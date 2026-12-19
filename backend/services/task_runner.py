"""Unified async task queue for PRTS downloads, voice prefetch, and checkpointed TTS synthesis."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import threading
import time
import unicodedata
import uuid
import wave
from typing import Any

from backend.db.connection import Database
from backend.engines.base import SynthesisRequest
from backend.engines.registry import EngineRegistry
from backend.services.avg_compiler import compile_chapter_timeline
from backend.services.cas_asset_store import CasAssetStore
from backend.services.cast_service import CastStudioService
from backend.services.prts_asset_resolver import PrtsAssetResolver
from backend.services.prts_operator_sync import VoiceBankService
from backend.services.prts_story_crawler import (
    PRTSStoryService,
    render_match_text,
    render_spoken_text,
)
from backend.ws_hub import EventHub


_ENGINE_SHORT_LABELS: dict[str, str] = {
    "windows-sapi": "Windows 自带",
    "edge-tts": "Edge-TTS",
    "qwen3-tts-0.6b": "Qwen3-0.6B",
    "qwen3-tts-1.7b": "Qwen3-1.7B",
}


def _engine_short_label(engine_id: str) -> str:
    return _ENGINE_SHORT_LABELS.get(engine_id, engine_id)


def _is_pure_punctuation(text: str) -> bool:
    """Return True if the line contains only punctuation/whitespace (e.g. '……' or '——')."""
    return not any(not (ch.isspace() or unicodedata.category(ch).startswith(("P", "S", "C"))) for ch in text)


def _make_short_silence_wav(duration_ms: int = 350, sample_rate: int = 16000) -> bytes:
    frames = b"\x00\x00" * int(sample_rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(frames)
    return buf.getvalue()


class TaskRunner:
    """Single-worker resilient queue with checkpointing, CAS deduplication, and auto-shutdown."""

    def __init__(
        self,
        db: Database,
        cas: CasAssetStore,
        events: EventHub,
        stories: PRTSStoryService,
        voice_bank: VoiceBankService,
        cast_service: CastStudioService,
        engines: EngineRegistry,
        asset_resolver: PrtsAssetResolver | None = None,
    ) -> None:
        self.db = db
        self.cas = cas
        self.events = events
        self.stories = stories
        self.voice_bank = voice_bank
        self.cast_service = cast_service
        self.engines = engines
        self.asset_resolver = asset_resolver

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._pause_wake = threading.Event()
        self._queue_running = threading.Event()
        self._paused = threading.Event()
        self._stop_current = threading.Event()
        self._shutdown_worker = threading.Event()
        self._running_task_id: str | None = None
        self._auto_shutdown_enabled = False
        self._shutdown_countdown_cancel = threading.Event()
        self._shutdown_countdown_active = False
        self._last_progress_emit = 0.0

        self._recover_interrupted_tasks()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    def queue_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._queue_running.is_set(),
                "paused": self._paused.is_set(),
                "busy": self._running_task_id is not None,
            }

    def _emit_queue_state(self) -> None:
        self.events.emit_sync("queue.state_changed", self.queue_state())

    def _recover_interrupted_tasks(self) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tasks SET status = 'queued', current_step = '已恢复排队（已保留进度）' WHERE status IN ('running', 'paused')"
            )
            conn.execute("UPDATE voice_packs SET status = 'stopped' WHERE status IN ('generating', 'paused')")

    def is_busy(self) -> bool:
        with self._lock:
            return self._running_task_id is not None

    def list_tasks(self, status: str | None = None, task_type: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            if status == "active":
                clauses.append("status IN ('queued', 'running', 'paused')")
            elif status == "attention":
                clauses.append("status IN ('partial', 'failed', 'cancelled')")
            else:
                clauses.append("status = ?")
                params.append(status)
        if task_type and task_type != "all":
            clauses.append("task_type = ?")
            params.append(task_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.query_all(
            f"SELECT * FROM tasks {where} ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'paused' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END, priority ASC, created_at DESC",
            tuple(params),
        )
        return [self._serialize_task(r) for r in rows]

    @staticmethod
    def _serialize_task(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "task_id": row["task_id"],
            "task_type": row["task_type"],
            "title": row["title"],
            "priority": int(row["priority"] or 100),
            "status": row["status"],
            "progress_done": int(row["progress_done"] or 0),
            "progress_total": int(row["progress_total"] or 0),
            "current_step": str(row.get("current_step") or ""),
            "result_ref_id": str(row.get("result_ref_id") or ""),
            "error_summary": str(row.get("error_summary") or ""),
            "created_at": int(row["created_at"] or 0),
            "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"),
        }

    def _emit_task(self, task_id: str, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_progress_emit) < 0.2:
            return
        self._last_progress_emit = now
        row = self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
        if row is not None:
            self.events.emit_sync("task.updated", self._serialize_task(row))

    def enqueue_story_download(self, collection_id: str, chapter_ids: list[str] | None = None) -> dict[str, Any]:
        col = self.db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if col is None:
            raise KeyError(f"找不到剧目：{collection_id}")
        if chapter_ids:
            placeholders = ",".join("?" for _ in chapter_ids)
            ch_rows = self.db.query_all(
                f"SELECT chapter_id FROM story_chapters WHERE collection_id = ? AND chapter_id IN ({placeholders}) ORDER BY sort_order ASC",
                (collection_id, *chapter_ids),
            )
        else:
            ch_rows = self.db.query_all(
                "SELECT chapter_id FROM story_chapters WHERE collection_id = ? ORDER BY sort_order ASC",
                (collection_id,),
            )
        ids = [str(r["chapter_id"]) for r in ch_rows]
        if not ids:
            raise ValueError("没有可下载的章节")
        task_id = f"task-{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        payload = {"collection_id": collection_id, "chapter_ids": ids}
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks(task_id, task_type, title, priority, status, progress_done, progress_total, current_step, payload_json, result_ref_id, created_at)
                VALUES (?, 'story_download', ?, 50, 'queued', 0, ?, '等待下载', ?, ?, ?)
                """,
                (task_id, f"下载剧目：{col['title']}（{len(ids)} 章）", len(ids), json.dumps(payload, ensure_ascii=False), collection_id, now),
            )
        self._emit_task(task_id, force=True)
        if self._queue_running.is_set():
            self._wake.set()
        return self._serialize_task(self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,)) or {})

    def enqueue_theater_preload(self, collection_id: str) -> dict[str, Any]:
        col = self.db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if col is None:
            raise KeyError(f"找不到剧目：{collection_id}")
        ch_rows = self.db.query_all(
            "SELECT chapter_id FROM story_chapters WHERE collection_id = ? ORDER BY sort_order ASC",
            (collection_id,),
        )
        ids = [str(r["chapter_id"]) for r in ch_rows]
        if not ids:
            raise ValueError("该剧目没有可预缓存的章节")
        task_id = f"task-{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        payload = {"collection_id": collection_id, "chapter_ids": ids}
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks(task_id, task_type, title, priority, status, progress_done, progress_total, current_step, payload_json, result_ref_id, created_at)
                VALUES (?, 'theater_preload', ?, 60, 'queued', 0, ?, '等待离线缓存演出素材', ?, ?, ?)
                """,
                (task_id, f"离线缓存剧场素材：{col['title']}（{len(ids)} 章）", len(ids), json.dumps(payload, ensure_ascii=False), collection_id, now),
            )
        self._emit_task(task_id, force=True)
        if self._queue_running.is_set():
            self._wake.set()
        return self._serialize_task(self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,)) or {})

    def enqueue_voice_prefetch(self, operator_ids: list[str], langs: list[str] | None = None) -> dict[str, Any]:
        if not operator_ids:
            raise ValueError("请选择至少一名干员")
        langs = langs or ["ja", "zh-CN"]
        task_id = f"task-{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        payload = {"operator_ids": list(operator_ids), "langs": list(langs)}
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks(task_id, task_type, title, priority, status, progress_done, progress_total, current_step, payload_json, created_at)
                VALUES (?, 'voice_bank_prefetch', ?, 80, 'queued', 0, ?, '等待拉取参考音源', ?, ?)
                """,
                (task_id, f"预取干员参考音源（{len(operator_ids)} 名）", len(operator_ids), json.dumps(payload, ensure_ascii=False), now),
            )
        self._emit_task(task_id, force=True)
        if self._queue_running.is_set():
            self._wake.set()
        return self._serialize_task(self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,)) or {})

    def enqueue_quick_synthesis(
        self,
        *,
        collection_id: str,
        chapter_ids: list[str] | None,
        engine_id: str,
        engine_options: dict[str, Any],
        voice_source: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        col = self.db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if col is None:
            raise KeyError(f"找不到剧目：{collection_id}")
        provider = self.engines.get(engine_id)
        if not chapter_ids:
            ch_rows = self.db.query_all(
                "SELECT chapter_id FROM story_chapters WHERE collection_id = ? AND is_downloaded = 1 ORDER BY sort_order ASC",
                (collection_id,),
            )
            chapter_ids = [str(r["chapter_id"]) for r in ch_rows]
        if not chapter_ids:
            raise ValueError("该剧目尚无已下载的章节")

        voice_source = voice_source or {"kind": "preset", "id": str(engine_options.get("voice") or "")}
        ref_audio_sha = ""
        ref_transcript = ""
        clone_method = "audio_only"
        voice_label = str(engine_options.get("voice") or provider.label)

        if provider.descriptor()["capabilities"]["requires_gpu_sidecar"]:
            kind = str(voice_source.get("kind") or "")
            vid = str(voice_source.get("id") or "")
            if kind == "operator" and vid:
                mat = self.voice_bank.resolve_operator_clone_material(
                    vid,
                    requested_lang=str(voice_source.get("lang") or "ja"),
                    clone_method="audio_only",
                    download_if_missing=True,
                )
                ref_audio_sha = mat["audio_sha256"]
                ref_transcript = mat["transcript"]
                op = self.db.query_one("SELECT name_zh FROM operators WHERE operator_id = ?", (vid,))
                voice_label = f"克隆 · {(op or {}).get('name_zh', vid)}"
            elif kind == "custom_voice" and vid:
                cv = self.db.query_one("SELECT * FROM custom_voices WHERE voice_id = ?", (vid,))
                if cv is None:
                    raise ValueError(f"找不到自定义音色：{vid}")
                ref_audio_sha = str(cv["audio_sha256"])
                ref_transcript = str(cv.get("transcript") or "")
                voice_label = f"克隆 · {cv['display_name']}"
            else:
                raise ValueError("Qwen3 声音克隆模式需要选择一名干员或自定义音色作为参考音频")

        eng_label = _engine_short_label(provider.engine_id)
        if len(chapter_ids) == 1:
            ch_row = self.db.query_one(
                "SELECT story_name, phase_tag FROM story_chapters WHERE chapter_id = ?",
                (chapter_ids[0],),
            )
            if ch_row:
                pt = str(ch_row.get("phase_tag") or "").strip()
                scope_label = f"{ch_row['story_name']}{f' ({pt})' if pt else ''}"
            else:
                scope_label = str(col["title"])
        else:
            scope_label = f"{col['title']} · {len(chapter_ids)}章"

        return self._create_pack_and_task(
            collection_id=collection_id,
            cast_project_id=None,
            title=f"{scope_label}（{eng_label} · {voice_label}）",
            mode="quick",
            engine_id=engine_id,
            engine_options=engine_options,
            voice_summary=f"{eng_label} · {voice_label}",
            chapter_ids=chapter_ids,
            speaker_voice_map={
                "__default__": {
                    "voice": str(engine_options.get("voice") or ""),
                    "audio_sha256": ref_audio_sha,
                    "transcript": ref_transcript,
                    "clone_method": clone_method,
                }
            },
        )

    def enqueue_cast_project(self, project_id: str) -> dict[str, Any]:
        project = self.cast_service.prepare_project_materials(project_id)
        chapter_ids = list(project["chapter_ids"])
        engine_id = str(project["engine_id"])
        provider = self.engines.get(engine_id)
        eng_label = _engine_short_label(provider.engine_id)
        speaker_map: dict[str, dict[str, Any]] = {}
        for b in project["bindings"]:
            speaker_map[str(b["speaker_key"])] = {
                "voice": "",
                "audio_sha256": str(b.get("resolved_audio_sha256") or ""),
                "transcript": str(b.get("resolved_transcript") or ""),
                "clone_method": str(b.get("clone_method") or "audio_only"),
            }
        base_name = str(project["name"]).strip()
        pack_title = base_name if eng_label in base_name else f"{base_name}（{eng_label} · 多角色）"
        return self._create_pack_and_task(
            collection_id=str(project["collection_id"]),
            cast_project_id=project_id,
            title=pack_title,
            mode="immersive",
            engine_id=engine_id,
            engine_options=dict(project["engine_options"]),
            voice_summary=f"{eng_label} · {len(speaker_map)} 角色沉浸配音",
            chapter_ids=chapter_ids,
            speaker_voice_map=speaker_map,
        )

    def _create_pack_and_task(
        self,
        *,
        collection_id: str,
        cast_project_id: str | None,
        title: str,
        mode: str,
        engine_id: str,
        engine_options: dict[str, Any],
        voice_summary: str,
        chapter_ids: list[str],
        speaker_voice_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        nickname = str(self.db.get_setting("doctor_nickname", "博士") or "博士")
        placeholders = ",".join("?" for _ in chapter_ids)
        # Preserve exact chapter order
        ch_order = {cid: i for i, cid in enumerate(chapter_ids)}
        raw_lines = self.db.query_all(
            f"""
            SELECT line_uid, chapter_id, seq, speaker_raw, speaker_key, raw_text, match_template
            FROM dialogue_lines
            WHERE chapter_id IN ({placeholders}) AND should_speak = 1
            """,
            tuple(chapter_ids),
        )
        raw_lines.sort(key=lambda r: (ch_order.get(str(r["chapter_id"]), 9999), int(r["seq"])))
        if not raw_lines:
            raise ValueError("所选章节中没有可合成的有效台词")

        pack_id = f"pack-{uuid.uuid4().hex[:10]}"
        task_id = f"task-{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO voice_packs(
                    pack_id, collection_id, cast_project_id, title, mode, engine_id, voice_summary,
                    nickname_used, chapter_ids_json, total_lines, completed_lines, failed_lines,
                    status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 'queued', ?, ?)
                """,
                (
                    pack_id,
                    collection_id,
                    cast_project_id,
                    title,
                    mode,
                    engine_id,
                    voice_summary,
                    nickname,
                    json.dumps(chapter_ids, ensure_ascii=False),
                    len(raw_lines),
                    now,
                    now,
                ),
            )
            conn.executemany(
                """
                INSERT INTO voice_pack_lines(
                    pack_id, seq_global, line_uid, chapter_id, speaker_label, spoken_text, match_text, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                [
                    (
                        pack_id,
                        idx,
                        line["line_uid"],
                        line["chapter_id"],
                        str(line["speaker_raw"] or "旁白"),
                        render_spoken_text(str(line["raw_text"]), nickname),
                        render_match_text(str(line["match_template"]), nickname),
                        now,
                    )
                    for idx, line in enumerate(raw_lines)
                ],
            )
            payload = {
                "pack_id": pack_id,
                "engine_id": engine_id,
                "engine_options": engine_options,
                "speaker_voice_map": speaker_voice_map,
                "line_speaker_keys": {idx: str(line["speaker_key"]) for idx, line in enumerate(raw_lines)},
            }
            conn.execute(
                """
                INSERT INTO tasks(task_id, task_type, title, priority, status, progress_done, progress_total, current_step, payload_json, result_ref_id, created_at)
                VALUES (?, 'pack_synthesis', ?, 100, 'queued', 0, ?, '等待合成', ?, ?, ?)
                """,
                (task_id, f"合成语音：{title}", len(raw_lines), json.dumps(payload, ensure_ascii=False), pack_id, now),
            )
        self._emit_task(task_id, force=True)
        if self._queue_running.is_set():
            self._wake.set()
        return {
            "pack_id": pack_id,
            "task": self._serialize_task(self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,)) or {}),
        }

    def control_queue(self, action: str) -> dict[str, Any]:
        if action == "pause":
            if self._queue_running.is_set() or self._running_task_id is not None:
                self._paused.set()
                if self._running_task_id:
                    self.db.execute(
                        "UPDATE tasks SET status = 'paused', current_step = '正在暂停（当前句/批次完成后挂起）' WHERE task_id = ? AND status = 'running'",
                        (self._running_task_id,),
                    )
                    row = self.db.query_one(
                        "SELECT task_type, result_ref_id FROM tasks WHERE task_id = ?",
                        (self._running_task_id,),
                    )
                    if row and row["task_type"] == "pack_synthesis" and row.get("result_ref_id"):
                        self.db.execute(
                            "UPDATE voice_packs SET status = 'paused', updated_at = ? WHERE pack_id = ? AND status = 'generating'",
                            (int(time.time()), str(row["result_ref_id"])),
                        )
                    self._emit_task(self._running_task_id, force=True)
        elif action in {"start", "resume"}:
            self._paused.clear()
            self._stop_current.clear()
            self._queue_running.set()
            if self._running_task_id:
                self.db.execute(
                    "UPDATE tasks SET status = 'running', current_step = '已恢复运行' WHERE task_id = ? AND status = 'paused'",
                    (self._running_task_id,),
                )
                row = self.db.query_one(
                    "SELECT task_type, result_ref_id FROM tasks WHERE task_id = ?",
                    (self._running_task_id,),
                )
                if row and row["task_type"] == "pack_synthesis" and row.get("result_ref_id"):
                    self.db.execute(
                        "UPDATE voice_packs SET status = 'generating', updated_at = ? WHERE pack_id = ? AND status = 'paused'",
                        (int(time.time()), str(row["result_ref_id"])),
                    )
                self._emit_task(self._running_task_id, force=True)
            self._pause_wake.set()
            self._wake.set()
        elif action == "stop_all":
            self._paused.clear()
            self._queue_running.clear()
            self._stop_current.set()
            self._pause_wake.set()
            self.db.execute("UPDATE tasks SET status = 'cancelled', current_step = '用户停止（已保留进度）' WHERE status = 'queued'")
            for row in self.db.query_all("SELECT task_id FROM tasks WHERE status IN ('running', 'paused', 'cancelled')"):
                self._emit_task(str(row["task_id"]), force=True)
        self._emit_queue_state()
        return {"ok": True, **self.queue_state()}

    def control_task(self, task_id: str, action: str) -> dict[str, Any]:
        task = self.db.query_one("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
        if task is None:
            raise KeyError(f"找不到任务：{task_id}")
        if action == "cancel":
            if self._running_task_id == task_id:
                self._stop_current.set()
                self._pause_wake.set()
            else:
                self.db.execute("UPDATE tasks SET status = 'cancelled', current_step = '已取消' WHERE task_id = ?", (task_id,))
                if task["task_type"] == "pack_synthesis" and task.get("result_ref_id"):
                    self.db.execute(
                        "UPDATE voice_packs SET status = 'stopped', updated_at = ? WHERE pack_id = ? AND status IN ('queued', 'generating', 'paused')",
                        (int(time.time()), str(task["result_ref_id"])),
                    )
                self._emit_task(task_id, force=True)
        elif action == "move_top":
            min_row = self.db.query_one("SELECT COALESCE(MIN(priority), 10) AS p FROM tasks WHERE status = 'queued'")
            new_p = int((min_row or {}).get("p", 10)) - 1
            self.db.execute("UPDATE tasks SET priority = ? WHERE task_id = ?", (new_p, task_id))
            self._emit_task(task_id, force=True)
        elif action in {"retry_failed", "resume_task"}:
            if task["task_type"] == "pack_synthesis":
                pack_id = str(task["result_ref_id"])
                self.db.execute("UPDATE voice_pack_lines SET status = 'pending', error_message = '' WHERE pack_id = ? AND status = 'failed'", (pack_id,))
                self.db.execute("UPDATE voice_packs SET status = 'queued', failed_lines = 0 WHERE pack_id = ?", (pack_id,))
            self.db.execute("UPDATE tasks SET status = 'queued', error_summary = '', current_step = '已加入队列（断点续跑）' WHERE task_id = ?", (task_id,))
            self._emit_task(task_id, force=True)
            if action == "resume_task":
                self._paused.clear()
                self._stop_current.clear()
                self._queue_running.set()
                self._pause_wake.set()
                self._wake.set()
                self._emit_queue_state()
            elif self._queue_running.is_set() and not self._paused.is_set():
                self._wake.set()
        elif action == "delete_record":
            if self._running_task_id == task_id:
                raise RuntimeError("无法删除正在运行中的任务，请先取消")
            self.db.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
            self.events.emit_sync("task.updated", {"task_id": task_id, "deleted": True})
        return {"ok": True}

    def set_auto_shutdown(self, *, enabled: bool | None = None, cancel_countdown: bool = False) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self._auto_shutdown_enabled = bool(enabled)
            if cancel_countdown and self._shutdown_countdown_active:
                self._shutdown_countdown_cancel.set()
                self._shutdown_countdown_active = False
                self.events.emit_sync("system.shutdown_countdown", {"active": False, "remaining_seconds": 0})
            return {
                "enabled": self._auto_shutdown_enabled,
                "countdown_active": self._shutdown_countdown_active,
            }

    def _trigger_shutdown_countdown(self) -> None:
        with self._lock:
            if not self._auto_shutdown_enabled or self._shutdown_countdown_active:
                return
            self._shutdown_countdown_active = True
            self._shutdown_countdown_cancel.clear()

        def countdown() -> None:
            for remaining in range(60, 0, -1):
                if self._shutdown_countdown_cancel.is_set() or self._shutdown_worker.is_set():
                    with self._lock:
                        self._shutdown_countdown_active = False
                    self.events.emit_sync("system.shutdown_countdown", {"active": False, "remaining_seconds": 0})
                    return
                self.events.emit_sync("system.shutdown_countdown", {"active": True, "remaining_seconds": remaining})
                time.sleep(1.0)
            with self._lock:
                self._shutdown_countdown_active = False
                self._auto_shutdown_enabled = False
            self.events.emit_sync("system.shutdown_countdown", {"active": False, "remaining_seconds": 0})
            if os.name == "nt":
                subprocess.Popen(["shutdown", "/s", "/t", "5"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        threading.Thread(target=countdown, daemon=True).start()

    def _wait_if_paused(
        self,
        *,
        task_id: str | None = None,
        pack_id: str | None = None,
        completed: int | None = None,
        total: int | None = None,
    ) -> bool:
        notified_paused = False
        while self._paused.is_set():
            if self._stop_current.is_set() or self._shutdown_worker.is_set():
                return False
            if not notified_paused and task_id is not None:
                notified_paused = True
                msg = (
                    f"已暂停（已完成 {completed}/{total}，点击继续恢复）"
                    if completed is not None and total is not None
                    else "已暂停（点击继续恢复）"
                )
                self.db.execute(
                    "UPDATE tasks SET status = 'paused', current_step = ? WHERE task_id = ? AND status IN ('running', 'paused')",
                    (msg, task_id),
                )
                if pack_id:
                    self.db.execute(
                        "UPDATE voice_packs SET status = 'paused', updated_at = ? WHERE pack_id = ? AND status IN ('generating', 'paused')",
                        (int(time.time()), pack_id),
                    )
                self._emit_task(task_id, force=True)
            self._pause_wake.wait(timeout=0.15)
            self._pause_wake.clear()
        return not (self._stop_current.is_set() or self._shutdown_worker.is_set())

    def _loop(self) -> None:
        ran_any_in_batch = False
        while not self._shutdown_worker.is_set():
            if not self._queue_running.is_set():
                ran_any_in_batch = False
                self._wake.wait(timeout=1.0)
                self._wake.clear()
                continue

            nxt = self.db.query_one(
                "SELECT * FROM tasks WHERE status = 'queued' ORDER BY priority ASC, created_at ASC LIMIT 1"
            )
            if nxt is None:
                self._queue_running.clear()
                self._paused.clear()
                self._emit_queue_state()
                if ran_any_in_batch and not self._stop_current.is_set():
                    ran_any_in_batch = False
                    self._trigger_shutdown_countdown()
                self._wake.wait(timeout=1.0)
                self._wake.clear()
                continue

            if self._paused.is_set():
                time.sleep(0.2)
                continue

            ran_any_in_batch = True
            self._stop_current.clear()
            task_id = str(nxt["task_id"])
            with self._lock:
                self._running_task_id = task_id
            self._emit_queue_state()
            try:
                self._execute_task(nxt)
            finally:
                with self._lock:
                    self._running_task_id = None
                self._emit_queue_state()

    def _execute_task(self, task: dict[str, Any]) -> None:
        task_id = str(task["task_id"])
        task_type = str(task["task_type"])
        payload = json.loads(str(task["payload_json"] or "{}"))
        now = int(time.time())
        self.db.execute(
            "UPDATE tasks SET status = 'running', started_at = COALESCE(started_at, ?), error_summary = '' WHERE task_id = ?",
            (now, task_id),
        )
        self._emit_task(task_id, force=True)

        try:
            if task_type == "story_download":
                self._run_story_download(task_id, payload)
            elif task_type == "theater_preload":
                self._run_theater_preload(task_id, payload)
            elif task_type == "voice_bank_prefetch":
                self._run_voice_prefetch(task_id, payload)
            elif task_type == "pack_synthesis":
                self._run_pack_synthesis(task_id, payload)
            else:
                raise ValueError(f"未知任务类型：{task_type}")
        except Exception as exc:
            self.db.execute(
                "UPDATE tasks SET status = 'failed', error_summary = ?, current_step = '任务失败', finished_at = ? WHERE task_id = ?",
                (str(exc), int(time.time()), task_id),
            )
            self._emit_task(task_id, force=True)

    def _run_story_download(self, task_id: str, payload: dict[str, Any]) -> None:
        chapter_ids = list(payload.get("chapter_ids") or [])
        total = len(chapter_ids)
        done = 0
        errors: list[str] = []
        for ch_id in chapter_ids:
            if not self._wait_if_paused():
                self.db.execute("UPDATE tasks SET status = 'cancelled', current_step = '已停止（已保留完成章节）' WHERE task_id = ?", (task_id,))
                self._emit_task(task_id, force=True)
                return
            try:
                self.stories.download_chapter(
                    ch_id,
                    progress=lambda step: self._update_step(task_id, done, total, step),
                )
                if self.asset_resolver is not None:
                    self._preload_chapter_avg_assets(task_id, ch_id, done, total)
                done += 1
                self._update_step(task_id, done, total, f"已完成 {done}/{total} 章（含剧本与演出素材）")
            except Exception as exc:
                errors.append(str(exc))
        final_status = "completed" if not errors else ("partial" if done > 0 else "failed")
        self.db.execute(
            "UPDATE tasks SET status = ?, progress_done = ?, progress_total = ?, current_step = ?, error_summary = ?, finished_at = ? WHERE task_id = ?",
            (final_status, done, total, f"下载结束（成功 {done}/{total}）", "；".join(errors[:3]), int(time.time()), task_id),
        )
        self._emit_task(task_id, force=True)

    def _preload_chapter_avg_assets(self, task_id: str, chapter_id: str, done: int, total: int) -> None:
        if self.asset_resolver is None:
            return
        ch = self.db.query_one(
            "SELECT story_name, raw_wikitext FROM story_chapters WHERE chapter_id = ?",
            (chapter_id,),
        )
        raw_wiki = str((ch or {}).get("raw_wikitext") or "")
        if not raw_wiki.strip():
            return
        story_name = str((ch or {}).get("story_name") or chapter_id)
        try:
            compiled = compile_chapter_timeline(
                chapter_id=chapter_id,
                raw_wikitext=raw_wiki,
                resolver=self.asset_resolver,
            )
            urls = list(compiled.get("preload_media_urls") or [])
            if urls:
                self.asset_resolver.preload_chapter_media(
                    urls,
                    max_workers=4,
                    on_progress=lambda c, t: self._update_step(
                        task_id,
                        done,
                        total,
                        f"已完成 {done}/{total} 章 · 离线缓存 {story_name} 演出素材 ({c}/{t})",
                    ),
                )
        except Exception:
            pass

    def _run_theater_preload(self, task_id: str, payload: dict[str, Any]) -> None:
        chapter_ids = list(payload.get("chapter_ids") or [])
        total = len(chapter_ids)
        done = 0
        errors: list[str] = []
        for ch_id in chapter_ids:
            if not self._wait_if_paused():
                self.db.execute("UPDATE tasks SET status = 'cancelled', current_step = '已停止（已保留已缓存素材）' WHERE task_id = ?", (task_id,))
                self._emit_task(task_id, force=True)
                return
            try:
                ch = self.db.query_one("SELECT is_downloaded, prts_page, raw_wikitext FROM story_chapters WHERE chapter_id = ?", (ch_id,))
                if ch is not None and not str(ch.get("raw_wikitext") or "").strip() and str(ch.get("prts_page") or ""):
                    self.stories.download_chapter(
                        ch_id,
                        progress=lambda step: self._update_step(task_id, done, total, step),
                    )
                self._preload_chapter_avg_assets(task_id, ch_id, done, total)
                done += 1
                self._update_step(task_id, done, total, f"已缓存 {done}/{total} 章演出素材")
            except Exception as exc:
                errors.append(str(exc))
        final_status = "completed" if not errors else ("partial" if done > 0 else "failed")
        self.db.execute(
            "UPDATE tasks SET status = ?, progress_done = ?, progress_total = ?, current_step = ?, error_summary = ?, finished_at = ? WHERE task_id = ?",
            (final_status, done, total, f"演出素材缓存完成（{done}/{total} 章）", "；".join(errors[:3]), int(time.time()), task_id),
        )
        self._emit_task(task_id, force=True)

    def _run_voice_prefetch(self, task_id: str, payload: dict[str, Any]) -> None:
        op_ids = list(payload.get("operator_ids") or [])
        langs = list(payload.get("langs") or ["ja", "zh-CN"])
        total = len(op_ids)
        done = 0
        errors: list[str] = []
        for op_id in op_ids:
            if not self._wait_if_paused():
                self.db.execute("UPDATE tasks SET status = 'cancelled', current_step = '已停止' WHERE task_id = ?", (task_id,))
                self._emit_task(task_id, force=True)
                return
            try:
                for lang in langs:
                    self.voice_bank.resolve_operator_clone_material(op_id, requested_lang=lang, download_if_missing=True)
                done += 1
                self._update_step(task_id, done, total, f"已缓存 {done}/{total} 名干员")
            except Exception as exc:
                errors.append(f"{op_id}: {exc}")
        final_status = "completed" if not errors else ("partial" if done > 0 else "failed")
        self.db.execute(
            "UPDATE tasks SET status = ?, progress_done = ?, progress_total = ?, current_step = ?, error_summary = ?, finished_at = ? WHERE task_id = ?",
            (final_status, done, total, f"预取完成（成功 {done}/{total}）", "；".join(errors[:3]), int(time.time()), task_id),
        )
        self._emit_task(task_id, force=True)

    def _run_pack_synthesis(self, task_id: str, payload: dict[str, Any]) -> None:
        pack_id = str(payload["pack_id"])
        engine_id = str(payload["engine_id"])
        engine_options = dict(payload.get("engine_options") or {})
        speaker_voice_map: dict[str, dict[str, Any]] = payload.get("speaker_voice_map") or {}
        line_speaker_keys: dict[str, str] = {str(k): str(v) for k, v in (payload.get("line_speaker_keys") or {}).items()}
        provider = self.engines.get(engine_id)
        requires_gpu = bool(provider.descriptor().get("capabilities", {}).get("requires_gpu_sidecar"))

        self.db.execute("UPDATE voice_packs SET status = 'generating', updated_at = ? WHERE pack_id = ?", (int(time.time()), pack_id))
        lines = self.db.query_all(
            "SELECT seq_global, speaker_label, spoken_text, status FROM voice_pack_lines WHERE pack_id = ? ORDER BY seq_global ASC",
            (pack_id,),
        )
        total = len(lines)
        completed = sum(1 for r in lines if r["status"] == "completed")
        failed = 0
        consecutive_failures = 0
        errors: list[str] = []
        circuit_broken = False

        # Immediately sync checkpointed progress on start/resume
        self._update_step(
            task_id,
            completed,
            total,
            f"准备合成（已完成 {completed}/{total}）" if completed > 0 else f"准备合成（共 {total} 句）",
            force=True,
        )

        # Build pending synthesis work items
        pending_items: list[dict[str, Any]] = []
        for line in lines:
            if line["status"] == "completed":
                continue
            seq = int(line["seq_global"])
            spoken = str(line["spoken_text"])
            spk_key = line_speaker_keys.get(str(seq), "__default__")
            vcfg = speaker_voice_map.get(spk_key) or speaker_voice_map.get("__default__") or {}

            ref_audio_path = ""
            ref_sha = str(vcfg.get("audio_sha256") or "")
            if ref_sha:
                resolved = self.cas.resolve_path(ref_sha)
                if resolved is not None:
                    ref_audio_path = str(resolved[0])

            clone_method = str(vcfg.get("clone_method") or "audio_only")
            req = SynthesisRequest(
                text=spoken,
                engine_options=engine_options,
                voice=str(vcfg.get("voice") or engine_options.get("voice") or ""),
                speed=float(engine_options.get("speed", 1.0)),
                reference_audio_path=ref_audio_path,
                reference_text=str(vcfg.get("transcript") or ""),
                clone_method=clone_method,
            )
            synth_key = hashlib.sha256(
                json.dumps(
                    {
                        "text": spoken,
                        "ref_sha": ref_sha,
                        "fp": provider.fingerprint_fields(req),
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            pending_items.append(
                {
                    "seq": seq,
                    "speaker_label": str(line["speaker_label"]),
                    "spoken": spoken,
                    "spk_key": spk_key,
                    "group_key": (spk_key, ref_sha, clone_method),
                    "req": req,
                    "synth_key": synth_key,
                }
            )

        # Determine batch size and scheduling plan for GPU sidecar engines
        if requires_gpu:
            raw_opt = engine_options.get("batch_size")
            if raw_opt is not None and str(raw_opt).strip().lower() not in {"", "auto", "0"}:
                try:
                    batch_size = max(1, min(12, int(raw_opt)))
                except (TypeError, ValueError):
                    batch_size = 4
            else:
                batch_enabled = bool(self.db.get_setting("qwen_batch_enabled", True))
                if batch_enabled:
                    try:
                        batch_size = max(2, min(12, int(self.db.get_setting("qwen_batch_size", 4) or 4)))
                    except (TypeError, ValueError):
                        batch_size = 4
                else:
                    batch_size = 1

            eff_backend = str(engine_options.get("gpu_backend") or "").strip().lower()
            if not eff_backend or eff_backend == "auto":
                eff_backend = str(self.db.get_setting("default_gpu_backend", "auto") or "auto").strip().lower()
            if eff_backend == "cpu":
                batch_size = 1

            if batch_size > 1:
                # Cross-speaker length-bucketed batching: group similar text lengths together to minimize padding waste
                sorted_items = sorted(pending_items, key=lambda it: (len(it["spoken"]), it["spk_key"], it["seq"]))
                work_groups = [sorted_items] if sorted_items else []
            else:
                # Sequential mode: group by speaker to maximize prompt locality
                grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
                for item in pending_items:
                    grouped.setdefault(item["group_key"], []).append(item)
                work_groups = list(grouped.values())
        else:
            batch_size = 1
            work_groups = [pending_items] if pending_items else []

        def _mark_stopped() -> None:
            self.db.execute(
                "UPDATE voice_packs SET status = 'stopped', completed_lines = ?, failed_lines = ?, updated_at = ? WHERE pack_id = ?",
                (completed, failed, int(time.time()), pack_id),
            )
            self.db.execute(
                "UPDATE tasks SET status = 'cancelled', progress_done = ?, progress_total = ?, current_step = '已停止（已保留断点）' WHERE task_id = ?",
                (completed, total, task_id),
            )
            self._emit_task(task_id, force=True)

        def _commit_line_ok(item: dict[str, Any], audio_sha: str, *, cached: bool = False) -> None:
            nonlocal completed, consecutive_failures
            now_ts = int(time.time())
            seq = item["seq"]
            spoken = item["spoken"]
            preview = spoken[:22] + ("…" if len(spoken) > 22 else "")
            self.db.execute(
                "UPDATE voice_pack_lines SET status = 'completed', audio_sha256 = ?, error_message = '', updated_at = ? WHERE pack_id = ? AND seq_global = ?",
                (audio_sha, now_ts, pack_id, seq),
            )
            completed += 1
            consecutive_failures = 0
            self.db.execute(
                "UPDATE voice_packs SET completed_lines = ?, updated_at = ? WHERE pack_id = ?",
                (completed, now_ts, pack_id),
            )
            tag = "命中缓存" if cached else "已完成"
            self._update_step(task_id, completed, total, f"{tag} [{item['speaker_label']}] {preview}")

        def _commit_line_fail(item: dict[str, Any], exc: Exception) -> bool:
            nonlocal failed, consecutive_failures, circuit_broken
            failed += 1
            consecutive_failures += 1
            seq = item["seq"]
            err_msg = str(exc)
            errors.append(f"第{seq + 1}句: {err_msg}")
            self.db.execute(
                "UPDATE voice_pack_lines SET status = 'failed', error_message = ?, updated_at = ? WHERE pack_id = ? AND seq_global = ?",
                (err_msg, int(time.time()), pack_id, seq),
            )
            self.db.execute(
                "UPDATE voice_packs SET failed_lines = ?, updated_at = ? WHERE pack_id = ?",
                (failed, int(time.time()), pack_id),
            )
            self.db.execute(
                "UPDATE tasks SET error_summary = ?, current_step = ? WHERE task_id = ?",
                (err_msg, f"第 {seq + 1} 句失败（累计失败 {failed}）", task_id),
            )
            self._emit_task(task_id, force=True)
            if consecutive_failures >= 3:
                circuit_broken = True
                errors.insert(0, f"连续 {consecutive_failures} 句失败已自动熔断停止：{err_msg}")
                return True
            return False

        for group in work_groups:
            if circuit_broken:
                break
            uncached_group: list[dict[str, Any]] = []
            # Fast-path: pure punctuation and CAS cross-chapter audio cache hits
            for item in group:
                if not self._wait_if_paused(task_id=task_id, pack_id=pack_id, completed=completed, total=total):
                    _mark_stopped()
                    return
                if _is_pure_punctuation(item["spoken"]):
                    asset = self.cas.store_bytes(
                        _make_short_silence_wav(350),
                        ".wav",
                        "synthesized",
                        synthesis_key=f"silence:{item['synth_key']}",
                        trim_silence=False,
                    )
                    _commit_line_ok(item, str(asset["sha256"]), cached=True)
                    continue
                cached_asset = self.cas.find_by_synthesis_key(item["synth_key"])
                if cached_asset is not None:
                    _commit_line_ok(item, str(cached_asset["sha256"]), cached=True)
                    continue
                uncached_group.append(item)

            # Process uncached items in mini-batches (batch_size=1 for non-GPU/CPU, 1..4 for GPU)
            for idx in range(0, len(uncached_group), batch_size):
                if circuit_broken:
                    break
                if not self._wait_if_paused(task_id=task_id, pack_id=pack_id, completed=completed, total=total):
                    _mark_stopped()
                    return

                batch = uncached_group[idx : idx + batch_size]
                # Deduplicate identical synth_keys within the same mini-batch & skip keys populated by earlier batches
                unique_batch: list[dict[str, Any]] = []
                dup_map: dict[str, list[dict[str, Any]]] = {}
                for it in batch:
                    sk = it["synth_key"]
                    if sk in dup_map:
                        dup_map[sk].append(it)
                        continue
                    earlier_hit = self.cas.find_by_synthesis_key(sk)
                    if earlier_hit is not None:
                        _commit_line_ok(it, str(earlier_hit["sha256"]), cached=True)
                        continue
                    dup_map[sk] = [it]
                    unique_batch.append(it)

                if not unique_batch:
                    continue

                first_item = unique_batch[0]
                preview = first_item["spoken"][:22] + ("…" if len(first_item["spoken"]) > 22 else "")
                if len(unique_batch) > 1:
                    step_text = f"批量合成 {len(unique_batch)} 句 [{first_item['speaker_label']}]：{preview}"
                else:
                    step_text = f"正在合成第 {first_item['seq'] + 1}/{total} 句：[{first_item['speaker_label']}] {preview}"
                self._update_step(task_id, completed, total, step_text, force=(completed == 0 and failed == 0))

                if len(unique_batch) > 1:
                    try:
                        results = provider.synthesize_batch([it["req"] for it in unique_batch])
                        if len(results) != len(unique_batch):
                            raise RuntimeError(f"批量合成输出数量不匹配：{len(results)} != {len(unique_batch)}")
                        for it, res in zip(unique_batch, results):
                            asset = self.cas.store_bytes(
                                res.audio_bytes,
                                res.ext,
                                "synthesized",
                                synthesis_key=it["synth_key"],
                                trim_silence=True,
                            )
                            audio_sha = str(asset["sha256"])
                            for dup_it in dup_map[it["synth_key"]]:
                                _commit_line_ok(dup_it, audio_sha, cached=(dup_it is not it))
                        continue
                    except Exception:
                        # Fallback to single-item synthesis so one bad line doesn't fail the whole batch
                        pass

                for it in unique_batch:
                    if not self._wait_if_paused(task_id=task_id, pack_id=pack_id, completed=completed, total=total):
                        _mark_stopped()
                        return
                    try:
                        # Re-check CAS in case an earlier line in this run populated the exact same key
                        cached_asset = self.cas.find_by_synthesis_key(it["synth_key"])
                        if cached_asset is not None:
                            audio_sha = str(cached_asset["sha256"])
                            for dup_it in dup_map[it["synth_key"]]:
                                _commit_line_ok(dup_it, audio_sha, cached=True)
                            continue
                        result = provider.synthesize(it["req"])
                        asset = self.cas.store_bytes(
                            result.audio_bytes,
                            result.ext,
                            "synthesized",
                            synthesis_key=it["synth_key"],
                            trim_silence=True,
                        )
                        audio_sha = str(asset["sha256"])
                        for dup_it in dup_map[it["synth_key"]]:
                            _commit_line_ok(dup_it, audio_sha, cached=(dup_it is not it))
                    except Exception as exc:
                        should_break = False
                        for dup_it in dup_map[it["synth_key"]]:
                            if _commit_line_fail(dup_it, exc):
                                should_break = True
                                break
                        if should_break:
                            break

        now = int(time.time())
        if failed == 0 and completed == total:
            pack_status = task_status = "completed"
        elif completed > 0:
            pack_status = task_status = "partial"
        else:
            pack_status = task_status = "failed"

        self.db.execute(
            "UPDATE voice_packs SET status = ?, completed_lines = ?, failed_lines = ?, updated_at = ? WHERE pack_id = ?",
            (pack_status, completed, failed, now, pack_id),
        )
        step_msg = (
            f"已熔断（完成 {completed}/{total}，失败 {failed}）"
            if circuit_broken
            else f"完成 {completed}/{total}" + (f"，失败 {failed}" if failed else "")
        )
        self.db.execute(
            "UPDATE tasks SET status = ?, progress_done = ?, progress_total = ?, current_step = ?, error_summary = ?, finished_at = ? WHERE task_id = ?",
            (task_status, completed, total, step_msg, "；".join(errors[:2]), now, task_id),
        )
        self._emit_task(task_id, force=True)

    def _update_step(self, task_id: str, done: int, total: int, step: str, force: bool = False) -> None:
        self.db.execute(
            "UPDATE tasks SET progress_done = ?, progress_total = ?, current_step = ? WHERE task_id = ?",
            (done, total, step, task_id),
        )
        self._emit_task(task_id, force=force)

    def shutdown(self) -> None:
        self._shutdown_worker.set()
        self._stop_current.set()
        self._shutdown_countdown_cancel.set()
        self._pause_wake.set()
        self._wake.set()

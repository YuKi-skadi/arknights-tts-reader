"""Storage overview, portable voice pack export, reference-safe deletion, and cache cleanup."""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from backend.config import cache_dir, cas_dir, db_path, exports_dir, theater_assets_dir
from backend.db.connection import Database
from backend.services.cas_asset_store import CasAssetStore
from backend.services.task_runner import TaskRunner


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus"}


def _dir_stats(path: Path) -> tuple[int, int]:
    if not path.exists():
        return 0, 0
    total = 0
    count = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
                count += 1
            except OSError:
                pass
    return total, count


def _dir_size(path: Path) -> int:
    return _dir_stats(path)[0]


def _theater_media_stats(path: Path) -> dict[str, int]:
    img_bytes = 0
    img_count = 0
    aud_bytes = 0
    aud_count = 0
    other_bytes = 0
    other_count = 0
    if path.exists():
        for item in path.rglob("*"):
            if not item.is_file():
                continue
            try:
                sz = item.stat().st_size
            except OSError:
                continue
            ext = item.suffix.lower()
            if ext in _IMAGE_EXTS:
                img_bytes += sz
                img_count += 1
            elif ext in _AUDIO_EXTS:
                aud_bytes += sz
                aud_count += 1
            else:
                other_bytes += sz
                other_count += 1
    return {
        "bytes": img_bytes + aud_bytes + other_bytes,
        "image_bytes": img_bytes,
        "image_count": img_count,
        "audio_bytes": aud_bytes,
        "audio_count": aud_count,
        "total_files": img_count + aud_count + other_count,
    }


def _safe_filename(value: str, fallback: str = "pack") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or "")).strip(" .")
    return (cleaned or fallback)[:80]


class StorageService:
    def __init__(
        self,
        db: Database,
        cas: CasAssetStore,
        tasks: TaskRunner,
    ) -> None:
        self.db = db
        self.cas = cas
        self.tasks = tasks

    def overview(self) -> dict[str, Any]:
        synth_row = self.db.query_one(
            "SELECT COALESCE(SUM(size_bytes), 0) AS s, COUNT(*) AS c FROM audio_assets WHERE source_kind = 'synthesized'"
        ) or {}
        synth_bytes = int(synth_row.get("s", 0))
        synth_asset_count = int(synth_row.get("c", 0))

        prts_ref_row = self.db.query_one(
            "SELECT COALESCE(SUM(size_bytes), 0) AS s, COUNT(*) AS c FROM audio_assets WHERE source_kind = 'prts_ref'"
        ) or {}
        prts_ref_bytes = int(prts_ref_row.get("s", 0))
        prts_ref_count = int(prts_ref_row.get("c", 0))
        cached_op_count = int(
            (
                self.db.query_one(
                    "SELECT COUNT(DISTINCT operator_id) AS c FROM operator_voice_records WHERE audio_sha256 IS NOT NULL"
                )
                or {}
            ).get("c", 0)
        )

        custom_ref_row = self.db.query_one(
            "SELECT COALESCE(SUM(size_bytes), 0) AS s, COUNT(*) AS c FROM audio_assets WHERE source_kind = 'user_upload'"
        ) or {}
        custom_ref_bytes = int(custom_ref_row.get("s", 0))
        custom_voice_count = int((self.db.query_one("SELECT COUNT(*) AS c FROM custom_voices") or {}).get("c", 0))

        ref_bytes = prts_ref_bytes + custom_ref_bytes
        db_bytes = db_path().stat().st_size if db_path().is_file() else 0

        prts_http_bytes, prts_http_count = _dir_stats(cache_dir() / "prts_http")
        avg_index_bytes, avg_index_count = _dir_stats(cache_dir() / "avg_index")
        audition_bytes, audition_count = _dir_stats(cache_dir() / "audition")
        exports_bytes, exports_count = _dir_stats(exports_dir())
        cache_bytes = _dir_size(cache_dir())

        theater_stats = _theater_media_stats(theater_assets_dir())
        theater_bytes = theater_stats["bytes"]

        dl_chapters = int(
            (self.db.query_one("SELECT COUNT(*) AS c FROM story_chapters WHERE is_downloaded = 1") or {}).get("c", 0)
        )
        dl_collections = int(
            (self.db.query_one("SELECT COUNT(*) AS c FROM story_collections WHERE downloaded_count > 0") or {}).get("c", 0)
        )

        active_pack_tasks = {
            str(r["result_ref_id"])
            for r in self.db.query_all(
                "SELECT result_ref_id FROM tasks WHERE task_type = 'pack_synthesis' AND status IN ('queued', 'running', 'paused')"
            )
        }
        packs = []
        by_type = {"immersive": 0, "edge_tts": 0, "windows_sapi": 0, "qwen_quick": 0}
        for row in self.db.query_all("SELECT * FROM voice_packs ORDER BY updated_at DESC"):
            pid = str(row["pack_id"])
            size_row = self.db.query_one(
                """
                SELECT COALESCE(SUM(a.size_bytes), 0) AS bytes
                FROM voice_pack_lines l
                JOIN audio_assets a ON a.sha256 = l.audio_sha256
                WHERE l.pack_id = ?
                """,
                (pid,),
            )
            mode = str(row.get("mode") or "")
            eng = str(row.get("engine_id") or "")
            if mode == "immersive":
                by_type["immersive"] += 1
            elif eng == "edge-tts":
                by_type["edge_tts"] += 1
            elif eng == "windows-sapi":
                by_type["windows_sapi"] += 1
            else:
                by_type["qwen_quick"] += 1
            packs.append(
                {
                    **row,
                    "chapter_ids": json.loads(str(row.get("chapter_ids_json") or "[]")),
                    "size_bytes": int((size_row or {}).get("bytes", 0)),
                    "in_use_by_task": pid in active_pack_tasks,
                }
            )
        return {
            "disk_usage": {
                "voice_packs_bytes": synth_bytes,
                "reference_audio_bytes": ref_bytes,
                "database_bytes": db_bytes,
                "theater_assets_bytes": theater_bytes,
                "cache_bytes": cache_bytes,
                "exports_bytes": exports_bytes,
                "total_bytes": synth_bytes + ref_bytes + db_bytes + theater_bytes + cache_bytes + exports_bytes,
            },
            "breakdown": {
                "voice_packs": {
                    "bytes": synth_bytes,
                    "pack_count": len(packs),
                    "asset_count": synth_asset_count,
                    "by_type": by_type,
                },
                "reference_audio": {
                    "bytes": ref_bytes,
                    "prts_ref_bytes": prts_ref_bytes,
                    "prts_ref_count": prts_ref_count,
                    "cached_operators": cached_op_count,
                    "custom_voice_bytes": custom_ref_bytes,
                    "custom_voice_count": custom_voice_count,
                },
                "theater_assets": theater_stats,
                "stories_and_index": {
                    "bytes": db_bytes + prts_http_bytes + avg_index_bytes,
                    "db_bytes": db_bytes,
                    "downloaded_collections": dl_collections,
                    "downloaded_chapters": dl_chapters,
                    "prts_http_bytes": prts_http_bytes,
                    "prts_http_count": prts_http_count,
                    "avg_index_bytes": avg_index_bytes,
                    "avg_index_count": avg_index_count,
                },
                "temp_and_exports": {
                    "audition_bytes": audition_bytes,
                    "audition_count": audition_count,
                    "exports_bytes": exports_bytes,
                    "exports_count": exports_count,
                },
            },
            "packs": packs,
        }

    def pack_lines(self, pack_id: str, status: str | None = None) -> list[dict[str, Any]]:
        if status and status != "all":
            rows = self.db.query_all(
                "SELECT * FROM voice_pack_lines WHERE pack_id = ? AND status = ? ORDER BY seq_global ASC",
                (pack_id, status),
            )
        else:
            rows = self.db.query_all(
                "SELECT * FROM voice_pack_lines WHERE pack_id = ? ORDER BY seq_global ASC",
                (pack_id,),
            )
        return [
            {
                **r,
                "audio_url": f"/api/v1/assets/{r['audio_sha256']}" if r.get("audio_sha256") else "",
            }
            for r in rows
        ]

    def retry_failed_lines(self, pack_id: str) -> dict[str, Any]:
        task = self.db.query_one(
            "SELECT task_id FROM tasks WHERE task_type = 'pack_synthesis' AND result_ref_id = ? ORDER BY created_at DESC LIMIT 1",
            (pack_id,),
        )
        if task is None:
            raise KeyError("未找到该语音包对应的合成任务记录")
        return self.tasks.control_task(str(task["task_id"]), "retry_failed")

    def delete_pack(self, pack_id: str) -> dict[str, Any]:
        busy = self.db.query_one(
            "SELECT task_id FROM tasks WHERE task_type = 'pack_synthesis' AND result_ref_id = ? AND status IN ('queued', 'running', 'paused')",
            (pack_id,),
        )
        if busy is not None:
            raise RuntimeError("该语音包正在合成队列中，请先取消任务后再删除。")
        self.db.execute("DELETE FROM voice_packs WHERE pack_id = ?", (pack_id,))
        gc_res = self.cas.gc_unreferenced()
        return {"deleted": True, **gc_res}

    def export_pack(self, pack_id: str, destination_dir: str | None = None) -> dict[str, Any]:
        pack = self.db.query_one("SELECT * FROM voice_packs WHERE pack_id = ?", (pack_id,))
        if pack is None:
            raise KeyError(f"找不到语音包：{pack_id}")
        base = Path(destination_dir) if destination_dir else exports_dir()
        base.mkdir(parents=True, exist_ok=True)
        folder_name = _safe_filename(str(pack["title"]), pack_id)
        target = base / folder_name
        idx = 1
        while target.exists():
            target = base / f"{folder_name}（{idx}）"
            idx += 1
        target.mkdir(parents=True, exist_ok=False)

        lines = self.db.query_all(
            "SELECT * FROM voice_pack_lines WHERE pack_id = ? AND status = 'completed' AND audio_sha256 IS NOT NULL ORDER BY seq_global ASC",
            (pack_id,),
        )
        manifest_lines = []
        exported = 0
        for row in lines:
            resolved = self.cas.resolve_path(str(row["audio_sha256"]))
            if resolved is None:
                continue
            src_path, _mime = resolved
            out_name = f"{int(row['seq_global']) + 1:04d}_{_safe_filename(str(row['speaker_label']), 'line')}{src_path.suffix}"
            shutil.copy2(src_path, target / out_name)
            exported += 1
            manifest_lines.append(
                {
                    "seq": int(row["seq_global"]),
                    "speaker": str(row["speaker_label"]),
                    "text": str(row["spoken_text"]),
                    "match_text": str(row["match_text"]),
                    "audio": out_name,
                }
            )
        (target / "pack.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "pack_id": pack_id,
                    "title": pack["title"],
                    "mode": pack["mode"],
                    "engine_id": pack["engine_id"],
                    "exported_at": int(time.time()),
                    "lines": manifest_lines,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {"export_path": str(target), "exported_files": exported}

    def gc_cache(self) -> dict[str, Any]:
        """Clean temporary audition files and unreferenced CAS items without touching downloaded stories or theater media."""
        freed = 0
        for sub in ("audition",):
            folder = cache_dir() / sub
            if folder.is_dir():
                for item in list(folder.iterdir()):
                    try:
                        if item.is_file():
                            freed += item.stat().st_size
                            item.unlink()
                        elif item.is_dir():
                            freed += _dir_size(item)
                            shutil.rmtree(item, ignore_errors=True)
                    except OSError:
                        pass
        gc_res = self.cas.gc_unreferenced()
        return {"cache_freed_bytes": freed, **gc_res}

    def clear_theater_assets(self) -> dict[str, Any]:
        """Explicitly clear offline cached theater images, sprites, and BGM/SFX files."""
        freed = 0
        for folder in (theater_assets_dir(), cache_dir() / "avg_media"):
            if folder.is_dir():
                for item in list(folder.iterdir()):
                    try:
                        if item.is_file():
                            freed += item.stat().st_size
                            item.unlink()
                        elif item.is_dir():
                            freed += _dir_size(item)
                            shutil.rmtree(item, ignore_errors=True)
                    except OSError:
                        pass
        return {"freed_bytes": freed}

    def clear_prompt_cache(self) -> dict[str, Any]:
        """Explicitly clear persisted Qwen3 voice-clone prompt cache files."""
        freed = 0
        deleted_files = 0
        folder = cache_dir() / "voice_prompts"
        if folder.is_dir():
            for item in list(folder.iterdir()):
                if item.is_file():
                    try:
                        freed += item.stat().st_size
                        item.unlink()
                        deleted_files += 1
                    except OSError:
                        pass
        return {"freed_bytes": freed, "deleted_files": deleted_files}

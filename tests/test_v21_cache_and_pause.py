"""Tests for v2.1 universal acceleration (disk prompt cache, SDPA fallback, grouped batching)
and hardened pause/resume/breakpoint-recovery in TaskRunner."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from backend.db.connection import Database
from backend.engines.base import SynthesisRequest, SynthesisResult, TTSEngineProvider
from backend.engines.qwen_provider import Qwen3BaseProvider
from backend.engines.registry import EngineRegistry
from backend.services.cas_asset_store import CasAssetStore
from backend.services.cast_service import CastStudioService
from backend.services.prts_operator_sync import VoiceBankService
from backend.services.prts_story_crawler import PRTSStoryService
from backend.services.speaker_resolver import SpeakerResolver
from backend.services.task_runner import TaskRunner
from backend.ws_hub import EventHub
from sidecar.qwen_tts_server import QwenRuntime


def _make_wav_bytes(seed: int = 1) -> bytes:
    import io
    import struct
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        samples = [int(1000 * ((i + seed) % 7 - 3)) for i in range(1600)]
        w.writeframes(struct.pack("<" + "h" * len(samples), *samples))
    return buf.getvalue()


class _FakeGpuBatchProvider(TTSEngineProvider):
    def __init__(
        self,
        engine_id: str,
        model_size: str,
        *,
        on_line_started: threading.Event | None = None,
        allow_continue: threading.Event | None = None,
        fail_batch: bool = False,
    ) -> None:
        self.engine_id = engine_id
        self.model_size = model_size
        self.label = f"Fake {model_size}"
        self.description = "Fake GPU provider"
        self.single_calls: list[str] = []
        self.batch_calls: list[list[str]] = []
        self.on_line_started = on_line_started
        self.allow_continue = allow_continue
        self.fail_batch = fail_batch

    def descriptor(self) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "label": self.label,
            "description": self.description,
            "capabilities": {
                "supports_quick": True,
                "supports_immersive_clone": True,
                "requires_gpu_sidecar": True,
                "requires_network": False,
            },
            "parameter_schema": [],
        }

    def fingerprint_fields(self, request: SynthesisRequest) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "model_size": self.model_size,
            "speed": round(float(request.speed), 2),
            "clone_method": request.clone_method,
            "ref_text": request.reference_text if request.clone_method == "audio_text" else "",
        }

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        self.single_calls.append(request.text)
        if self.on_line_started is not None:
            self.on_line_started.set()
        if self.allow_continue is not None:
            self.allow_continue.wait(timeout=5.0)
        seed = (10 if self.model_size == "0.6B" else 50) + int(round(request.speed * 10)) + (sum(ord(c) for c in request.text) % 29)
        return SynthesisResult(audio_bytes=_make_wav_bytes(seed), ext=".wav")

    def synthesize_batch(self, requests: list[SynthesisRequest]) -> list[SynthesisResult]:
        self.batch_calls.append([r.text for r in requests])
        if self.on_line_started is not None:
            self.on_line_started.set()
        if self.allow_continue is not None:
            self.allow_continue.wait(timeout=5.0)
        if self.fail_batch:
            raise RuntimeError("Simulated GPU OOM during batch")
        base = 10 if self.model_size == "0.6B" else 50
        return [
            SynthesisResult(audio_bytes=_make_wav_bytes(base + (sum(ord(c) for c in r.text) % 29)), ext=".wav")
            for r in requests
        ]


def _setup_runner(tmp_path: Path, providers: list[TTSEngineProvider]) -> tuple[Database, CasAssetStore, TaskRunner, str]:
    db = Database(tmp_path / "app.sqlite3")
    cas = CasAssetStore(db, tmp_path / "cas")
    events = EventHub()
    stories = PRTSStoryService(db)
    voice_bank = VoiceBankService(db, cas)
    resolver = SpeakerResolver(db)
    cast_service = CastStudioService(db, cas, voice_bank, resolver)
    registry = EngineRegistry(compute=None)  # type: ignore[arg-type]
    for p in providers:
        registry.register(p)
    runner = TaskRunner(db, cas, events, stories, voice_bank, cast_service, registry)

    now = int(time.time())
    ref_asset = cas.store_bytes(_make_wav_bytes(99), ".wav", "user_upload", trim_silence=False)
    ref_sha = str(ref_asset["sha256"])

    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO story_collections(collection_id, title, category, source_type, chapter_count, downloaded_count, updated_at) VALUES ('col1', '测试剧目', 'main', 'prts', 1, 1, ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO story_chapters(chapter_id, collection_id, story_code, story_name, sort_order, is_downloaded) VALUES ('ch1', 'col1', '0-1', '第一章', 0, 1)"
        )
        lines = [
            ("l1", "阿米娅", "amiya", "博士，请跟我来。"),
            ("l2", "凯尔希", "kaltsit", "保持冷静。"),
            ("l3", "阿米娅", "amiya", "前面就是罗德岛了。"),
            ("l4", "阿米娅", "amiya", "博士，请跟我来。"),  # Duplicate line for CAS dedup
            ("l5", "凯尔希", "kaltsit", "不要轻举妄动。"),
            ("l6", "阿米娅", "amiya", "我们出发吧！"),
        ]
        for idx, (uid, spk_raw, spk_key, txt) in enumerate(lines):
            conn.execute(
                """
                INSERT INTO dialogue_lines(line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak)
                VALUES (?, 'ch1', ?, 'dialogue', ?, ?, ?, ?, 1)
                """,
                (uid, idx, spk_raw, spk_key, txt, txt),
            )
    return db, cas, runner, ref_sha


def test_qwen_fingerprint_separates_06b_and_17b_and_ignores_backend() -> None:
    p06 = Qwen3BaseProvider("0.6B", compute=None)  # type: ignore[arg-type]
    p17 = Qwen3BaseProvider("1.7B", compute=None)  # type: ignore[arg-type]

    req_cuda = SynthesisRequest(
        text="你好",
        engine_options={"gpu_backend": "cuda", "batch_size": 2, "speed": 1.0},
        reference_audio_path=r"D:\drive_a\ref.wav",
        clone_method="audio_only",
    )
    req_rocm = SynthesisRequest(
        text="你好",
        engine_options={"gpu_backend": "rocm", "batch_size": 4, "speed": 1.0},
        reference_audio_path=r"E:\drive_b\ref.wav",
        clone_method="audio_only",
    )
    # Same model size across CUDA/ROCm/different drive paths -> identical fingerprint
    assert p06.fingerprint_fields(req_cuda) == p06.fingerprint_fields(req_rocm)
    # 0.6B vs 1.7B -> strictly different fingerprints
    assert p06.fingerprint_fields(req_cuda) != p17.fingerprint_fields(req_cuda)
    assert p06.fingerprint_fields(req_cuda)["model_size"] == "0.6B"
    assert p17.fingerprint_fields(req_cuda)["model_size"] == "1.7B"


def test_sidecar_prompt_cache_keys_isolate_06b_and_17b(tmp_path: Path) -> None:
    ref_audio = tmp_path / "ref.wav"
    ref_audio.write_bytes(_make_wav_bytes(7))
    cache_dir = tmp_path / "voice_prompts"

    rt06 = QwenRuntime(tmp_path / "Qwen3-TTS-12Hz-0.6B-Base", None, "cuda", prompt_cache_dir=cache_dir)
    rt17 = QwenRuntime(tmp_path / "Qwen3-TTS-12Hz-1.7B-Base", None, "cuda", prompt_cache_dir=cache_dir)

    k06 = rt06._prompt_cache_key(str(ref_audio), "", "audio_only")
    k17 = rt17._prompt_cache_key(str(ref_audio), "", "audio_only")
    assert k06 != k17
    p06 = rt06._prompt_disk_path(k06)
    p17 = rt17._prompt_disk_path(k17)
    assert p06 is not None and p17 is not None
    assert p06.name.startswith("0.6b_")
    assert p17.name.startswith("1.7b_")


def test_grouped_batching_cross_model_isolation_and_oom_fallback(tmp_path: Path) -> None:
    p06 = _FakeGpuBatchProvider("qwen3-tts-0.6b", "0.6B")
    p17 = _FakeGpuBatchProvider("qwen3-tts-1.7b", "1.7B", fail_batch=True)
    db, _cas, runner, ref_sha = _setup_runner(tmp_path, [p06, p17])
    try:
        # 1) Run 0.6B with batch_size=2
        res06 = runner._create_pack_and_task(
            collection_id="col1",
            cast_project_id=None,
            title="Pack 0.6B",
            mode="immersive",
            engine_id="qwen3-tts-0.6b",
            engine_options={"batch_size": 2, "speed": 1.0},
            voice_summary="0.6B",
            chapter_ids=["ch1"],
            speaker_voice_map={
                "amiya": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
                "kaltsit": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
            },
        )
        runner.control_queue("start")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            t = db.query_one("SELECT status FROM tasks WHERE task_id = ?", (res06["task"]["task_id"],))
            if t and t["status"] == "completed":
                break
            time.sleep(0.05)

        t06 = db.query_one("SELECT status, progress_done, progress_total FROM tasks WHERE task_id = ?", (res06["task"]["task_id"],))
        assert t06 is not None and t06["status"] == "completed"
        assert t06["progress_done"] == 6 and t06["progress_total"] == 6
        # Grouped by speaker + batch_size=2 -> batched calls happened and duplicate line l4 was deduplicated!
        assert len(p06.batch_calls) >= 2
        total_synthesized_06 = sum(len(b) for b in p06.batch_calls) + len(p06.single_calls)
        assert total_synthesized_06 == 5  # 6 lines with 1 duplicate -> only 5 GPU generations

        # 2) Run 1.7B on the exact same chapter -> MUST NOT reuse 0.6B CAS audio, and must survive batch OOM fallback!
        res17 = runner._create_pack_and_task(
            collection_id="col1",
            cast_project_id=None,
            title="Pack 1.7B",
            mode="immersive",
            engine_id="qwen3-tts-1.7b",
            engine_options={"batch_size": 2, "speed": 1.0},
            voice_summary="1.7B",
            chapter_ids=["ch1"],
            speaker_voice_map={
                "amiya": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
                "kaltsit": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
            },
        )
        runner.control_queue("start")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            t = db.query_one("SELECT status FROM tasks WHERE task_id = ?", (res17["task"]["task_id"],))
            if t and t["status"] == "completed":
                break
            time.sleep(0.05)

        t17 = db.query_one("SELECT status, progress_done FROM tasks WHERE task_id = ?", (res17["task"]["task_id"],))
        assert t17 is not None and t17["status"] == "completed" and t17["progress_done"] == 6
        # Batch raised simulated OOM -> fell back cleanly to single_calls and generated all 5 unique lines!
        assert len(p17.single_calls) == 5
    finally:
        runner.shutdown()


def test_frequent_pause_resume_and_startup_recovery(tmp_path: Path) -> None:
    started = threading.Event()
    allow = threading.Event()
    p06 = _FakeGpuBatchProvider("qwen3-tts-0.6b", "0.6B", on_line_started=started, allow_continue=allow)
    db, cas, runner, ref_sha = _setup_runner(tmp_path, [p06])
    try:
        res = runner._create_pack_and_task(
            collection_id="col1",
            cast_project_id=None,
            title="Pause Test",
            mode="quick",
            engine_id="qwen3-tts-0.6b",
            engine_options={"batch_size": 1, "speed": 1.0},
            voice_summary="0.6B",
            chapter_ids=["ch1"],
            speaker_voice_map={"__default__": {"audio_sha256": ref_sha, "clone_method": "audio_only"}},
        )
        task_id = res["task"]["task_id"]
        pack_id = res["pack_id"]

        runner.control_queue("start")
        assert started.wait(timeout=3.0)

        # Pause while line 1 is in-flight, then allow line 1 to finish
        runner.control_queue("pause")
        allow.set()

        # Wait until task cleanly parks in 'paused' state with 1 line completed
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            row = db.query_one("SELECT status, progress_done, current_step FROM tasks WHERE task_id = ?", (task_id,))
            pack = db.query_one("SELECT status, completed_lines FROM voice_packs WHERE pack_id = ?", (pack_id,))
            if row and row["status"] == "paused" and "已暂停" in str(row["current_step"]):
                assert pack is not None and pack["status"] == "paused"
                assert row["progress_done"] >= 1
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Task did not park in paused state cleanly")

        # Resume and let it finish all remaining lines
        runner.control_queue("resume")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            row = db.query_one("SELECT status, progress_done FROM tasks WHERE task_id = ?", (task_id,))
            if row and row["status"] == "completed":
                break
            time.sleep(0.05)

        final_row = db.query_one("SELECT status, progress_done FROM tasks WHERE task_id = ?", (task_id,))
        assert final_row is not None and final_row["status"] == "completed" and final_row["progress_done"] == 6

        # Test startup recovery of an orphaned 'paused' task
        db.execute("UPDATE tasks SET status = 'paused' WHERE task_id = ?", (task_id,))
        db.execute("UPDATE voice_packs SET status = 'paused' WHERE pack_id = ?", (pack_id,))
        runner._recover_interrupted_tasks()
        recovered_task = db.query_one("SELECT status FROM tasks WHERE task_id = ?", (task_id,))
        recovered_pack = db.query_one("SELECT status FROM voice_packs WHERE pack_id = ?", (pack_id,))
        assert recovered_task is not None and recovered_task["status"] == "queued"
        assert recovered_pack is not None and recovered_pack["status"] == "stopped"
    finally:
        runner.shutdown()


def test_length_bucketed_cross_speaker_batch_and_disable_switch(tmp_path: Path) -> None:
    p06 = _FakeGpuBatchProvider("qwen3-tts-0.6b", "0.6B")
    db, _cas, runner, ref_sha = _setup_runner(tmp_path, [p06])
    try:
        # 1) Global setting enabled with batch_size=4 and engine_options batch_size='auto'
        db.set_settings({"qwen_batch_enabled": True, "qwen_batch_size": 4})
        res1 = runner._create_pack_and_task(
            collection_id="col1",
            cast_project_id=None,
            title="Auto Batch 4",
            mode="immersive",
            engine_id="qwen3-tts-0.6b",
            engine_options={"batch_size": "auto", "speed": 1.0},
            voice_summary="0.6B",
            chapter_ids=["ch1"],
            speaker_voice_map={
                "amiya": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
                "kaltsit": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
            },
        )
        runner.control_queue("start")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            t = db.query_one("SELECT status FROM tasks WHERE task_id = ?", (res1["task"]["task_id"],))
            if t and t["status"] == "completed":
                break
            time.sleep(0.05)

        assert any(len(b) == 4 for b in p06.batch_calls)
        # First 4-item batch should be ordered by shortest text lengths first (cross-speaker)
        first_batch = p06.batch_calls[0]
        assert len(first_batch[0]) <= len(first_batch[-1])

        # 2) Global setting disabled -> forces sequential batch_size=1 (new speed=1.1 to bypass CAS)
        p06.batch_calls.clear()
        p06.single_calls.clear()
        db.set_settings({"qwen_batch_enabled": False, "qwen_batch_size": 8})
        res2 = runner._create_pack_and_task(
            collection_id="col1",
            cast_project_id=None,
            title="Disabled Batch",
            mode="immersive",
            engine_id="qwen3-tts-0.6b",
            engine_options={"batch_size": "auto", "speed": 1.1},
            voice_summary="0.6B",
            chapter_ids=["ch1"],
            speaker_voice_map={
                "amiya": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
                "kaltsit": {"audio_sha256": ref_sha, "clone_method": "audio_only"},
            },
        )
        runner.control_queue("start")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            t = db.query_one("SELECT status FROM tasks WHERE task_id = ?", (res2["task"]["task_id"],))
            if t and t["status"] == "completed":
                break
            time.sleep(0.05)

        assert len(p06.batch_calls) == 0
        assert len(p06.single_calls) == 5
    finally:
        runner.shutdown()

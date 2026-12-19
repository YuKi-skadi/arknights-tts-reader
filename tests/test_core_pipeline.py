"""Comprehensive unit and end-to-end integration tests for Arknights TTS Reader 2.0."""

from __future__ import annotations

import io
import math
import struct
import time
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.engines.base import SynthesisRequest, SynthesisResult, TTSEngineProvider
from backend.services.cas_asset_store import trim_wav_leading_silence
from backend.services.prts_operator_sync import (
    choose_best_default_pair,
    parse_operator_list_html,
    parse_real_name_wikitext,
    parse_voice_records_wikitext,
)
from backend.services.prts_story_crawler import (
    NARRATION_KEY,
    parse_navigation,
    parse_story_wikitext,
    render_spoken_text,
)


def _make_wav_with_leading_silence(silence_ms: int = 220, tone_ms: int = 300, sr: int = 16000) -> bytes:
    n_sil = int(sr * silence_ms / 1000)
    n_tone = int(sr * tone_ms / 1000)
    samples = [0] * n_sil + [int(14000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(n_tone)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


class _FakeTestProvider(TTSEngineProvider):
    engine_id = "edge-tts"
    label = "Fake Edge"
    description = "Deterministic offline test engine"

    def __init__(self) -> None:
        self.calls = 0

    def descriptor(self):
        return {
            "engine_id": self.engine_id,
            "label": self.label,
            "description": self.description,
            "capabilities": {
                "supports_quick": True,
                "supports_immersive_clone": False,
                "requires_gpu_sidecar": False,
                "requires_network": False,
            },
            "parameter_schema": [],
        }

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        self.calls += 1
        return SynthesisResult(audio_bytes=_make_wav_with_leading_silence(200, 180), ext=".wav")


def test_prts_navigation_and_wikitext_parsing():
    nav = """
    |-
    ! 主线剧情一览
    |-
    ! 黑暗时代
    | [[0-1 坍塌/NBT|0-1 坍塌]] [[0-2 守卫/NBT|0-2 守卫]]
    |}
    """
    chapters = parse_navigation(nav)
    assert len(chapters) == 2
    assert chapters[0].category == "maintheme"
    assert chapters[0].event_title == "黑暗时代"

    wiki = """
    {{剧情|文本数据=
    [name="阿米娅"]{@nickname}，欢迎回到罗德岛！
    [Subtitle(text="切尔诺伯格，暴雨将至。")]
    [name="凯尔希"]别浪费时间。
    *爆炸声*
    }} {{剧情导航}}
    """
    lines = parse_story_wikitext(wiki)
    assert len(lines) == 3
    assert lines[0].speaker_raw == "阿米娅"
    assert render_spoken_text(lines[0].raw_text, "刀客塔") == "刀客塔，欢迎回到罗德岛！"
    assert lines[1].line_type == "subtitle"
    assert lines[1].speaker_key == NARRATION_KEY
    assert lines[2].speaker_raw == "凯尔希"


def test_operator_voice_parsing_and_default_pair_selection():
    html = """
    <div id="filter-data">
      <div data-id="char_002_amiya" data-zh="阿米娅" data-ja="アーミヤ" data-en="Amiya" data-profession="术师" data-branch="中坚术师" data-rarity="4" data-sortid="10"></div>
      <div data-id="char_003_kalts" data-zh="凯尔希" data-ja="ケルシー" data-en="Kal'tsit" data-profession="医疗" data-branch="医师" data-rarity="5" data-sortid="20"></div>
    </div>
    """
    ops = parse_operator_list_html(html)
    assert len(ops) == 2
    assert ops[1]["rarity"] == 6

    real = "{{干员头像|凯尔希}} || Kal'tsit || AMA-10 / 老女人\n"
    aliases = parse_real_name_wikitext(real)
    assert "AMA-10" in aliases["凯尔希"]

    voice_raw = """
    |语音key=char_003_kalts
    |路径=中文:voice_cn/char_003_kalts,日语:voice/char_003_kalts
    |标题1=打招呼
    |语音1=CN_001.wav
    |台词1={{VoiceData/word|中文|你好。}}{{VoiceData/word|日语|こんにちは。}}
    |标题2=交谈1
    |语音2=CN_002.wav
    |台词2={{VoiceData/word|中文|这片大地的苦难从未停止，我们只能继续前行，直到黎明到来。}}{{VoiceData/word|日语|この大地の苦しみは終わらない。}}
    """
    recs = parse_voice_records_wikitext(voice_raw, "char_003_kalts", "凯尔希")
    assert len(recs) == 4
    assert recs[0]["remote_url"] == "https://torappu.prts.wiki/assets/audio/voice_cn/char_003_kalts/cn_001.mp3"
    best_pair = choose_best_default_pair(recs)
    assert best_pair == "char_003_kalts:2"


def test_wav_leading_silence_trimming():
    raw = _make_wav_with_leading_silence(silence_ms=250, tone_ms=300, sr=16000)
    trimmed, dur_ms, sr = trim_wav_leading_silence(raw, threshold_db=-45.0, keep_lead_ms=15)
    assert sr == 16000
    assert dur_ms is not None
    # Original was ~550ms; trimmed should remove ~235ms silence -> ~315ms
    assert 290 <= dur_ms <= 360
    assert len(trimmed) < len(raw)


def test_end_to_end_api_and_cas_dedup(tmp_path: Path):
    app = create_app(db_file=tmp_path / "test.sqlite3", cas_root=tmp_path / "cas", session_token="test-tok")
    fake = _FakeTestProvider()
    app.state.container.engines.register(fake)
    headers = {"X-Session-Token": "test-tok"}

    with TestClient(app) as client:
        # 1. Health & engines
        assert client.get("/api/v1/health").json()["ok"] is True
        assert client.get("/api/v1/engines", headers=headers).status_code == 200

        # 2. Import custom text with speakers
        txt = "阿米娅：博士，欢迎回来。\n凯尔希：请立即前往舰桥。\n阿米娅：博士，欢迎回来。\n"
        imp = client.post(
            "/api/v1/stories/custom/import",
            headers=headers,
            files={"file": ("demo.txt", txt.encode("utf-8"), "text/plain")},
        )
        assert imp.status_code == 200
        col_id = imp.json()["collection_id"]

        # 3. Create Cast Studio project & verify speaker collection
        proj = client.post(
            "/api/v1/cast-studio/projects",
            headers=headers,
            json={"collection_id": col_id},
        )
        assert proj.status_code == 200
        assert len(proj.json()["bindings"]) == 2

        # 4. Quick synthesize (3 lines, 2 unique texts -> CAS dedup should synthesize only 2 times!)
        qres = client.post(
            "/api/v1/packs/quick-synthesize",
            headers=headers,
            json={"collection_id": col_id, "engine_id": "edge-tts", "engine_options": {"voice": "zh-CN-XiaoxiaoNeural"}},
        )
        assert qres.status_code == 200
        pack_id = qres.json()["pack_id"]

        # Verify manual-start queue policy: enqueuing does NOT auto-start synthesis!
        time.sleep(0.15)
        assert fake.calls == 0

        # Explicitly click "Start Queue"
        start_res = client.post("/api/v1/tasks/queue/control", headers=headers, json={"action": "start"})
        assert start_res.status_code == 200
        assert start_res.json()["running"] is True

        # Wait briefly for background TaskRunner
        for _ in range(40):
            ov = client.get("/api/v1/storage/overview", headers=headers).json()
            pack = next(p for p in ov["packs"] if p["pack_id"] == pack_id)
            if pack["status"] == "completed":
                break
            time.sleep(0.05)
        assert pack["status"] == "completed"
        assert pack["completed_lines"] == 3
        assert fake.calls == 2  # Line 0 and Line 2 share exact text+voice -> instant CAS reuse!

        # 5. Verify pack lines endpoint & audio asset streaming
        lines = client.get(f"/api/v1/storage/packs/{pack_id}/lines", headers=headers).json()["items"]
        assert len(lines) == 3
        audio_resp = client.get(lines[0]["audio_url"], headers=headers)
        assert audio_resp.status_code == 200
        assert audio_resp.content[:4] == b"RIFF"

        # 6. Export pack & delete pack + GC
        exp = client.post(
            f"/api/v1/storage/packs/{pack_id}/export",
            headers=headers,
            json={"destination_dir": str(tmp_path / "exports")},
        )
        assert exp.status_code == 200
        assert exp.json()["exported_files"] == 3

        deleted = client.delete(f"/api/v1/storage/packs/{pack_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["removed_files"] >= 1

"""Tests for PRTS AVG CSV/JSON parsing, character.json expressions, local disk cache, and SSRF protection."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.services.prts_asset_resolver import (
    DisallowedMediaHostError,
    PrtsAssetResolver,
    validate_media_url,
)


def _make_resolver(tmp_path: Path) -> tuple[PrtsAssetResolver, list[str]]:
    calls: list[str] = []

    # Real PRTS format: Widget:Data_Char and Widget:Data_Image are key,url CSV lines!
    char_csv = "\n".join(
        [
            "char_002_amiya_1,https://media.prts.wiki/0/09/Avg_char_002_amiya_1.png",
            "char_002_amiya_2,https://media.prts.wiki/2/22/Avg_char_002_amiya_2.png",
            "char_130_doberm_ex,https://media.prts.wiki/b/be/Avg_char_130_doberm_ex.png",
            "char_148_nearl_1,https://media.prts.wiki/a/aa/Avg_char_148_nearl_1.png",
            "char_148_nearl_6,https://media.prts.wiki/4/4e/Avg_char_148_nearl_6.png",
            "avg_003_kalts_1-2$1,https://media.prts.wiki/4/4f/Avg_avg_003_kalts_1-2$1.png",
            "char_003_kalts_1,https://media.prts.wiki/kalts.png",
        ]
    )
    image_csv = "\n".join(
        [
            "bg_bg_cher_5,https://media.prts.wiki/1/12/Avg_bg_bg_cher_5.png",
            "bg_rhodes_bridge,avg/backgrounds/bg_rhodes_bridge.png",
            "20_I01,avg/images/20_i01.png",
        ]
    )
    audio_raw = (
        '{\n'
        '  "darkness01_intro": "Sound_Beta_2/Music/Act1/darkness01_intro",\n'
        '  "darkness01_loop": "Sound_Beta_2/Music/Act1/darkness01_loop",\n'
        '}'
    )
    char_hub_json = json.dumps(
        {
            "char_148_nearl_1": {
                "pos": {"x": 0.0, "y": 192.0},
                "size": {"x": 1178.0, "y": 1178.0},
                "groups": [],
                "array": [
                    {"name": "char_148_nearl_1", "alias": "normal", "group": -1, "body": 0, "index": 0},
                    {"name": "char_148_nearl_6", "alias": "sad", "group": -1, "body": 0, "index": 3},
                ],
            },
            "avg_003_kalts_1": {
                "pos": {"x": 0.0, "y": 180.0},
                "size": {"x": 890.0, "y": 890.0},
                "groups": [{"mode": "face_overlay", "base": "avg_003_kalts_1/avg_003_kalts_1$1"}],
                "array": [
                    {"name": "1$1", "alias": "", "group": 0, "body": 0, "index": 0},
                    {"name": "2$1", "alias": "", "group": 0, "body": 0, "index": 1},
                ],
            },
        }
    )
    metadata_json = json.dumps(
        {
            "storyVariables": {
                "escape_intro": "Sound_Beta_2/Music/beta2_180603/m_dia_escape_intro",
            }
        }
    )

    def fake_fetch(url: str) -> bytes:
        calls.append(url)
        if "Widget:Data_Char" in url:
            return char_csv.encode("utf-8")
        if "Widget:Data_Image" in url:
            return image_csv.encode("utf-8")
        if "Widget:Data_Audio" in url:
            return audio_raw.encode("utf-8")
        if "character.json" in url:
            return char_hub_json.encode("utf-8")
        if "metadata.json" in url:
            return metadata_json.encode("utf-8")
        if url.endswith("404.png"):
            raise FileNotFoundError("404")
        if url.endswith(".mp3"):
            return b"ID3FAKEAUDIO"
        return b"\x89PNG\r\n\x1a\nFAKEPNG"

    return PrtsAssetResolver(cache_root=tmp_path, fetcher=fake_fetch), calls


def test_csv_character_hub_and_key_resolution(tmp_path: Path) -> None:
    resolver, calls = _make_resolver(tmp_path)

    # CSV parsing & literal key match
    assert resolver.resolve_char_url("char_130_doberm_ex") == "https://media.prts.wiki/b/be/Avg_char_130_doberm_ex.png"
    assert resolver.resolve_char_url("char_002_amiya_1") == "https://media.prts.wiki/0/09/Avg_char_002_amiya_1.png"
    assert resolver.resolve_char_url("char_002_amiya_1#2") == "https://media.prts.wiki/2/22/Avg_char_002_amiya_2.png"
    assert resolver.resolve_char_url("char_empty") == ""

    # character.json hub expression mapping + 1280x720 layout extraction
    nearl = resolver.resolve_char_sprite("char_148_nearl_1#4")
    assert nearl["url"] == "https://media.prts.wiki/4/4e/Avg_char_148_nearl_6.png"
    assert nearl["layout"] == {"x": 0.0, "y": 192.0, "w": 1178.0, "h": 1178.0}

    # face_overlay baked CSV lookup (`avg_003_kalts_1#2$1` -> `avg_003_kalts_1-2$1`)
    kalts = resolver.resolve_char_sprite("avg_003_kalts_1#2$1")
    assert kalts["url"] == "https://media.prts.wiki/4/4f/Avg_avg_003_kalts_1-2$1.png"
    assert kalts["layout"] == {"x": 0.0, "y": 180.0, "w": 890.0, "h": 890.0}

    # CSV background & CG + torappu fallback
    assert resolver.resolve_background_url("bg_cher_5") == "https://media.prts.wiki/1/12/Avg_bg_bg_cher_5.png"
    assert resolver.resolve_background_url("rhodes_bridge") == "https://torappu.prts.wiki/assets/avg/backgrounds/bg_rhodes_bridge.png"
    assert resolver.resolve_cg_url("20_I01") == "https://torappu.prts.wiki/assets/avg/images/20_i01.png"

    # Audio resolution: Data_Audio + metadata storyVariables + `# -> __` escaping
    assert resolver.resolve_audio_url("$darkness01_intro") == "https://torappu.prts.wiki/assets/audio/music/act1/darkness01_intro.mp3"
    assert resolver.resolve_audio_url("$escape_intro") == "https://torappu.prts.wiki/assets/audio/music/beta2_180603/m_dia_escape_intro.mp3"
    assert resolver.resolve_audio_url("@/avg/sfx_boom") == "https://torappu.prts.wiki/assets/avg/sfx_boom.mp3"
    assert resolver.resolve_audio_url("Sound_Beta_2/Battle/b_char_defboost#2") == "https://torappu.prts.wiki/assets/audio/battle/b_char_defboost__2.mp3"

    # Indexes fetched only once across all calls and persisted under avg_index/
    assert len(calls) == 5
    assert (tmp_path / "avg_index" / "data_char.json").is_file()
    assert (tmp_path / "avg_index" / "character_hub.json").is_file()

    # Local-First fresh resolver loads immediately with 0 network calls (even if TTL elapsed, doesn't block)
    resolver2, calls2 = _make_resolver(tmp_path)
    assert resolver2.resolve_audio_url("$darkness01_loop") == "https://torappu.prts.wiki/assets/audio/music/act1/darkness01_loop.mp3"
    assert len(calls2) == 0


def test_media_proxy_caching_and_ssrf_whitelist(tmp_path: Path) -> None:
    resolver, calls = _make_resolver(tmp_path)
    proxy_path = resolver.resolve_and_proxy("bg", "bg_cher_5")
    assert proxy_path.startswith("/api/v1/theater/media/")
    media_id = proxy_path.rsplit("/", 1)[-1]

    calls.clear()
    file_path, mime = resolver.get_or_fetch_media(media_id)
    assert file_path.is_file()
    assert mime == "image/png"
    assert len(calls) == 1

    file_path2, mime2 = resolver.get_or_fetch_media(media_id)
    assert file_path2 == file_path
    assert mime2 == "image/png"
    assert len(calls) == 1
    assert resolver.media_cache_status([proxy_path]) == {"cached": 1, "total": 1, "all_cached": True}

    for bad in [
        "http://127.0.0.1:8080/secret.png",
        "https://evil.example.com/payload.mp3",
        "file:///C:/Windows/win.ini",
        "",
    ]:
        with pytest.raises(DisallowedMediaHostError):
            validate_media_url(bad)

    ok_audio = resolver.resolve_and_proxy("audio", "$darkness01_intro")
    missing_proxy = resolver.register_media_url("https://torappu.prts.wiki/assets/missing/404.png")
    stats = resolver.preload_chapter_media([proxy_path, ok_audio, missing_proxy], max_workers=2)
    assert stats["total"] == 3
    assert stats["cached"] == 2
    assert stats["failed"] == 1

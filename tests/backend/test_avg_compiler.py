"""Tests for ASTR-style AVG timeline compiler, smart voice merge, and Story Theater API."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.services.avg_compiler import compile_chapter_timeline
from backend.services.prts_asset_resolver import PrtsAssetResolver
from backend.services.prts_story_crawler import parse_story_wikitext


def _build_resolver(tmp_path: Path) -> PrtsAssetResolver:
    char_json = json.dumps(
        {
            "char_002_amiya_1": "avg/char/amiya.png",
            "char_003_kalts_1": "avg/char/kalts.png",
        }
    )
    image_json = json.dumps(
        {
            "bg_rhodes": "avg/bg/rhodes.png",
            "cg_battle": "avg/cg/battle.png",
        }
    )
    audio_json = json.dumps(
        {
            "bgm_intro": "Sound_Beta_2/Music/bgm_intro",
            "bgm_loop": "Sound_Beta_2/Music/bgm_loop",
            "sfx_step": "Sound_Beta_2/SFX/sfx_step",
        }
    )

    def fetcher(url: str) -> bytes:
        if "Widget:Data_Char" in url:
            return char_json.encode("utf-8")
        if "Widget:Data_Image" in url:
            return image_json.encode("utf-8")
        if "Widget:Data_Audio" in url:
            return audio_json.encode("utf-8")
        return b"OK"

    return PrtsAssetResolver(cache_root=tmp_path, fetcher=fetcher)


def test_avg_compiler_snapshots_branches_and_line_uid_alignment(tmp_path: Path) -> None:
    resolver = _build_resolver(tmp_path)
    wikitext = """
{{剧情|文本数据=
[Background(image="rhodes", fadetime=1.0)]
[PlayMusic(intro="$bgm_intro", key="$bgm_loop", volume=0.6, crossfade=1.0)]
[charslot(slot="l", name="char_002_amiya_1")]
[charslot(slot="r", name="char_003_kalts_1", focus="l")]
[name="阿米娅"]{@nickname}，欢迎回到罗德岛！
[charslot(slot="r", focus="r")]
[PlaySound(key="$sfx_step", volume=0.9)]
[CameraShake(duration=0.4, xstrength=12, ystrength=10)]
[name="凯尔希"]准备执行任务。
[Subtitle(text="2026 年 · 罗德岛舰桥")]
[Image(image="cg_battle", fadetime=0.5)]
[ImageTween(xScaleFrom=1.0, xScaleTo=1.1, duration=2.0)]
[Decision(options="立刻出发;再等一会", values="1;2")]
[Predicate(references="1")]
[name="阿米娅"]明白，我们马上出发！
[Predicate(references="2")]
[name="凯尔希"]别拖延太久。
[Predicate(references="1;2")]
[StopMusic()]
[charslot]
[name="阿米娅"]全员就位。
}} {{剧情导航}}
"""
    chapter_id = "prts:ch:test01"
    parsed_lines = parse_story_wikitext(wikitext)
    db_rows = [
        {"line_uid": f"{chapter_id}#{line.seq}", "raw_text": line.raw_text, "seq": line.seq}
        for line in parsed_lines
    ]

    compiled = compile_chapter_timeline(
        chapter_id=chapter_id,
        raw_wikitext=wikitext,
        resolver=resolver,
        doctor_nickname="刀客塔",
        db_lines=db_rows,
    )
    steps = compiled["steps"]
    # 6 spoken lines + 1 Decision step
    assert len(steps) == 7

    # Step 0: Dialogue with bgm + bg + 2 standees (left focused)
    s0 = steps[0]
    assert s0["step_type"] == "dialogue"
    assert s0["speaker"] == "阿米娅"
    assert s0["text"] == "刀客塔，欢迎回到罗德岛！"
    assert s0["line_uid"] == f"{chapter_id}#0"
    assert s0["scene"]["background"]["key"] == "rhodes"
    assert s0["scene"]["bgm"]["intro_url"].startswith("/api/v1/theater/media/")
    assert s0["scene"]["bgm"]["loop_url"].startswith("/api/v1/theater/media/")
    assert s0["scene"]["slots"]["left"]["focus"] is True
    assert s0["scene"]["slots"]["right"]["focus"] is False

    # Step 1: One-shot CameraShake + SFX attached ONLY to step 1; focus switched right
    s1 = steps[1]
    assert s1["line_uid"] == f"{chapter_id}#1"
    assert s1["scene"]["camera_shake"] is not None
    assert len(s1["scene"]["sfx"]) == 1
    assert s1["scene"]["slots"]["right"]["focus"] is True
    assert s1["scene"]["slots"]["left"]["focus"] is False

    # Step 2: Subtitle resets one-shot sfx & shake
    s2 = steps[2]
    assert s2["step_type"] == "subtitle"
    assert s2["scene"]["camera_shake"] is None
    assert s2["scene"]["sfx"] == []

    # Step 3: Decision step has CG + tween and 2 options without advancing line_uid
    s3 = steps[3]
    assert s3["step_type"] == "decision"
    assert s3["line_uid"] is None
    assert s3["scene"]["cg"]["key"] == "cg_battle"
    assert s3["scene"]["cg"]["tween"]["x_scale_to"] == 1.1
    assert [o["value"] for o in s3["options"]] == ["1", "2"]

    # Branch steps carry predicate_refs
    assert steps[4]["predicate_refs"] == ["1"]
    assert steps[4]["line_uid"] == f"{chapter_id}#3"
    assert steps[5]["predicate_refs"] == ["2"]
    assert steps[5]["line_uid"] == f"{chapter_id}#4"

    # Reconvergence cleared slots and stopped music
    assert steps[6]["predicate_refs"] == ["1", "2"]
    assert steps[6]["scene"]["bgm"] is None
    assert steps[6]["scene"]["slots"] == {}
    assert steps[6]["line_uid"] == f"{chapter_id}#5"


def test_theater_smart_voice_merge_and_api_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ARK_DATA_ROOT_BASE", str(tmp_path))
    app = create_app(db_file=tmp_path / "theater.sqlite3", cas_root=tmp_path / "cas", session_token="tok")
    container = app.state.container
    headers = {"X-Session-Token": "tok"}

    with TestClient(app) as client:
        # 1. Custom TXT import + timeline fallback
        imp = client.post(
            "/api/v1/stories/custom/import",
            headers=headers,
            files={"file": ("story.txt", "阿米娅：你好，博士。\n凯尔希：准备行动。\n".encode("utf-8"), "text/plain")},
        )
        assert imp.status_code == 200
        custom_col = imp.json()["collection_id"]
        custom_ch = container.db.query_one("SELECT chapter_id FROM story_chapters WHERE collection_id = ?", (custom_col,))["chapter_id"]

        # 2. Seed a PRTS chapter with two voice packs to verify auto merge (immersive > quick)
        col_id = "prts:maintheme:demo"
        ch_id = "prts:ch:demo1"
        container.db.execute(
            "INSERT INTO story_collections (collection_id, source_type, category, title, chapter_count, downloaded_count, total_lines, sort_order, updated_at) VALUES (?, 'prts', 'maintheme', '测试章节', 1, 1, 2, 0, 100)",
            (col_id,),
        )
        raw_wiki = '{{剧情|文本数据=\n[name="阿米娅"]第一句语音。\n[name="凯尔希"]第二句语音。\n}}'
        container.db.execute(
            "INSERT INTO story_chapters (chapter_id, collection_id, story_code, story_name, phase_tag, prts_page, sort_order, is_downloaded, speakable_count, raw_wikitext) VALUES (?, ?, '0-1', '0-1', 'NBT', '0-1/NBT', 0, 1, 2, ?)",
            (ch_id, col_id, raw_wiki),
        )
        container.db.execute(
            "INSERT INTO dialogue_lines (line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak, is_decision_point) VALUES (?, ?, 0, 'dialogue', '阿米娅', 'amiya', '第一句语音。', '第一句语音', 1, 0)",
            (f"{ch_id}#0", ch_id),
        )
        container.db.execute(
            "INSERT INTO dialogue_lines (line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak, is_decision_point) VALUES (?, ?, 1, 'dialogue', '凯尔希', 'kalts', '第二句语音。', '第二句语音', 1, 0)",
            (f"{ch_id}#1", ch_id),
        )

        # Two fake audio hashes stored in CAS
        sha_imm = container.cas.store_bytes(b"RIFFIMMERSIVE", ext=".wav", source_kind="synthesized")["sha256"]
        sha_qk = container.cas.store_bytes(b"RIFFQUICKFALLBACK", ext=".wav", source_kind="synthesized")["sha256"]

        container.db.execute(
            "INSERT INTO voice_packs (pack_id, collection_id, title, mode, engine_id, voice_summary, chapter_ids_json, total_lines, completed_lines, status, created_at, updated_at) VALUES ('pk_imm', ?, '沉浸包', 'immersive', 'qwen3-tts-1.7b', 'immersive', '[]', 2, 1, 'completed', 200, 200)",
            (col_id,),
        )
        container.db.execute(
            "INSERT INTO voice_packs (pack_id, collection_id, title, mode, engine_id, voice_summary, chapter_ids_json, total_lines, completed_lines, status, created_at, updated_at) VALUES ('pk_qk', ?, '极速包', 'quick', 'edge-tts', 'edge', '[]', 2, 2, 'completed', 150, 150)",
            (col_id,),
        )
        # pk_imm covers only line 0; pk_qk covers line 0 & line 1
        container.db.execute(
            "INSERT INTO voice_pack_lines (pack_id, seq_global, line_uid, chapter_id, speaker_label, spoken_text, match_text, audio_sha256, status, updated_at) VALUES ('pk_imm', 0, ?, ?, '阿米娅', '第一句语音。', '第一句语音', ?, 'completed', 200)",
            (f"{ch_id}#0", ch_id, sha_imm),
        )
        container.db.execute(
            "INSERT INTO voice_pack_lines (pack_id, seq_global, line_uid, chapter_id, speaker_label, spoken_text, match_text, audio_sha256, status, updated_at) VALUES ('pk_qk', 0, ?, ?, '阿米娅', '第一句语音。', '第一句语音', ?, 'completed', 150)",
            (f"{ch_id}#0", ch_id, sha_qk),
        )
        container.db.execute(
            "INSERT INTO voice_pack_lines (pack_id, seq_global, line_uid, chapter_id, speaker_label, spoken_text, match_text, audio_sha256, status, updated_at) VALUES ('pk_qk', 1, ?, ?, '凯尔希', '第二句语音。', '第二句语音', ?, 'completed', 150)",
            (f"{ch_id}#1", ch_id, sha_qk),
        )

        # Catalog check: default voiced_only=true hides voiceless collections/chapters and counts packs per chapter
        cat = client.get("/api/v1/theater/catalog", headers=headers)
        assert cat.status_code == 200
        cat_items = cat.json()["items"]
        assert len(cat_items) == 1
        assert cat_items[0]["voiced_chapter_count"] == 1
        assert cat_items[0]["chapters"][0]["voice_pack_count"] == 2
        assert len(cat_items[0]["chapters"][0]["voice_packs"]) == 2

        # Catalog with voiced_only=false returns both collections (including unvoiced custom TXT)
        cat_all = client.get("/api/v1/theater/catalog?voiced_only=false", headers=headers)
        assert cat_all.status_code == 200
        assert len(cat_all.json()["items"]) == 2

        # Catalog with downloaded_only=true & voiced_only=false returns downloaded chapters for Cast Studio
        cat_dl = client.get("/api/v1/theater/catalog?voiced_only=false&downloaded_only=true", headers=headers)
        assert cat_dl.status_code == 200
        assert len(cat_dl.json()["items"]) == 2

        # Auto smart merge: line 0 uses pk_imm, line 1 falls back to pk_qk
        tl_auto = client.get(f"/api/v1/theater/chapters/{ch_id}/timeline?pack_id=auto", headers=headers).json()
        assert tl_auto["voice_coverage"]["voiced"] == 2
        assert tl_auto["steps"][0]["voice"]["pack_id"] == "pk_imm"
        assert tl_auto["steps"][1]["voice"]["pack_id"] == "pk_qk"

        # Silent mode: pack_id=none binds zero voice URLs
        tl_none = client.get(f"/api/v1/theater/chapters/{ch_id}/timeline?pack_id=none", headers=headers).json()
        assert tl_none["voice_coverage"]["voiced"] == 0
        assert tl_none["steps"][0]["voice"]["url"] == ""

        # Custom TXT timeline fallback
        tl_custom = client.get(f"/api/v1/theater/chapters/{custom_ch}/timeline", headers=headers)
        assert tl_custom.status_code == 200
        assert len(tl_custom.json()["steps"]) == 2

        # Media proxy SSRF whitelist guard rejects non-PRTS host
        evil = client.get(
            f"/api/v1/theater/media/{'a' * 40}.mp3?u=https://evil.example.com/payload.mp3",
            headers=headers,
        )
        assert evil.status_code == 403

        # Removed /reader endpoints should 404 cleanly
        assert client.get("/api/v1/reader/state", headers=headers).status_code == 404

        # Cache-Control: immutable header on CAS & Theater media + gc_cache preserves theater media
        media_proxy = container.asset_resolver.register_media_url("https://media.prts.wiki/1/12/Avg_bg_bg_cher_5.png")
        mid = media_proxy.rsplit("/", 1)[-1]
        cached_path, _ = container.asset_resolver._media_paths(mid)
        cached_path.write_bytes(b"\x89PNG\r\n\x1a\nOFFLINEBG")
        m_resp = client.get(media_proxy, headers=headers)
        assert m_resp.status_code == 200
        assert "immutable" in m_resp.headers.get("cache-control", "")

        # Normal gc_cache must NOT delete cached theater assets
        gc_resp = client.post("/api/v1/storage/gc-cache", headers=headers)
        assert gc_resp.status_code == 200
        assert cached_path.is_file()

        # Undownloaded PRTS chapter triggers on-demand singular download_chapter (not download_chapters)
        undl_ch = "prts:ch:undl_1"
        container.db.execute(
            "INSERT INTO story_chapters (chapter_id, collection_id, story_code, story_name, phase_tag, prts_page, sort_order, is_downloaded, speakable_count, raw_wikitext) VALUES (?, ?, 'TL-ST-1', 'TL-ST-1', '', 'TL-ST-1/NBT', 2, 0, 0, '')",
            (undl_ch, col_id),
        )
        called_with: list[tuple[str, bool]] = []

        def fake_download_chapter(chapter_id: str, *, refresh: bool = False, progress=None) -> int:
            called_with.append((chapter_id, refresh))
            container.db.execute(
                "INSERT INTO dialogue_lines (line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak) VALUES (?, ?, 0, 'dialogue', '阿米娅', '阿米娅', '测试台词。', '测试台词', 1)",
                (f"{chapter_id}#0", chapter_id),
            )
            container.db.execute(
                "UPDATE story_chapters SET is_downloaded = 1, speakable_count = 1, raw_wikitext = ? WHERE chapter_id = ?",
                ('{{剧情|文本数据=\n[name="阿米娅"] 测试台词。\n}}', chapter_id),
            )
            return 1

        container.stories.download_chapter = fake_download_chapter  # type: ignore[method-assign]
        tl_undl = client.get(f"/api/v1/theater/chapters/{undl_ch}/timeline?pack_id=none", headers=headers)
        assert tl_undl.status_code == 200
        assert called_with == [(undl_ch, False)]
        assert len(tl_undl.json()["steps"]) == 1


def test_header_stripping_blocker_float_rgb_and_legacy_line_uid_alignment(tmp_path: Path) -> None:
    resolver = _build_resolver(tmp_path)
    # Emulate real PRTS 0-6 END wikitext with trailing title after [HEADER] and Unity 0..1 float Blocker
    wikitext = """
{{剧情|文本数据=
[HEADER(key="title_test", is_skippable=true)] 第三关（后）
[Background(image="bg_rhodes", x=0, y=20, xScale=1.1, yScale=1.1)]
[PlayMusic(intro="$bgm_intro", key="$bgm_loop", volume=0.8)]
[Character(name="char_002_amiya_1")]
[name="阿米娅"]  哈，哈……
[Blocker(a=1, r=0.95, g=0.95, b=0.95, fadetime=0.2)]
[Character(name="char_002_amiya_1", name2="char_003_kalts_1")]
[name="凯尔希"]  准备好了吗？
[Blocker(block=true)]
[name="阿米娅"]  准备完毕。
}} {{剧情导航}}
"""
    chapter_id = "prts:ch:0_6_end"
    # Legacy DB rows still have #0 = "第三关（后）", #1 = "哈，哈……"
    legacy_db_rows = [
        {"line_uid": f"{chapter_id}#0", "raw_text": "第三关（后）", "seq": 0},
        {"line_uid": f"{chapter_id}#1", "raw_text": "哈，哈……", "seq": 1},
        {"line_uid": f"{chapter_id}#2", "raw_text": "准备好了吗？", "seq": 2},
        {"line_uid": f"{chapter_id}#3", "raw_text": "准备完毕。", "seq": 3},
    ]

    compiled = compile_chapter_timeline(
        chapter_id=chapter_id,
        raw_wikitext=wikitext,
        resolver=resolver,
        db_lines=legacy_db_rows,
    )
    steps = compiled["steps"]
    # HEADER title line must NOT create a black step 0; step 0 is immediately dialogue with bg+sprite+bgm!
    assert len(steps) == 3
    s0 = steps[0]
    assert s0["speaker"] == "阿米娅"
    assert s0["text"] == "哈，哈……"
    assert s0["line_uid"] == f"{chapter_id}#1"
    assert s0["scene"]["background"]["url"].startswith("/api/v1/theater/media/")
    assert s0["scene"]["background"]["y"] == 20.0
    assert s0["scene"]["background"]["x_scale"] == 1.1
    assert s0["scene"]["slots"]["center"]["url"].startswith("/api/v1/theater/media/")
    assert s0["scene"]["bgm"]["intro_url"].startswith("/api/v1/theater/media/")

    # Step 1 has Unity float 0.95 -> RGB 242 white/grey blocker, and omitted focus keeps both speakers bright
    s1 = steps[1]
    assert s1["scene"]["blocker"]["r"] == 242
    assert s1["scene"]["blocker"]["g"] == 242
    assert s1["scene"]["blocker"]["b"] == 242
    assert s1["scene"]["slots"]["left"]["focus"] is True
    assert s1["scene"]["slots"]["right"]["focus"] is True

    # Step 2 clears blocker cleanly on [Blocker(block=true)]
    assert steps[2]["scene"]["blocker"] is None


def test_charslot_motion_tween_camera_effect_and_curtain(tmp_path: Path) -> None:
    resolver = _build_resolver(tmp_path)
    wikitext = """
{{剧情|文本数据=
[Background(image="bg_rhodes", x=10, y=20, xScale=1.0, yScale=1.0)]
[BackgroundTween(xTo=-50, duration=4)]
[charslot(slot="m", name="char_002_amiya_1")]
[CameraEffect(effect="Grayscale", amount=0.8, fadetime=2)]
[curtain(direction=0, fillfrom=0.5, fillto=0.18, fadetime=0.2)]
[name="阿米娅"]第一句。
[charslot(slot="m", posfrom="0,0", posto="-200,0", duration=1, action="shake")]
[name="阿米娅"]第二句。
[charslot(slot="m", posfrom="-200,0", posto="-100,0", afrom=1, ato=0, duration=0.5)]
[Blocker(a=0.8, r=0, g=0, b=0, afrom=0, fadetime=0.3)]
[name="阿米娅"]第三句。
[Blocker(a=0, fadetime=0.4)]
[CameraEffect(effect="Grayscale", amount=0, fadetime=1)]
[curtain]
[name="阿米娅"]第四句。
}} {{剧情导航}}
"""
    compiled = compile_chapter_timeline(
        chapter_id="prts:ch:anim01",
        raw_wikitext=wikitext,
        resolver=resolver,
    )
    steps = compiled["steps"]
    assert len(steps) == 4

    # Step 0: BackgroundTween preserves starting x=10, y=20 and sets unique id
    bg = steps[0]["scene"]["background"]
    assert bg["tween"]["id"] == 1
    assert bg["tween"]["x_from"] == 10.0
    assert bg["tween"]["x_to"] == -50.0
    assert bg["tween"]["y_from"] == 20.0
    assert bg["tween"]["y_to"] == 20.0
    assert bg["tween"]["duration"] == 4.0
    assert steps[0]["scene"]["camera_effect"]["grayscale"] == 0.8
    assert steps[0]["scene"]["curtains"]["top"]["fill"] == 0.18

    # Step 1: nameless charslot motion MUST NOT remove the sprite, persists offset_x=-200
    s1 = steps[1]["scene"]
    assert "center" in s1["slots"]
    assert s1["slots"]["center"]["offset_x"] == -200.0
    assert s1["slot_motions"]["center"]["x_from"] == 0.0
    assert s1["slot_motions"]["center"]["x_to"] == -200.0
    assert s1["slot_motions"]["center"]["action"] == "shake"

    # Step 2: ato=0 keeps sprite for exit animation on this step, blocker carries afrom
    s2 = steps[2]["scene"]
    assert "center" in s2["slots"]
    assert s2["slot_motions"]["center"]["a_from"] == 1.0
    assert s2["slot_motions"]["center"]["a_to"] == 0.0
    assert s2["blocker"]["afrom"] == 0.0

    # Step 3: exited sprite removed, blocker cleared with fadeout cue, curtains cleared
    s3 = steps[3]["scene"]
    assert "center" not in s3["slots"]
    assert s3["slot_motions"] == {}
    assert s3["blocker"] is None
    assert s3["blocker_fadeout"]["afrom"] == 0.8
    assert s3["blocker_fadeout"]["fadetime"] == 0.4
    assert s3["camera_effect"]["grayscale"] == 0.0
    assert s3["curtains"] == {}

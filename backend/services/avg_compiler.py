"""ASTR-style PRTS AVG wikitext compiler producing per-line SceneSnapshots, audio cues, and branching steps."""

from __future__ import annotations

import copy
import re
from typing import Any

from backend.services.prts_asset_resolver import PrtsAssetResolver
from backend.services.prts_story_crawler import (
    clean_display,
    clean_story_text_preserve_nickname,
    make_match_template,
    render_spoken_text,
)

_COMMAND_RE = re.compile(r"\[([A-Za-z_]+)([^\]]*)\]")
_ATTR_KV_RE = re.compile(r"""([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s,)\]]+))""")
_BARE_EQ_RE = re.compile(r"""^\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s\]]+))""")

_SLOT_ALIASES: dict[str, str] = {
    "l": "left",
    "left": "left",
    "m": "center",
    "c": "center",
    "mid": "center",
    "middle": "center",
    "center": "center",
    "r": "right",
    "right": "right",
}


def parse_avg_attributes(attr_str: str) -> dict[str, str]:
    """Parse AVG tag attributes like key=\"val\", flag=true, num=0.5, or bare ='Speaker'."""
    raw = str(attr_str or "").strip()
    if not raw:
        return {}
    attrs: dict[str, str] = {}
    bare = _BARE_EQ_RE.match(raw)
    if bare:
        attrs["_value"] = next((g for g in bare.groups() if g is not None), "")
        raw = raw[bare.end() :]
    for m in _ATTR_KV_RE.finditer(raw):
        key = m.group(1).strip().lower()
        val = next((g for g in (m.group(2), m.group(3), m.group(4)) if g is not None), "")
        attrs[key] = val
    return attrs


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _parse_blocker_rgb(attrs: dict[str, str]) -> tuple[int, int, int]:
    """Normalize both Unity 0..1 float RGB and 0..255 integer RGB into 0..255."""
    rf = _to_float(attrs.get("r"), 0.0)
    gf = _to_float(attrs.get("g"), 0.0)
    bf = _to_float(attrs.get("b"), 0.0)
    max_c = max(rf, gf, bf)
    if 0.0 < max_c <= 1.0:
        r, g, b = round(rf * 255), round(gf * 255), round(bf * 255)
    else:
        r, g, b = int(round(rf)), int(round(gf)), int(round(bf))
    return max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))


_CURTAIN_DIRS: dict[str, str] = {
    "0": "top",
    "2": "right",
    "4": "bottom",
    "6": "left",
}

_MOTION_ATTR_KEYS = ("posfrom", "posto", "afrom", "ato", "action", "duration")


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, val))


def _parse_vec2(val: str | None, default: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    if not val:
        return default
    parts = [p.strip() for p in str(val).split(",")]
    if len(parts) < 2:
        return default
    return _to_float(parts[0], default[0]), _to_float(parts[1], default[1])


def _empty_scene() -> dict[str, Any]:
    return {
        "background": None,
        "cg": None,
        "slots": {},
        "slot_motions": {},
        "blocker": None,
        "blocker_fadeout": None,
        "camera_shake": None,
        "camera_effect": None,
        "curtains": {},
        "bgm": None,
        "sfx": [],
    }


def _match_line_uid(
    cleaned_preserve_nickname: str,
    db_lines: list[dict[str, Any]],
    cursor: int,
) -> tuple[str | None, int]:
    """Align compiled spoken text to existing dialogue_lines rows for exact 1:1 TTS binding."""
    if not db_lines or cursor >= len(db_lines):
        return None, cursor
    target_tpl = make_match_template(cleaned_preserve_nickname)
    if make_match_template(str(db_lines[cursor].get("raw_text") or "")) == target_tpl:
        return str(db_lines[cursor]["line_uid"]), cursor + 1
    limit = min(len(db_lines), cursor + 8)
    for idx in range(cursor + 1, limit):
        if make_match_template(str(db_lines[idx].get("raw_text") or "")) == target_tpl:
            return str(db_lines[idx]["line_uid"]), idx + 1
    return str(db_lines[cursor]["line_uid"]), cursor + 1


def _normalize_slot_focus(slots: dict[str, dict[str, Any]], focus_target: str | None) -> None:
    if not slots:
        return
    if focus_target is None:
        return
    f = focus_target.strip().lower()
    if f == "none":
        for slot in slots.values():
            slot["focus"] = False
        return
    if f == "all":
        for slot in slots.values():
            slot["focus"] = True
        return
    mapped = _SLOT_ALIASES.get(f, f)
    for slot_name, slot in slots.items():
        slot["focus"] = slot_name == mapped


def compile_from_dialogue_rows(
    *,
    chapter_id: str,
    db_lines: list[dict[str, Any]],
    doctor_nickname: str = "博士",
) -> dict[str, Any]:
    """Fallback compiler for custom TXT chapters or PRTS rows lacking raw_wikitext."""
    steps: list[dict[str, Any]] = []
    for idx, row in enumerate(db_lines):
        raw = str(row.get("raw_text") or "")
        text = render_spoken_text(raw, doctor_nickname)
        speaker = clean_display(str(row.get("speaker_raw") or ""))
        ltype = str(row.get("line_type") or ("dialogue" if speaker else "narration"))
        if ltype not in {"dialogue", "narration", "subtitle"}:
            ltype = "dialogue" if speaker else "narration"
        steps.append(
            {
                "step_index": idx,
                "step_type": ltype,
                "speaker": speaker if ltype == "dialogue" else "",
                "text": text,
                "line_uid": str(row.get("line_uid") or f"{chapter_id}#{idx}"),
                "predicate_refs": [],
                "options": None,
                "scene": _empty_scene(),
            }
        )
    return {"steps": steps, "preload_media_urls": []}


def compile_chapter_timeline(
    *,
    chapter_id: str,
    raw_wikitext: str,
    resolver: PrtsAssetResolver,
    doctor_nickname: str = "博士",
    db_lines: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compile PRTS AVG raw wikitext into frozen SceneSnapshot timeline steps."""
    if not raw_wikitext or not raw_wikitext.strip():
        return compile_from_dialogue_rows(
            chapter_id=chapter_id,
            db_lines=db_lines or [],
            doctor_nickname=doctor_nickname,
        )

    marker = "|文本数据="
    start = raw_wikitext.find(marker)
    body = raw_wikitext[start + len(marker) :] if start >= 0 else raw_wikitext
    end = body.find("}} {{剧情导航")
    if end < 0:
        end = body.rfind("}}")
    if end >= 0:
        body = body[:end]
    body = re.sub(r"\[HEADER\b[^\]]*\][^\r\n]*", "", body, flags=re.IGNORECASE)

    scene: dict[str, Any] = _empty_scene()
    pending_sfx: list[dict[str, Any]] = []
    pending_shake: dict[str, Any] | None = None
    pending_slot_motions: dict[str, dict[str, Any]] = {}
    pending_slot_removals: set[str] = set()
    pending_blocker_fadeout: dict[str, Any] | None = None
    tween_seq = 0
    active_speaker = ""
    active_dialogue = False
    active_predicates: list[str] = []

    steps: list[dict[str, Any]] = []
    preload_urls: list[str] = []
    preload_seen: set[str] = set()
    db_rows = list(db_lines or [])
    db_cursor = 0
    spoken_seq = 0

    def record_media(url: str) -> str:
        if url and url not in preload_seen:
            preload_seen.add(url)
            preload_urls.append(url)
        return url

    def snapshot_scene() -> dict[str, Any]:
        nonlocal pending_sfx, pending_shake, pending_slot_motions, pending_slot_removals, pending_blocker_fadeout
        snap = copy.deepcopy(scene)
        snap["sfx"] = list(pending_sfx)
        snap["camera_shake"] = copy.deepcopy(pending_shake)
        snap["slot_motions"] = copy.deepcopy(pending_slot_motions)
        snap["blocker_fadeout"] = copy.deepcopy(pending_blocker_fadeout)
        pending_sfx = []
        pending_shake = None
        pending_slot_motions = {}
        pending_blocker_fadeout = None
        if pending_slot_removals:
            for rem in pending_slot_removals:
                scene["slots"].pop(rem, None)
            pending_slot_removals = set()
        return snap

    def push_spoken(raw_segment: str, step_type: str, speaker: str) -> None:
        nonlocal db_cursor, spoken_seq
        cleaned = clean_story_text_preserve_nickname(raw_segment)
        if not cleaned or cleaned.startswith("{{"):
            return
        display_text = render_spoken_text(cleaned, doctor_nickname)
        if not display_text.strip():
            return
        uid, db_cursor = _match_line_uid(cleaned, db_rows, db_cursor)
        if uid is None:
            uid = f"{chapter_id}#{spoken_seq}"
        spoken_seq += 1
        steps.append(
            {
                "step_index": len(steps),
                "step_type": step_type,
                "speaker": speaker.strip() if step_type == "dialogue" else "",
                "text": display_text,
                "line_uid": uid,
                "predicate_refs": list(active_predicates),
                "options": None,
                "scene": snapshot_scene(),
            }
        )

    cursor = 0
    for match in _COMMAND_RE.finditer(body):
        seg = body[cursor : match.start()]
        if seg.strip():
            stype = "dialogue" if active_dialogue and active_speaker else "narration"
            push_spoken(seg, stype, active_speaker)

        cmd = match.group(1).lower()
        attrs = parse_avg_attributes(match.group(2))

        if cmd == "name":
            spk = clean_display(attrs.get("_value") or attrs.get("name") or "")
            active_speaker = spk
            active_dialogue = bool(spk)
        elif cmd == "multiline":
            spk = clean_display(attrs.get("name") or attrs.get("_value") or "")
            if spk:
                active_speaker = spk
                active_dialogue = True
        elif cmd == "dialog":
            active_speaker = ""
            active_dialogue = False
        elif cmd == "header":
            active_speaker = ""
            active_dialogue = False
            active_predicates = []
        elif cmd == "background":
            img_key = attrs.get("image", "").strip()
            if img_key:
                url = record_media(resolver.resolve_and_proxy("bg", img_key))
                scene["background"] = {
                    "key": img_key,
                    "url": url,
                    "fadetime": max(0.0, _to_float(attrs.get("fadetime"), 0.5)),
                    "x": _to_float(attrs.get("x"), 0.0),
                    "y": _to_float(attrs.get("y"), 0.0),
                    "x_scale": _to_float(attrs.get("xscale"), 1.0),
                    "y_scale": _to_float(attrs.get("yscale"), 1.0),
                    "tween": None,
                }
            else:
                scene["background"] = None
            active_dialogue = False
        elif cmd == "image":
            img_key = attrs.get("image", "").strip()
            if img_key:
                url = record_media(resolver.resolve_and_proxy("cg", img_key))
                scene["cg"] = {
                    "key": img_key,
                    "url": url,
                    "fadetime": _to_float(attrs.get("fadetime"), 0.5),
                    "x": _to_float(attrs.get("x"), 0.0),
                    "y": _to_float(attrs.get("y"), 0.0),
                    "x_scale": _to_float(attrs.get("xscale"), 1.0),
                    "y_scale": _to_float(attrs.get("yscale"), 1.0),
                    "tween": None,
                }
            else:
                scene["cg"] = None
            active_dialogue = False
        elif cmd in {"imagetween", "backgroundtween"}:
            target_layer: dict[str, Any] | None = None
            if cmd == "backgroundtween":
                target_layer = scene["background"]
            else:
                img_key = attrs.get("image", "").strip()
                if img_key:
                    if scene["cg"] is not None and scene["cg"].get("key") == img_key:
                        target_layer = scene["cg"]
                    elif scene["background"] is not None and scene["background"].get("key") == img_key:
                        target_layer = scene["background"]
                    else:
                        target_layer = scene["cg"] if scene["cg"] is not None else scene["background"]
                else:
                    target_layer = scene["cg"] if scene["cg"] is not None else scene["background"]

            if target_layer is not None:
                cur_x = float(target_layer.get("x", 0.0))
                cur_y = float(target_layer.get("y", 0.0))
                cur_sx = float(target_layer.get("x_scale", 1.0))
                cur_sy = float(target_layer.get("y_scale", 1.0))
                x_from = _to_float(attrs.get("xfrom"), cur_x) if "xfrom" in attrs else cur_x
                y_from = _to_float(attrs.get("yfrom"), cur_y) if "yfrom" in attrs else cur_y
                sx_from = _to_float(attrs.get("xscalefrom"), cur_sx) if "xscalefrom" in attrs else cur_sx
                sy_from = _to_float(attrs.get("yscalefrom"), cur_sy) if "yscalefrom" in attrs else cur_sy
                x_to = _to_float(attrs.get("xto"), x_from) if "xto" in attrs else x_from
                y_to = _to_float(attrs.get("yto"), y_from) if "yto" in attrs else y_from
                sx_to = _to_float(attrs.get("xscaleto"), sx_from) if "xscaleto" in attrs else sx_from
                sy_to = _to_float(attrs.get("yscaleto"), sy_from) if "yscaleto" in attrs else sy_from
                tween_seq += 1
                tween = {
                    "id": tween_seq,
                    "x_from": x_from,
                    "x_to": x_to,
                    "y_from": y_from,
                    "y_to": y_to,
                    "x_scale_from": sx_from,
                    "x_scale_to": sx_to,
                    "y_scale_from": sy_from,
                    "y_scale_to": sy_to,
                    "duration": max(0.05, _to_float(attrs.get("duration"), 1.0)),
                }
                target_layer["x"] = x_to
                target_layer["y"] = y_to
                target_layer["x_scale"] = sx_to
                target_layer["y_scale"] = sy_to
                target_layer["tween"] = tween
            active_dialogue = False
        elif cmd == "character":
            name1 = attrs.get("name", "").strip()
            name2 = attrs.get("name2", "").strip()
            if name1.lower() == "char_empty":
                name1 = ""
            if name2.lower() == "char_empty":
                name2 = ""
            fadetime = _to_float(attrs.get("fadetime"), 0.25)
            focus_raw = attrs.get("focus")
            focus_str = str(focus_raw).strip().lower() if focus_raw is not None else ""
            if not name1 and not name2:
                scene["slots"] = {}
                pending_slot_motions = {}
                pending_slot_removals = set()
            elif name1 and name2:
                raw_u1, l1 = resolver.resolve_char_and_proxy(name1)
                raw_u2, l2 = resolver.resolve_char_and_proxy(name2)
                u1 = record_media(raw_u1)
                u2 = record_media(raw_u2)
                if not focus_str or focus_str == "0" or focus_str == "all":
                    left_focus, right_focus = True, True
                elif focus_str in {"none", "-1"}:
                    left_focus, right_focus = False, False
                else:
                    f_idx = _to_int(focus_raw, 1)
                    left_focus = f_idx == 1
                    right_focus = f_idx == 2
                scene["slots"] = {
                    "left": {"char_key": name1, "url": u1, "focus": left_focus, "fadetime": fadetime, "layout": l1, "offset_x": 0.0, "offset_y": 0.0, "alpha": 1.0},
                    "right": {"char_key": name2, "url": u2, "focus": right_focus, "fadetime": fadetime, "layout": l2, "offset_x": 0.0, "offset_y": 0.0, "alpha": 1.0},
                }
                pending_slot_motions = {}
                pending_slot_removals = set()
            else:
                key = name1 or name2
                raw_u, lay = resolver.resolve_char_and_proxy(key)
                url = record_media(raw_u)
                focused = focus_str not in {"none", "-1"}
                scene["slots"] = {
                    "center": {"char_key": key, "url": url, "focus": focused, "fadetime": fadetime, "layout": lay, "offset_x": 0.0, "offset_y": 0.0, "alpha": 1.0},
                }
                pending_slot_motions = {}
                pending_slot_removals = set()
            active_dialogue = False
        elif cmd == "charslot":
            slot_raw = attrs.get("slot", "").strip().lower()
            char_name = attrs.get("name", "").strip()
            focus_raw = attrs.get("focus")
            fadetime = max(0.0, _to_float(attrs.get("fadetime"), 0.25))
            has_motion = any(k in attrs for k in _MOTION_ATTR_KEYS)
            if not slot_raw and not char_name and focus_raw is None:
                scene["slots"] = {}
                pending_slot_motions = {}
                pending_slot_removals = set()
            else:
                slot_name = _SLOT_ALIASES.get(slot_raw, "")
                if slot_name:
                    if char_name.lower() == "char_empty":
                        scene["slots"].pop(slot_name, None)
                        pending_slot_motions.pop(slot_name, None)
                        pending_slot_removals.discard(slot_name)
                    elif char_name or has_motion:
                        existing = scene["slots"].get(slot_name)
                        is_new = existing is None
                        if char_name:
                            raw_u, lay = resolver.resolve_char_and_proxy(char_name)
                            url = record_media(raw_u)
                            if is_new or existing.get("char_key", "").split("#")[0] != char_name.split("#")[0]:
                                cur_ox, cur_oy = 0.0, 0.0
                                cur_a = 0.0
                            else:
                                cur_ox = float(existing.get("offset_x", 0.0))
                                cur_oy = float(existing.get("offset_y", 0.0))
                                cur_a = float(existing.get("alpha", 1.0))
                            slot_obj: dict[str, Any] = {
                                "char_key": char_name,
                                "url": url,
                                "focus": True if is_new else bool(existing.get("focus", True)),
                                "fadetime": fadetime,
                                "layout": lay,
                                "offset_x": cur_ox,
                                "offset_y": cur_oy,
                                "alpha": 1.0,
                            }
                            scene["slots"][slot_name] = slot_obj
                            if focus_raw is None:
                                _normalize_slot_focus(scene["slots"], slot_name)
                        elif existing is not None:
                            slot_obj = existing
                            cur_ox = float(existing.get("offset_x", 0.0))
                            cur_oy = float(existing.get("offset_y", 0.0))
                            cur_a = float(existing.get("alpha", 1.0))
                        else:
                            slot_obj = {}
                            cur_ox, cur_oy, cur_a = 0.0, 0.0, 0.0

                        if slot_obj:
                            duration = max(0.0, _to_float(attrs.get("duration"), fadetime)) if "duration" in attrs else fadetime
                            from_x, from_y = _parse_vec2(attrs.get("posfrom"), (cur_ox, cur_oy)) if "posfrom" in attrs else (cur_ox, cur_oy)
                            to_x, to_y = _parse_vec2(attrs.get("posto"), (from_x, from_y)) if "posto" in attrs else (from_x, from_y)
                            a_from = _clamp01(_to_float(attrs.get("afrom"), cur_a)) if "afrom" in attrs else cur_a
                            a_to = _clamp01(_to_float(attrs.get("ato"), float(slot_obj.get("alpha", 1.0)))) if "ato" in attrs else float(slot_obj.get("alpha", 1.0))
                            action = attrs.get("action", "").strip().lower()
                            slot_obj["offset_x"] = to_x
                            slot_obj["offset_y"] = to_y
                            slot_obj["alpha"] = a_to
                            slot_obj["fadetime"] = duration
                            if is_new or has_motion:
                                pending_slot_motions[slot_name] = {
                                    "x_from": from_x,
                                    "y_from": from_y,
                                    "x_to": to_x,
                                    "y_to": to_y,
                                    "a_from": a_from,
                                    "a_to": a_to,
                                    "duration": duration,
                                    "action": action,
                                }
                            if a_to <= 0.01:
                                pending_slot_removals.add(slot_name)
                            else:
                                pending_slot_removals.discard(slot_name)
                    elif focus_raw is None:
                        scene["slots"].pop(slot_name, None)
                        pending_slot_motions.pop(slot_name, None)
                        pending_slot_removals.discard(slot_name)
                if focus_raw is not None:
                    _normalize_slot_focus(scene["slots"], focus_raw)
            active_dialogue = False
        elif cmd == "blocker":
            alpha = _to_float(attrs.get("a"), 0.0)
            fadetime = max(0.0, _to_float(attrs.get("fadetime"), 0.35))
            prev_blocker = scene["blocker"]
            if alpha <= 0.01:
                if prev_blocker is not None and float(prev_blocker.get("a", 0.0)) > 0.01 and fadetime > 0.01:
                    pending_blocker_fadeout = {
                        "r": prev_blocker["r"],
                        "g": prev_blocker["g"],
                        "b": prev_blocker["b"],
                        "afrom": float(prev_blocker["a"]),
                        "fadetime": fadetime,
                    }
                scene["blocker"] = None
            else:
                pending_blocker_fadeout = None
                r, g, b = _parse_blocker_rgb(attrs)
                afrom = _clamp01(_to_float(attrs.get("afrom"), 0.0)) if "afrom" in attrs else None
                scene["blocker"] = {
                    "r": r,
                    "g": g,
                    "b": b,
                    "a": _clamp01(alpha),
                    "afrom": afrom,
                    "fadetime": fadetime,
                }
            active_dialogue = False
        elif cmd == "cameraeffect":
            eff = attrs.get("effect", "").strip().lower()
            amount = _clamp01(_to_float(attrs.get("amount"), 0.0))
            fadetime = max(0.0, _to_float(attrs.get("fadetime"), 0.5))
            cur_eff = dict(scene["camera_effect"] or {"grayscale": 0.0, "blur": 0.0, "fadetime": 0.0})
            if eff == "grayscale":
                cur_eff["grayscale"] = amount
                cur_eff["fadetime"] = fadetime
            elif "blur" in eff:
                cur_eff["blur"] = round(amount * 8.0, 2)
                cur_eff["fadetime"] = fadetime
            if cur_eff["grayscale"] <= 0.001 and cur_eff["blur"] <= 0.001:
                scene["camera_effect"] = {"grayscale": 0.0, "blur": 0.0, "fadetime": fadetime} if scene["camera_effect"] else None
            else:
                scene["camera_effect"] = cur_eff
            active_dialogue = False
        elif cmd == "curtain":
            if not attrs:
                scene["curtains"] = {}
            else:
                side = _CURTAIN_DIRS.get(str(attrs.get("direction", "")).strip())
                if side:
                    prev_c = scene["curtains"].get(side)
                    prev_fill = float(prev_c["fill"]) if prev_c else 0.0
                    fill_to = _clamp01(_to_float(attrs.get("fillto"), 0.0))
                    fill_from = _clamp01(_to_float(attrs.get("fillfrom"), prev_fill)) if "fillfrom" in attrs else prev_fill
                    fadetime = max(0.0, _to_float(attrs.get("fadetime"), 0.3))
                    scene["curtains"][side] = {
                        "fill": fill_to,
                        "fill_from": fill_from,
                        "fadetime": fadetime,
                    }
            active_dialogue = False
        elif cmd == "camerashake":
            pending_shake = {
                "duration": max(0.1, _to_float(attrs.get("duration"), 0.4)),
                "xstrength": _to_float(attrs.get("xstrength"), 12.0),
                "ystrength": _to_float(attrs.get("ystrength"), 10.0),
                "vibrato": _to_int(attrs.get("vibrato"), 16),
            }
            active_dialogue = False
        elif cmd == "playmusic":
            intro_key = attrs.get("intro", "").strip()
            loop_key = attrs.get("key", "").strip()
            intro_url = record_media(resolver.resolve_and_proxy("audio", intro_key)) if intro_key else ""
            loop_url = record_media(resolver.resolve_and_proxy("audio", loop_key)) if loop_key else ""
            scene["bgm"] = {
                "key": loop_key or intro_key,
                "intro_url": intro_url,
                "loop_url": loop_url,
                "volume": max(0.0, min(1.0, _to_float(attrs.get("volume"), 0.8))),
                "crossfade": max(0.0, _to_float(attrs.get("crossfade"), 1.0)),
            }
            active_dialogue = False
        elif cmd == "stopmusic":
            scene["bgm"] = None
            active_dialogue = False
        elif cmd == "playsound":
            s_key = attrs.get("key", "").strip()
            if s_key:
                s_url = record_media(resolver.resolve_and_proxy("audio", s_key))
                if s_url:
                    pending_sfx.append(
                        {
                            "key": s_key,
                            "url": s_url,
                            "volume": max(0.0, min(1.0, _to_float(attrs.get("volume"), 0.85))),
                            "delay": max(0.0, _to_float(attrs.get("delay"), 0.0)),
                        }
                    )
            active_dialogue = False
        elif cmd in {"subtitle", "sticker"}:
            sub_text = attrs.get("text", "").strip()
            if sub_text:
                push_spoken(sub_text, "subtitle", "")
            active_dialogue = False
        elif cmd == "decision":
            raw_opts = [o.strip() for o in attrs.get("options", "").split(";") if o.strip()]
            raw_vals = [v.strip() for v in attrs.get("values", "").split(";") if v.strip()]
            options = [
                {
                    "label": render_spoken_text(clean_story_text_preserve_nickname(opt), doctor_nickname),
                    "value": raw_vals[i] if i < len(raw_vals) else str(i + 1),
                }
                for i, opt in enumerate(raw_opts)
            ]
            if options:
                steps.append(
                    {
                        "step_index": len(steps),
                        "step_type": "decision",
                        "speaker": "",
                        "text": "",
                        "line_uid": None,
                        "predicate_refs": list(active_predicates),
                        "options": options,
                        "scene": snapshot_scene(),
                    }
                )
            active_dialogue = False
        elif cmd == "predicate":
            refs_raw = attrs.get("references", "").strip()
            refs = [r.strip() for r in refs_raw.split(";") if r.strip()]
            active_predicates = refs
            active_dialogue = False
        else:
            active_dialogue = False

        cursor = match.end()

    tail = body[cursor:]
    if tail.strip():
        stype = "dialogue" if active_dialogue and active_speaker else "narration"
        push_spoken(tail, stype, active_speaker)

    # Edge case: chapter contains only visual commands with zero dialogue lines.
    if not steps and (scene["background"] or scene["cg"] or scene["slots"] or scene["bgm"]):
        steps.append(
            {
                "step_index": 0,
                "step_type": "stage_effect",
                "speaker": "",
                "text": "",
                "line_uid": None,
                "predicate_refs": [],
                "options": None,
                "scene": snapshot_scene(),
            }
        )

    return {
        "steps": steps,
        "preload_media_urls": preload_urls,
    }

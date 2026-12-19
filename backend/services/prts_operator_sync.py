"""PRTS operator catalog, real-name alias table, and voice record synchronization."""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from backend.db.connection import Database
from backend.services.cas_asset_store import CasAssetStore
from backend.services.prts_story_crawler import PRTS_BASE


CHARACTER_LIST_PAGE = "干员一览"
REAL_NAME_PAGE = "角色真名"
CATALOG_TTL_SECONDS = 30 * 86400
MIN_VOICE_FETCH_INTERVAL = 1.5
SUPPORTED_LANGS = {"zh-CN", "ja", "en", "ko"}


def normalize_name(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[\s·•・.。,_、/\\()（）［］【】<>《》'\"“”‘’`~～\-]+", "", text)


def _clean_markup(value: object) -> str:
    text = unescape(str(value or ""))
    text = re.sub(r"<[^>]*>", "", text)
    text = text.replace("\u200b", "").replace("\ufeff", "")
    for _ in range(6):
        prev = text
        text = re.sub(r"\{\{popup\|.*?图标=([^|{}]+).*?\}\}", r"\1", text)
        text = re.sub(
            r"\{\{(?:Color|color|ruby|ja|lang)\|([^{}|]+)(?:\|([^{}|]+))?.*?\}\}",
            lambda m: m.group(2) or m.group(1),
            text,
        )
        text = re.sub(r"\{\{[^{}]*\|([^{}|]+)\}\}", r"\1", text)
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
        if text == prev:
            break
    text = re.sub(r"\[\[([^]|]+?)(?:\|([^]]+?))?\]\]", lambda m: m.group(2) or m.group(1), text)
    return unicodedata.normalize("NFKC", text).strip()


def normalize_language(value: object) -> str:
    text = str(value or "").casefold()
    if "日" in text or text in {"ja", "jp", "japanese"}:
        return "ja"
    if "英" in text or text in {"en", "english"}:
        return "en"
    if "韩" in text or text in {"ko", "korean"}:
        return "ko"
    if "中" in text or text in {"zh", "zh-cn", "cn", "mandarin", "chinese"}:
        return "zh-CN"
    return "unknown"


class _OperatorListHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self.records: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.casefold(): (v or "") for k, v in attrs}
        if tag.casefold() == "div" and amap.get("id") == "filter-data":
            self._depth = 1
            return
        if self._depth > 0:
            if tag.casefold() == "div":
                self._depth += 1
            if amap.get("data-zh"):
                raw_rarity = amap.get("data-rarity", "").strip()
                rarity_digits = re.search(r"\d+", raw_rarity)
                # PRTS data-rarity is sometimes 0-indexed (0..5) or 1-indexed (1..6)
                rarity = int(rarity_digits.group(0)) if rarity_digits else 0
                if 0 <= rarity <= 5 and "★" not in raw_rarity and "星" not in raw_rarity:
                    rarity += 1
                raw_sort = amap.get("data-sortid", "").strip()
                sort_id = int(raw_sort) if raw_sort.isdigit() else 0
                raw_tags = (amap.get("data-tags") or amap.get("data-tag") or "").strip()
                tags = [t.strip() for t in re.split(r"[\s,，、]+", raw_tags) if t.strip()]
                name_zh = amap.get("data-zh", "").strip()
                self.records.append(
                    {
                        "operator_id": (amap.get("data-id") or normalize_name(name_zh)).strip(),
                        "name_zh": name_zh,
                        "name_ja": amap.get("data-ja", "").strip(),
                        "name_en": amap.get("data-en", "").strip(),
                        "profession": amap.get("data-profession", "").strip(),
                        "branch": (
                            amap.get("data-branch")
                            or amap.get("data-subprofession")
                            or amap.get("data-sub-profession")
                            or amap.get("data-profession2")
                            or ""
                        ).strip(),
                        "rarity": rarity,
                        "position": (amap.get("data-position") or amap.get("data-range") or "").strip(),
                        "gender": (amap.get("data-gender") or amap.get("data-sex") or "").strip(),
                        "obtain_method": (
                            amap.get("data-obtain")
                            or amap.get("data-acquisition")
                            or amap.get("data-get")
                            or amap.get("data-obtainmethod")
                            or ""
                        ).strip(),
                        "tags": tags,
                        "sort_id": sort_id,
                    }
                )

    def handle_endtag(self, tag: str) -> None:
        if self._depth > 0 and tag.casefold() == "div":
            self._depth -= 1


def parse_operator_list_html(html: str) -> list[dict[str, Any]]:
    parser = _OperatorListHTMLParser()
    parser.feed(html)
    seen: set[str] = set()
    output: list[dict[str, Any]] = []
    for rec in parser.records:
        key = rec["operator_id"]
        if not rec["name_zh"] or key in seen:
            continue
        seen.add(key)
        output.append(rec)
    return output


def parse_real_name_wikitext(raw: str) -> dict[str, list[str]]:
    """Return mapping normalized_operator_name -> list of real-name aliases."""
    aliases: dict[str, list[str]] = {}
    for line in raw.splitlines():
        if "{{干员头像|" not in line or "||" not in line:
            continue
        op_match = re.search(r"\{\{干员头像\|([^}|]+)", line)
        if not op_match:
            continue
        operator_name = _clean_markup(op_match.group(1))
        cells = line.split("||")
        if len(cells) < 3:
            continue
        code = _clean_markup(cells[1]) or operator_name
        real_raw = _clean_markup(cells[2])
        parts = [_clean_markup(p) for p in re.split(r"[→>,，、/]+", real_raw) if p.strip()]
        values = [p for p in parts if p]
        if code and code != operator_name:
            values.insert(0, code)
        if values:
            aliases[normalize_name(operator_name)] = list(dict.fromkeys(values))
    return aliases


def _voice_words(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for lang, text in re.findall(r"\{\{VoiceData/word\|([^|]+)\|(.+?)\}\}", value):
        norm = normalize_language(lang)
        if norm in SUPPORTED_LANGS:
            result[norm] = _clean_markup(text)
    return result


def _path_map(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in value.split(","):
        if ":" not in item:
            continue
        lang, path = item.split(":", 1)
        norm = normalize_language(lang)
        if norm in SUPPORTED_LANGS:
            result[norm] = path.strip().strip("/")
    return result


def parse_voice_records_wikitext(raw: str, operator_id: str, operator_name: str) -> list[dict[str, Any]]:
    key_match = re.search(r"\|语音key\s*=\s*([^\n|]+)", raw)
    voice_key = key_match.group(1).strip() if key_match else normalize_name(operator_name)
    path_match = re.search(r"\|路径\s*=\s*([^\n]+)", raw)
    base_paths = _path_map(path_match.group(1) if path_match else "")
    direct: dict[int, dict[str, str]] = {}
    for index, val in re.findall(r"\|直链(\d+)\s*=\s*([^\n]+)", raw):
        direct[int(index)] = _path_map(val)
    titles = {int(i): _clean_markup(v) for i, v in re.findall(r"\|标题(\d+)\s*=\s*([^\n]+)", raw)}
    texts = {int(i): _voice_words(v) for i, v in re.findall(r"\|台词(\d+)\s*=\s*([^\n]+)", raw)}
    filenames = {int(i): v.strip() for i, v in re.findall(r"\|语音(\d+)\s*=\s*([^\n]+)", raw)}

    records: list[dict[str, Any]] = []
    for idx in sorted(set(titles) & set(filenames)):
        pair_id = f"{operator_id}:{idx}"
        for lang in ("zh-CN", "ja", "en", "ko"):
            base_path = base_paths.get(lang, "")
            direct_url = (direct.get(idx) or {}).get(lang, "")
            if direct_url and not direct_url.startswith("http"):
                direct_url = ""
            transcript = (texts.get(idx) or {}).get(lang, "")
            if not base_path and not direct_url and not transcript:
                continue
            remote_url = ""
            if direct_url:
                remote_url = direct_url
            elif base_path:
                remote_name = re.sub(r"\.wav$", ".mp3", filenames[idx], flags=re.IGNORECASE).lower()
                remote_url = f"https://torappu.prts.wiki/assets/audio/{quote(base_path.lower(), safe='/_.-')}/{quote(remote_name, safe='_.-')}"
            records.append(
                {
                    "record_id": f"{operator_id}:{idx}:{lang}",
                    "pair_id": pair_id,
                    "operator_id": operator_id,
                    "voice_index": idx,
                    "title": titles[idx],
                    "lang": lang,
                    "remote_url": remote_url,
                    "transcript": transcript,
                    "fetch_status": "remote_available" if remote_url else "missing_official",
                }
            )
    return records


def choose_best_default_pair(records: list[dict[str, Any]], preferred_pair_id: str = "") -> str | None:
    """Pick preferred pair_id, or ideal CN transcript length (18..75 chars, else longest)."""
    by_pair: dict[str, dict[str, dict[str, Any]]] = {}
    for rec in records:
        by_pair.setdefault(str(rec["pair_id"]), {})[str(rec["lang"])] = rec
    if not by_pair:
        return None
    if preferred_pair_id and preferred_pair_id in by_pair:
        return preferred_pair_id

    ideal: list[tuple[int, str]] = []
    fallback: list[tuple[int, str]] = []
    for pair_id, langs in by_pair.items():
        zh = langs.get("zh-CN") or {}
        ja = langs.get("ja") or {}
        has_any_audio = bool(zh.get("remote_url") or zh.get("audio_sha256") or ja.get("remote_url") or ja.get("audio_sha256"))
        if not has_any_audio:
            continue
        zh_len = len(str(zh.get("transcript") or "").strip())
        if 18 <= zh_len <= 75:
            ideal.append((zh_len, pair_id))
        fallback.append((zh_len, pair_id))
    if ideal:
        ideal.sort(key=lambda x: x[0], reverse=True)
        return ideal[0][1]
    if fallback:
        fallback.sort(key=lambda x: x[0], reverse=True)
        return fallback[0][1]
    return next(iter(by_pair.keys()))


def _torappu_audio_candidates(url: str) -> list[str]:
    """Return ordered fallback URLs for Torappu audio (prefers lowercase path/filename)."""
    prefix = "https://torappu.prts.wiki/assets/audio/"
    if not url.startswith(prefix):
        return [url]
    suffix = url[len(prefix) :]
    lower_url = f"{prefix}{suffix.lower()}"
    candidates: list[str] = [lower_url]
    if url not in candidates:
        candidates.append(url)
    if lower_url.endswith(".mp3"):
        candidates.append(lower_url[:-4] + ".wav")
    elif lower_url.endswith(".wav"):
        candidates.append(lower_url[:-4] + ".mp3")
    return candidates


class VoiceBankService:
    """Manages PRTS operators, voice records, audio downloads into CAS, and custom voices."""

    def __init__(self, db: Database, cas: CasAssetStore, timeout: float = 30.0) -> None:
        self.db = db
        self.cas = cas
        self.timeout = timeout
        self._rate_lock = threading.Lock()
        self._last_net_ts = 0.0

    def _polite_wait(self) -> None:
        with self._rate_lock:
            elapsed = time.monotonic() - self._last_net_ts
            if elapsed < MIN_VOICE_FETCH_INTERVAL:
                time.sleep(MIN_VOICE_FETCH_INTERVAL - elapsed)
            self._last_net_ts = time.monotonic()

    def _http_get_bytes(self, url: str, polite: bool = False) -> bytes:
        if polite:
            self._polite_wait()
        req = Request(url, headers={"User-Agent": "ArknightsTTSReader/2.0"})
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError(f"请求失败 ({url})：{exc}") from exc

    def sync_status(self) -> dict[str, Any]:
        last_ts = int(self.db.get_setting("voice_bank_last_synced_at", 0) or 0)
        count_row = self.db.query_one("SELECT COUNT(*) AS cnt FROM operators")
        total = int((count_row or {}).get("cnt", 0))
        is_stale = total == 0 or (time.time() - last_ts) > CATALOG_TTL_SECONDS
        return {
            "total_operators": total,
            "last_synced_at": last_ts,
            "is_stale": is_stale,
        }

    def sync_catalog(self, force: bool = False) -> dict[str, Any]:
        status = self.sync_status()
        if not force and not status["is_stale"]:
            return {"synced": False, **status}

        op_html = self._http_get_bytes(f"{PRTS_BASE}/w/{quote(CHARACTER_LIST_PAGE, safe='')}").decode("utf-8", errors="replace")
        operators = parse_operator_list_html(op_html)
        aliases_map: dict[str, list[str]] = {}
        try:
            real_raw = self._http_get_bytes(f"{PRTS_BASE}/w/{quote(REAL_NAME_PAGE, safe='')}?action=raw").decode("utf-8", errors="replace")
            aliases_map = parse_real_name_wikitext(real_raw)
        except Exception:
            aliases_map = {}

        now = int(time.time())
        with self.db.transaction() as conn:
            for op in operators:
                real_names = aliases_map.get(normalize_name(op["name_zh"]), [])
                conn.execute(
                    """
                    INSERT INTO operators(
                        operator_id, name_zh, name_ja, name_en, real_names_json,
                        profession, branch, rarity, position, gender, obtain_method,
                        tags_json, sort_id, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(operator_id) DO UPDATE SET
                        name_zh = excluded.name_zh,
                        name_ja = excluded.name_ja,
                        name_en = excluded.name_en,
                        real_names_json = excluded.real_names_json,
                        profession = excluded.profession,
                        branch = excluded.branch,
                        rarity = excluded.rarity,
                        position = excluded.position,
                        gender = excluded.gender,
                        obtain_method = excluded.obtain_method,
                        tags_json = excluded.tags_json,
                        sort_id = excluded.sort_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        op["operator_id"],
                        op["name_zh"],
                        op["name_ja"],
                        op["name_en"],
                        json.dumps(real_names, ensure_ascii=False),
                        op["profession"],
                        op["branch"],
                        op["rarity"],
                        op["position"],
                        op["gender"],
                        op["obtain_method"],
                        json.dumps(op["tags"], ensure_ascii=False),
                        op["sort_id"],
                        now,
                    ),
                )
        self.db.set_settings({"voice_bank_last_synced_at": now})
        return {"synced": True, "total_operators": len(operators), "last_synced_at": now, "is_stale": False}

    def ensure_operator_records(self, operator_id: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        op = self.db.query_one("SELECT * FROM operators WHERE operator_id = ?", (operator_id,))
        if op is None:
            raise KeyError(f"找不到干员：{operator_id}")
        existing = self.db.query_all(
            "SELECT * FROM operator_voice_records WHERE operator_id = ? ORDER BY voice_index ASC, lang ASC",
            (operator_id,),
        )
        if existing and not force_refresh:
            return existing

        page = f"{op['name_zh']}/语音记录"
        raw = self._http_get_bytes(f"{PRTS_BASE}/w/{quote(page, safe='')}?action=raw", polite=True).decode("utf-8", errors="replace")
        parsed = parse_voice_records_wikitext(raw, operator_id, str(op["name_zh"]))
        now = int(time.time())
        with self.db.transaction() as conn:
            for rec in parsed:
                conn.execute(
                    """
                    INSERT INTO operator_voice_records(
                        record_id, pair_id, operator_id, voice_index, title, lang, remote_url, transcript, fetch_status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(record_id) DO UPDATE SET
                        title = excluded.title,
                        remote_url = excluded.remote_url,
                        transcript = excluded.transcript,
                        fetch_status = CASE
                            WHEN operator_voice_records.audio_sha256 IS NOT NULL THEN 'cached'
                            ELSE excluded.fetch_status
                        END
                    """,
                    (
                        rec["record_id"],
                        rec["pair_id"],
                        rec["operator_id"],
                        rec["voice_index"],
                        rec["title"],
                        rec["lang"],
                        rec["remote_url"],
                        rec["transcript"],
                        rec["fetch_status"],
                    ),
                )
            conn.execute("UPDATE operators SET voice_synced_at = ? WHERE operator_id = ?", (now, operator_id))
        return self.db.query_all(
            "SELECT * FROM operator_voice_records WHERE operator_id = ? ORDER BY voice_index ASC, lang ASC",
            (operator_id,),
        )

    def ensure_record_audio_cached(self, record_id: str) -> dict[str, Any]:
        rec = self.db.query_one("SELECT * FROM operator_voice_records WHERE record_id = ?", (record_id,))
        if rec is None:
            raise KeyError(f"找不到语音记录：{record_id}")
        if rec.get("audio_sha256") and self.cas.resolve_path(str(rec["audio_sha256"])) is not None:
            return rec
        url = str(rec.get("remote_url") or "")
        if not url:
            raise RuntimeError(f"语音记录 {record_id} 无可用远端音频地址")
        last_exc: Exception | None = None
        for cand_url in _torappu_audio_candidates(url):
            try:
                data = self._http_get_bytes(cand_url, polite=True)
                ext = ".mp3" if ".mp3" in cand_url.lower() else ".wav"
                asset = self.cas.store_bytes(data, ext, "prts_ref")
                self.db.execute(
                    "UPDATE operator_voice_records SET remote_url = ?, audio_sha256 = ?, fetch_status = 'cached' WHERE record_id = ?",
                    (cand_url, asset["sha256"], record_id),
                )
                return self.db.query_one("SELECT * FROM operator_voice_records WHERE record_id = ?", (record_id,)) or rec
            except Exception as exc:
                last_exc = exc
                continue
        self.db.execute(
            "UPDATE operator_voice_records SET fetch_status = 'failed' WHERE record_id = ?",
            (record_id,),
        )
        assert last_exc is not None
        raise last_exc

    def resolve_operator_clone_material(
        self,
        operator_id: str,
        requested_lang: str = "ja",
        clone_method: str = "audio_only",
        override_pair_id: str = "",
        download_if_missing: bool = True,
    ) -> dict[str, Any]:
        """Resolve actual reference audio + transcript with transparent JA->ZH fallback."""
        op = self.db.query_one("SELECT * FROM operators WHERE operator_id = ?", (operator_id,))
        if op is None:
            raise KeyError(f"找不到干员：{operator_id}")
        records = self.ensure_operator_records(operator_id)
        if not records:
            raise RuntimeError(f"干员「{op['name_zh']}」未解析到可用 PRTS 语音记录")

        pair_id = override_pair_id or str(op.get("preferred_pair_id") or "")
        selected_pair = choose_best_default_pair(records, pair_id)
        if not selected_pair:
            raise RuntimeError(f"干员「{op['name_zh']}」缺少可用参考音频")

        pair_recs = {str(r["lang"]): r for r in records if str(r["pair_id"]) == selected_pair}
        effective_lang = requested_lang
        fallback_reason = ""

        chosen = pair_recs.get(requested_lang)
        if chosen is None or (not chosen.get("remote_url") and not chosen.get("audio_sha256")):
            other = "zh-CN" if requested_lang == "ja" else "ja"
            if other in pair_recs and (pair_recs[other].get("remote_url") or pair_recs[other].get("audio_sha256")):
                chosen = pair_recs[other]
                effective_lang = other
                fallback_reason = f"该条目缺 {requested_lang} 音源，已自动回退为 {other}"
            else:
                raise RuntimeError(f"干员「{op['name_zh']}」条目 {selected_pair} 缺少音频资源")

        if clone_method == "audio_text" and not str(chosen.get("transcript") or "").strip():
            zh_rec = pair_recs.get("zh-CN")
            if (
                effective_lang == "ja"
                and zh_rec is not None
                and str(zh_rec.get("transcript") or "").strip()
                and (zh_rec.get("remote_url") or zh_rec.get("audio_sha256"))
            ):
                chosen = zh_rec
                effective_lang = "zh-CN"
                fallback_reason = "缺日文原文，自动回退为中文音源+原文"
            else:
                clone_method = "audio_only"
                fallback_reason = "该条目缺少台词原文，已自动降级为仅音源模式"

        if download_if_missing:
            chosen = self.ensure_record_audio_cached(str(chosen["record_id"]))

        return {
            "operator_id": operator_id,
            "pair_id": selected_pair,
            "record_id": str(chosen["record_id"]),
            "title": str(chosen["title"]),
            "effective_lang": effective_lang,
            "effective_clone_method": clone_method,
            "fallback_reason": fallback_reason,
            "audio_sha256": str(chosen.get("audio_sha256") or ""),
            "transcript": str(chosen.get("transcript") or ""),
        }

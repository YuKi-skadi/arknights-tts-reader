"""PRTS Wiki story catalog & AVG wikitext parser (clean 2.0 implementation)."""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from backend.config import cache_dir
from backend.db.connection import Database


PRTS_BASE = "https://prts.wiki"
PRTS_NAV_TEMPLATE = "Template:剧情导航"
NARRATION_KEY = "__narration__"
NICKNAME_PLACEHOLDER = "{@nickname}"

_LINK_RE = re.compile(r"\[\[([^|\]]+?)(?:\|([^\]]+?))?\]\]")
_COMMAND_RE = re.compile(r"\[([A-Za-z]+)([^\]]*)\]")
_SPEAKER_RE = re.compile(r"^\s*=\s*[\"']([^\"']+)[\"']")
_SUBTITLE_TEXT_RE = re.compile(r"text\s*=\s*[\"']([^\"']+)[\"']")
_STAR_LABEL_RE = re.compile(r"^\s*\*[^*\r\n]{1,40}\*\s*$")
_NICKNAME_TOKEN = "__ARK_NICKNAME_TOKEN__"


def normalize_speaker_key(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"[\s·•・.。,_、/\\()（）［］【】<>《》'\"“”‘’`~～\-]+", "", text)
    if not text or text in {"旁白", "narration"}:
        return NARRATION_KEY
    return text


def clean_display(value: str) -> str:
    value = re.sub(r"<[^>]*>", "", str(value or ""))
    value = re.sub(r"\{\{[^{}]*\}\}", "", value)
    return unicodedata.normalize("NFKC", value).strip()


def clean_story_text_preserve_nickname(value: str) -> str:
    """Clean PRTS AVG text while keeping {@nickname} configurable."""
    text = str(value or "").replace("\\n", "\n").replace("\\r", "")
    text = re.sub(r"\{@nickname\}", _NICKNAME_TOKEN, text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"\{@[^}]+\}", "", text)
    text = unicodedata.normalize("NFC", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not _STAR_LABEL_RE.fullmatch(line)]
    cleaned = "\n".join(lines).strip()
    return cleaned.replace(_NICKNAME_TOKEN, NICKNAME_PLACEHOLDER)


def render_spoken_text(raw_text: str, doctor_nickname: str = "博士") -> str:
    nick = str(doctor_nickname or "博士").strip() or "博士"
    return str(raw_text or "").replace(NICKNAME_PLACEHOLDER, nick)


def make_match_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = re.sub(r"<[^>]*>", "", normalized)
    normalized = normalized.replace("\u200b", "").replace("\ufeff", "")
    normalized = re.sub(r"\s+", "", normalized).strip()
    stripped = "".join(ch for ch in normalized if not unicodedata.category(ch).startswith("P"))
    return stripped or normalized


def make_match_template(raw_text: str) -> str:
    protected = str(raw_text or "").replace(NICKNAME_PLACEHOLDER, _NICKNAME_TOKEN)
    return make_match_text(protected).replace(_NICKNAME_TOKEN, NICKNAME_PLACEHOLDER)


def render_match_text(match_template: str, doctor_nickname: str = "博士") -> str:
    return make_match_text(render_spoken_text(match_template, doctor_nickname))


@dataclass(frozen=True)
class ParsedChapterMeta:
    collection_id: str
    event_code: str
    event_title: str
    category: str
    chapter_id: str
    story_code: str
    story_name: str
    phase_tag: str
    prts_page: str
    sort_order: int


@dataclass(frozen=True)
class ParsedDialogueLine:
    seq: int
    line_type: str
    speaker_raw: str
    speaker_key: str
    raw_text: str
    match_template: str
    should_speak: bool = True
    is_decision_point: bool = False


def _cells(block: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line.startswith("!"):
            continue
        cell = line[1:].strip()
        attrs, value = cell.split("|", 1) if "|" in cell else ("", cell)
        result.append((attrs.strip(), clean_display(value)))
    return result


def _event_name(cells: list[tuple[str, str]], category: str) -> str:
    if not cells:
        return "未分类剧情"
    values = [value for _attrs, value in cells if value]
    if not values:
        return "未分类剧情"
    if category == "maintheme":
        return values[0]
    if "rowspan" in cells[0][0] and len(values) > 1:
        return values[1] if values[1] not in {"支线", "剧情"} else f"{values[0]} {values[1]}"
    if len(values) > 1 and values[1] in {"支线", "剧情"}:
        return values[0]
    return values[0]


def parse_navigation(raw: str) -> list[ParsedChapterMeta]:
    """Parse PRTS Template:剧情导航 into ordered collections and chapters."""
    chapters: list[ParsedChapterMeta] = []
    order = 0
    active_table: str | None = None
    for block in raw.split("|-"):
        if "主线剧情一览" in block:
            active_table = "maintheme"
        elif "活动剧情一览" in block:
            active_table = "activity"
        if active_table is None:
            continue

        links = [(target.strip(), (label or target).strip()) for target, label in _LINK_RE.findall(block)]
        links = [item for item in links if item[0] not in {"剧情一览", "Template:剧情导航"}]
        if not links:
            if "|}" in block:
                active_table = None
            continue

        cell_data = _cells(block)
        values = {value for _attrs, value in cell_data}
        if active_table == "maintheme":
            category = "storyset" if "剧情" in values else "maintheme"
        else:
            category = "storyset" if "剧情" in values else "sidestory"

        title = _event_name(cell_data, category)
        event_hash = hashlib.sha1(f"{category}|{title}|{links[0][0]}".encode("utf-8")).hexdigest()[:12]
        collection_id = f"prts:{category}:{event_hash}"
        for idx, (target, label) in enumerate(links):
            phase = target.rsplit("/", 1)[-1] if "/" in target else ""
            ch_hash = hashlib.sha1(target.encode("utf-8")).hexdigest()[:12]
            chapter_id = f"prts:ch:{ch_hash}"
            chapters.append(
                ParsedChapterMeta(
                    collection_id=collection_id,
                    event_code=event_hash,
                    event_title=title,
                    category=category,
                    chapter_id=chapter_id,
                    story_code=label,
                    story_name=label,
                    phase_tag=phase if phase != target else "",
                    prts_page=target,
                    sort_order=order,
                )
            )
            order += 1
        if "|}" in block:
            active_table = None
    return chapters


def parse_story_wikitext(raw: str) -> list[ParsedDialogueLine]:
    """Parse PRTS AVG command wikitext into cleaned dialogue and narration lines."""
    marker = "|文本数据="
    start = raw.find(marker)
    body = raw[start + len(marker):] if start >= 0 else raw
    end = body.find("}} {{剧情导航")
    if end < 0:
        end = body.rfind("}}")
    if end >= 0:
        body = body[:end]
    body = re.sub(r"\[HEADER\b[^\]]*\][^\r\n]*", "", body, flags=re.IGNORECASE)

    lines: list[ParsedDialogueLine] = []
    cursor = 0
    active_speaker = ""
    active_dialogue = False

    def push_line(text: str, line_type: str, speaker: str) -> None:
        cleaned = clean_story_text_preserve_nickname(text)
        if not cleaned or cleaned.startswith("{{"):
            return
        spk = speaker.strip() if line_type == "dialogue" else ""
        lines.append(
            ParsedDialogueLine(
                seq=len(lines),
                line_type=line_type,
                speaker_raw=spk,
                speaker_key=normalize_speaker_key(spk),
                raw_text=cleaned,
                match_template=make_match_template(cleaned),
                should_speak=True,
            )
        )

    for match in _COMMAND_RE.finditer(body):
        segment_text = body[cursor:match.start()]
        if segment_text.strip():
            ltype = "dialogue" if active_dialogue and active_speaker else "narration"
            push_line(segment_text, ltype, active_speaker)

        command = match.group(1).lower()
        attributes = match.group(2)
        if command == "name":
            spk_match = _SPEAKER_RE.search(attributes)
            active_speaker = clean_display(spk_match.group(1)) if spk_match else ""
            active_dialogue = bool(active_speaker)
        elif command in {"multiline"}:
            name_m = re.search(r'name\s*=\s*["\']([^"\']+)["\']', attributes)
            if name_m:
                active_speaker = clean_display(name_m.group(1))
                active_dialogue = bool(active_speaker)
        elif command in {"subtitle", "sticker"}:
            sub_m = _SUBTITLE_TEXT_RE.search(attributes)
            if sub_m:
                push_line(sub_m.group(1), "subtitle", "")
            active_dialogue = False
        elif command == "decision":
            # Mark the immediately preceding spoken line so Auto-Advance pauses for player choice
            if lines:
                prev = lines[-1]
                lines[-1] = ParsedDialogueLine(
                    seq=prev.seq,
                    line_type=prev.line_type,
                    speaker_raw=prev.speaker_raw,
                    speaker_key=prev.speaker_key,
                    raw_text=prev.raw_text,
                    match_template=prev.match_template,
                    should_speak=prev.should_speak,
                    is_decision_point=True,
                )
            active_dialogue = False
        else:
            active_dialogue = False
        cursor = match.end()

    tail = body[cursor:]
    if tail.strip():
        ltype = "dialogue" if active_dialogue and active_speaker else "narration"
        push_line(tail, ltype, active_speaker)

    return lines


class PRTSStoryService:
    """Fetches PRTS story catalogs & chapters into SQLite."""

    def __init__(self, db: Database, http_cache_dir: Path | None = None, timeout: float = 30.0) -> None:
        self.db = db
        self.timeout = timeout
        self.http_cache_dir = (http_cache_dir or (cache_dir() / "prts_http")).resolve()
        self.http_cache_dir.mkdir(parents=True, exist_ok=True)

    def _fetch_raw(self, page: str, refresh: bool = False) -> str:
        cache_key = hashlib.sha1(page.encode("utf-8")).hexdigest() + ".txt"
        cached = self.http_cache_dir / cache_key
        if cached.is_file() and not refresh:
            return cached.read_text(encoding="utf-8")
        url = f"{PRTS_BASE}/w/{quote(page, safe='')}?action=raw"
        req = Request(url, headers={"User-Agent": "ArknightsTTSReader/2.0"})
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError(f"无法从 PRTS 获取页面「{page}」：{exc}") from exc
        try:
            cached.write_text(text, encoding="utf-8")
        except OSError:
            pass
        return text

    def sync_catalog(self, refresh: bool = True) -> dict[str, int]:
        raw = self._fetch_raw(PRTS_NAV_TEMPLATE, refresh=refresh)
        chapters = parse_navigation(raw)
        now = int(time.time())

        grouped: dict[str, list[ParsedChapterMeta]] = {}
        order_index: dict[str, int] = {}
        for ch in chapters:
            if ch.collection_id not in grouped:
                grouped[ch.collection_id] = []
                order_index[ch.collection_id] = len(order_index)
            grouped[ch.collection_id].append(ch)

        with self.db.transaction() as conn:
            for col_id, col_chapters in grouped.items():
                first = col_chapters[0]
                conn.execute(
                    """
                    INSERT INTO story_collections(collection_id, source_type, category, event_code, title, chapter_count, sort_order, updated_at)
                    VALUES (?, 'prts', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(collection_id) DO UPDATE SET
                        category = excluded.category,
                        title = excluded.title,
                        chapter_count = excluded.chapter_count,
                        sort_order = excluded.sort_order,
                        updated_at = excluded.updated_at
                    """,
                    (col_id, first.category, first.event_code, first.event_title, len(col_chapters), order_index[col_id], now),
                )
                for idx, ch in enumerate(col_chapters):
                    conn.execute(
                        """
                        INSERT INTO story_chapters(chapter_id, collection_id, story_code, story_name, phase_tag, prts_page, sort_order)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(chapter_id) DO UPDATE SET
                            story_code = excluded.story_code,
                            story_name = excluded.story_name,
                            phase_tag = excluded.phase_tag,
                            prts_page = excluded.prts_page,
                            sort_order = excluded.sort_order
                        """,
                        (ch.chapter_id, ch.collection_id, ch.story_code, ch.story_name, ch.phase_tag, ch.prts_page, idx),
                    )
            self._recompute_all_collection_stats(conn)

        return {"collections": len(grouped), "chapters": len(chapters)}

    def download_chapter(
        self,
        chapter_id: str,
        *,
        refresh: bool = False,
        progress: Callable[[str], None] | None = None,
    ) -> int:
        chapter = self.db.query_one("SELECT * FROM story_chapters WHERE chapter_id = ?", (chapter_id,))
        if chapter is None:
            raise KeyError(f"找不到章节：{chapter_id}")
        page = str(chapter["prts_page"] or "")
        if not page:
            raise ValueError(f"章节 {chapter_id} 缺少 PRTS 页面地址")
        if progress:
            progress(f"下载 {chapter['story_name']}")
        raw = self._fetch_raw(page, refresh=refresh)
        parsed = parse_story_wikitext(raw)
        content_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = int(time.time())

        with self.db.transaction() as conn:
            conn.execute("DELETE FROM dialogue_lines WHERE chapter_id = ?", (chapter_id,))
            conn.executemany(
                """
                INSERT INTO dialogue_lines(line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak, is_decision_point)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"{chapter_id}#{line.seq}",
                        chapter_id,
                        line.seq,
                        line.line_type,
                        line.speaker_raw,
                        line.speaker_key,
                        line.raw_text,
                        line.match_template,
                        1 if line.should_speak else 0,
                        1 if line.is_decision_point else 0,
                    )
                    for line in parsed
                ],
            )
            conn.execute(
                """
                UPDATE story_chapters
                SET is_downloaded = 1, speakable_count = ?, content_sha256 = ?, raw_wikitext = ?, downloaded_at = ?
                WHERE chapter_id = ?
                """,
                (len(parsed), content_sha, raw, now, chapter_id),
            )
            self._recompute_collection_stats(conn, str(chapter["collection_id"]))
        return len(parsed)

    @staticmethod
    def _recompute_collection_stats(conn: Any, collection_id: str) -> None:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total_ch,
                   SUM(CASE WHEN is_downloaded = 1 THEN 1 ELSE 0 END) AS dl_ch,
                   COALESCE(SUM(speakable_count), 0) AS total_lines
            FROM story_chapters
            WHERE collection_id = ?
            """,
            (collection_id,),
        ).fetchone()
        if row is not None:
            conn.execute(
                """
                UPDATE story_collections
                SET chapter_count = ?, downloaded_count = ?, total_lines = ?, updated_at = ?
                WHERE collection_id = ?
                """,
                (int(row["total_ch"] or 0), int(row["dl_ch"] or 0), int(row["total_lines"] or 0), int(time.time()), collection_id),
            )

    @classmethod
    def _recompute_all_collection_stats(cls, conn: Any) -> None:
        rows = conn.execute("SELECT collection_id FROM story_collections").fetchall()
        for row in rows:
            cls._recompute_collection_stats(conn, str(row["collection_id"]))

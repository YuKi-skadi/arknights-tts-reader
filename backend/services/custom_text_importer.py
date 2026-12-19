"""Custom text (.txt/.md/.log) importer with speaker parsing and auto-deduplicated titles."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from pathlib import Path
from typing import Any

from backend.db.connection import Database
from backend.services.prts_story_crawler import (
    NARRATION_KEY,
    clean_story_text_preserve_nickname,
    make_match_template,
    normalize_speaker_key,
)


ALLOWED_EXTENSIONS = {".txt", ".md", ".log"}
_SPEAKER_PREFIX_RE = re.compile(r"^([^\s:：\[\]【】]{1,18})[:：]\s*(.+)$")


def parse_custom_text_lines(content: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for raw_line in content.splitlines():
        text = raw_line.strip()
        if not text:
            continue
        # Strip markdown headings/list markers lightly
        text = re.sub(r"^[#>*\-]+\s+", "", text).strip()
        if not text:
            continue
        speaker = ""
        line_type = "narration"
        m = _SPEAKER_PREFIX_RE.match(text)
        if m:
            candidate_spk = m.group(1).strip()
            candidate_body = m.group(2).strip()
            if candidate_body and not candidate_spk.startswith("http"):
                speaker = candidate_spk
                text = candidate_body
                line_type = "dialogue"
        cleaned = clean_story_text_preserve_nickname(text)
        if not cleaned:
            continue
        lines.append(
            {
                "seq": len(lines),
                "line_type": line_type,
                "speaker_raw": speaker,
                "speaker_key": normalize_speaker_key(speaker) if speaker else NARRATION_KEY,
                "raw_text": cleaned,
                "match_template": make_match_template(cleaned),
            }
        )
    return lines


class CustomTextImporter:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _unique_title(self, base_title: str) -> str:
        existing = {
            str(r["title"])
            for r in self.db.query_all("SELECT title FROM story_collections WHERE source_type = 'custom'")
        }
        if base_title not in existing:
            return base_title
        idx = 1
        while f"{base_title}（{idx}）" in existing:
            idx += 1
        return f"{base_title}（{idx}）"

    def import_text(self, filename: str, content: str) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        if ext and ext not in ALLOWED_EXTENSIONS:
            raise ValueError(f"不支持的文本格式：{ext}（仅支持 .txt / .md / .log）")
        base_name = Path(filename).stem.strip() or "未命名文本"
        title = self._unique_title(base_name)
        parsed = parse_custom_text_lines(content)
        if not parsed:
            raise ValueError("文本文件中未找到可朗读的有效内容")

        now = int(time.time())
        col_id = f"custom:{uuid.uuid4().hex[:12]}"
        ch_id = f"{col_id}:ch0"
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO story_collections(collection_id, source_type, category, event_code, title, chapter_count, downloaded_count, total_lines, sort_order, updated_at)
                VALUES (?, 'custom', 'custom', ?, ?, 1, 1, ?, 0, ?)
                """,
                (col_id, col_id, title, len(parsed), now),
            )
            conn.execute(
                """
                INSERT INTO story_chapters(chapter_id, collection_id, story_code, story_name, phase_tag, prts_page, sort_order, is_downloaded, speakable_count, content_sha256, downloaded_at)
                VALUES (?, ?, 'TXT', ?, '', '', 0, 1, ?, ?, ?)
                """,
                (ch_id, col_id, title, len(parsed), sha, now),
            )
            conn.executemany(
                """
                INSERT INTO dialogue_lines(line_uid, chapter_id, seq, line_type, speaker_raw, speaker_key, raw_text, match_template, should_speak)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                [
                    (
                        f"{ch_id}#{line['seq']}",
                        ch_id,
                        line["seq"],
                        line["line_type"],
                        line["speaker_raw"],
                        line["speaker_key"],
                        line["raw_text"],
                        line["match_template"],
                    )
                    for line in parsed
                ],
            )
        return {
            "collection_id": col_id,
            "chapter_id": ch_id,
            "title": title,
            "line_count": len(parsed),
        }

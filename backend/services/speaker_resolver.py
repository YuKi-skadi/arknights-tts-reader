"""Conservative speaker-to-operator identity resolver backed by SQLite."""

from __future__ import annotations

import json
from typing import Any

from backend.db.connection import Database
from backend.services.prts_operator_sync import normalize_name
from backend.services.prts_story_crawler import NARRATION_KEY


class SpeakerResolver:
    """Resolves story speaker names against global user aliases and PRTS operators."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _build_operator_index(self) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
        by_key: dict[str, list[dict[str, Any]]] = {}
        by_id: dict[str, dict[str, Any]] = {}
        for op in self.db.query_all("SELECT * FROM operators"):
            op_id = str(op["operator_id"])
            by_id[op_id] = op
            names = [op.get("name_zh", ""), op.get("name_ja", ""), op.get("name_en", "")]
            try:
                names.extend(json.loads(str(op.get("real_names_json") or "[]")))
            except ValueError:
                pass
            seen_local: set[str] = set()
            for candidate in names:
                key = normalize_name(candidate)
                if key and key not in seen_local:
                    seen_local.add(key)
                    by_key.setdefault(key, []).append(op)
        return by_key, by_id

    def resolve_speakers_for_chapters(self, chapter_ids: list[str]) -> list[dict[str, Any]]:
        if not chapter_ids:
            return []
        placeholders = ",".join("?" for _ in chapter_ids)
        rows = self.db.query_all(
            f"""
            SELECT speaker_key,
                   MAX(CASE WHEN speaker_raw <> '' THEN speaker_raw ELSE '旁白' END) AS speaker_label,
                   COUNT(*) AS line_count,
                   COALESCE(
                       NULLIF(MAX(CASE WHEN LENGTH(raw_text) BETWEEN 8 AND 48 THEN raw_text ELSE '' END), ''),
                       MAX(raw_text)
                   ) AS sample_text
            FROM dialogue_lines
            WHERE chapter_id IN ({placeholders}) AND should_speak = 1
            GROUP BY speaker_key
            ORDER BY line_count DESC, speaker_label ASC
            """,
            tuple(chapter_ids),
        )
        aliases = {
            str(r["speaker_key"]): r
            for r in self.db.query_all("SELECT * FROM global_speaker_aliases")
        }
        op_by_key, _op_by_id = self._build_operator_index()

        resolved: list[dict[str, Any]] = []
        for row in rows:
            skey = str(row["speaker_key"])
            slabel = "旁白" if skey == NARRATION_KEY else str(row["speaker_label"] or skey)
            base = {
                "speaker_key": skey,
                "speaker_label": slabel,
                "line_count": int(row["line_count"] or 0),
                "sample_text": str(row["sample_text"] or "")[:120],
            }
            if skey == NARRATION_KEY:
                resolved.append(
                    {
                        **base,
                        "match_source": "narrator",
                        "target_kind": "narrator_default",
                        "target_id": "",
                        "requested_lang": "zh-CN",
                        "clone_method": "audio_only",
                        "candidates": [],
                    }
                )
                continue

            if skey in aliases:
                alias = aliases[skey]
                resolved.append(
                    {
                        **base,
                        "match_source": "global_alias",
                        "target_kind": str(alias["target_kind"]),
                        "target_id": str(alias["target_id"]),
                        "requested_lang": str(alias["preferred_lang"] or "ja"),
                        "clone_method": str(alias["clone_method"] or "audio_only"),
                        "candidates": [],
                    }
                )
                continue

            matches = op_by_key.get(skey, [])
            if len(matches) == 1:
                op = matches[0]
                resolved.append(
                    {
                        **base,
                        "match_source": "auto_exact",
                        "target_kind": "operator",
                        "target_id": str(op["operator_id"]),
                        "requested_lang": "ja",
                        "clone_method": "audio_only",
                        "candidates": [str(op["operator_id"])],
                    }
                )
            elif len(matches) > 1:
                resolved.append(
                    {
                        **base,
                        "match_source": "ambiguous",
                        "target_kind": "",
                        "target_id": "",
                        "requested_lang": "ja",
                        "clone_method": "audio_only",
                        "candidates": [str(m["operator_id"]) for m in matches],
                    }
                )
            else:
                resolved.append(
                    {
                        **base,
                        "match_source": "unassigned",
                        "target_kind": "",
                        "target_id": "",
                        "requested_lang": "ja",
                        "clone_method": "audio_only",
                        "candidates": [],
                    }
                )
        return resolved

"""Cast Studio service: project lifecycle, bindings, templates, and preparation."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from backend.db.connection import Database
from backend.services.cas_asset_store import CasAssetStore
from backend.services.prts_operator_sync import VoiceBankService
from backend.services.speaker_resolver import SpeakerResolver


class CastStudioService:
    def __init__(
        self,
        db: Database,
        cas: CasAssetStore,
        voice_bank: VoiceBankService,
        resolver: SpeakerResolver,
    ) -> None:
        self.db = db
        self.cas = cas
        self.voice_bank = voice_bank
        self.resolver = resolver

    def list_projects(self, collection_id: str | None = None) -> list[dict[str, Any]]:
        if collection_id:
            rows = self.db.query_all(
                "SELECT * FROM cast_projects WHERE collection_id = ? ORDER BY updated_at DESC",
                (collection_id,),
            )
        else:
            rows = self.db.query_all("SELECT * FROM cast_projects ORDER BY updated_at DESC")
        return [self._hydrate_project_summary(r) for r in rows]

    def _hydrate_project_summary(self, row: dict[str, Any]) -> dict[str, Any]:
        col = self.db.query_one(
            "SELECT title, category FROM story_collections WHERE collection_id = ?",
            (row["collection_id"],),
        ) or {}
        stats = self.db.query_one(
            """
            SELECT COUNT(*) AS total_speakers,
                   SUM(CASE WHEN target_id <> '' OR target_kind = 'narrator_default' THEN 1 ELSE 0 END) AS assigned_speakers,
                   COALESCE(SUM(line_count), 0) AS total_lines
            FROM cast_bindings WHERE project_id = ?
            """,
            (row["project_id"],),
        ) or {}
        return {
            **row,
            "chapter_ids": json.loads(str(row.get("chapter_ids_json") or "[]")),
            "engine_options": json.loads(str(row.get("engine_options_json") or "{}")),
            "collection_title": col.get("title", ""),
            "collection_category": col.get("category", ""),
            "total_speakers": int(stats.get("total_speakers") or 0),
            "assigned_speakers": int(stats.get("assigned_speakers") or 0),
            "total_lines": int(stats.get("total_lines") or 0),
        }

    def create_or_open_project(
        self,
        collection_id: str,
        chapter_ids: list[str] | None = None,
        name: str | None = None,
        engine_id: str = "qwen3-tts-0.6b",
    ) -> dict[str, Any]:
        col = self.db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if col is None:
            raise KeyError(f"找不到剧目：{collection_id}")

        if not chapter_ids:
            ch_rows = self.db.query_all(
                "SELECT chapter_id FROM story_chapters WHERE collection_id = ? AND is_downloaded = 1 ORDER BY sort_order ASC",
                (collection_id,),
            )
            chapter_ids = [str(r["chapter_id"]) for r in ch_rows]
        if not chapter_ids:
            raise ValueError("该剧目尚无已下载的章节，请先在剧目书架中下载剧情。")

        project_id = f"cast-{uuid.uuid4().hex[:10]}"
        title = (name or "").strip() or f"{col['title']} · 沉浸配音"
        now = int(time.time())
        resolved = self.resolver.resolve_speakers_for_chapters(chapter_ids)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO cast_projects(
                    project_id, collection_id, name, chapter_ids_json, engine_id,
                    engine_options_json, default_lang, default_clone_method,
                    narrator_target_kind, narrator_target_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, '{}', 'ja', 'audio_only', 'preset_voice', 'zh-CN-YunjianNeural', ?)
                """,
                (project_id, collection_id, title, json.dumps(chapter_ids, ensure_ascii=False), engine_id, now),
            )
            conn.executemany(
                """
                INSERT INTO cast_bindings(
                    project_id, speaker_key, speaker_label, line_count, sample_text,
                    match_source, target_kind, target_id, requested_lang, clone_method
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        project_id,
                        item["speaker_key"],
                        item["speaker_label"],
                        item["line_count"],
                        item["sample_text"],
                        item["match_source"],
                        item["target_kind"],
                        item["target_id"],
                        item["requested_lang"],
                        item["clone_method"],
                    )
                    for item in resolved
                ],
            )
        return self.get_project_detail(project_id)

    def get_project_detail(self, project_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM cast_projects WHERE project_id = ?", (project_id,))
        if row is None:
            raise KeyError(f"找不到配音工程：{project_id}")
        summary = self._hydrate_project_summary(row)
        bindings = self.db.query_all(
            "SELECT * FROM cast_bindings WHERE project_id = ? ORDER BY line_count DESC, speaker_label ASC",
            (project_id,),
        )
        # Enrich target display names
        ops = {str(r["operator_id"]): str(r["name_zh"]) for r in self.db.query_all("SELECT operator_id, name_zh FROM operators")}
        customs = {str(r["voice_id"]): str(r["display_name"]) for r in self.db.query_all("SELECT voice_id, display_name FROM custom_voices")}
        enriched_bindings = []
        for b in bindings:
            tk = str(b.get("target_kind") or "")
            tid = str(b.get("target_id") or "")
            if tk == "operator":
                target_name = ops.get(tid, tid)
            elif tk == "custom_voice":
                target_name = customs.get(tid, tid)
            elif tk == "narrator_default":
                target_name = "默认旁白声线"
            else:
                target_name = ""
            enriched_bindings.append({**b, "target_name": target_name})
        summary["bindings"] = enriched_bindings
        return summary

    def update_project(self, project_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        existing = self.db.query_one("SELECT * FROM cast_projects WHERE project_id = ?", (project_id,))
        if existing is None:
            raise KeyError(f"找不到配音工程：{project_id}")

        fields: list[str] = []
        values: list[Any] = []
        for col_name, key in (
            ("name", "name"),
            ("engine_id", "engine_id"),
            ("default_lang", "default_lang"),
            ("default_clone_method", "default_clone_method"),
            ("narrator_target_kind", "narrator_target_kind"),
            ("narrator_target_id", "narrator_target_id"),
        ):
            if key in updates and updates[key] is not None:
                fields.append(f"{col_name} = ?")
                values.append(str(updates[key]))
        if "engine_options" in updates and updates["engine_options"] is not None:
            fields.append("engine_options_json = ?")
            values.append(json.dumps(updates["engine_options"], ensure_ascii=False))

        new_chapters = updates.get("chapter_ids")
        if new_chapters is not None:
            fields.append("chapter_ids_json = ?")
            values.append(json.dumps(list(new_chapters), ensure_ascii=False))

        fields.append("updated_at = ?")
        values.append(int(time.time()))
        values.append(project_id)

        with self.db.transaction() as conn:
            conn.execute(f"UPDATE cast_projects SET {', '.join(fields)} WHERE project_id = ?", tuple(values))

        if new_chapters is not None:
            self._sync_project_speakers(project_id, list(new_chapters))
        return self.get_project_detail(project_id)

    def _sync_project_speakers(self, project_id: str, chapter_ids: list[str]) -> None:
        fresh = self.resolver.resolve_speakers_for_chapters(chapter_ids)
        old_rows = {
            str(r["speaker_key"]): r
            for r in self.db.query_all("SELECT * FROM cast_bindings WHERE project_id = ?", (project_id,))
        }
        keep_keys = {item["speaker_key"] for item in fresh}
        with self.db.transaction() as conn:
            for key in set(old_rows) - keep_keys:
                conn.execute("DELETE FROM cast_bindings WHERE project_id = ? AND speaker_key = ?", (project_id, key))
            for item in fresh:
                skey = item["speaker_key"]
                if skey in old_rows:
                    conn.execute(
                        "UPDATE cast_bindings SET line_count = ?, sample_text = ?, speaker_label = ? WHERE project_id = ? AND speaker_key = ?",
                        (item["line_count"], item["sample_text"], item["speaker_label"], project_id, skey),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO cast_bindings(
                            project_id, speaker_key, speaker_label, line_count, sample_text,
                            match_source, target_kind, target_id, requested_lang, clone_method
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            project_id,
                            skey,
                            item["speaker_label"],
                            item["line_count"],
                            item["sample_text"],
                            item["match_source"],
                            item["target_kind"],
                            item["target_id"],
                            item["requested_lang"],
                            item["clone_method"],
                        ),
                    )

    def batch_update_bindings(self, project_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        now = int(time.time())
        with self.db.transaction() as conn:
            for item in items:
                skey = str(item["speaker_key"])
                row = conn.execute(
                    "SELECT * FROM cast_bindings WHERE project_id = ? AND speaker_key = ?",
                    (project_id, skey),
                ).fetchone()
                if row is None:
                    continue
                target_kind = str(item.get("target_kind", row["target_kind"]))
                target_id = str(item.get("target_id", row["target_id"]))
                override_pair_id = str(item.get("override_pair_id", row["override_pair_id"]))
                requested_lang = str(item.get("requested_lang", row["requested_lang"]))
                clone_method = str(item.get("clone_method", row["clone_method"]))
                match_source = "manual" if ("target_kind" in item or "target_id" in item) else str(row["match_source"])
                conn.execute(
                    """
                    UPDATE cast_bindings
                    SET match_source = ?, target_kind = ?, target_id = ?, override_pair_id = ?,
                        requested_lang = ?, clone_method = ?, resolved_audio_sha256 = NULL,
                        effective_lang = '', fallback_reason = ''
                    WHERE project_id = ? AND speaker_key = ?
                    """,
                    (match_source, target_kind, target_id, override_pair_id, requested_lang, clone_method, project_id, skey),
                )
                if item.get("save_to_global_alias") and target_kind in {"operator", "custom_voice"} and target_id:
                    conn.execute(
                        """
                        INSERT INTO global_speaker_aliases(speaker_key, speaker_label, target_kind, target_id, preferred_lang, clone_method, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(speaker_key) DO UPDATE SET
                            target_kind = excluded.target_kind,
                            target_id = excluded.target_id,
                            preferred_lang = excluded.preferred_lang,
                            clone_method = excluded.clone_method,
                            updated_at = excluded.updated_at
                        """,
                        (skey, str(row["speaker_label"]), target_kind, target_id, requested_lang, clone_method, now),
                    )
            conn.execute("UPDATE cast_projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
        return self.get_project_detail(project_id)

    def resolve_binding_audio(self, binding: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
        """Resolve a single cast binding to a concrete local audio_sha256 + transcript."""
        tk = str(binding.get("target_kind") or "")
        tid = str(binding.get("target_id") or "")
        if tk == "narrator_default" or not tk:
            tk = str(project.get("narrator_target_kind") or "")
            tid = str(project.get("narrator_target_id") or "")

        if tk == "operator" and tid:
            return self.voice_bank.resolve_operator_clone_material(
                operator_id=tid,
                requested_lang=str(binding.get("requested_lang") or project.get("default_lang") or "ja"),
                clone_method=str(binding.get("clone_method") or project.get("default_clone_method") or "audio_only"),
                override_pair_id=str(binding.get("override_pair_id") or ""),
                download_if_missing=True,
            )
        if tk == "custom_voice" and tid:
            cv = self.db.query_one("SELECT * FROM custom_voices WHERE voice_id = ?", (tid,))
            if cv is None:
                raise RuntimeError(f"找不到自定义音色样本：{tid}")
            transcript = str(cv.get("transcript") or "")
            req_method = str(binding.get("clone_method") or "audio_only")
            eff_method = req_method
            reason = ""
            if req_method == "audio_text" and not transcript.strip():
                eff_method = "audio_only"
                reason = "自定义样本未填原文，已自动降级为仅音源模式"
            return {
                "effective_lang": str(cv.get("lang") or "zh-CN"),
                "effective_clone_method": eff_method,
                "fallback_reason": reason,
                "audio_sha256": str(cv["audio_sha256"]),
                "transcript": transcript,
            }
        raise RuntimeError(f"角色「{binding.get('speaker_label', binding.get('speaker_key'))}」尚未绑定有效音源（请在配音台指定干员或自定义样本）")

    def prepare_project_materials(self, project_id: str) -> dict[str, Any]:
        """Ensure every speaker binding has cached reference audio and locked fallback metadata."""
        project = self.get_project_detail(project_id)
        errors: list[str] = []
        resolved_map: dict[str, dict[str, Any]] = {}
        for binding in project["bindings"]:
            skey = str(binding["speaker_key"])
            try:
                res = self.resolve_binding_audio(binding, project)
                resolved_map[skey] = res
                self.db.execute(
                    """
                    UPDATE cast_bindings
                    SET effective_lang = ?, clone_method = ?, fallback_reason = ?,
                        resolved_audio_sha256 = ?, resolved_transcript = ?
                    WHERE project_id = ? AND speaker_key = ?
                    """,
                    (
                        res["effective_lang"],
                        res["effective_clone_method"],
                        res["fallback_reason"],
                        res["audio_sha256"],
                        res["transcript"],
                        project_id,
                        skey,
                    ),
                )
            except Exception as exc:
                errors.append(f"{binding['speaker_label']}：{exc}")
        if errors:
            raise RuntimeError("；".join(errors[:5]))
        return self.get_project_detail(project_id)

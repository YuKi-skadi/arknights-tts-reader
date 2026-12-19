"""Story Theater service: chapter catalog, timeline compilation, smart voice merge, and preloading."""

from __future__ import annotations

from typing import Any, Callable

from backend.db.connection import Database
from backend.services.avg_compiler import compile_chapter_timeline, compile_from_dialogue_rows
from backend.services.cas_asset_store import CasAssetStore
from backend.services.prts_asset_resolver import PrtsAssetResolver
from backend.services.prts_story_crawler import PRTSStoryService


class TheaterService:
    """Provides Story Theater timelines, smart voice bindings, and media preloading."""

    def __init__(
        self,
        db: Database,
        cas: CasAssetStore,
        stories: PRTSStoryService,
        resolver: PrtsAssetResolver,
    ) -> None:
        self.db = db
        self.cas = cas
        self.stories = stories
        self.resolver = resolver

    def get_catalog(self, *, voiced_only: bool = True, downloaded_only: bool = False) -> dict[str, Any]:
        """Return collections with ordered chapters and per-chapter voice packs for Theater / Cast Studio."""
        collections = self.db.query_all(
            """
            SELECT collection_id, source_type, category, title, chapter_count, downloaded_count, total_lines, sort_order, updated_at
            FROM story_collections
            ORDER BY CASE source_type WHEN 'custom' THEN 0 ELSE 1 END, sort_order ASC, updated_at DESC
            """
        )
        chapters_all = self.db.query_all(
            """
            SELECT chapter_id, collection_id, story_code, story_name, phase_tag, prts_page,
                   sort_order, is_downloaded, speakable_count,
                   CASE WHEN raw_wikitext IS NOT NULL AND raw_wikitext != '' THEN 1 ELSE 0 END AS has_wikitext
            FROM story_chapters
            ORDER BY sort_order ASC
            """
        )
        packs_all = self.db.query_all(
            """
            SELECT pack_id, collection_id, title, mode, engine_id, voice_summary,
                   completed_lines, total_lines, status, updated_at
            FROM voice_packs
            WHERE completed_lines > 0
            ORDER BY CASE mode WHEN 'immersive' THEN 0 ELSE 1 END, updated_at DESC
            """
        )
        chapter_pack_rows = self.db.query_all(
            """
            SELECT vpl.chapter_id, vp.pack_id, vp.collection_id, vp.title, vp.mode, vp.engine_id,
                   vp.voice_summary, vp.completed_lines, vp.total_lines, vp.status, vp.updated_at,
                   COUNT(vpl.line_uid) AS chapter_completed_lines
            FROM voice_pack_lines vpl
            JOIN voice_packs vp ON vp.pack_id = vpl.pack_id
            WHERE vpl.status = 'completed' AND vpl.audio_sha256 IS NOT NULL
            GROUP BY vpl.chapter_id, vp.pack_id
            ORDER BY CASE vp.mode WHEN 'immersive' THEN 0 ELSE 1 END,
                     COUNT(vpl.line_uid) DESC,
                     vp.updated_at DESC
            """
        )

        packs_by_ch: dict[str, list[dict[str, Any]]] = {}
        for row in chapter_pack_rows:
            ch_id = str(row["chapter_id"])
            entry = {k: v for k, v in row.items() if k != "chapter_id"}
            packs_by_ch.setdefault(ch_id, []).append(entry)

        ch_by_col: dict[str, list[dict[str, Any]]] = {}
        voiced_count_by_col: dict[str, int] = {}
        for ch in chapters_all:
            cid = str(ch["collection_id"])
            ch_id = str(ch["chapter_id"])
            ch_packs = packs_by_ch.get(ch_id, [])
            pack_count = len(ch_packs)
            if pack_count > 0:
                voiced_count_by_col[cid] = voiced_count_by_col.get(cid, 0) + 1
            if downloaded_only and int(ch.get("is_downloaded") or 0) != 1:
                continue
            if voiced_only and pack_count == 0:
                continue
            ch_by_col.setdefault(cid, []).append(
                {
                    **ch,
                    "voice_pack_count": pack_count,
                    "voice_packs": ch_packs,
                }
            )

        packs_by_col: dict[str, list[dict[str, Any]]] = {}
        for p in packs_all:
            packs_by_col.setdefault(str(p["collection_id"]), []).append(p)

        items = []
        for col in collections:
            cid = str(col["collection_id"])
            col_chapters = ch_by_col.get(cid, [])
            if (voiced_only or downloaded_only) and not col_chapters:
                continue
            items.append(
                {
                    **col,
                    "voiced_chapter_count": voiced_count_by_col.get(cid, 0),
                    "chapters": col_chapters,
                    "voice_packs": packs_by_col.get(cid, []),
                }
            )
        return {"items": items}

    def _chapter_voice_candidates(self, collection_id: str, chapter_id: str) -> list[dict[str, Any]]:
        return self.db.query_all(
            """
            SELECT vp.pack_id, vp.collection_id, vp.title, vp.mode, vp.engine_id, vp.voice_summary,
                   vp.completed_lines, vp.total_lines, vp.status, vp.updated_at,
                   COUNT(vpl.line_uid) AS chapter_completed_lines
            FROM voice_packs vp
            JOIN voice_pack_lines vpl
              ON vpl.pack_id = vp.pack_id
             AND vpl.chapter_id = ?
             AND vpl.status = 'completed'
             AND vpl.audio_sha256 IS NOT NULL
            WHERE vp.collection_id = ?
            GROUP BY vp.pack_id
            ORDER BY CASE vp.mode WHEN 'immersive' THEN 0 ELSE 1 END,
                     COUNT(vpl.line_uid) DESC,
                     vp.updated_at DESC
            """,
            (chapter_id, collection_id),
        )

    def _resolve_chapter_voices(
        self,
        collection_id: str,
        chapter_id: str,
        pack_id: str | None,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], str]:
        candidates = self._chapter_voice_candidates(collection_id, chapter_id)
        mode_req = (pack_id or "auto").strip()
        if mode_req == "none":
            return {}, candidates, "none"

        voice_map: dict[str, dict[str, Any]] = {}
        if mode_req != "auto":
            rows = self.db.query_all(
                """
                SELECT vpl.line_uid, vpl.speaker_label, vpl.audio_sha256, vp.mode, a.duration_ms
                FROM voice_pack_lines vpl
                JOIN voice_packs vp ON vp.pack_id = vpl.pack_id
                LEFT JOIN audio_assets a ON a.sha256 = vpl.audio_sha256
                WHERE vpl.pack_id = ? AND vpl.chapter_id = ?
                  AND vpl.status = 'completed' AND vpl.audio_sha256 IS NOT NULL
                """,
                (mode_req, chapter_id),
            )
            for row in rows:
                sha = str(row["audio_sha256"])
                voice_map[str(row["line_uid"])] = {
                    "url": f"/api/v1/assets/{sha}",
                    "source": str(row["mode"]),
                    "pack_id": mode_req,
                    "speaker_matched": str(row.get("speaker_label") or ""),
                    "duration_ms": row.get("duration_ms"),
                }
            if voice_map or not candidates:
                return voice_map, candidates, mode_req
            # Requested pack_id does not cover this chapter; fall back to smart merge if candidates exist.

        # Auto smart merge: immersive packs take precedence per line_uid, falling back to quick packs.
        for cand in candidates:
            pid = str(cand["pack_id"])
            pmode = str(cand["mode"])
            rows = self.db.query_all(
                """
                SELECT vpl.line_uid, vpl.speaker_label, vpl.audio_sha256, a.duration_ms
                FROM voice_pack_lines vpl
                LEFT JOIN audio_assets a ON a.sha256 = vpl.audio_sha256
                WHERE vpl.pack_id = ? AND vpl.chapter_id = ?
                  AND vpl.status = 'completed' AND vpl.audio_sha256 IS NOT NULL
                """,
                (pid, chapter_id),
            )
            for row in rows:
                uid = str(row["line_uid"])
                if uid in voice_map:
                    continue
                sha = str(row["audio_sha256"])
                voice_map[uid] = {
                    "url": f"/api/v1/assets/{sha}",
                    "source": pmode,
                    "pack_id": pid,
                    "speaker_matched": str(row.get("speaker_label") or ""),
                    "duration_ms": row.get("duration_ms"),
                }
        return voice_map, candidates, "auto"

    def _ensure_chapter_ready(self, chapter: dict[str, Any], collection: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        chapter_id = str(chapter["chapter_id"])
        db_lines = self.db.query_all(
            "SELECT * FROM dialogue_lines WHERE chapter_id = ? ORDER BY seq ASC",
            (chapter_id,),
        )
        raw_wiki = str(chapter.get("raw_wikitext") or "")
        if str(collection.get("source_type")) == "prts":
            if not db_lines:
                self.stories.download_chapter(chapter_id, refresh=False)
                chapter = self.db.query_one("SELECT * FROM story_chapters WHERE chapter_id = ?", (chapter_id,)) or chapter
                db_lines = self.db.query_all(
                    "SELECT * FROM dialogue_lines WHERE chapter_id = ? ORDER BY seq ASC",
                    (chapter_id,),
                )
            elif not raw_wiki.strip():
                prts_page = str(chapter.get("prts_page") or "")
                if prts_page:
                    try:
                        fetched = self.stories._fetch_raw(prts_page, refresh=False)
                        if fetched.strip():
                            self.db.execute(
                                "UPDATE story_chapters SET raw_wikitext = ?, is_downloaded = 1 WHERE chapter_id = ?",
                                (fetched, chapter_id),
                            )
                            chapter["raw_wikitext"] = fetched
                    except Exception:
                        pass
        return chapter, db_lines

    def get_chapter_timeline(self, chapter_id: str, pack_id: str | None = "auto") -> dict[str, Any]:
        chapter = self.db.query_one("SELECT * FROM story_chapters WHERE chapter_id = ?", (chapter_id,))
        if chapter is None:
            raise KeyError(f"找不到章节：{chapter_id}")
        collection_id = str(chapter["collection_id"])
        collection = self.db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if collection is None:
            raise KeyError(f"找不到剧集：{collection_id}")

        chapter, db_lines = self._ensure_chapter_ready(chapter, collection)
        doctor_nickname = str(self.db.get_setting("doctor_nickname", "博士") or "博士")

        raw_wiki = str(chapter.get("raw_wikitext") or "")
        if str(collection.get("source_type")) == "prts" and raw_wiki.strip():
            compiled = compile_chapter_timeline(
                chapter_id=chapter_id,
                raw_wikitext=raw_wiki,
                resolver=self.resolver,
                doctor_nickname=doctor_nickname,
                db_lines=db_lines,
            )
        else:
            compiled = compile_from_dialogue_rows(
                chapter_id=chapter_id,
                db_lines=db_lines,
                doctor_nickname=doctor_nickname,
            )

        voice_map, candidates, resolved_pack_mode = self._resolve_chapter_voices(
            collection_id=collection_id,
            chapter_id=chapter_id,
            pack_id=pack_id,
        )

        voiced_count = 0
        speakable_total = 0
        steps = compiled["steps"]
        for step in steps:
            uid = step.get("line_uid")
            if step["step_type"] in {"dialogue", "narration", "subtitle"}:
                speakable_total += 1
            voice_info = voice_map.get(str(uid)) if uid else None
            if voice_info:
                voiced_count += 1
                step["voice"] = voice_info
            else:
                step["voice"] = {
                    "url": "",
                    "source": "none",
                    "pack_id": "",
                    "speaker_matched": "",
                    "duration_ms": None,
                }

        voiced_siblings = self.db.query_all(
            """
            SELECT DISTINCT sc.chapter_id, sc.sort_order
            FROM story_chapters sc
            JOIN voice_pack_lines vpl
              ON vpl.chapter_id = sc.chapter_id
             AND vpl.status = 'completed'
             AND vpl.audio_sha256 IS NOT NULL
            WHERE sc.collection_id = ?
            ORDER BY sc.sort_order ASC
            """,
            (collection_id,),
        )
        cur_order = int(chapter.get("sort_order") or 0)
        prev_id: str | None = None
        next_id: str | None = None
        for row in voiced_siblings:
            sid = str(row["chapter_id"])
            if sid == chapter_id:
                continue
            s_order = int(row.get("sort_order") or 0)
            if s_order < cur_order or (s_order == cur_order and sid < chapter_id):
                prev_id = sid
            elif next_id is None:
                next_id = sid

        return {
            "chapter": {
                "chapter_id": chapter["chapter_id"],
                "collection_id": collection_id,
                "story_code": chapter["story_code"],
                "story_name": chapter["story_name"],
                "phase_tag": chapter["phase_tag"],
                "sort_order": chapter["sort_order"],
                "has_avg_visuals": bool(raw_wiki.strip()),
            },
            "collection": {
                "collection_id": collection["collection_id"],
                "source_type": collection["source_type"],
                "category": collection["category"],
                "title": collection["title"],
            },
            "prev_chapter_id": prev_id,
            "next_chapter_id": next_id,
            "pack_id_resolved": resolved_pack_mode,
            "available_packs": candidates,
            "voice_coverage": {
                "voiced": voiced_count,
                "total": speakable_total,
                "ratio": round(voiced_count / speakable_total, 4) if speakable_total else 0.0,
            },
            "media_cache_status": self.resolver.media_cache_status(compiled["preload_media_urls"]),
            "preload_media_urls": compiled["preload_media_urls"],
            "steps": steps,
        }

    def preload_chapter(
        self,
        chapter_id: str,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        timeline = self.get_chapter_timeline(chapter_id, pack_id="none")
        urls = list(timeline.get("preload_media_urls") or [])
        stats = self.resolver.preload_chapter_media(urls, max_workers=4, on_progress=on_progress)
        return {"chapter_id": chapter_id, **stats}

"""FastAPI REST & WebSocket application assembly for Arknights TTS Reader 2.0."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import APP_NAME, APP_VERSION, cache_dir, custom_ui_dir, frontend_dist_dir, generate_session_token
from backend.db.connection import Database
from backend.engines.base import SynthesisRequest
from backend.engines.registry import EngineRegistry
from backend.services.cas_asset_store import CasAssetStore
from backend.services.cast_service import CastStudioService
from backend.services.compute_manager import ComputeManager
from backend.services.custom_text_importer import CustomTextImporter
from backend.services.prts_asset_resolver import DisallowedMediaHostError, MediaNotFoundError, PrtsAssetResolver
from backend.services.prts_operator_sync import VoiceBankService
from backend.services.prts_story_crawler import PRTSStoryService, normalize_speaker_key, render_spoken_text
from backend.services.speaker_resolver import SpeakerResolver
from backend.services.storage_service import StorageService
from backend.services.task_runner import TaskRunner
from backend.services.theater_service import TheaterService
from backend.ws_hub import EventHub


@dataclass
class AppContainer:
    db: Database
    events: EventHub
    cas: CasAssetStore
    stories: PRTSStoryService
    custom_importer: CustomTextImporter
    voice_bank: VoiceBankService
    resolver: SpeakerResolver
    cast_service: CastStudioService
    compute: ComputeManager
    engines: EngineRegistry
    tasks: TaskRunner
    asset_resolver: PrtsAssetResolver
    theater: TheaterService
    storage: StorageService
    session_token: str
    native_callbacks: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.native_callbacks is None:
            self.native_callbacks = {}

    def shutdown(self) -> None:
        self.tasks.shutdown()
        self.compute.shutdown()
        self.db.close()


# ---- Request Schemas ----
class DownloadRequest(BaseModel):
    chapter_ids: list[str] | None = None


class QuickSynthesizeRequest(BaseModel):
    collection_id: str
    chapter_ids: list[str] | None = None
    engine_id: str = "edge-tts"
    engine_options: dict[str, Any] = Field(default_factory=dict)
    voice_source: dict[str, Any] | None = None


class SyncRequest(BaseModel):
    force: bool = False


class OperatorPreferenceRequest(BaseModel):
    preferred_pair_id: str = ""


class PrefetchRequest(BaseModel):
    operator_ids: list[str]
    langs: list[str] = Field(default_factory=lambda: ["ja", "zh-CN"])


class AliasUpsertRequest(BaseModel):
    speaker_label: str
    target_kind: str
    target_id: str
    preferred_lang: str = "ja"
    clone_method: str = "audio_only"


class CreateCastProjectRequest(BaseModel):
    collection_id: str
    chapter_ids: list[str] | None = None
    name: str | None = None
    engine_id: str = "qwen3-tts-0.6b"


class UpdateCastProjectRequest(BaseModel):
    name: str | None = None
    chapter_ids: list[str] | None = None
    engine_id: str | None = None
    engine_options: dict[str, Any] | None = None
    default_lang: str | None = None
    default_clone_method: str | None = None
    narrator_target_kind: str | None = None
    narrator_target_id: str | None = None


class BatchBindingsRequest(BaseModel):
    items: list[dict[str, Any]]


class AuditionRequest(BaseModel):
    text: str
    engine_id: str = "qwen3-tts-0.6b"
    engine_options: dict[str, Any] = Field(default_factory=dict)
    target_kind: str = "operator"  # operator | custom_voice | preset
    target_id: str = ""
    override_pair_id: str = ""
    requested_lang: str = "ja"
    clone_method: str = "audio_only"


class QueueControlRequest(BaseModel):
    action: str


class AutoShutdownRequest(BaseModel):
    enabled: bool | None = None
    cancel_countdown: bool = False


class ExportPackRequest(BaseModel):
    destination_dir: str | None = None


class PlaybackSyncRequest(BaseModel):
    action: str
    seq_global: int | None = None
    playback_rate: float | None = None
    volume: float | None = None


class NativeFullscreenRequest(BaseModel):
    fullscreen: bool | None = None


def create_app(
    *,
    db_file: Path | str | None = None,
    cas_root: Path | None = None,
    session_token: str | None = None,
) -> FastAPI:
    token = session_token or generate_session_token()
    db = Database(db_file)
    events = EventHub()
    cas = CasAssetStore(db, cas_root)
    stories = PRTSStoryService(db)
    custom_importer = CustomTextImporter(db)
    voice_bank = VoiceBankService(db, cas)
    resolver = SpeakerResolver(db)
    cast_service = CastStudioService(db, cas, voice_bank, resolver)
    compute = ComputeManager(db, events)
    engines = EngineRegistry(compute)
    asset_resolver = PrtsAssetResolver()
    tasks = TaskRunner(db, cas, events, stories, voice_bank, cast_service, engines, asset_resolver=asset_resolver)
    theater = TheaterService(db, cas, stories, asset_resolver)
    storage = StorageService(db, cas, tasks)

    container = AppContainer(
        db=db,
        events=events,
        cas=cas,
        stories=stories,
        custom_importer=custom_importer,
        voice_bank=voice_bank,
        resolver=resolver,
        cast_service=cast_service,
        compute=compute,
        engines=engines,
        tasks=tasks,
        asset_resolver=asset_resolver,
        theater=theater,
        storage=storage,
        session_token=token,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        events.bind_loop(asyncio.get_running_loop())
        yield
        container.shutdown()

    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:18765"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(KeyError)
    async def _key_err(_req: Request, exc: KeyError) -> JSONResponse:
        msg = exc.args[0] if exc.args else str(exc)
        return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": str(msg), "details": {}}})

    @app.exception_handler(ValueError)
    async def _val_err(_req: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": {"code": "BAD_REQUEST", "message": str(exc), "details": {}}})

    @app.exception_handler(DisallowedMediaHostError)
    async def _media_host_err(_req: Request, exc: DisallowedMediaHostError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"error": {"code": "FORBIDDEN_MEDIA_HOST", "message": str(exc), "details": {}}})

    @app.exception_handler(MediaNotFoundError)
    async def _media_not_found_err(_req: Request, exc: MediaNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": {"code": "MEDIA_NOT_FOUND", "message": str(exc), "details": {}}})

    @app.exception_handler(RuntimeError)
    async def _rt_err(_req: Request, exc: RuntimeError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": {"code": "CONFLICT", "message": str(exc), "details": {}}})

    def verify_token(
        x_session_token: str | None = Header(default=None),
        token_q: str | None = Query(default=None, alias="token"),
    ) -> None:
        if os.environ.get("ARK_DEV_NO_AUTH") == "1":
            return
        supplied = x_session_token or token_q or ""
        if supplied != container.session_token:
            raise HTTPException(status_code=401, detail={"error": {"code": "UNAUTHORIZED", "message": "无效的本地会话令牌"}})

    api = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_token)])

    # ---- Health ----
    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "app": APP_NAME, "version": APP_VERSION}

    # ---- Stories & Custom Texts ----
    @api.get("/stories/collections")
    def list_collections(category: str = "all", q: str = "") -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if category and category != "all":
            clauses.append("c.category = ?")
            params.append(category)
        if q.strip():
            clauses.append("LOWER(c.title) LIKE ?")
            params.append(f"%{q.strip().lower()}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = db.query_all(
            f"""
            SELECT c.*,
                   (SELECT COUNT(*) FROM voice_packs vp WHERE vp.collection_id = c.collection_id AND vp.mode = 'quick' AND vp.completed_lines > 0) AS quick_packs,
                   (SELECT COUNT(*) FROM voice_packs vp WHERE vp.collection_id = c.collection_id AND vp.mode = 'immersive' AND vp.completed_lines > 0) AS immersive_packs
            FROM story_collections c
            {where}
            ORDER BY CASE c.source_type WHEN 'custom' THEN 0 ELSE 1 END, c.sort_order ASC, c.updated_at DESC
            """,
            tuple(params),
        )
        return {"items": rows}

    @api.post("/stories/catalog/sync")
    def sync_story_catalog() -> dict[str, Any]:
        return stories.sync_catalog(refresh=True)

    @api.get("/stories/collections/{collection_id}")
    def get_collection_detail(collection_id: str) -> dict[str, Any]:
        col = db.query_one("SELECT * FROM story_collections WHERE collection_id = ?", (collection_id,))
        if col is None:
            raise KeyError(f"找不到剧目：{collection_id}")
        chapters = db.query_all(
            "SELECT * FROM story_chapters WHERE collection_id = ? ORDER BY sort_order ASC",
            (collection_id,),
        )
        packs = db.query_all(
            "SELECT pack_id, title, mode, engine_id, voice_summary, total_lines, completed_lines, failed_lines, status, updated_at FROM voice_packs WHERE collection_id = ? ORDER BY updated_at DESC",
            (collection_id,),
        )
        speakers = db.query_all(
            """
            SELECT d.speaker_key,
                   MAX(CASE WHEN d.speaker_raw <> '' THEN d.speaker_raw ELSE '旁白' END) AS speaker_label,
                   COUNT(*) AS line_count
            FROM dialogue_lines d
            JOIN story_chapters ch ON ch.chapter_id = d.chapter_id
            WHERE ch.collection_id = ? AND d.should_speak = 1
            GROUP BY d.speaker_key
            ORDER BY line_count DESC
            LIMIT 40
            """,
            (collection_id,),
        )
        return {"collection": col, "chapters": chapters, "voice_packs": packs, "speakers": speakers}

    @api.get("/stories/chapters/{chapter_id}/lines")
    def get_chapter_lines(chapter_id: str) -> dict[str, Any]:
        nick = str(db.get_setting("doctor_nickname", "博士") or "博士")
        rows = db.query_all(
            "SELECT line_uid, seq, line_type, speaker_raw, speaker_key, raw_text FROM dialogue_lines WHERE chapter_id = ? ORDER BY seq ASC",
            (chapter_id,),
        )
        return {
            "chapter_id": chapter_id,
            "items": [
                {
                    **r,
                    "speaker_label": r["speaker_raw"] or "旁白",
                    "display_text": render_spoken_text(str(r["raw_text"]), nick),
                }
                for r in rows
            ],
        }

    @api.get("/stories/chapters/{chapter_id}/raw-script")
    def get_chapter_raw_script(chapter_id: str) -> dict[str, Any]:
        row = db.query_one(
            "SELECT chapter_id, story_code, story_name, raw_wikitext FROM story_chapters WHERE chapter_id = ?",
            (chapter_id,),
        )
        if row is None:
            raise KeyError(f"找不到章节：{chapter_id}")
        return {
            "chapter_id": row["chapter_id"],
            "title": f"{row['story_code']} {row['story_name']}".strip(),
            "raw_wikitext": str(row.get("raw_wikitext") or ""),
        }

    @api.post("/stories/custom/import")
    async def import_custom_text(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030", errors="replace")
        return custom_importer.import_text(file.filename or "custom.txt", text)

    @api.post("/stories/collections/{collection_id}/download")
    def enqueue_download(collection_id: str, body: DownloadRequest) -> dict[str, Any]:
        return {"task": tasks.enqueue_story_download(collection_id, body.chapter_ids)}

    @api.delete("/stories/collections/{collection_id}")
    def delete_collection(collection_id: str) -> dict[str, Any]:
        db.execute("DELETE FROM story_collections WHERE collection_id = ?", (collection_id,))
        return {"deleted": True}

    # ---- Engines & Quick Synthesis ----
    @api.get("/engines")
    def list_engines() -> dict[str, Any]:
        return {"engines": engines.list_descriptors()}

    @api.post("/packs/quick-synthesize")
    def quick_synthesize(body: QuickSynthesizeRequest) -> dict[str, Any]:
        return tasks.enqueue_quick_synthesis(
            collection_id=body.collection_id,
            chapter_ids=body.chapter_ids,
            engine_id=body.engine_id,
            engine_options=body.engine_options,
            voice_source=body.voice_source,
        )

    # ---- Voice Bank ----
    @api.get("/voice-bank/operators")
    def list_operators(
        q: str = "",
        professions: str = "",
        rarities: str = "",
        positions: str = "",
        gender: str = "",
        cached_only: bool = False,
        page: int = 1,
        page_size: int = 60,
    ) -> dict[str, Any]:
        all_ops = db.query_all("SELECT * FROM operators ORDER BY sort_id DESC, name_zh ASC")
        # Gather 4-resource status summary per operator in one SQL query
        rec_rows = db.query_all(
            "SELECT operator_id, lang, MAX(CASE WHEN audio_sha256 IS NOT NULL THEN 2 WHEN remote_url <> '' THEN 1 ELSE 0 END) AS audio_st, "
            "MAX(CASE WHEN transcript <> '' THEN 1 ELSE 0 END) AS text_st "
            "FROM operator_voice_records WHERE lang IN ('zh-CN', 'ja') GROUP BY operator_id, lang"
        )
        res_map: dict[str, dict[str, str]] = {}
        for r in rec_rows:
            op_id = str(r["operator_id"])
            slot = res_map.setdefault(op_id, {"zh_audio": "unchecked", "ja_audio": "unchecked", "zh_text": "unchecked", "ja_text": "unchecked"})
            prefix = "zh" if r["lang"] == "zh-CN" else "ja"
            ast = int(r["audio_st"] or 0)
            slot[f"{prefix}_audio"] = "cached" if ast == 2 else ("remote" if ast == 1 else "missing")
            slot[f"{prefix}_text"] = "cached" if int(r["text_st"] or 0) == 1 else "missing"

        prof_set = {p.strip() for p in professions.split(",") if p.strip()}
        rarity_set = {int(r) for r in rarities.split(",") if r.strip().isdigit()}
        pos_set = {p.strip() for p in positions.split(",") if p.strip()}
        gender_set = {g.strip() for g in gender.split(",") if g.strip()}
        q_low = q.strip().casefold()

        filtered: list[dict[str, Any]] = []
        all_profs: set[str] = set()
        for op in all_ops:
            if op["profession"]:
                all_profs.add(str(op["profession"]))
            badges = res_map.get(str(op["operator_id"]), {"zh_audio": "unchecked", "ja_audio": "unchecked", "zh_text": "unchecked", "ja_text": "unchecked"})
            if prof_set and str(op["profession"]) not in prof_set:
                continue
            if rarity_set and int(op["rarity"] or 0) not in rarity_set:
                continue
            if pos_set and str(op["position"]) not in pos_set:
                continue
            if gender_set and str(op["gender"]) not in gender_set:
                continue
            if cached_only and badges["zh_audio"] != "cached" and badges["ja_audio"] != "cached":
                continue
            if q_low:
                hay = " ".join([
                    str(op["name_zh"]),
                    str(op["name_ja"]),
                    str(op["name_en"]),
                    str(op["real_names_json"]),
                    str(op["branch"]),
                ]).casefold()
                if q_low not in hay:
                    continue
            filtered.append(
                {
                    **op,
                    "real_names": json.loads(str(op["real_names_json"] or "[]")),
                    "tags": json.loads(str(op["tags_json"] or "[]")),
                    "resources": badges,
                }
            )

        total = len(filtered)
        start = max(0, (page - 1) * page_size)
        page_items = filtered[start : start + page_size]
        return {
            "sync_status": voice_bank.sync_status(),
            "facets": {"professions": sorted(all_profs)},
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": page_items,
        }

    @api.post("/voice-bank/sync")
    def sync_voice_bank(body: SyncRequest) -> dict[str, Any]:
        return voice_bank.sync_catalog(force=body.force)

    @api.get("/voice-bank/operators/{operator_id}/records")
    def get_operator_records(operator_id: str, refresh: bool = False) -> dict[str, Any]:
        op = db.query_one("SELECT * FROM operators WHERE operator_id = ?", (operator_id,))
        if op is None:
            raise KeyError(f"找不到干员：{operator_id}")
        records = voice_bank.ensure_operator_records(operator_id, force_refresh=refresh)
        grouped: dict[str, dict[str, Any]] = {}
        for r in records:
            pid = str(r["pair_id"])
            entry = grouped.setdefault(
                pid,
                {"pair_id": pid, "voice_index": int(r["voice_index"]), "title": str(r["title"]), "langs": {}},
            )
            entry["langs"][str(r["lang"])] = {
                "record_id": r["record_id"],
                "remote_url": r["remote_url"],
                "transcript": r["transcript"],
                "fetch_status": r["fetch_status"],
                "audio_sha256": r["audio_sha256"] or "",
                "audio_url": f"/api/v1/assets/{r['audio_sha256']}" if r.get("audio_sha256") else "",
            }
        return {
            "operator": {
                **op,
                "real_names": json.loads(str(op["real_names_json"] or "[]")),
            },
            "pairs": sorted(grouped.values(), key=lambda x: x["voice_index"]),
        }

    @api.post("/voice-bank/records/{record_id}/cache")
    def cache_single_record(record_id: str) -> dict[str, Any]:
        rec = voice_bank.ensure_record_audio_cached(record_id)
        return {
            **rec,
            "audio_url": f"/api/v1/assets/{rec['audio_sha256']}" if rec.get("audio_sha256") else "",
        }

    @api.patch("/voice-bank/operators/{operator_id}/preference")
    def set_operator_preference(operator_id: str, body: OperatorPreferenceRequest) -> dict[str, Any]:
        db.execute("UPDATE operators SET preferred_pair_id = ? WHERE operator_id = ?", (body.preferred_pair_id, operator_id))
        return {"ok": True, "preferred_pair_id": body.preferred_pair_id}

    @api.post("/voice-bank/prefetch")
    def prefetch_operators(body: PrefetchRequest) -> dict[str, Any]:
        return {"task": tasks.enqueue_voice_prefetch(body.operator_ids, body.langs)}

    @api.get("/voice-bank/custom-voices")
    def list_custom_voices() -> dict[str, Any]:
        rows = db.query_all("SELECT * FROM custom_voices ORDER BY created_at DESC")
        return {
            "items": [{**r, "audio_url": f"/api/v1/assets/{r['audio_sha256']}"} for r in rows]
        }

    @api.post("/voice-bank/custom-voices")
    async def upload_custom_voice(
        file: UploadFile = File(...),
        display_name: str = Form(...),
        lang: str = Form("zh-CN"),
        transcript: str = Form(""),
        notes: str = Form(""),
    ) -> dict[str, Any]:
        raw = await file.read()
        ext = Path(file.filename or "sample.wav").suffix.lower() or ".wav"
        if ext not in {".wav", ".mp3", ".flac", ".ogg", ".m4a"}:
            raise ValueError(f"不支持的音频格式：{ext}")
        asset = cas.store_bytes(raw, ext, "user_upload")
        vid = f"cv-{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        db.execute(
            "INSERT INTO custom_voices(voice_id, display_name, lang, transcript, audio_sha256, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (vid, display_name.strip() or "自定义音色", lang, transcript.strip(), asset["sha256"], notes.strip(), now),
        )
        return {"voice_id": vid, "display_name": display_name, "audio_sha256": asset["sha256"], "audio_url": f"/api/v1/assets/{asset['sha256']}"}

    @api.delete("/voice-bank/custom-voices/{voice_id}")
    def delete_custom_voice(voice_id: str) -> dict[str, Any]:
        db.execute("DELETE FROM custom_voices WHERE voice_id = ?", (voice_id,))
        cas.gc_unreferenced()
        return {"deleted": True}

    @api.get("/voice-bank/aliases")
    def list_aliases() -> dict[str, Any]:
        rows = db.query_all("SELECT * FROM global_speaker_aliases ORDER BY updated_at DESC")
        return {"items": rows}

    @api.put("/voice-bank/aliases/{speaker_key}")
    def upsert_alias(speaker_key: str, body: AliasUpsertRequest) -> dict[str, Any]:
        norm = normalize_speaker_key(speaker_key or body.speaker_label)
        db.execute(
            """
            INSERT INTO global_speaker_aliases(speaker_key, speaker_label, target_kind, target_id, preferred_lang, clone_method, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(speaker_key) DO UPDATE SET
                speaker_label = excluded.speaker_label,
                target_kind = excluded.target_kind,
                target_id = excluded.target_id,
                preferred_lang = excluded.preferred_lang,
                clone_method = excluded.clone_method,
                updated_at = excluded.updated_at
            """,
            (norm, body.speaker_label, body.target_kind, body.target_id, body.preferred_lang, body.clone_method, int(time.time())),
        )
        return {"ok": True, "speaker_key": norm}

    @api.delete("/voice-bank/aliases/{speaker_key}")
    def delete_alias(speaker_key: str) -> dict[str, Any]:
        db.execute("DELETE FROM global_speaker_aliases WHERE speaker_key = ?", (speaker_key,))
        return {"deleted": True}

    # ---- Cast Studio ----
    @api.get("/cast-studio/projects")
    def list_cast_projects(collection_id: str | None = None) -> dict[str, Any]:
        return {"items": cast_service.list_projects(collection_id)}

    @api.post("/cast-studio/projects")
    def create_cast_project(body: CreateCastProjectRequest) -> dict[str, Any]:
        return cast_service.create_or_open_project(
            collection_id=body.collection_id,
            chapter_ids=body.chapter_ids,
            name=body.name,
            engine_id=body.engine_id,
        )

    @api.get("/cast-studio/projects/{project_id}")
    def get_cast_project(project_id: str) -> dict[str, Any]:
        return cast_service.get_project_detail(project_id)

    @api.patch("/cast-studio/projects/{project_id}")
    def patch_cast_project(project_id: str, body: UpdateCastProjectRequest) -> dict[str, Any]:
        return cast_service.update_project(project_id, body.model_dump(exclude_none=True))

    @api.delete("/cast-studio/projects/{project_id}")
    def delete_cast_project(project_id: str) -> dict[str, Any]:
        db.execute("DELETE FROM cast_projects WHERE project_id = ?", (project_id,))
        return {"deleted": True}

    @api.put("/cast-studio/projects/{project_id}/bindings/batch")
    def batch_cast_bindings(project_id: str, body: BatchBindingsRequest) -> dict[str, Any]:
        return cast_service.batch_update_bindings(project_id, body.items)

    @api.post("/cast-studio/projects/{project_id}/prepare-and-enqueue")
    def prepare_and_enqueue_cast(project_id: str) -> dict[str, Any]:
        return tasks.enqueue_cast_project(project_id)

    @api.post("/cast-studio/audition")
    def live_audition(body: AuditionRequest) -> dict[str, Any]:
        nick = str(db.get_setting("doctor_nickname", "博士") or "博士")
        spoken = render_spoken_text(body.text, nick).strip()
        if not spoken:
            raise ValueError("试听文本不能为空")
        provider = engines.get(body.engine_id)
        ref_path = ""
        ref_text = ""
        eff_method = body.clone_method
        if provider.descriptor()["capabilities"]["requires_gpu_sidecar"]:
            if body.target_kind == "operator" and body.target_id:
                mat = voice_bank.resolve_operator_clone_material(
                    body.target_id,
                    requested_lang=body.requested_lang,
                    clone_method=body.clone_method,
                    override_pair_id=body.override_pair_id,
                    download_if_missing=True,
                )
                resolved = cas.resolve_path(mat["audio_sha256"])
                if resolved is None:
                    raise RuntimeError("参考音频文件缺失")
                ref_path = str(resolved[0])
                ref_text = mat["transcript"]
                eff_method = mat["effective_clone_method"]
            elif body.target_kind == "custom_voice" and body.target_id:
                cv = db.query_one("SELECT * FROM custom_voices WHERE voice_id = ?", (body.target_id,))
                if cv is None:
                    raise KeyError("找不到自定义音色")
                resolved = cas.resolve_path(str(cv["audio_sha256"]))
                if resolved is None:
                    raise RuntimeError("自定义参考音频文件缺失")
                ref_path = str(resolved[0])
                ref_text = str(cv.get("transcript") or "")
                if eff_method == "audio_text" and not ref_text.strip():
                    eff_method = "audio_only"
            else:
                raise ValueError("试听声音克隆需要先选定干员或自定义样本")

        result = provider.synthesize(
            SynthesisRequest(
                text=spoken,
                engine_options=body.engine_options,
                voice=str(body.engine_options.get("voice") or body.target_id or ""),
                speed=float(body.engine_options.get("speed", 1.0)),
                reference_audio_path=ref_path,
                reference_text=ref_text,
                clone_method=eff_method,
            )
        )
        aud_dir = cache_dir() / "audition"
        aud_dir.mkdir(parents=True, exist_ok=True)
        fname = f"aud-{uuid.uuid4().hex[:10]}{result.ext}"
        (aud_dir / fname).write_bytes(result.audio_bytes)
        return {"audio_url": f"/api/v1/cache/audition/{fname}", "spoken_text": spoken}

    @api.get("/cache/audition/{filename}")
    def serve_audition(filename: str) -> FileResponse:
        safe = Path(filename).name
        target = cache_dir() / "audition" / safe
        if not target.is_file():
            raise KeyError("试听缓存文件不存在")
        return FileResponse(target)

    # ---- Tasks & Compute ----
    @api.get("/tasks")
    def list_tasks(status: str = "all", task_type: str = "all") -> dict[str, Any]:
        return {
            "items": tasks.list_tasks(status=status, task_type=task_type),
            "queue_state": tasks.queue_state(),
            "auto_shutdown": tasks.set_auto_shutdown(),
        }

    @api.post("/tasks/queue/control")
    def control_queue(body: QueueControlRequest) -> dict[str, Any]:
        return tasks.control_queue(body.action)

    @api.post("/tasks/{task_id}/control")
    def control_task(task_id: str, body: QueueControlRequest) -> dict[str, Any]:
        return tasks.control_task(task_id, body.action)

    @api.put("/tasks/auto-shutdown")
    def update_auto_shutdown(body: AutoShutdownRequest) -> dict[str, Any]:
        return tasks.set_auto_shutdown(enabled=body.enabled, cancel_countdown=body.cancel_countdown)

    @api.get("/compute/status")
    def get_compute_status() -> dict[str, Any]:
        return compute.status()

    @api.post("/compute/release-vram")
    def release_vram() -> dict[str, Any]:
        if tasks.is_busy():
            raise RuntimeError("当前有合成任务正在运行，请先暂停队列再释放显存。")
        return compute.release_vram()

    # ---- Story Theater & PRTS Media Proxy ----
    @api.get("/theater/catalog")
    def get_theater_catalog(voiced_only: bool = True, downloaded_only: bool = False) -> dict[str, Any]:
        return theater.get_catalog(voiced_only=voiced_only, downloaded_only=downloaded_only)

    @api.get("/theater/chapters/{chapter_id}/timeline")
    def get_theater_timeline(chapter_id: str, pack_id: str = "auto") -> dict[str, Any]:
        return theater.get_chapter_timeline(chapter_id, pack_id=pack_id)

    @api.post("/theater/chapters/{chapter_id}/preload")
    def preload_theater_chapter(chapter_id: str) -> dict[str, Any]:
        return theater.preload_chapter(chapter_id)

    @api.post("/theater/collections/{collection_id}/preload")
    def preload_theater_collection(collection_id: str) -> dict[str, Any]:
        return tasks.enqueue_theater_preload(collection_id)

    @api.get("/theater/media/{media_id}")
    def serve_theater_media(media_id: str, u: str | None = None) -> FileResponse:
        path, mime = asset_resolver.get_or_fetch_media(media_id, url_override=u)
        return FileResponse(
            path,
            media_type=mime,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @api.post("/playback/sync")
    def sync_playback(body: PlaybackSyncRequest) -> dict[str, Any]:
        events.emit_sync("playback.sync", body.model_dump(exclude_none=True))
        return {"ok": True}

    # ---- Native Desktop Shell HTTP Bridge ----
    @api.get("/native/status")
    def native_status() -> dict[str, Any]:
        return {"is_desktop_shell": bool(container.native_callbacks.get("is_desktop_shell"))}

    @api.post("/native/theme")
    def native_set_theme(body: dict[str, Any]) -> dict[str, Any]:
        fn = container.native_callbacks.get("set_theme")
        if fn is not None:
            fn(str(body.get("theme") or "dark"))
        return {"ok": True}

    @api.post("/native/fullscreen")
    def native_set_fullscreen(body: NativeFullscreenRequest) -> dict[str, Any]:
        fn = container.native_callbacks.get("set_fullscreen")
        if fn is None:
            return {"ok": False, "fullscreen": False}
        state = bool(fn(body.fullscreen))
        return {"ok": True, "fullscreen": state}

    @api.get("/assets/{sha256}")
    def serve_cas_asset(sha256: str) -> FileResponse:
        resolved = cas.resolve_path(sha256)
        if resolved is None:
            raise KeyError(f"找不到音频资产：{sha256}")
        path, mime = resolved
        return FileResponse(
            path,
            media_type=mime,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    # ---- Storage ----
    @api.get("/storage/overview")
    def get_storage_overview() -> dict[str, Any]:
        return storage.overview()

    @api.get("/storage/packs/{pack_id}/lines")
    def get_pack_lines(pack_id: str, status: str = "all") -> dict[str, Any]:
        return {"items": storage.pack_lines(pack_id, status=status)}

    @api.post("/storage/packs/{pack_id}/retry-failed")
    def retry_pack_failed(pack_id: str) -> dict[str, Any]:
        return storage.retry_failed_lines(pack_id)

    @api.post("/storage/packs/{pack_id}/export")
    def export_pack(pack_id: str, body: ExportPackRequest) -> dict[str, Any]:
        return storage.export_pack(pack_id, body.destination_dir)

    @api.delete("/storage/packs/{pack_id}")
    def delete_pack(pack_id: str) -> dict[str, Any]:
        return storage.delete_pack(pack_id)

    @api.post("/storage/gc-cache")
    def gc_cache() -> dict[str, Any]:
        return storage.gc_cache()

    @api.delete("/storage/theater-assets")
    def delete_theater_assets() -> dict[str, Any]:
        return storage.clear_theater_assets()

    @api.delete("/storage/prompt-cache")
    def delete_prompt_cache() -> dict[str, Any]:
        res = storage.clear_prompt_cache()
        compute.on_prompt_cache_setting_changed()
        return res

    # ---- Settings & Custom Sidebar Image ----
    @api.get("/settings")
    def get_settings() -> dict[str, Any]:
        return {"settings": db.get_settings()}

    @api.patch("/settings")
    def patch_settings(updates: dict[str, Any]) -> dict[str, Any]:
        payload = dict(updates)
        backend_changed = "default_gpu_backend" in payload
        prompt_cache_changed = (
            "prompt_disk_cache_enabled" in payload or "prompt_disk_cache_max_mb" in payload
        )
        if backend_changed:
            raw_backend = str(payload["default_gpu_backend"] or "auto").strip().lower()
            if raw_backend not in {"auto", "cuda", "rocm", "mps", "cpu"}:
                raise ValueError(f"不支持的加速框架选项：{payload['default_gpu_backend']}")
            payload["default_gpu_backend"] = raw_backend
        if "prompt_disk_cache_enabled" in payload:
            payload["prompt_disk_cache_enabled"] = bool(payload["prompt_disk_cache_enabled"])
        if "prompt_disk_cache_max_mb" in payload:
            try:
                mb_val = int(payload["prompt_disk_cache_max_mb"])
            except (TypeError, ValueError):
                mb_val = 200
            payload["prompt_disk_cache_max_mb"] = max(200, min(4096, mb_val))
        if "qwen_batch_enabled" in payload:
            payload["qwen_batch_enabled"] = bool(payload["qwen_batch_enabled"])
        if "qwen_batch_size" in payload:
            try:
                bs_val = int(payload["qwen_batch_size"])
            except (TypeError, ValueError):
                bs_val = 4
            payload["qwen_batch_size"] = max(2, min(12, bs_val))
        saved = db.set_settings(payload)
        if backend_changed:
            compute.on_backend_setting_changed(can_unload=not tasks.is_busy())
        if prompt_cache_changed:
            compute.on_prompt_cache_setting_changed()
        return {"settings": saved}

    _SIDEBAR_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

    def _list_sidebar_images() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in sorted(custom_ui_dir().glob("sidebar*"), key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
            if p.is_file() and p.suffix.lower() in _SIDEBAR_IMAGE_EXTS:
                items.append(
                    {
                        "filename": p.name,
                        "is_gif": p.suffix.lower() == ".gif",
                        "size_bytes": p.stat().st_size,
                        "url": f"/api/v1/settings/sidebar-image/file?name={p.name}",
                    }
                )
        return items

    @api.get("/settings/sidebar-images")
    def list_sidebar_images() -> dict[str, Any]:
        items = _list_sidebar_images()
        active = str(db.get_setting("custom_sidebar_image", "") or "")
        if active and not any(it["filename"] == active for it in items):
            active = items[0]["filename"] if items else ""
            db.set_settings({"custom_sidebar_image": active})
        return {"items": items, "active": active}

    @api.post("/settings/sidebar-image")
    async def upload_sidebar_image(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        ext = Path(file.filename or "art.png").suffix.lower() or ".png"
        if ext not in _SIDEBAR_IMAGE_EXTS:
            raise ValueError("仅支持 PNG / JPG / WEBP / GIF 图片")
        stamp = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:4]}"
        target = custom_ui_dir() / f"sidebar_{stamp}{ext}"
        target.write_bytes(raw)
        url = f"/api/v1/settings/sidebar-image/file?name={target.name}"
        db.set_settings({"custom_sidebar_image": target.name})
        return {"url": url, "filename": target.name, "items": _list_sidebar_images()}

    @api.delete("/settings/sidebar-image")
    def clear_sidebar_image(name: str | None = None) -> dict[str, Any]:
        if name:
            safe_name = Path(name).name
            target = custom_ui_dir() / safe_name
            if target.is_file() and safe_name.startswith("sidebar"):
                target.unlink(missing_ok=True)
            items = _list_sidebar_images()
            cur = str(db.get_setting("custom_sidebar_image", "") or "")
            if cur == safe_name or not any(it["filename"] == cur for it in items):
                next_active = items[0]["filename"] if items else ""
                db.set_settings({"custom_sidebar_image": next_active})
            else:
                next_active = cur
            return {"ok": True, "active": next_active, "items": items}

        for old in custom_ui_dir().glob("sidebar*"):
            if old.is_file():
                old.unlink(missing_ok=True)
        db.set_settings({"custom_sidebar_image": ""})
        return {"ok": True, "active": "", "items": []}

    @api.get("/settings/sidebar-image/file")
    def serve_sidebar_image(name: str | None = None) -> FileResponse:
        chosen = Path(name).name if name else Path(str(db.get_setting("custom_sidebar_image", "") or "")).name
        if not chosen:
            raise KeyError("未设置自定义立绘")
        target = custom_ui_dir() / chosen
        if not target.is_file():
            raise KeyError("立绘文件不存在")
        headers = {"Cache-Control": "no-cache"} if chosen.startswith("sidebar.") else {"Cache-Control": "public, max-age=31536000, immutable"}
        return FileResponse(target, headers=headers)

    app.include_router(api)

    # ---- Unified WebSocket ----
    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket, token_q: str = Query(default="", alias="token")) -> None:
        if os.environ.get("ARK_DEV_NO_AUTH") != "1" and token_q != container.session_token:
            await websocket.close(code=4401)
            return
        await events.connect(websocket)
        try:
            # Push initial snapshot immediately upon connect
            await websocket.send_text(
                json.dumps({"event": "compute.status_updated", "ts": int(time.time() * 1000), "payload": compute.status()}, ensure_ascii=False)
            )
            await websocket.send_text(
                json.dumps({"event": "queue.state_changed", "ts": int(time.time() * 1000), "payload": tasks.queue_state()}, ensure_ascii=False)
            )
            while True:
                raw_msg = await websocket.receive_text()
                try:
                    msg = json.loads(raw_msg)
                    ev_name = msg.get("event")
                    payload = msg.get("payload")
                    if ev_name == "playback.sync" and isinstance(payload, dict):
                        await events.broadcast("playback.sync", payload)
                except ValueError:
                    pass
        except WebSocketDisconnect:
            events.disconnect(websocket)
        except Exception:
            events.disconnect(websocket)

    # ---- Serve Built Frontend Static SPA ----
    dist = frontend_dist_dir()
    if dist.is_dir():
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "API endpoint not found"}})
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app

"""PRTS AVG asset index resolver (Widget:Data_* + torappu character/metadata) and persistent local media proxy."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from backend.config import cache_dir, theater_assets_dir

ASSET_BASE = "https://torappu.prts.wiki/assets/"
ALLOWED_MEDIA_HOSTS = frozenset({"media.prts.wiki", "torappu.prts.wiki"})

INDEX_URLS: dict[str, str] = {
    "char": "https://prts.wiki/w/Widget:Data_Char?action=raw",
    "image": "https://prts.wiki/w/Widget:Data_Image?action=raw",
    "audio": "https://prts.wiki/w/Widget:Data_Audio?action=raw",
    "char_hub": "https://torappu.prts.wiki/assets/avg/character.json",
    "metadata": "https://torappu.prts.wiki/assets/avg/metadata.json",
}

INDEX_TTL_SECONDS = 7 * 24 * 3600

_MEDIA_CONTENT_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
}

_SAFE_MEDIA_EXTS = frozenset(_MEDIA_CONTENT_TYPES.keys())
_USER_AGENT = "ArknightsTTSReader/2.0"
_MEDIA_ID_RE = re.compile(r"^[0-9a-f]{40}(?:\.[a-z0-9]{2,5})?$", re.IGNORECASE)


class DisallowedMediaHostError(ValueError):
    """Raised when a media URL does not belong to the PRTS media host whitelist."""


class MediaNotFoundError(FileNotFoundError):
    """Raised when a requested media ID has no registered or cached upstream URL."""


def validate_media_url(url: str) -> str:
    """Validate that url is HTTPS/HTTP and points strictly to an allowed PRTS media host."""
    raw = str(url or "").strip()
    if not raw:
        raise DisallowedMediaHostError("媒体 URL 不能为空")
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in {"http", "https"} or host not in ALLOWED_MEDIA_HOSTS:
        raise DisallowedMediaHostError(f"不允许代理该域名的媒体资源：{host or raw}")
    return raw


def guess_media_content_type(media_id_or_ext: str) -> str:
    ext = Path(str(media_id_or_ext or "")).suffix.lower()
    if not ext and str(media_id_or_ext).startswith("."):
        ext = str(media_id_or_ext).lower()
    return _MEDIA_CONTENT_TYPES.get(ext, "application/octet-stream")


def _default_fetch_bytes(url: str, timeout: float = 25.0) -> bytes:
    parts = urllib.parse.urlsplit(url)
    safe_path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@$!&'()*+,;=-._~")
    safe_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, safe_path, parts.query, parts.fragment))
    req = urllib.request.Request(safe_url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _quote_rel_path(rel: str) -> str:
    return "/".join(urllib.parse.quote(urllib.parse.unquote(seg), safe="$@!()*+,;=-._~") for seg in rel.lstrip("/").split("/") if seg)


def _normalize_asset_url(raw_val: str, default_ext: str = "") -> str:
    val = str(raw_val or "").strip()
    if not val:
        return ""
    if val.startswith("//"):
        val = f"https:{val}"
    if val.startswith("http://") or val.startswith("https://"):
        parts = urllib.parse.urlsplit(val)
        safe_path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@$!&'()*+,;=-._~")
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, safe_path, parts.query, parts.fragment))
    url = f"{ASSET_BASE}{_quote_rel_path(val)}"
    if default_ext and not Path(urllib.parse.urlsplit(url).path).suffix:
        url = f"{url}{default_ext}"
    return url


def parse_widget_kv_map(raw_text: str, *, lowercase_values: bool = False) -> dict[str, str]:
    """Parse either PRTS Widget CSV ('key,url' per line) or JSON object ('{\"key\": \"val\"}')."""
    text = str(raw_text or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        cleaned = re.sub(r",\s*\}\s*$", "}", text)
        data = json.loads(cleaned)
        if not isinstance(data, dict):
            return {}
        out_json: dict[str, str] = {}
        for k, v in data.items():
            ks = str(k).strip().lower()
            if ks and isinstance(v, str) and v.strip():
                vs = v.strip().lower() if lowercase_values else v.strip()
                out_json[ks] = vs
        return out_json

    out_csv: dict[str, str] = {}
    for line in text.splitlines():
        row = line.strip()
        if not row or row.startswith("#") or row.startswith("//") or "," not in row:
            continue
        k, v = row.split(",", 1)
        ks = k.strip().lower()
        vs = v.strip().lower() if lowercase_values else v.strip()
        if ks and vs:
            out_csv[ks] = vs
    return out_csv


def _parse_character_ref(raw_key: str) -> tuple[str, int, int | None, str | None]:
    """Parse PRTS AVG character specifier into (base, 0-based index, 0-based group|None, alias|None)."""
    t = str(raw_key or "").strip().lower()
    if not t:
        return "", 0, None, None
    group: int | None = None
    if "$" in t:
        pre, post = t.rsplit("$", 1)
        if post.isdigit():
            group = max(0, int(post) - 1)
            t = pre
    alias: str | None = None
    index = 0
    if "@" in t:
        pre, post = t.rsplit("@", 1)
        alias = post.strip() or None
        t = pre
    elif "#" in t:
        pre, post = t.rsplit("#", 1)
        if post.isdigit():
            index = max(0, int(post) - 1)
            t = pre
    return t, index, group, alias


class PrtsAssetResolver:
    """Resolves PRTS AVG sprite/background/CG/audio keys and serves persistent cached proxy files."""

    def __init__(
        self,
        cache_root: Path | None = None,
        fetcher: Callable[[str], bytes] | None = None,
        index_ttl_seconds: int = INDEX_TTL_SECONDS,
    ) -> None:
        self._cache_root = cache_root
        self._fetcher = fetcher or _default_fetch_bytes
        self._index_ttl_seconds = max(60, int(index_ttl_seconds))

        self._lock = threading.RLock()
        self._indexes_loaded = False
        self._bg_refresh_running = False
        self._char_map: dict[str, str] = {}
        self._image_map: dict[str, str] = {}
        self._audio_map: dict[str, str] = {}
        self._char_hubs: dict[str, dict[str, Any]] = {}
        self._media_urls: dict[str, str] = {}
        self._inflight_media: dict[str, threading.Event] = {}

    @property
    def index_dir(self) -> Path:
        root = self._cache_root or cache_dir()
        path = root / "avg_index"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def media_dir(self) -> Path:
        if self._cache_root is not None:
            path = self._cache_root / "avg_media"
        else:
            path = theater_assets_dir() / "media"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _legacy_media_dir(self) -> Path | None:
        if self._cache_root is not None:
            return None
        legacy = cache_dir() / "avg_media"
        return legacy if legacy.is_dir() else None

    def ensure_indexes(self, force_refresh: bool = False) -> None:
        with self._lock:
            if self._indexes_loaded and not force_refresh:
                return
            char_raw, exp_c = self._load_or_fetch_index("char", "data_char.json", force_refresh)
            image_raw, exp_i = self._load_or_fetch_index("image", "data_image.json", force_refresh)
            audio_raw, exp_a = self._load_or_fetch_index("audio", "data_audio.json", force_refresh)
            hub_raw, exp_h = self._load_or_fetch_index("char_hub", "character_hub.json", force_refresh)
            meta_raw, exp_m = self._load_or_fetch_index("metadata", "avg_metadata.json", force_refresh)

            self._apply_loaded_texts(
                char_raw=char_raw,
                image_raw=image_raw,
                audio_raw=audio_raw,
                hub_raw=hub_raw,
                meta_raw=meta_raw,
            )
            self._indexes_loaded = True

            if (exp_c or exp_i or exp_a or exp_h or exp_m) and not force_refresh and not self._bg_refresh_running:
                self._bg_refresh_running = True
                threading.Thread(target=self._background_refresh_indexes, daemon=True).start()

    def _apply_loaded_texts(
        self,
        *,
        char_raw: str,
        image_raw: str,
        audio_raw: str,
        hub_raw: str,
        meta_raw: str,
    ) -> None:
        self._char_map = self._safe_parse_map(char_raw, lowercase_values=False)
        self._image_map = self._safe_parse_map(image_raw, lowercase_values=False)
        self._audio_map = self._safe_parse_map(audio_raw, lowercase_values=True)
        self._char_hubs = self._safe_parse_char_hubs(hub_raw)

        meta_vars = self._safe_parse_metadata_audio(meta_raw)
        if meta_vars:
            merged = dict(meta_vars)
            merged.update(self._audio_map)
            self._audio_map = merged

    def _background_refresh_indexes(self) -> None:
        try:
            mapping = {
                "char": "data_char.json",
                "image": "data_image.json",
                "audio": "data_audio.json",
                "char_hub": "character_hub.json",
                "metadata": "avg_metadata.json",
            }
            fetched: dict[str, str] = {}
            for kind, fname in mapping.items():
                text = self._fetch_and_save_index(kind, fname)
                if text:
                    fetched[kind] = text
                else:
                    target = self.index_dir / fname
                    fetched[kind] = target.read_text(encoding="utf-8") if target.is_file() else ""
            with self._lock:
                self._apply_loaded_texts(
                    char_raw=fetched["char"],
                    image_raw=fetched["image"],
                    audio_raw=fetched["audio"],
                    hub_raw=fetched["char_hub"],
                    meta_raw=fetched["metadata"],
                )
        except Exception:
            pass
        finally:
            with self._lock:
                self._bg_refresh_running = False

    def _safe_parse_map(self, raw_text: str, *, lowercase_values: bool) -> dict[str, str]:
        if not raw_text:
            return {}
        try:
            return parse_widget_kv_map(raw_text, lowercase_values=lowercase_values)
        except Exception:
            return {}

    def _safe_parse_char_hubs(self, raw_text: str) -> dict[str, dict[str, Any]]:
        text = str(raw_text or "").strip()
        if not text or not text.startswith("{"):
            return {}
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                return {}
            return {str(k).strip().lower(): v for k, v in data.items() if isinstance(v, dict)}
        except Exception:
            return {}

    def _safe_parse_metadata_audio(self, raw_text: str) -> dict[str, str]:
        text = str(raw_text or "").strip()
        if not text or not text.startswith("{"):
            return {}
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                return {}
            sv = data.get("storyVariables")
            if not isinstance(sv, dict):
                return {}
            return {
                str(k).strip().lower(): str(v).strip().lower()
                for k, v in sv.items()
                if str(k).strip() and isinstance(v, str) and v.strip()
            }
        except Exception:
            return {}

    def _fetch_and_save_index(self, kind: str, filename: str) -> str:
        target = self.index_dir / filename
        url = INDEX_URLS[kind]
        try:
            raw_bytes = self._fetcher(url)
            text = raw_bytes.decode("utf-8", errors="replace")
            if text.strip():
                tmp = target.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, target)
                return text
        except Exception:
            pass
        return ""

    def _load_or_fetch_index(self, kind: str, filename: str, force_refresh: bool) -> tuple[str, bool]:
        """Local-First loader: returns (content, is_expired). Never blocks online when local exists."""
        target = self.index_dir / filename
        if not force_refresh and target.is_file():
            try:
                text = target.read_text(encoding="utf-8")
                if text.strip():
                    expired = (time.time() - target.stat().st_mtime) > self._index_ttl_seconds
                    return text, expired
            except OSError:
                pass

        fetched = self._fetch_and_save_index(kind, filename)
        if fetched:
            return fetched, False

        if target.is_file():
            try:
                return target.read_text(encoding="utf-8"), False
            except OSError:
                return "", False
        return "", False

    def resolve_char_sprite(self, raw_key: str) -> dict[str, Any]:
        """Resolve PRTS character key into {'url': str, 'layout': {'x','y','w','h'} | None}."""
        key = str(raw_key or "").strip().lower()
        if not key or key == "char_empty":
            return {"url": "", "layout": None}

        self.ensure_indexes()
        base, index, group, alias = _parse_character_ref(key)
        layout: dict[str, float] | None = None

        hub = self._char_hubs.get(base)
        if hub:
            pos = hub.get("pos") if isinstance(hub.get("pos"), dict) else {}
            size = hub.get("size") if isinstance(hub.get("size"), dict) else {}
            layout = {
                "x": float(pos.get("x") or 0.0),
                "y": float(pos.get("y") or 0.0),
                "w": float(size.get("x") or 1024.0),
                "h": float(size.get("y") or 1024.0),
            }

        # 1. Exact literal key match in Widget:Data_Char
        direct = self._char_map.get(key)
        if direct:
            return {"url": _normalize_asset_url(direct), "layout": layout}

        # 2. Official torappu character.json hub lookup + pre-composited Data_Char CSV match
        if hub:
            arr = [e for e in (hub.get("array") or []) if isinstance(e, dict)]
            chosen: dict[str, Any] | None = None
            if alias is not None:
                chosen = next((e for e in arr if str(e.get("alias") or "").strip().lower() == alias), None)
            elif group is not None:
                cands = [e for e in arr if e.get("body") == group]
                if not cands:
                    cands = [e for e in arr if str(e.get("name") or "").lower().endswith(f"${group + 1}")]
                if cands:
                    chosen = next((e for e in cands if e.get("index") == index), None)
                    if chosen is None:
                        chosen = cands[index] if index < len(cands) else cands[0]
            else:
                cands = [e for e in arr if e.get("body", 0) == 0] or arr
                chosen = next((e for e in cands if e.get("index") == index), None)
                if chosen is None and arr:
                    chosen = arr[index] if index < len(arr) else arr[0]

            if chosen:
                ename = str(chosen.get("name") or "").strip().lower()
                egroup = int(chosen.get("group", -1))
                if egroup >= 0 and ename:
                    baked = self._char_map.get(f"{base}-{ename}")
                    if baked:
                        return {"url": _normalize_asset_url(baked), "layout": layout}
                    groups_list = hub.get("groups") or []
                    if egroup < len(groups_list) and isinstance(groups_list[egroup], dict):
                        gbase = str(groups_list[egroup].get("base") or "").strip()
                        if gbase:
                            return {"url": f"{ASSET_BASE}avg/characters/{_quote_rel_path(gbase)}.png", "layout": layout}
                if ename and ename in self._char_map:
                    return {"url": _normalize_asset_url(self._char_map[ename]), "layout": layout}
                img_rel = str(chosen.get("image") or "").strip()
                if img_rel:
                    return {"url": f"{ASSET_BASE}avg/characters/{_quote_rel_path(img_rel)}.png", "layout": layout}

        # 3. Heuristic fallbacks when character_hub.json is unavailable
        expr_num = index + 1
        group_num = (group + 1) if group is not None else 1
        candidates = [
            f"{base}-{expr_num}${group_num}",
            f"{base}_{expr_num}",
            re.sub(r"_1$", f"_{expr_num}", base),
            base,
        ]
        for cand in candidates:
            mapped = self._char_map.get(cand)
            if mapped:
                return {"url": _normalize_asset_url(mapped), "layout": layout}

        return {"url": "", "layout": layout}

    def resolve_char_url(self, raw_key: str) -> str:
        return str(self.resolve_char_sprite(raw_key)["url"])

    def resolve_background_url(self, raw_name: str) -> str:
        name = str(raw_name or "").strip().lower()
        if not name:
            return ""
        self.ensure_indexes()
        mapped = self._image_map.get(f"bg_{name}") or self._image_map.get(name)
        if mapped:
            return _normalize_asset_url(mapped)
        if self._char_hubs:
            return f"{ASSET_BASE}avg/background/{_quote_rel_path(name)}.png"
        return ""

    def resolve_cg_url(self, raw_name: str) -> str:
        name = str(raw_name or "").strip().lower()
        if not name:
            return ""
        self.ensure_indexes()
        mapped = self._image_map.get(name) or self._image_map.get(f"bg_{name}")
        if mapped:
            return _normalize_asset_url(mapped)
        if self._char_hubs:
            return f"{ASSET_BASE}avg/images/{_quote_rel_path(name)}.png"
        return ""

    def resolve_audio_url(self, raw_key: str) -> str:
        key = str(raw_key or "").strip().lower()
        if not key:
            return ""
        if key.startswith("$"):
            self.ensure_indexes()
            mapped = self._audio_map.get(key[1:], "")
            if not mapped:
                return ""
            if mapped.startswith("http://") or mapped.startswith("https://") or mapped.startswith("//"):
                return _normalize_asset_url(mapped)
            path = mapped.replace("sound_beta_2", "audio").replace("#", "__")
        elif key.startswith("@"):
            path = key.lstrip("@/").replace("#", "__")
        else:
            path = key.replace("sound_beta_2", "audio").replace("#", "__")

        path = path.lstrip("/")
        if not path:
            return ""
        if not Path(path).suffix:
            path = f"{path}.mp3"
        return f"{ASSET_BASE}{_quote_rel_path(path)}"

    def _compute_media_id(self, source_url: str) -> str:
        sha = hashlib.sha1(source_url.encode("utf-8")).hexdigest()
        suffix = Path(urllib.parse.urlsplit(source_url).path).suffix.lower()
        ext = suffix if suffix in _SAFE_MEDIA_EXTS else ".bin"
        return f"{sha}{ext}"

    def _media_paths(self, media_id: str) -> tuple[Path, Path]:
        if not _MEDIA_ID_RE.match(media_id):
            raise ValueError(f"非法 media_id：{media_id}")
        shard = media_id[:2].lower()
        folder = self.media_dir / shard
        folder.mkdir(parents=True, exist_ok=True)
        data_path = folder / media_id.lower()
        url_meta_path = folder / f"{media_id.lower()}.url"
        return data_path, url_meta_path

    def _promote_legacy_media(self, media_id: str, target_data: Path, target_meta: Path) -> None:
        """Promote any already-downloaded asset from legacy cache/avg_media to persistent theater_assets."""
        legacy = self._legacy_media_dir()
        if legacy is None or (target_data.is_file() and target_data.stat().st_size > 0):
            return
        shard = media_id[:2].lower()
        old_data = legacy / shard / media_id.lower()
        old_meta = legacy / shard / f"{media_id.lower()}.url"
        if old_data.is_file() and old_data.stat().st_size > 0:
            try:
                target_data.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old_data), str(target_data))
                if old_meta.is_file() and not target_meta.is_file():
                    shutil.move(str(old_meta), str(target_meta))
            except OSError:
                pass

    def register_media_url(self, source_url: str) -> str:
        """Validate upstream PRTS media URL, register its media_id, and return local proxy path."""
        validated = validate_media_url(source_url)
        media_id = self._compute_media_id(validated)
        with self._lock:
            self._media_urls[media_id] = validated
        _, url_meta_path = self._media_paths(media_id)
        if not url_meta_path.is_file():
            try:
                tmp = url_meta_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
                tmp.write_text(validated, encoding="utf-8")
                os.replace(tmp, url_meta_path)
            except OSError:
                pass
        return f"/api/v1/theater/media/{media_id}"

    def to_proxy_url(self, source_url: str) -> str:
        if not source_url:
            return ""
        try:
            return self.register_media_url(source_url)
        except DisallowedMediaHostError:
            return ""

    def resolve_char_and_proxy(self, raw_key: str) -> tuple[str, dict[str, float] | None]:
        res = self.resolve_char_sprite(raw_key)
        return self.to_proxy_url(str(res["url"])), res["layout"]

    def resolve_and_proxy(self, kind: str, raw_key: str) -> str:
        """Resolve an AVG asset key ('char'|'bg'|'cg'|'audio') into a local proxy URL or empty string."""
        if kind == "char":
            url = self.resolve_char_url(raw_key)
        elif kind == "bg":
            url = self.resolve_background_url(raw_key)
        elif kind == "cg":
            url = self.resolve_cg_url(raw_key)
        elif kind == "audio":
            url = self.resolve_audio_url(raw_key)
        else:
            url = ""
        return self.to_proxy_url(url)

    def _lookup_source_url(self, media_id: str, url_override: str | None = None) -> str:
        if url_override:
            validated = validate_media_url(url_override)
            expected = self._compute_media_id(validated)
            if expected.lower() != media_id.lower():
                raise DisallowedMediaHostError("URL 与 media_id 不匹配")
            with self._lock:
                self._media_urls[media_id.lower()] = validated
            return validated

        with self._lock:
            cached = self._media_urls.get(media_id.lower())
        if cached:
            return validate_media_url(cached)

        _, url_meta_path = self._media_paths(media_id)
        if url_meta_path.is_file():
            stored = url_meta_path.read_text(encoding="utf-8").strip()
            validated = validate_media_url(stored)
            with self._lock:
                self._media_urls[media_id.lower()] = validated
            return validated

        raise MediaNotFoundError(f"未注册的媒体资源：{media_id}")

    def get_or_fetch_media(
        self,
        media_id: str,
        url_override: str | None = None,
    ) -> tuple[Path, str]:
        """Return cached (file_path, content_type), fetching upstream once on cache miss."""
        norm_id = str(media_id or "").strip().lower()
        if url_override is not None:
            validate_media_url(url_override)
        data_path, url_meta_path = self._media_paths(norm_id)
        self._promote_legacy_media(norm_id, data_path, url_meta_path)
        content_type = guess_media_content_type(norm_id)

        if data_path.is_file() and data_path.stat().st_size > 0:
            return data_path, content_type

        source_url = self._lookup_source_url(norm_id, url_override=url_override)

        wait_event: threading.Event | None = None
        is_owner = False
        with self._lock:
            if data_path.is_file() and data_path.stat().st_size > 0:
                return data_path, content_type
            existing = self._inflight_media.get(norm_id)
            if existing is None:
                wait_event = threading.Event()
                self._inflight_media[norm_id] = wait_event
                is_owner = True
            else:
                wait_event = existing

        if not is_owner:
            wait_event.wait(timeout=30.0)
            if data_path.is_file() and data_path.stat().st_size > 0:
                return data_path, content_type
            raise MediaNotFoundError(f"媒体预加载失败：{norm_id}")

        tmp_path = data_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            payload = self._fetcher(source_url)
            if not payload:
                raise MediaNotFoundError(f"上游返回空媒体：{norm_id}")
            tmp_path.write_bytes(payload)
            os.replace(tmp_path, data_path)
            return data_path, content_type
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            with self._lock:
                self._inflight_media.pop(norm_id, None)
            wait_event.set()

    def is_media_cached(self, proxy_url_or_id: str) -> bool:
        mid = str(proxy_url_or_id or "").strip().split("/")[-1].split("?")[0].lower()
        if not _MEDIA_ID_RE.match(mid):
            return False
        data_path, url_meta_path = self._media_paths(mid)
        self._promote_legacy_media(mid, data_path, url_meta_path)
        return data_path.is_file() and data_path.stat().st_size > 0

    def media_cache_status(self, proxy_urls: list[str]) -> dict[str, Any]:
        seen: list[str] = []
        seen_set: set[str] = set()
        for u in proxy_urls:
            mid = str(u or "").strip().split("/")[-1].split("?")[0].lower()
            if _MEDIA_ID_RE.match(mid) and mid not in seen_set:
                seen_set.add(mid)
                seen.append(mid)
        cached = sum(1 for mid in seen if self.is_media_cached(mid))
        total = len(seen)
        return {
            "cached": cached,
            "total": total,
            "all_cached": total == 0 or cached >= total,
        }

    def preload_chapter_media(
        self,
        proxy_urls: list[str],
        max_workers: int = 4,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, int]:
        """Concurrently warm local disk cache for proxy media URLs without raising on single 404s."""
        seen: list[str] = []
        seen_set: set[str] = set()
        for u in proxy_urls:
            mid = str(u or "").strip().split("/")[-1].split("?")[0].lower()
            if _MEDIA_ID_RE.match(mid) and mid not in seen_set:
                seen_set.add(mid)
                seen.append(mid)

        already_cached = 0
        to_fetch: list[str] = []
        for mid in seen:
            data_path, url_meta_path = self._media_paths(mid)
            self._promote_legacy_media(mid, data_path, url_meta_path)
            if data_path.is_file() and data_path.stat().st_size > 0:
                already_cached += 1
            else:
                to_fetch.append(mid)

        fetched = 0
        failed = 0
        done_count = already_cached
        total = len(seen)
        if on_progress and total > 0:
            on_progress(done_count, total)

        if to_fetch:
            with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 8))) as pool:
                futures = {pool.submit(self.get_or_fetch_media, mid): mid for mid in to_fetch}
                for fut in as_completed(futures):
                    try:
                        fut.result()
                        fetched += 1
                    except Exception:
                        failed += 1
                    done_count += 1
                    if on_progress:
                        on_progress(done_count, total)

        return {
            "total": total,
            "cached": already_cached + fetched,
            "fetched": fetched,
            "failed": failed,
        }

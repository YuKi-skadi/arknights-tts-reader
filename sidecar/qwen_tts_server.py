"""Isolated Qwen3-TTS GPU/CPU Sidecar Worker (CUDA / ROCm / Apple MPS / CPU).

Features (v2.1):
- Persistent disk cache for voice-clone prompts (strictly separated by 0.6B vs 1.7B),
  stored as CPU tensors so CUDA / ROCm / MPS / CPU share the same portable format.
- 64-slot in-memory LRU prompt cache (upgraded from 6).
- Unified SDPA attention on CUDA / ROCm / MPS with automatic fallback to eager.
- Batched voice-clone synthesis (/synthesize_batch) with automatic single-item fallback.

Never imported by the FastAPI main process or PySide6 shell.
"""

from __future__ import annotations

import argparse
import base64
import gc
import hashlib
import io
import json
import os
import threading
import time
import wave
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


PROMPT_CACHE_SCHEMA_VERSION = "v1"
DEFAULT_MAX_MEMORY_PROMPTS = 64
DEFAULT_PROMPT_DISK_CAP_BYTES = 200 * 1024 * 1024  # 200 MB


def _infer_model_size(model_dir: Path, explicit: str = "") -> str:
    if explicit.strip():
        return explicit.strip().upper()
    name = model_dir.name.upper()
    if "1.7B" in name:
        return "1.7B"
    if "0.6B" in name:
        return "0.6B"
    return model_dir.name


def _serialize_prompt_item(item: Any) -> dict[str, Any]:
    ref_code = getattr(item, "ref_code", None)
    ref_spk = getattr(item, "ref_spk_embedding", None)
    return {
        "schema": PROMPT_CACHE_SCHEMA_VERSION,
        "ref_code": ref_code.detach().cpu() if hasattr(ref_code, "detach") else ref_code,
        "ref_spk_embedding": ref_spk.detach().cpu() if hasattr(ref_spk, "detach") else ref_spk,
        "x_vector_only_mode": bool(getattr(item, "x_vector_only_mode", True)),
        "icl_mode": bool(getattr(item, "icl_mode", False)),
        "ref_text": getattr(item, "ref_text", None),
    }


def _deserialize_prompt_item(data: dict[str, Any], device: Any) -> Any:
    from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

    ref_code = data.get("ref_code")
    ref_spk = data.get("ref_spk_embedding")
    if hasattr(ref_code, "to") and device is not None:
        ref_code = ref_code.to(device)
    if hasattr(ref_spk, "to") and device is not None:
        ref_spk = ref_spk.to(device)
    return VoiceClonePromptItem(
        ref_code=ref_code,
        ref_spk_embedding=ref_spk,
        x_vector_only_mode=bool(data.get("x_vector_only_mode", True)),
        icl_mode=bool(data.get("icl_mode", False)),
        ref_text=data.get("ref_text"),
    )


class QwenRuntime:
    def __init__(
        self,
        model_dir: Path,
        tokenizer_dir: Path | None,
        backend: str,
        model_size: str = "",
        prompt_cache_dir: Path | None = None,
        max_memory_prompts: int = DEFAULT_MAX_MEMORY_PROMPTS,
        max_disk_cache_bytes: int = DEFAULT_PROMPT_DISK_CAP_BYTES,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.tokenizer_dir = tokenizer_dir
        self.backend = backend
        self.model_size = _infer_model_size(self.model_dir, model_size)
        self.prompt_cache_dir = Path(prompt_cache_dir) if prompt_cache_dir else None
        self.max_disk_cache_bytes = max(1024 * 1024, int(max_disk_cache_bytes))
        self.model = None
        self.attn_implementation = ""
        self._clone_prompts: OrderedDict[str, list[Any]] = OrderedDict()
        self._max_clone_prompts = max(1, int(max_memory_prompts))
        self._audio_hash_cache: dict[tuple[str, int, int], str] = {}
        self._lock = threading.Lock()
        self.last_active_ts = time.time()
        if self.prompt_cache_dir is not None:
            self.prompt_cache_dir.mkdir(parents=True, exist_ok=True)

    def _model_device(self) -> Any:
        if self.model is None:
            return None
        dev = getattr(self.model, "device", None)
        if dev is not None:
            return dev
        inner = getattr(self.model, "model", None)
        return getattr(inner, "device", None) if inner is not None else None

    def _hash_audio_file(self, audio_path: str) -> str:
        p = Path(audio_path)
        st = p.stat()
        key = (str(p.resolve()), int(st.st_mtime_ns), int(st.st_size))
        cached = self._audio_hash_cache.get(key)
        if cached is not None:
            return cached
        h = hashlib.sha256()
        with p.open("rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        digest = h.hexdigest()
        if len(self._audio_hash_cache) > 512:
            self._audio_hash_cache.clear()
        self._audio_hash_cache[key] = digest
        return digest

    def _prompt_cache_key(self, reference_audio_path: str, ref_text: str, method: str) -> str:
        audio_sha = self._hash_audio_file(reference_audio_path)
        norm_text = ref_text if method == "audio_text" else ""
        raw = json.dumps(
            {
                "schema": PROMPT_CACHE_SCHEMA_VERSION,
                "model_size": self.model_size,
                "model_dir_name": self.model_dir.name,
                "method": method,
                "audio_sha256": audio_sha,
                "ref_text": norm_text,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _prompt_disk_path(self, cache_key: str) -> Path | None:
        if self.prompt_cache_dir is None:
            return None
        safe_size = self.model_size.lower().replace("/", "_").replace("\\", "_")
        return self.prompt_cache_dir / f"{safe_size}_{cache_key[:24]}.pt"

    def _evict_disk_prompt_cache(self) -> None:
        if self.prompt_cache_dir is None or not self.prompt_cache_dir.is_dir():
            return
        files: list[tuple[float, int, Path]] = []
        total = 0
        for p in self.prompt_cache_dir.glob("*.pt"):
            try:
                st = p.stat()
                total += st.st_size
                files.append((st.st_mtime, st.st_size, p))
            except OSError:
                continue
        if total <= self.max_disk_cache_bytes:
            return
        files.sort(key=lambda item: item[0])  # oldest first
        for _mtime, sz, p in files:
            if total <= self.max_disk_cache_bytes:
                break
            try:
                p.unlink()
                total -= sz
            except OSError:
                continue

    def _load_prompt_from_disk(self, cache_key: str) -> list[Any] | None:
        path = self._prompt_disk_path(cache_key)
        if path is None or not path.is_file():
            return None
        try:
            import torch

            payload = torch.load(str(path), map_location="cpu", weights_only=True)
            if not isinstance(payload, dict) or payload.get("schema") != PROMPT_CACHE_SCHEMA_VERSION:
                return None
            if payload.get("model_size") != self.model_size:
                return None
            raw_items = payload.get("items")
            if not isinstance(raw_items, list) or not raw_items:
                return None
            device = self._model_device()
            items = [_deserialize_prompt_item(entry, device) for entry in raw_items]
            try:
                os.utime(path, None)
            except OSError:
                pass
            return items
        except Exception:
            try:
                path.unlink()
            except OSError:
                pass
            return None

    def _save_prompt_to_disk(self, cache_key: str, prompt_items: list[Any]) -> None:
        path = self._prompt_disk_path(cache_key)
        if path is None or not prompt_items:
            return
        try:
            import torch

            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema": PROMPT_CACHE_SCHEMA_VERSION,
                "model_size": self.model_size,
                "model_dir_name": self.model_dir.name,
                "items": [_serialize_prompt_item(item) for item in prompt_items],
            }
            tmp_path = path.with_suffix(".pt.tmp")
            torch.save(payload, str(tmp_path))
            os.replace(tmp_path, path)
            self._evict_disk_prompt_cache()
        except Exception:
            pass

    def configure_prompt_cache(
        self,
        *,
        enabled: bool,
        prompt_cache_dir: Path | None,
        max_mb: int,
    ) -> None:
        with self._lock:
            clamped_mb = max(200, int(max_mb or 200))
            self.max_disk_cache_bytes = clamped_mb * 1024 * 1024
            if enabled and prompt_cache_dir is not None:
                self.prompt_cache_dir = Path(prompt_cache_dir)
                self.prompt_cache_dir.mkdir(parents=True, exist_ok=True)
                self._evict_disk_prompt_cache()
            else:
                self.prompt_cache_dir = None

    def disk_prompt_cache_count(self) -> int:
        if self.prompt_cache_dir is None or not self.prompt_cache_dir.is_dir():
            return 0
        try:
            return sum(1 for _ in self.prompt_cache_dir.glob("*.pt"))
        except OSError:
            return 0

    def vram_stats(self) -> dict[str, int]:
        try:
            import torch

            if self.backend == "mps" and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                allocated = 0
                if hasattr(torch, "mps") and hasattr(torch.mps, "current_allocated_memory"):
                    allocated = int(torch.mps.current_allocated_memory() // (1024 * 1024))
                reserved = 0
                if hasattr(torch, "mps") and hasattr(torch.mps, "driver_allocated_memory"):
                    reserved = int(torch.mps.driver_allocated_memory() // (1024 * 1024))
                total = 0
                if hasattr(torch, "mps") and hasattr(torch.mps, "recommended_max_memory"):
                    total = int(torch.mps.recommended_max_memory() // (1024 * 1024))
                return {
                    "vram_allocated_mb": max(allocated, reserved),
                    "vram_reserved_mb": reserved,
                    "vram_total_mb": total,
                }
            if self.backend in {"cuda", "rocm"} and torch.cuda.is_available():
                allocated = int(torch.cuda.memory_allocated() // (1024 * 1024))
                reserved = int(torch.cuda.memory_reserved() // (1024 * 1024))
                try:
                    free_b, total_b = torch.cuda.mem_get_info()
                    total = int(total_b // (1024 * 1024))
                    used = int((total_b - free_b) // (1024 * 1024))
                except Exception:
                    props = torch.cuda.get_device_properties(0)
                    total = int(props.total_memory // (1024 * 1024))
                    used = reserved
                return {
                    "vram_allocated_mb": max(allocated, used if self.model is not None else allocated),
                    "vram_reserved_mb": reserved,
                    "vram_total_mb": total,
                }
        except Exception:
            pass
        return {"vram_allocated_mb": 0, "vram_reserved_mb": 0, "vram_total_mb": 0}

    def load(self) -> Any:
        if self.model is not None:
            return self.model
        with self._lock:
            if self.model is not None:
                return self.model
            import torch

            # Guard against transformers 4.52.1 UnboundLocalError in auto_class_docstring
            # when qwen_tts decorates non-AutoMapping output classes with @auto_docstring.
            try:
                from transformers.utils import args_doc as _args_doc

                _orig_auto_class = _args_doc.auto_class_docstring

                def _safe_auto_class(cls, *args, **kwargs):
                    try:
                        return _orig_auto_class(cls, *args, **kwargs)
                    except UnboundLocalError:
                        return cls

                _args_doc.auto_class_docstring = _safe_auto_class
            except Exception:
                pass
            from qwen_tts import Qwen3TTSModel

            if self.backend in {"cuda", "rocm"}:
                if not torch.cuda.is_available():
                    raise RuntimeError(f"{self.backend.upper()} 后端未检测到可用 GPU")
                device_map = "cuda:0"
                dtype = torch.bfloat16
            elif self.backend == "mps":
                if not (hasattr(torch.backends, "mps") and torch.backends.mps.is_available()):
                    raise RuntimeError("Apple MPS 后端未检测到可用的 Apple Silicon GPU")
                device_map = "mps"
                dtype = torch.float16
            else:
                device_map = "cpu"
                dtype = torch.float32

            # Unified SDPA preference across CUDA / ROCm / MPS / CPU, with automatic fallback to eager.
            attn_candidates = ("sdpa", "eager")
            last_exc: Exception | None = None
            for attn_impl in attn_candidates:
                try:
                    self.model = Qwen3TTSModel.from_pretrained(
                        str(self.model_dir),
                        device_map=device_map,
                        dtype=dtype,
                        attn_implementation=attn_impl,
                    )
                    self.attn_implementation = attn_impl
                    break
                except Exception as exc:
                    last_exc = exc
                    if attn_impl == attn_candidates[-1]:
                        raise
            if self.model is None and last_exc is not None:
                raise last_exc
            self.last_active_ts = time.time()
            return self.model

    def _clear_gpu_cache(self) -> None:
        try:
            import torch

            gc.collect()
            if self.backend == "mps":
                if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                    torch.mps.empty_cache()
            elif torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            gc.collect()

    def unload(self) -> None:
        with self._lock:
            self.model = None
            self.attn_implementation = ""
            self._clone_prompts.clear()
            self._clear_gpu_cache()

    def _get_or_create_prompt(
        self,
        model: Any,
        reference_audio_path: str,
        reference_text: str,
        clone_method: str,
    ) -> list[Any]:
        if not reference_audio_path or not Path(reference_audio_path).is_file():
            raise RuntimeError("Qwen3-TTS 声音克隆需要有效的参考音频文件")
        method = str(clone_method or "audio_only")
        ref_text = str(reference_text or "").strip()
        if method == "audio_text" and not ref_text:
            raise RuntimeError("音频+原文克隆模式需要提供对应的参考文本")
        if method not in {"audio_only", "audio_text"}:
            raise RuntimeError(f"未知的声音克隆方式：{method}")

        cache_key = self._prompt_cache_key(reference_audio_path, ref_text, method)
        prompt = self._clone_prompts.get(cache_key)
        if prompt is not None:
            self._clone_prompts.move_to_end(cache_key)
            return prompt

        disk_prompt = self._load_prompt_from_disk(cache_key)
        if disk_prompt is not None:
            self._clone_prompts[cache_key] = disk_prompt
            self._clone_prompts.move_to_end(cache_key)
            while len(self._clone_prompts) > self._max_clone_prompts:
                self._clone_prompts.popitem(last=False)
            return disk_prompt

        prompt_args: dict[str, Any] = {
            "ref_audio": reference_audio_path,
            "x_vector_only_mode": method == "audio_only",
        }
        if method == "audio_text":
            prompt_args["ref_text"] = ref_text
        prompt = model.create_voice_clone_prompt(**prompt_args)
        self._save_prompt_to_disk(cache_key, prompt)
        self._clone_prompts[cache_key] = prompt
        self._clone_prompts.move_to_end(cache_key)
        while len(self._clone_prompts) > self._max_clone_prompts:
            self._clone_prompts.popitem(last=False)
        return prompt

    def synthesize(
        self,
        text: str,
        speed: float,
        clone_method: str,
        reference_audio_path: str,
        reference_text: str,
    ) -> bytes:
        model = self.load()
        with self._lock:
            self.last_active_ts = time.time()
            prompt = self._get_or_create_prompt(model, reference_audio_path, reference_text, clone_method)
            wavs, sample_rate = model.generate_voice_clone(
                text=text,
                language="Chinese",
                voice_clone_prompt=prompt,
            )
            self.last_active_ts = time.time()
        return make_wav_bytes(wavs[0], sample_rate)

    def synthesize_batch(self, items: list[dict[str, Any]]) -> list[bytes]:
        if not items:
            return []
        if len(items) == 1:
            it = items[0]
            return [
                self.synthesize(
                    text=str(it["text"]),
                    speed=float(it.get("speed", 1.0)),
                    clone_method=str(it.get("clone_method", "audio_only")),
                    reference_audio_path=str(it.get("reference_audio_path") or it.get("reference_audio") or ""),
                    reference_text=str(it.get("reference_text", "")),
                )
            ]

        model = self.load()
        with self._lock:
            self.last_active_ts = time.time()
            texts: list[str] = []
            prompt_items: list[Any] = []
            for it in items:
                prompt = self._get_or_create_prompt(
                    model,
                    str(it.get("reference_audio_path") or it.get("reference_audio") or ""),
                    str(it.get("reference_text", "")),
                    str(it.get("clone_method", "audio_only")),
                )
                texts.append(str(it["text"]))
                prompt_items.append(prompt[0] if isinstance(prompt, list) else prompt)

            try:
                wavs, sample_rate = model.generate_voice_clone(
                    text=texts,
                    language="Chinese",
                    voice_clone_prompt=prompt_items,
                )
                if len(wavs) != len(texts):
                    raise RuntimeError(f"批量推理输出数量不匹配：{len(wavs)} != {len(texts)}")
                self.last_active_ts = time.time()
                return [make_wav_bytes(w, sample_rate) for w in wavs]
            except Exception:
                # Automatic OOM / compatibility fallback to sequential single-item synthesis.
                self._clear_gpu_cache()
                results: list[bytes] = []
                for text_i, p_item in zip(texts, prompt_items):
                    wavs, sample_rate = model.generate_voice_clone(
                        text=text_i,
                        language="Chinese",
                        voice_clone_prompt=[p_item],
                    )
                    results.append(make_wav_bytes(wavs[0], sample_rate))
                self.last_active_ts = time.time()
                return results


def make_wav_bytes(audio: Any, sample_rate: int) -> bytes:
    import numpy as np

    if hasattr(audio, "detach"):
        audio = audio.detach().float().cpu().numpy()
    samples = np.asarray(audio).reshape(-1)
    samples = np.clip(samples, -1.0, 1.0)
    pcm = (samples * 32767.0).astype(np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(sample_rate))
        out.writeframes(pcm)
    return buf.getvalue()


class SidecarHandler(BaseHTTPRequestHandler):
    runtime: QwenRuntime
    server_ref: ThreadingHTTPServer

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/health":
            stats = self.runtime.vram_stats()
            self._json(
                {
                    "ok": True,
                    "model_loaded": self.runtime.model is not None,
                    "model_dir": str(self.runtime.model_dir),
                    "model_size": self.runtime.model_size,
                    "attn_implementation": self.runtime.attn_implementation,
                    "backend": self.runtime.backend,
                    "cached_prompts": len(self.runtime._clone_prompts),
                    "max_cached_prompts": self.runtime._max_clone_prompts,
                    "disk_cached_prompts": self.runtime.disk_prompt_cache_count(),
                    "last_active_ts": self.runtime.last_active_ts,
                    **stats,
                }
            )
            return
        self.send_error(404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/synthesize":
                audio = self.runtime.synthesize(
                    text=str(body["text"]),
                    speed=float(body.get("speed", 1.0)),
                    clone_method=str(body.get("clone_method", "audio_only")),
                    reference_audio_path=str(body.get("reference_audio_path") or body.get("reference_audio") or ""),
                    reference_text=str(body.get("reference_text", "")),
                )
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(audio)))
                self.end_headers()
                self.wfile.write(audio)
                return
            if self.path == "/synthesize_batch":
                items = list(body.get("items") or [])
                audios = self.runtime.synthesize_batch(items)
                self._json(
                    {
                        "ok": True,
                        "audios_b64": [base64.b64encode(a).decode("ascii") for a in audios],
                    }
                )
                return
            if self.path == "/prompt_cache_config":
                enabled = bool(body.get("enabled", True))
                raw_dir = str(body.get("prompt_cache_dir") or "").strip()
                max_mb = max(200, int(body.get("max_mb", 200) or 200))
                self.runtime.configure_prompt_cache(
                    enabled=enabled,
                    prompt_cache_dir=Path(raw_dir) if raw_dir else None,
                    max_mb=max_mb,
                )
                self._json(
                    {
                        "ok": True,
                        "enabled": self.runtime.prompt_cache_dir is not None,
                        "max_mb": int(self.runtime.max_disk_cache_bytes // (1024 * 1024)),
                        "disk_cached_prompts": self.runtime.disk_prompt_cache_count(),
                    }
                )
                return
            if self.path == "/unload":
                self.runtime.unload()
                self._json({"ok": True})
                return
            if self.path == "/shutdown":
                self._json({"ok": True})
                threading.Thread(target=self._shutdown, daemon=True).start()
                return
            self.send_error(404)
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, status=500)

    def _shutdown(self) -> None:
        self.runtime.unload()
        self.server_ref.shutdown()

    def _json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main() -> None:
    parser = argparse.ArgumentParser(description="Qwen3-TTS Isolated GPU/CPU Sidecar")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--model-size", default="")
    parser.add_argument("--tokenizer-dir", type=Path)
    parser.add_argument("--prompt-cache-dir", type=Path)
    parser.add_argument("--prompt-cache-max-mb", type=int, default=200)
    parser.add_argument("--backend", choices=("cuda", "rocm", "mps", "cpu"), default="cuda")
    parser.add_argument("--preload", action="store_true")
    args = parser.parse_args()

    runtime = QwenRuntime(
        args.model_dir,
        args.tokenizer_dir,
        args.backend,
        model_size=args.model_size,
        prompt_cache_dir=args.prompt_cache_dir,
        max_disk_cache_bytes=max(200, int(args.prompt_cache_max_mb or 200)) * 1024 * 1024,
    )
    if args.preload:
        runtime.load()

    class BoundHandler(SidecarHandler):
        pass

    server = ThreadingHTTPServer(("127.0.0.1", args.port), BoundHandler)
    BoundHandler.runtime = runtime
    BoundHandler.server_ref = server
    try:
        server.serve_forever()
    finally:
        runtime.unload()
        server.server_close()


if __name__ == "__main__":
    main()

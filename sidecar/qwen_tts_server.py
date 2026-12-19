"""Isolated Qwen3-TTS GPU Sidecar Worker (runs in portable CUDA, ROCm, or Apple MPS Python).

Never imported by the FastAPI main process or PySide6 shell.
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import threading
import time
import wave
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


class QwenRuntime:
    def __init__(self, model_dir: Path, tokenizer_dir: Path | None, backend: str) -> None:
        self.model_dir = model_dir
        self.tokenizer_dir = tokenizer_dir
        self.backend = backend
        self.model = None
        self._clone_prompts: OrderedDict[tuple[str, str, str], Any] = OrderedDict()
        self._max_clone_prompts = 6
        self._lock = threading.Lock()
        self.last_active_ts = time.time()

    def vram_stats(self) -> dict[str, int]:
        if self.backend == "cpu":
            return {"vram_allocated_mb": 0, "vram_reserved_mb": 0, "vram_total_mb": 0}
        try:
            import torch

            if self.backend == "mps":
                if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                    allocated = 0
                    reserved = 0
                    total = 0
                    if hasattr(torch, "mps"):
                        if hasattr(torch.mps, "current_allocated_memory"):
                            allocated = int(torch.mps.current_allocated_memory() // (1024 * 1024))
                        if hasattr(torch.mps, "driver_allocated_memory"):
                            reserved = int(torch.mps.driver_allocated_memory() // (1024 * 1024))
                        if hasattr(torch.mps, "recommended_max_memory"):
                            total = int(torch.mps.recommended_max_memory() // (1024 * 1024))
                    return {
                        "vram_allocated_mb": max(allocated, reserved if self.model is not None else allocated),
                        "vram_reserved_mb": reserved,
                        "vram_total_mb": total,
                    }
                return {"vram_allocated_mb": 0, "vram_reserved_mb": 0, "vram_total_mb": 0}

            if torch.cuda.is_available():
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

            self.model = Qwen3TTSModel.from_pretrained(
                str(self.model_dir),
                device_map=device_map,
                dtype=dtype,
                attn_implementation="eager" if self.backend == "cuda" else "sdpa",
            )
            self.last_active_ts = time.time()
            return self.model

    def unload(self) -> None:
        with self._lock:
            self.model = None
            self._clone_prompts.clear()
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
            if not reference_audio_path or not Path(reference_audio_path).is_file():
                raise RuntimeError("Qwen3-TTS 声音克隆需要有效的参考音频文件")
            method = str(clone_method or "audio_only")
            ref_text = str(reference_text or "").strip()
            if method == "audio_text" and not ref_text:
                raise RuntimeError("音频+原文克隆模式需要提供对应的参考文本")
            if method not in {"audio_only", "audio_text"}:
                raise RuntimeError(f"未知的声音克隆方式：{method}")

            cache_key = (reference_audio_path, ref_text if method == "audio_text" else "", method)
            prompt = self._clone_prompts.get(cache_key)
            if prompt is None:
                prompt_args: dict[str, Any] = {
                    "ref_audio": reference_audio_path,
                    "x_vector_only_mode": method == "audio_only",
                }
                if method == "audio_text":
                    prompt_args["ref_text"] = ref_text
                prompt = model.create_voice_clone_prompt(**prompt_args)
                self._clone_prompts[cache_key] = prompt
                self._clone_prompts.move_to_end(cache_key)
                while len(self._clone_prompts) > self._max_clone_prompts:
                    self._clone_prompts.popitem(last=False)
            else:
                self._clone_prompts.move_to_end(cache_key)

            wavs, sample_rate = model.generate_voice_clone(
                text=text,
                language="Chinese",
                voice_clone_prompt=prompt,
            )
            self.last_active_ts = time.time()
        return make_wav_bytes(wavs[0], sample_rate)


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
                    "backend": self.runtime.backend,
                    "cached_prompts": len(self.runtime._clone_prompts),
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
    parser = argparse.ArgumentParser(description="Qwen3-TTS Isolated GPU Sidecar")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--tokenizer-dir", type=Path)
    parser.add_argument("--backend", choices=("cuda", "rocm", "mps", "cpu"), default="cuda")
    parser.add_argument("--preload", action="store_true")
    args = parser.parse_args()

    runtime = QwenRuntime(args.model_dir, args.tokenizer_dir, args.backend)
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

"""GPU runtime detection, Qwen3 Sidecar lifecycle, VRAM telemetry, and idle auto-unload."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from backend.config import cache_dir, data_dir, project_root, sidecar_script_path
from backend.db.connection import Database
from backend.ws_hub import EventHub


def detect_preferred_gpu_backend() -> str:
    if os.name == "nt" and shutil.which("nvidia-smi"):
        return "cuda"
    if shutil.which("rocminfo") or os.environ.get("ROCM_PATH") or os.environ.get("HIP_PATH"):
        return "rocm"
    root = project_root()
    if (root / "runtime_cuda" / "python" / "python.exe").is_file():
        return "cuda"
    if (root / "runtime_rocm" / "python" / "python.exe").is_file():
        return "rocm"
    return "cuda"


def build_sidecar_env(backend: str) -> dict[str, str]:
    env = {k.upper(): v for k, v in os.environ.items()}
    gpu_cache = cache_dir() / "gpu_runtime" / backend
    for sub in ("kernels", "temp", "matplotlib", "numba"):
        (gpu_cache / sub).mkdir(parents=True, exist_ok=True)
    env["PYTHONUTF8"] = "1"
    env["TEMP"] = str(gpu_cache / "temp")
    env["TMP"] = str(gpu_cache / "temp")
    env["MPLCONFIGDIR"] = str(gpu_cache / "matplotlib")
    env["NUMBA_CACHE_DIR"] = str(gpu_cache / "numba")
    env.setdefault("USE_MODELSCOPE", "false")
    if backend == "cuda":
        env["CUDA_MODULE_LOADING"] = "LAZY"
        env.pop("MIOPEN_USER_DB_PATH", None)
        env.pop("MIOPEN_CUSTOM_CACHE_DIR", None)
    else:
        env["MIOPEN_USER_DB_PATH"] = str(gpu_cache)
        env["MIOPEN_CUSTOM_CACHE_DIR"] = str(gpu_cache / "kernels")
    return env


class ComputeManager:
    """Owns the isolated Qwen3-TTS Sidecar process and broadcasts live VRAM status."""

    def __init__(self, db: Database, events: EventHub) -> None:
        self.db = db
        self.events = events
        self._lock = threading.RLock()
        self._process: subprocess.Popen[bytes] | None = None
        self._port = 0
        self._state = "idle"  # idle | loading | ready | busy | unloading
        self._loaded_model = ""  # "0.6B" | "1.7B" | ""
        self._backend = ""
        self._vram_used_mb = 0
        self._vram_total_mb = 0
        self._cached_prompts = 0
        self._last_active = time.monotonic()
        self._stop_monitor = threading.Event()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def diagnostics(self) -> dict[str, Any]:
        root = project_root()
        models_dir = root / "models"
        cuda_py = root / "runtime_cuda" / "python" / "python.exe"
        rocm_py = root / "runtime_rocm" / "python" / "python.exe"
        return {
            "detected_backend": detect_preferred_gpu_backend(),
            "cuda_runtime_ready": cuda_py.is_file(),
            "cuda_python_path": str(cuda_py),
            "rocm_runtime_ready": rocm_py.is_file(),
            "rocm_python_path": str(rocm_py),
            "models_dir": str(models_dir),
            "model_06b_ready": (models_dir / "Qwen3-TTS-12Hz-0.6B-Base" / "config.json").is_file(),
            "model_17b_ready": (models_dir / "Qwen3-TTS-12Hz-1.7B-Base" / "config.json").is_file(),
            "tokenizer_ready": (models_dir / "Qwen3-TTS-Tokenizer-12Hz").is_dir(),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "loaded_model": self._loaded_model,
                "backend": self._backend or detect_preferred_gpu_backend(),
                "vram_used_mb": self._vram_used_mb,
                "vram_total_mb": self._vram_total_mb,
                "cached_prompts": self._cached_prompts,
                "diagnostics": self.diagnostics(),
            }

    def _emit_status(self) -> None:
        self.events.emit_sync("compute.status_updated", self.status())

    def _locate_runtime(self, model_size: str, requested_backend: str) -> tuple[str, Path, Path, Path]:
        backend = detect_preferred_gpu_backend() if requested_backend in {"", "auto"} else requested_backend
        root = project_root()
        runtime_dir = root / ("runtime_cuda" if backend == "cuda" else "runtime_rocm")
        py_exe = runtime_dir / "python" / "python.exe"
        if not py_exe.is_file():
            # Fallback to the other runtime if present
            alt_backend = "rocm" if backend == "cuda" else "cuda"
            alt_py = root / ("runtime_cuda" if alt_backend == "cuda" else "runtime_rocm") / "python" / "python.exe"
            if requested_backend in {"", "auto"} and alt_py.is_file():
                backend = alt_backend
                py_exe = alt_py
            else:
                raise RuntimeError(f"未找到 {backend.upper()} 便携 Python 运行时：{py_exe}")

        model_dir = root / "models" / f"Qwen3-TTS-12Hz-{model_size}-Base"
        if not (model_dir / "config.json").is_file():
            raise RuntimeError(f"未找到 Qwen3-TTS {model_size} Base 模型目录：{model_dir}")
        tokenizer_dir = root / "models" / "Qwen3-TTS-Tokenizer-12Hz"
        return backend, py_exe, model_dir, tokenizer_dir

    def _request_sidecar(self, endpoint: str, payload: dict[str, Any] | None = None, timeout: float = 240.0) -> bytes:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self._port}{endpoint}",
            data=data,
            method="POST" if data is not None else "GET",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                body = json.loads(exc.read().decode("utf-8"))
                detail = str(body.get("error", ""))
            except Exception:
                pass
            raise RuntimeError(detail or f"Qwen3 Sidecar HTTP {exc.code}") from exc

    def _ensure_sidecar(self, model_size: str, requested_backend: str) -> None:
        backend, py_exe, model_dir, tokenizer_dir = self._locate_runtime(model_size, requested_backend)
        with self._lock:
            if (
                self._process is not None
                and self._process.poll() is None
                and self._loaded_model == model_size
                and self._backend == backend
            ):
                return
        if self._process is not None:
            self.release_vram()

        with self._lock:
            self._state = "loading"
            self._loaded_model = model_size
            self._backend = backend
            self._emit_status()

            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                self._port = probe.getsockname()[1]

            script = sidecar_script_path()
            cmd = [
                str(py_exe),
                str(script),
                "--port",
                str(self._port),
                "--model-dir",
                str(model_dir),
                "--backend",
                backend,
            ]
            if tokenizer_dir.is_dir():
                cmd.extend(["--tokenizer-dir", str(tokenizer_dir)])

            log_dir = data_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"qwen-{backend}.log"
            with log_path.open("ab") as log_file:
                self._process = subprocess.Popen(
                    cmd,
                    cwd=str(project_root()),
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=log_file,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env=build_sidecar_env(backend),
                )

            deadline = time.monotonic() + 180.0
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    self._process = None
                    self._state = "idle"
                    self._loaded_model = ""
                    self._emit_status()
                    raise RuntimeError(f"Qwen3 Sidecar 启动失败，请查看日志：{log_path}")
                try:
                    raw = self._request_sidecar("/health", None, timeout=2.0)
                    info = json.loads(raw.decode("utf-8"))
                    self._vram_used_mb = int(info.get("vram_allocated_mb") or 0)
                    self._vram_total_mb = int(info.get("vram_total_mb") or 0)
                    self._cached_prompts = int(info.get("cached_prompts") or 0)
                    self._state = "ready"
                    self._last_active = time.monotonic()
                    self._emit_status()
                    return
                except Exception:
                    time.sleep(0.3)

        self.release_vram()
        raise RuntimeError("Qwen3 Sidecar 启动超时")

    def synthesize_qwen(
        self,
        *,
        model_size: str,
        backend: str,
        text: str,
        speed: float,
        clone_method: str,
        reference_audio_path: str,
        reference_text: str,
    ) -> bytes:
        with self._lock:
            self._ensure_sidecar(model_size, backend)
            self._state = "busy"
            self._last_active = time.monotonic()
            self._emit_status()
            try:
                audio = self._request_sidecar(
                    "/synthesize",
                    {
                        "text": text,
                        "speed": round(float(speed), 2),
                        "clone_method": clone_method,
                        "reference_audio_path": reference_audio_path,
                        "reference_text": reference_text,
                    },
                    timeout=240.0,
                )
                self._refresh_health_unlocked()
                self._state = "ready"
                self._last_active = time.monotonic()
                self._emit_status()
                return audio
            except Exception:
                self._state = "ready" if (self._process and self._process.poll() is None) else "idle"
                self._emit_status()
                raise

    def _refresh_health_unlocked(self) -> None:
        if self._process is None or self._process.poll() is not None:
            return
        try:
            raw = self._request_sidecar("/health", None, timeout=2.0)
            info = json.loads(raw.decode("utf-8"))
            self._vram_used_mb = int(info.get("vram_allocated_mb") or 0)
            self._vram_total_mb = int(info.get("vram_total_mb") or 0)
            self._cached_prompts = int(info.get("cached_prompts") or 0)
        except Exception:
            pass

    def release_vram(self) -> dict[str, Any]:
        with self._lock:
            proc = self._process
            if proc is None:
                self._state = "idle"
                self._loaded_model = ""
                self._vram_used_mb = 0
                self._cached_prompts = 0
                self._emit_status()
                return self.status()
            self._state = "unloading"
            self._emit_status()
            self._process = None
            try:
                self._request_sidecar("/shutdown", {}, timeout=3.0)
            except Exception:
                pass
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
            self._state = "idle"
            self._loaded_model = ""
            self._vram_used_mb = 0
            self._cached_prompts = 0
            self._emit_status()
            return self.status()

    def _monitor_loop(self) -> None:
        while not self._stop_monitor.wait(15.0):
            try:
                idle_min = float(self.db.get_setting("vram_idle_unload_minutes", 10) or 0)
                with self._lock:
                    if self._process is None or self._state != "ready":
                        continue
                    if self._process.poll() is not None:
                        self._process = None
                        self._state = "idle"
                        self._loaded_model = ""
                        self._vram_used_mb = 0
                        self._emit_status()
                        continue
                    self._refresh_health_unlocked()
                    if idle_min > 0 and (time.monotonic() - self._last_active) >= idle_min * 60.0:
                        self.release_vram()
                    else:
                        self._emit_status()
            except Exception:
                pass

    def shutdown(self) -> None:
        self._stop_monitor.set()
        self.release_vram()

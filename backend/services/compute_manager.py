"""GPU runtime detection, Qwen3 Sidecar lifecycle, VRAM telemetry, and idle auto-unload."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from backend.config import cache_dir, data_dir, project_root, sidecar_script_path
from backend.db.connection import Database
from backend.ws_hub import EventHub

VALID_GPU_BACKENDS = ("auto", "cuda", "rocm", "mps", "cpu")
GPU_VENDOR_NVIDIA = 0x10DE
GPU_VENDOR_AMD = 0x1002
GPU_VENDOR_INTEL = 0x8086
GPU_VENDOR_APPLE = 0x106B
DXGI_ADAPTER_FLAG_SOFTWARE = 0x2

_AMD_INTEGRATED_NAME_RE = re.compile(
    r"^(?:amd\s+)?radeon(?:\(tm\))?\s+graphics$"
    r"|\bradeon(?:\(tm\))?\s+(?:vega\s+\d+|6[168]0m|7[468]0m|8[4689]0m)\b"
    r"|\bradeon\s+r[2-7]\s+graphics\b",
    re.IGNORECASE,
)
_AMD_DISCRETE_HINT_RE = re.compile(
    r"\b(?:rx|pro|vii|fury|r9|w[567]\d{3}|mi\d+)\b",
    re.IGNORECASE,
)


def _vendor_name(vendor_id: int) -> str:
    if vendor_id == GPU_VENDOR_NVIDIA:
        return "nvidia"
    if vendor_id == GPU_VENDOR_AMD:
        return "amd"
    if vendor_id == GPU_VENDOR_INTEL:
        return "intel"
    if vendor_id == GPU_VENDOR_APPLE:
        return "apple"
    return "other"


def _is_discrete_gpu(vendor: str, name: str, vram_mb: int) -> bool:
    low_name = name.strip().lower()
    if any(tok in low_name for tok in ("basic render", "basic display", "virtual", "remote display")):
        return False
    if vendor == "nvidia":
        return vram_mb >= 512 or any(
            tok in low_name for tok in ("geforce", "rtx", "gtx", "quadro", "tesla", "titan", "nvidia")
        )
    if vendor == "amd":
        if _AMD_INTEGRATED_NAME_RE.search(name):
            return False
        if vram_mb >= 2048:
            return True
        if vram_mb >= 1024 and _AMD_DISCRETE_HINT_RE.search(name):
            return True
        return False
    if vendor == "intel":
        return vram_mb >= 2048 and "arc" in low_name
    return False


def enumerate_windows_gpus() -> list[dict[str, Any]]:
    """Enumerate active hardware display adapters on Windows via DXGI (pure ctypes, <2ms)."""
    if os.name != "nt":
        return []
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", wintypes.WCHAR * 128),
            ("VendorId", wintypes.UINT),
            ("DeviceId", wintypes.UINT),
            ("SubSysId", wintypes.UINT),
            ("Revision", wintypes.UINT),
            ("DedicatedVideoMemory", ctypes.c_size_t),
            ("DedicatedSystemMemory", ctypes.c_size_t),
            ("SharedSystemMemory", ctypes.c_size_t),
            ("AdapterLuid", LUID),
            ("Flags", wintypes.UINT),
        ]

    iid_factory1 = GUID(
        0x770AAE78,
        0xF26F,
        0x4DBA,
        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
    )
    dxgi = ctypes.windll.dxgi  # type: ignore[attr-defined]
    factory = ctypes.c_void_p()
    hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid_factory1), ctypes.byref(factory))
    if hr != 0 or not factory.value:
        raise OSError(f"CreateDXGIFactory1 failed: 0x{hr & 0xFFFFFFFF:08X}")

    release_fn = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
    vtbl = ctypes.cast(ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    enum_adapters1 = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
    )(vtbl[12])

    dedup: dict[tuple[int, int, str], dict[str, Any]] = {}
    try:
        idx = 0
        while True:
            adapter = ctypes.c_void_p()
            hr = enum_adapters1(factory, idx, ctypes.byref(adapter))
            if hr != 0 or not adapter.value:
                break
            idx += 1
            avtbl = ctypes.cast(
                ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p)
            )
            try:
                get_desc1 = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_ADAPTER_DESC1)
                )(avtbl[10])
                desc = DXGI_ADAPTER_DESC1()
                if get_desc1(adapter, ctypes.byref(desc)) != 0:
                    continue
                if desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE:
                    continue
                name = str(desc.Description).strip()
                vendor_id = int(desc.VendorId)
                device_id = int(desc.DeviceId)
                vram_mb = int(desc.DedicatedVideoMemory // (1024 * 1024))
                vendor = _vendor_name(vendor_id)
                key = (vendor_id, device_id, name)
                prev = dedup.get(key)
                if prev is None or vram_mb > prev["vram_mb"]:
                    dedup[key] = {
                        "name": name,
                        "vendor": vendor,
                        "vendor_id": vendor_id,
                        "device_id": device_id,
                        "vram_mb": vram_mb,
                        "is_discrete": _is_discrete_gpu(vendor, name, vram_mb),
                    }
            finally:
                release_fn(avtbl[2])(adapter)
    finally:
        release_fn(vtbl[2])(factory)

    return sorted(dedup.values(), key=lambda g: (not g["is_discrete"], -g["vram_mb"], g["name"]))


def enumerate_macos_gpus() -> list[dict[str, Any]]:
    """Detect Apple Silicon (M-series) Metal/MPS unified GPU on macOS."""
    if sys.platform != "darwin":
        return []
    if platform.machine().lower() not in {"arm64", "aarch64"}:
        return []
    chip_name = "Apple Silicon"
    mem_mb = 0
    try:
        proc = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            chip_name = proc.stdout.strip()
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            mem_mb = int(int(proc.stdout.strip()) // (1024 * 1024))
    except Exception:
        pass
    return [
        {
            "name": f"{chip_name} (Apple MPS)",
            "vendor": "apple",
            "vendor_id": GPU_VENDOR_APPLE,
            "device_id": 0,
            "vram_mb": mem_mb,
            "is_discrete": True,
        }
    ]


def classify_gpu_backend(gpus: list[dict[str, Any]]) -> str:
    """Select preferred acceleration backend from enumerated hardware GPUs:
    discrete NVIDIA -> cuda, discrete AMD -> rocm, Apple Silicon -> mps, integrated-only/none -> cpu.
    """
    if any(g.get("vendor") == "nvidia" and g.get("is_discrete") for g in gpus):
        return "cuda"
    if any(g.get("vendor") == "amd" and g.get("is_discrete") for g in gpus):
        return "rocm"
    if any(g.get("vendor") == "apple" and g.get("is_discrete") for g in gpus):
        return "mps"
    return "cpu"


def detect_hardware_gpus() -> list[dict[str, Any]]:
    if os.name == "nt":
        try:
            return enumerate_windows_gpus()
        except Exception:
            return []
    if sys.platform == "darwin":
        try:
            return enumerate_macos_gpus()
        except Exception:
            return []
    return []


def detect_preferred_gpu_backend() -> str:
    if os.name == "nt":
        try:
            gpus = enumerate_windows_gpus()
            return classify_gpu_backend(gpus)
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            gpus = enumerate_macos_gpus()
            return classify_gpu_backend(gpus)
        except Exception:
            return "mps" if platform.machine().lower() in {"arm64", "aarch64"} else "cpu"
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "-L"],
                capture_output=True,
                text=True,
                timeout=3.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and "GPU " in proc.stdout:
                return "cuda"
        except Exception:
            pass
    if shutil.which("rocminfo") or os.environ.get("ROCM_PATH") or os.environ.get("HIP_PATH"):
        return "rocm"
    return "cpu"


def normalize_gpu_backend_setting(value: Any) -> str:
    raw = str(value or "auto").strip().lower()
    return raw if raw in VALID_GPU_BACKENDS else "auto"


def _find_runtime_python(root: Path, runtime_name: str) -> Path:
    base = root / runtime_name / "python"
    if os.name == "nt":
        return base / "python.exe"
    for rel in ("bin/python3", "bin/python", "python.exe"):
        candidate = base / rel
        if candidate.is_file():
            return candidate
    return base / "bin" / "python3"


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
        env.pop("PYTORCH_ENABLE_MPS_FALLBACK", None)
    elif backend == "rocm":
        env["MIOPEN_USER_DB_PATH"] = str(gpu_cache)
        env["MIOPEN_CUSTOM_CACHE_DIR"] = str(gpu_cache / "kernels")
        env.pop("PYTORCH_ENABLE_MPS_FALLBACK", None)
    elif backend == "mps":
        env["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
        env.pop("CUDA_MODULE_LOADING", None)
        env.pop("MIOPEN_USER_DB_PATH", None)
        env.pop("MIOPEN_CUSTOM_CACHE_DIR", None)
    else:
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["HIP_VISIBLE_DEVICES"] = ""
        env.pop("CUDA_MODULE_LOADING", None)
        env.pop("MIOPEN_USER_DB_PATH", None)
        env.pop("MIOPEN_CUSTOM_CACHE_DIR", None)
        env.pop("PYTORCH_ENABLE_MPS_FALLBACK", None)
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
        self._max_cached_prompts = 64
        self._disk_cached_prompts = 0
        self._attn_implementation = ""
        self._last_active = time.monotonic()
        self._stop_monitor = threading.Event()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def configured_backend(self) -> str:
        return normalize_gpu_backend_setting(self.db.get_setting("default_gpu_backend", "auto"))

    def resolve_effective_backend(self, requested_backend: str = "") -> str:
        req = str(requested_backend or "").strip().lower()
        if req in {"cuda", "rocm", "mps", "cpu"}:
            return req
        configured = self.configured_backend()
        if configured in {"cuda", "rocm", "mps", "cpu"}:
            return configured
        return detect_preferred_gpu_backend()

    def diagnostics(self) -> dict[str, Any]:
        root = project_root()
        models_dir = root / "models"
        cuda_py = _find_runtime_python(root, "runtime_cuda")
        rocm_py = _find_runtime_python(root, "runtime_rocm")
        mps_py = _find_runtime_python(root, "runtime_mps")
        gpus = detect_hardware_gpus()
        detected = classify_gpu_backend(gpus) if gpus else detect_preferred_gpu_backend()
        configured = self.configured_backend()
        effective = configured if configured in {"cuda", "rocm", "mps", "cpu"} else detected
        return {
            "detected_backend": detected,
            "configured_backend": configured,
            "effective_backend": effective,
            "detected_gpus": gpus,
            "cuda_runtime_ready": cuda_py.is_file(),
            "cuda_python_path": str(cuda_py),
            "rocm_runtime_ready": rocm_py.is_file(),
            "rocm_python_path": str(rocm_py),
            "mps_runtime_ready": mps_py.is_file(),
            "mps_python_path": str(mps_py),
            "models_dir": str(models_dir),
            "model_06b_ready": (models_dir / "Qwen3-TTS-12Hz-0.6B-Base" / "config.json").is_file(),
            "model_17b_ready": (models_dir / "Qwen3-TTS-12Hz-1.7B-Base" / "config.json").is_file(),
            "tokenizer_ready": (models_dir / "Qwen3-TTS-Tokenizer-12Hz").is_dir(),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            diag = self.diagnostics()
            return {
                "state": self._state,
                "loaded_model": self._loaded_model,
                "backend": self._backend or diag["effective_backend"],
                "vram_used_mb": self._vram_used_mb,
                "vram_total_mb": self._vram_total_mb,
                "cached_prompts": self._cached_prompts,
                "max_cached_prompts": self._max_cached_prompts,
                "disk_cached_prompts": self._disk_cached_prompts,
                "attn_implementation": self._attn_implementation,
                "diagnostics": diag,
            }

    def on_backend_setting_changed(self, *, can_unload: bool = True) -> dict[str, Any]:
        with self._lock:
            effective = self.resolve_effective_backend("")
            if (
                can_unload
                and self._process is not None
                and self._state == "ready"
                and self._backend
                and self._backend != effective
            ):
                return self.release_vram()
            if self._process is None:
                self._backend = ""
            self._emit_status()
            return self.status()

    def on_prompt_cache_setting_changed(self) -> dict[str, Any]:
        with self._lock:
            enabled = bool(self.db.get_setting("prompt_disk_cache_enabled", True))
            max_mb = max(200, int(self.db.get_setting("prompt_disk_cache_max_mb", 200) or 200))
            prompt_dir = cache_dir() / "voice_prompts"
            if self._process is not None and self._process.poll() is None:
                try:
                    raw = self._request_sidecar(
                        "/prompt_cache_config",
                        {
                            "enabled": enabled,
                            "prompt_cache_dir": str(prompt_dir) if enabled else "",
                            "max_mb": max_mb,
                        },
                        timeout=5.0,
                    )
                    info = json.loads(raw.decode("utf-8"))
                    self._disk_cached_prompts = int(info.get("disk_cached_prompts") or 0)
                    self._emit_status()
                except Exception:
                    pass
            return self.status()

    def _emit_status(self) -> None:
        self.events.emit_sync("compute.status_updated", self.status())

    def _locate_runtime(self, model_size: str, requested_backend: str) -> tuple[str, Path, Path, Path]:
        backend = self.resolve_effective_backend(requested_backend)
        root = project_root()
        cuda_py = _find_runtime_python(root, "runtime_cuda")
        rocm_py = _find_runtime_python(root, "runtime_rocm")
        mps_py = _find_runtime_python(root, "runtime_mps")
        if backend == "cuda":
            py_exe = cuda_py
            if not py_exe.is_file():
                raise RuntimeError(
                    f"未找到 CUDA 便携 Python 运行时：{py_exe}（如本机非 NVIDIA 显卡，请在系统设置中切换加速框架）"
                )
        elif backend == "rocm":
            py_exe = rocm_py
            if not py_exe.is_file():
                raise RuntimeError(
                    f"未找到 ROCm 便携 Python 运行时：{py_exe}（如本机无 AMD 独显，请在系统设置中切换加速框架）"
                )
        elif backend == "mps":
            if mps_py.is_file():
                py_exe = mps_py
            elif sys.platform == "darwin" and not getattr(sys, "frozen", False):
                py_exe = Path(sys.executable)
            else:
                raise RuntimeError(
                    f"未找到 Apple MPS 便携 Python 运行时：{mps_py}（请确保运行在 macOS Apple Silicon 环境并准备 runtime_mps）"
                )
        else:
            # CPU mode can reuse whichever bundled portable Python runtime exists
            if cuda_py.is_file():
                py_exe = cuda_py
            elif rocm_py.is_file():
                py_exe = rocm_py
            elif mps_py.is_file():
                py_exe = mps_py
            elif not getattr(sys, "frozen", False):
                py_exe = Path(sys.executable)
            else:
                raise RuntimeError(
                    f"未找到可用于 CPU 推理的便携 Python 运行时（需存在 {cuda_py}、{rocm_py} 或 {mps_py}）"
                )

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
            disk_cache_enabled = bool(self.db.get_setting("prompt_disk_cache_enabled", True))
            disk_cache_max_mb = max(200, int(self.db.get_setting("prompt_disk_cache_max_mb", 200) or 200))
            cmd = [
                str(py_exe),
                str(script),
                "--port",
                str(self._port),
                "--model-dir",
                str(model_dir),
                "--model-size",
                str(model_size),
                "--prompt-cache-max-mb",
                str(disk_cache_max_mb),
                "--backend",
                backend,
            ]
            if disk_cache_enabled:
                prompt_cache_dir = cache_dir() / "voice_prompts"
                prompt_cache_dir.mkdir(parents=True, exist_ok=True)
                cmd.extend(["--prompt-cache-dir", str(prompt_cache_dir)])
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
                    self._backend = ""
                    self._emit_status()
                    raise RuntimeError(f"Qwen3 Sidecar 启动失败，请查看日志：{log_path}")
                try:
                    raw = self._request_sidecar("/health", None, timeout=2.0)
                    info = json.loads(raw.decode("utf-8"))
                    self._vram_used_mb = int(info.get("vram_allocated_mb") or 0)
                    self._vram_total_mb = int(info.get("vram_total_mb") or 0)
                    self._cached_prompts = int(info.get("cached_prompts") or 0)
                    self._max_cached_prompts = int(info.get("max_cached_prompts") or 64)
                    self._disk_cached_prompts = int(info.get("disk_cached_prompts") or 0)
                    self._attn_implementation = str(info.get("attn_implementation") or "")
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

    def synthesize_qwen_batch(
        self,
        *,
        model_size: str,
        backend: str,
        items: list[dict[str, Any]],
    ) -> list[bytes]:
        if not items:
            return []
        if len(items) == 1:
            it = items[0]
            return [
                self.synthesize_qwen(
                    model_size=model_size,
                    backend=backend,
                    text=str(it["text"]),
                    speed=float(it.get("speed", 1.0)),
                    clone_method=str(it.get("clone_method", "audio_only")),
                    reference_audio_path=str(it.get("reference_audio_path") or ""),
                    reference_text=str(it.get("reference_text") or ""),
                )
            ]
        with self._lock:
            self._ensure_sidecar(model_size, backend)
            self._state = "busy"
            self._last_active = time.monotonic()
            self._emit_status()
            try:
                raw = self._request_sidecar(
                    "/synthesize_batch",
                    {"items": items},
                    timeout=max(240.0, 120.0 * len(items)),
                )
                payload = json.loads(raw.decode("utf-8"))
                audios = [base64.b64decode(b64) for b64 in (payload.get("audios_b64") or [])]
                if len(audios) != len(items):
                    raise RuntimeError(f"Qwen3 批量合成返回数量异常：{len(audios)} != {len(items)}")
                self._refresh_health_unlocked()
                self._state = "ready"
                self._last_active = time.monotonic()
                self._emit_status()
                return audios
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
            self._max_cached_prompts = int(info.get("max_cached_prompts") or 64)
            self._disk_cached_prompts = int(info.get("disk_cached_prompts") or 0)
            self._attn_implementation = str(info.get("attn_implementation") or "")
        except Exception:
            pass

    def release_vram(self) -> dict[str, Any]:
        with self._lock:
            proc = self._process
            if proc is None:
                self._state = "idle"
                self._loaded_model = ""
                self._backend = ""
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
            self._backend = ""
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
                        self._backend = ""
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

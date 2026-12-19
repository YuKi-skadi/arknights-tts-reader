"""Desktop application entry point for Arknights TTS Reader 2.0."""

from __future__ import annotations

import argparse
import os
import sys


def _ensure_stdio_streams() -> None:
    """Prevent PyInstaller --windowed crashes when libraries probe sys.stdout/stderr."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        from backend.config import data_dir

        log_dir = data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stream = (log_dir / "app.log").open("a", encoding="utf-8", buffering=1)
    except Exception:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main() -> int:
    _ensure_stdio_streams()
    parser = argparse.ArgumentParser(description="Arknights TTS Reader 2.0")
    parser.add_argument("--check", action="store_true", help="Run module import & runtime diagnostics check")
    args = parser.parse_args()

    if args.check:
        from backend.app import create_app
        from backend.services.compute_manager import detect_preferred_gpu_backend

        app = create_app(db_file=":memory:")
        diag = app.state.container.compute.diagnostics()
        print("Arknights TTS Reader 2.0 --check OK")
        print(f"Detected GPU backend: {detect_preferred_gpu_backend()}")
        print(f"CUDA runtime ready:   {diag['cuda_runtime_ready']}")
        print(f"ROCm runtime ready:   {diag['rocm_runtime_ready']}")
        print(f"MPS runtime ready:    {diag['mps_runtime_ready']}")
        print(f"Qwen3 0.6B ready:     {diag['model_06b_ready']}")
        print(f"Qwen3 1.7B ready:     {diag['model_17b_ready']}")
        app.state.container.shutdown()
        return 0

    from desktop_shell.shell_app import run_desktop_app

    return run_desktop_app()


if __name__ == "__main__":
    raise SystemExit(main())

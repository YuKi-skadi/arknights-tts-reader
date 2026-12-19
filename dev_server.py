"""Standalone FastAPI backend launcher for frontend development (Vite proxy)."""

from __future__ import annotations

import os
import uvicorn

from backend.app import create_app


def main() -> None:
    os.environ.setdefault("ARK_DEV_NO_AUTH", "1")
    port = int(os.environ.get("ARK_BACKEND_PORT", "18765"))
    app = create_app(session_token=os.environ.get("ARK_SESSION_TOKEN", "dev-token"))
    print(f"Arknights TTS Reader 2.0 Backend Dev Server -> http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()

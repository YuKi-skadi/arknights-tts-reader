"""Thin QWebChannel Native Bridge exposed as window.arkNative to React Studio."""

from __future__ import annotations

import json
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QFileDialog


class NativeBridge(QObject):
    """Exposes desktop-only capabilities cleanly to the WebEngine frontend."""

    fullscreenChanged = Signal(bool)

    def __init__(
        self,
        *,
        api_base_url: str,
        session_token: str,
        on_set_theme: Callable[[str], None] | None = None,
        on_set_fullscreen: Callable[[bool | None], bool] | None = None,
    ) -> None:
        super().__init__()
        self._api_base_url = api_base_url
        self._session_token = session_token
        self._on_set_theme = on_set_theme or (lambda _theme: None)
        self._on_set_fullscreen = on_set_fullscreen or (lambda _val: False)

    @Slot(result=str)
    def getBootstrapInfo(self) -> str:
        return json.dumps(
            {
                "apiBaseUrl": self._api_base_url,
                "sessionToken": self._session_token,
                "isDesktopShell": True,
            },
            ensure_ascii=False,
        )

    @Slot(str)
    def setWindowTheme(self, theme: str) -> None:
        self._on_set_theme(str(theme))

    @Slot(result=bool)
    def toggleFullscreen(self) -> bool:
        return bool(self._on_set_fullscreen(None))

    @Slot(bool, result=bool)
    def setFullscreen(self, enabled: bool) -> bool:
        return bool(self._on_set_fullscreen(bool(enabled)))

    @Slot(str, bool, result=str)
    def pickLocalFile(self, kind: str, multi: bool = False) -> str:
        if kind == "directory":
            chosen = QFileDialog.getExistingDirectory(None, "选择目录")
            return json.dumps([chosen] if chosen else [], ensure_ascii=False)
        filters = {
            "audio": "音频文件 (*.wav *.mp3 *.flac *.ogg *.m4a)",
            "text": "文本文件 (*.txt *.md *.log)",
            "image": "图片文件 (*.png *.jpg *.jpeg *.webp *.gif)",
        }
        flt = filters.get(kind, "所有文件 (*.*)")
        if multi:
            paths, _ = QFileDialog.getOpenFileNames(None, "选择文件", "", flt)
            return json.dumps(paths or [], ensure_ascii=False)
        path, _ = QFileDialog.getOpenFileName(None, "选择文件", "", flt)
        return json.dumps([path] if path else [], ensure_ascii=False)

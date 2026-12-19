"""Thin PySide6 Desktop Shell hosting FastAPI Studio Window, Theme Sync, F11 Fullscreen & Tray."""

from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import urllib.request
from typing import Any

import uvicorn
from PySide6.QtCore import QFile, QIODevice, QObject, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon

from backend.app import create_app
from backend.config import APP_NAME, assets_dir, generate_session_token
from desktop_shell.bridge import NativeBridge


def _inject_qwebchannel_script(view: QWebEngineView) -> None:
    """Inject Qt's bundled qwebchannel.js at DocumentCreation so http:// pages never hit qrc:// blocks."""
    f = QFile(":/qtwebchannel/qwebchannel.js")
    if not f.open(QIODevice.OpenModeFlag.ReadOnly):
        return
    source = bytes(f.readAll()).decode("utf-8", errors="ignore")
    f.close()
    script = QWebEngineScript()
    script.setName("qtwebchannel_inject")
    script.setSourceCode(source)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setRunsOnSubFrames(False)
    view.page().scripts().insert(script)


class _UiInvoker(QObject):
    """Thread-safe Qt main-thread dispatcher for FastAPI -> Qt native shell calls."""

    set_theme = Signal(str)
    set_fullscreen = Signal(object)


def _enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _apply_windows_titlebar_theme(hwnd: int, theme: str) -> None:
    """Sync Windows 10/11 native titlebar color with app theme."""
    if os.name != "nt" or not hwnd:
        return
    from ctypes import wintypes

    dwm = ctypes.windll.dwmapi
    is_dark = str(theme).lower() != "light"
    dark_flag = ctypes.c_int(1 if is_dark else 0)
    caption_color = ctypes.c_uint32(0x00140E0B if is_dark else 0x002479D8)
    text_color = ctypes.c_uint32(0x00F9F5F1 if is_dark else 0x00FFFFFF)
    border_color = ctypes.c_uint32(0x003F2D23 if is_dark else 0x001D65B8)
    try:
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag))
    except Exception:
        pass
    for attr_id, val in ((35, caption_color), (36, text_color), (34, border_color)):
        try:
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr_id, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass


class StudioMainWindow(QMainWindow):
    def __init__(
        self,
        url: str,
        bridge: NativeBridge,
        on_close_cb: Any,
        initial_theme: str = "dark",
    ) -> None:
        super().__init__()
        self._on_close_cb = on_close_cb
        self._theme = initial_theme
        self._force_quit = False
        self._tray_notified = False
        self._tray_icon: QSystemTrayIcon | None = None
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1024, 680)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(1360, max(1040, avail.width() - 60))
            h = min(860, max(680, avail.height() - 60))
            self.resize(w, h)
        else:
            self.resize(1320, 840)

        icon = assets_dir() / "app_icon.ico"
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))

        self.view = QWebEngineView(self)
        self.view.page().setBackgroundColor(QColor("#0B0E14" if initial_theme != "light" else "#F3F5F8"))
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        _inject_qwebchannel_script(self.view)
        self.channel = QWebChannel(self.view.page())
        self.channel.registerObject("arkNative", bridge)
        self.view.page().setWebChannel(self.channel)
        self.view.setUrl(QUrl(url))
        self.setCentralWidget(self.view)

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        self.view.page().setBackgroundColor(QColor("#0B0E14" if theme != "light" else "#F3F5F8"))
        _apply_windows_titlebar_theme(int(self.winId()), theme)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        _apply_windows_titlebar_theme(int(self.winId()), self._theme)

    def set_tray_icon(self, tray: QSystemTrayIcon) -> None:
        self._tray_icon = tray

    def request_force_quit(self) -> None:
        self._force_quit = True
        self.close()

    def closeEvent(self, event) -> None:
        if (
            not self._force_quit
            and self._tray_icon is not None
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self._tray_icon.showMessage(
                    APP_NAME,
                    "已最小化到右下角系统托盘，后台任务继续正常运行。点击托盘图标可恢复窗口，右键可彻底退出。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3500,
                )
            return
        self._on_close_cb()
        super().closeEvent(event)


def _find_free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_desktop_app() -> int:
    _enable_windows_dpi_awareness()
    port = int(os.environ.get("ARK_BACKEND_PORT") or _find_free_port())
    token = generate_session_token()
    api_app = create_app(session_token=token)
    container = api_app.state.container
    container.native_callbacks["is_desktop_shell"] = True

    server_config = uvicorn.Config(api_app, host="127.0.0.1", port=port, log_config=None)
    server = uvicorn.Server(server_config)
    threading.Thread(target=server.run, daemon=True).start()

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=0.5):
                break
        except Exception:
            time.sleep(0.1)

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setQuitOnLastWindowClosed(False)
    icon_path = assets_dir() / "app_icon.ico"
    if icon_path.is_file():
        qt_app.setWindowIcon(QIcon(str(icon_path)))

    dev_url = os.environ.get("ARK_FRONTEND_DEV_URL", "").strip().rstrip("/")
    ui_base = dev_url or f"http://127.0.0.1:{port}"
    api_base = f"http://127.0.0.1:{port}"
    main_url = f"{ui_base}/?token={token}"

    windows: dict[str, StudioMainWindow | None] = {"main": None}

    def handle_set_theme(theme: str) -> None:
        win = windows.get("main")
        if win is not None:
            win.apply_theme(theme)

    def handle_set_fullscreen(fullscreen: Any = None) -> bool:
        win = windows.get("main")
        if win is None:
            return False
        want_full = (not win.isFullScreen()) if fullscreen is None else bool(fullscreen)
        if want_full:
            win.showFullScreen()
        else:
            win.showNormal()
        actual = win.isFullScreen()
        bridge.fullscreenChanged.emit(actual)
        container.events.emit_sync("native.fullscreen_changed", {"fullscreen": actual})
        return actual

    def api_set_fullscreen(fullscreen: bool | None) -> bool:
        win = windows.get("main")
        want_full = (not win.isFullScreen()) if (fullscreen is None and win is not None) else bool(fullscreen)
        invoker.set_fullscreen.emit(want_full)
        return want_full

    invoker = _UiInvoker()
    invoker.set_theme.connect(handle_set_theme)
    invoker.set_fullscreen.connect(handle_set_fullscreen)

    container.native_callbacks.update(
        {
            "is_desktop_shell": True,
            "set_theme": lambda th: invoker.set_theme.emit(th),
            "set_fullscreen": api_set_fullscreen,
        }
    )

    bridge = NativeBridge(
        api_base_url=api_base,
        session_token=token,
        on_set_theme=handle_set_theme,
        on_set_fullscreen=handle_set_fullscreen,
    )

    def cleanup_all() -> None:
        server.should_exit = True
        container.shutdown()

    initial_theme = str(container.db.get_setting("theme", "dark") or "dark")
    main_win = StudioMainWindow(main_url, bridge, cleanup_all, initial_theme=initial_theme)
    windows["main"] = main_win

    f11_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F11), main_win)
    f11_shortcut.activated.connect(lambda: handle_set_fullscreen(None))

    tray = QSystemTrayIcon(qt_app)
    if icon_path.is_file():
        tray.setIcon(QIcon(str(icon_path)))
    tray.setToolTip(APP_NAME)
    main_win.set_tray_icon(tray)

    def restore_main_window() -> None:
        if main_win.isMinimized():
            main_win.showNormal()
        else:
            main_win.show()
        main_win.raise_()
        main_win.activateWindow()

    def quit_application() -> None:
        tray.hide()
        main_win.request_force_quit()
        qt_app.quit()

    def on_tray_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            restore_main_window()

    tray.activated.connect(on_tray_activated)
    menu = QMenu()
    act_show = QAction("显示主工作台", menu)
    act_quit = QAction("彻底退出程序", menu)
    act_show.triggered.connect(restore_main_window)
    act_quit.triggered.connect(quit_application)
    menu.addAction(act_show)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.show()

    main_win.show()
    return qt_app.exec()

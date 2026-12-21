#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""班级作业板 launcher.

Run normally to open the floating desktop sticky-note panel (Windows). It can
also run the classic board window or as a plain LAN server:

    python app.py --no-window --port 5080
    python app.py --browser
    python app.py --classic
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

try:
    from homework_board import APP_NAME, AUTHOR, LICENSE_NAME, VERSION
    from homework_board import autostart, network
    from homework_board.bridge import NativeApi
    from homework_board.config import SettingsStore
    from homework_board.paths import DataPaths, resolve_data_dir
    from homework_board.server import create_app
except ModuleNotFoundError as exc:  # dependencies missing from a source checkout
    message = (
        f"缺少运行依赖：{exc.name}\n\n"
        "请使用发布包里的“启动作业板.bat”，或在命令行中执行：\n"
        "    python -m pip install -r requirements.txt\n"
        "然后重新打开本软件。"
    )
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, message, "班级作业板", 0x10)
        except Exception:
            print(message)
    else:
        print(message, file=sys.stderr)
    raise SystemExit(1)

IS_WINDOWS = sys.platform.startswith("win")
LOGGER = logging.getLogger("homework_board.launcher")
MIN_WINDOW_WIDTH = 900
MIN_WINDOW_HEIGHT = 620
MIN_NOTE_WINDOW_WIDTH = 480
MIN_NOTE_WINDOW_HEIGHT = 300
NOTE_WINDOW_MAX_WIDTH_FRACTION = 0.5
NOTE_WINDOW_TOP_MARGIN = 24
MUTEX_NAME = "Local\\ClassHomeworkBoard_BD1BWG"
ERROR_ALREADY_EXISTS = 183
_mutex_handle: Any = None
_icon_handles: list[Any] = []
_dpi_awareness_done = False


# ---------------------------------------------------------------------------
# Small console helpers
# ---------------------------------------------------------------------------
def _message_box(message: str, *, error: bool = False) -> None:
    if IS_WINDOWS:
        try:
            flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, flags)
            return
        except Exception:
            pass
    print(message, file=sys.stderr if error else sys.stdout)


def _setup_logging(paths: DataPaths, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if getattr(root, "_homework_board_configured", False):
        return
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        paths.logs / "app.log",
        maxBytes=1_000_000,
        backupCount=2,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)
    setattr(root, "_homework_board_configured", True)



# ---------------------------------------------------------------------------
# Arguments / paths
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="班级作业板",
        description="面向教室电子白板的作业发布与查看工具",
    )
    parser.add_argument("--port", type=int, default=None, help="局域网服务端口")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认所有网卡）")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="数据文件夹（默认是软件目录下的 data）",
    )
    parser.add_argument(
        "--no-window",
        action="store_true",
        help="只启动局域网服务，不创建桌面窗口（测试/服务器模式）",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="用默认浏览器打开普通窗口界面，不创建独立窗口",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--classic",
        action="store_true",
        help="强制使用普通窗口模式（不带桌面悬浮便签层）",
    )
    mode_group.add_argument(
        "--desktop",
        action="store_true",
        help="强制使用桌面悬浮便签模式（默认）",
    )
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {VERSION}",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Windows helpers
# ---------------------------------------------------------------------------
def _webview2_available() -> bool:
    """Detect the Edge WebView2 Runtime that pywebview needs on Windows."""
    if not IS_WINDOWS:
        return False
    try:
        import winreg

        # pythonnet/pywebview need the .NET Framework 4.x runtime.
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
            ) as key:
                release, _kind = winreg.QueryValueEx(key, "Release")
                if int(release) < 394802:  # .NET Framework 4.6.2
                    return False
        except OSError:
            return False

        guids = (
            "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # Evergreen Runtime
            "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Beta
            "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Dev
            "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Canary
        )
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for prefix in (r"SOFTWARE", r"SOFTWARE\WOW6432Node"):
                for guid in guids:
                    path = rf"{prefix}\Microsoft\EdgeUpdate\Clients\{guid}"
                    try:
                        with winreg.OpenKey(root, path) as key:
                            version, _kind = winreg.QueryValueEx(key, "pv")
                            if str(version).strip():
                                return True
                    except OSError:
                        continue
        # Some fixed-version installations only leave the version directory.
        for base in (
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramFiles"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if not base:
                continue
            application = Path(base) / "Microsoft" / "EdgeWebView" / "Application"
            try:
                if any(child.is_dir() for child in application.iterdir()):
                    return True
            except OSError:
                continue
    except Exception:  # pragma: no cover - registry quirks
        LOGGER.debug("检测 WebView2 失败", exc_info=True)
    return False


def _acquire_single_instance() -> bool:
    """Return False when another copy of the app is already running."""
    global _mutex_handle
    if not IS_WINDOWS:
        return True
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        ]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return True
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        _mutex_handle = handle
        return True
    except Exception:  # pragma: no cover - never block startup for this
        LOGGER.debug("单实例检测失败", exc_info=True)
        return True


def _activate_existing_window() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_NAME)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE only when minimized
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW: keep maximized / visible state
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        LOGGER.debug("唤起已有窗口失败", exc_info=True)
        return False


def _enable_dpi_awareness() -> None:
    """Make Win32 DPI queries reliable before pywebview creates its window.

    pywebview itself calls SetProcessDPIAware() only inside webview.start(),
    after the initial window size has already been chosen.  Doing it earlier
    lets us compare persisted *logical* window sizes with the physical work
    area.  The teacher's 3840x2160 screen at 300% is logically ~1280x680.
    """
    global _dpi_awareness_done
    if not IS_WINDOWS or _dpi_awareness_done:
        return
    _dpi_awareness_done = True
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        LOGGER.debug("设置 DPI 感知失败", exc_info=True)


def _system_dpi_scale() -> float:
    """Current system DPI scale (1.0 = 96 DPI, 3.0 = 300%)."""
    if not IS_WINDOWS:
        return 1.0
    _enable_dpi_awareness()
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return max(1.0, dpi / 96.0)
    except Exception:
        pass
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hdc = user32.GetDC(0)
        if hdc:
            try:
                dpi = int(gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
                if dpi > 0:
                    return max(1.0, dpi / 96.0)
            finally:
                user32.ReleaseDC(0, hdc)
    except Exception:
        LOGGER.debug("读取系统 DPI 失败", exc_info=True)
    return 1.0


def _fit_window_to_work_area(
    width: int,
    height: int,
    *,
    min_width: int,
    min_height: int,
    available_width: int,
    available_height: int,
    margin: int = 24,
    max_fraction: float | None = None,
) -> tuple[int, int]:
    """Fit persisted logical sizes into a logical screen work area.

    ``max_fraction`` enforces an absolute ceiling on top of the ordinary
    margin-based fit.  The desktop note uses 0.5 so it may occupy at most half
    of the screen in each direction, even on very large / high-DPI displays.
    """
    width = max(min_width, int(width))
    height = max(min_height, int(height))
    usable_width = max(1, int(available_width) - 2 * int(margin))
    usable_height = max(1, int(available_height) - 2 * int(margin))
    if max_fraction is not None:
        fraction = max(0.05, min(1.0, float(max_fraction)))
        usable_width = min(usable_width, max(1, int(available_width * fraction)))
        usable_height = min(usable_height, max(1, int(available_height * fraction)))
    return (
        max(min_width, min(width, usable_width)),
        max(min_height, min(height, usable_height)),
    )


def _fit_note_window_to_work_area(
    width: int,
    available_width: int,
    available_height: int,
    *,
    min_width: int = MIN_NOTE_WINDOW_WIDTH,
    min_height: int = MIN_NOTE_WINDOW_HEIGHT,
    top_margin: int = NOTE_WINDOW_TOP_MARGIN,
) -> tuple[int, int]:
    """Size the right-side note as a full-height strip, at most half as wide.

    The window is positioned with a 24 px top margin; docking at the bottom of
    the work area means the height itself must consume the *rest* of the
    screen.  Persisted heights are therefore ignored for the note: shrinking
    the window would lift the dock away from the bottom again.
    """
    width = max(min_width, int(width))
    max_width = max(min_width, int(int(available_width) * NOTE_WINDOW_MAX_WIDTH_FRACTION))
    width = min(width, max_width)
    height = max(min_height, int(available_height) - max(0, int(top_margin)))
    return width, height


def _fit_window_size(
    width: int,
    height: int,
    min_width: int = MIN_WINDOW_WIDTH,
    min_height: int = MIN_WINDOW_HEIGHT,
    max_fraction: float | None = None,
    note: bool = False,
) -> tuple[int, int]:
    """Keep a remembered window inside the current screen's work area.

    SPI_GETWORKAREA is documented to return physical pixels regardless of the
    caller's DPI awareness.  pywebview expects *logical* widths/heights and
    multiplies them by the window scale, so convert the physical work area
    first.  Without this, 620x740 becomes 1860x2220 on a 300% screen, i.e.
    taller than the 2160-pixel display.
    """
    width = max(min_width, int(width))
    height = max(min_height, int(height))
    if not IS_WINDOWS:
        return width, height
    try:
        from ctypes import wintypes

        _enable_dpi_awareness()
        scale = _system_dpi_scale()
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(
            0x0030, 0, ctypes.byref(rect), 0
        ):  # SPI_GETWORKAREA (physical pixels)
            physical_width = max(1, rect.right - rect.left)
            physical_height = max(1, rect.bottom - rect.top)
        else:
            # SPI failure must not leave an oversized note on screen. Fall
            # back to the primary monitor size (includes the taskbar, so this
            # is deliberately the more conservative half-screen ceiling).
            physical_width = max(1, int(ctypes.windll.user32.GetSystemMetrics(0)))
            physical_height = max(1, int(ctypes.windll.user32.GetSystemMetrics(1)))
        logical_width = max(1, int(physical_width / scale))
        logical_height = max(1, int(physical_height / scale))
        if note:
            width, height = _fit_note_window_to_work_area(
                width,
                logical_width,
                logical_height,
                min_width=min_width,
                min_height=min_height,
            )
        else:
            width, height = _fit_window_to_work_area(
                width,
                height,
                min_width=min_width,
                min_height=min_height,
                available_width=logical_width,
                available_height=logical_height,
                max_fraction=max_fraction,
            )
    except Exception:
        LOGGER.debug("读取屏幕可用尺寸失败", exc_info=True)
    return width, height


def _desktop_geometry(store: SettingsStore) -> tuple[int, int]:
    """Compact default size for the right-side floating note panel.

    The note is a full-height right-side strip, at most half as wide as the
    logical work area.  Its bottom edge reaches the bottom of the work area so
    the dock sits at the screen bottom.
    """
    geometry = store.snapshot().get("note_window", {})
    try:
        width = int(geometry.get("width", 620))
        height = int(geometry.get("height", 740))
    except (TypeError, ValueError):
        width, height = 620, 740
    return _fit_window_size(
        width,
        height,
        MIN_NOTE_WINDOW_WIDTH,
        MIN_NOTE_WINDOW_HEIGHT,
        note=True,
    )


def _position_window_at_right(window: Any, margin: int = 24) -> bool:
    """Place the note window at the top-right of its current monitor's work area."""
    if not IS_WINDOWS:
        return False
    try:
        from ctypes import wintypes

        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is None:
            return False
        hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL

        monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not monitor:
            return False
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return False
        try:
            user32.GetDpiForWindow.argtypes = [wintypes.HWND]
            user32.GetDpiForWindow.restype = wintypes.UINT
            window_scale = max(1.0, int(user32.GetDpiForWindow(hwnd)) / 96.0)
        except Exception:
            window_scale = _system_dpi_scale()
        physical_margin = int(round(margin * window_scale))
        x = info.rcWork.right - width - physical_margin
        y = info.rcWork.top + physical_margin
        # NOSIZE | NOZORDER | NOACTIVATE
        ok = user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
        if ok:
            LOGGER.info("便签小窗已放到桌面右侧：%s,%s", x, y)
        return bool(ok)
    except Exception:
        LOGGER.debug("将便签小窗放到右侧失败", exc_info=True)
        return False


def _apply_window_icon(window: Any) -> None:
    """Give the native window our own icon (best effort)."""
    if not IS_WINDOWS:
        return
    icon_path = APP_ROOT / "assets" / "app.ico"
    if not icon_path.exists():
        return
    try:
        from ctypes import wintypes

        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is None:
            return
        hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        for size, which in ((16, 0), (48, 1)):  # ICON_SMALL / ICON_BIG
            icon = user32.LoadImageW(
                None,
                str(icon_path),
                1,  # IMAGE_ICON
                size,
                size,
                0x0010,  # LR_LOADFROMFILE
            )
            if icon:
                _icon_handles.append(icon)
                user32.SendMessageW(hwnd, 0x0080, which, icon)  # WM_SETICON
    except Exception:
        LOGGER.debug("设置窗口图标失败", exc_info=True)


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------
def _start_http_server(app: Any, host: str, port: int) -> tuple[Any, threading.Thread]:
    try:
        from waitress import create_server
    except ImportError as exc:  # pragma: no cover - release bundles this
        raise RuntimeError("缺少 waitress，请重新安装运行依赖。") from exc
    server = create_server(
        app,
        host=host,
        port=port,
        threads=8,
        ident="ClassHomeworkBoard",
    )
    thread = threading.Thread(
        target=server.run, name="class-homework-board-http", daemon=True
    )
    thread.start()
    return server, thread


def _wait_for_server(port: int, timeout: float = 8.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/healthz"
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=0.5) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.1)
    return False


# ---------------------------------------------------------------------------
# Main flows
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    _enable_dpi_awareness()
    args = parse_args(argv)
    # PowerShell enumeration of secondary NICs can take several seconds; never
    # put that on the board request or window-startup path.
    network.warm_up()
    if args.no_window:
        network.wait_for_refresh(2.0)
    paths = resolve_data_dir(args.data_dir)
    _setup_logging(paths, args.verbose)
    store = SettingsStore(paths.settings)
    LOGGER.info("启动 %s %s（作者 %s，%s）", APP_NAME, VERSION, AUTHOR, LICENSE_NAME)
    LOGGER.info("数据目录：%s", paths.root)

    gui_mode = not args.no_window
    browser_mode = args.browser and not args.no_window
    stored_mode = store.snapshot().get("window_mode", "desktop")
    if args.classic:
        requested_mode = "classic"
    elif args.desktop:
        requested_mode = "desktop"
    else:
        requested_mode = stored_mode if stored_mode in {"desktop", "classic"} else "desktop"
    # The desktop note layer relies on a transparent frameless window and
    # Win32 window-region hit testing. It is only enabled on Windows.
    desktop_mode = (
        gui_mode
        and not browser_mode
        and IS_WINDOWS
        and requested_mode == "desktop"
    )
    if gui_mode:
        LOGGER.info(
            "启动方式：%s",
            "桌面悬浮便签" if desktop_mode else "普通窗口",
        )

    if args.no_window:
        LOGGER.info("无窗口模式：仅提供局域网 HTTP 服务")
    elif IS_WINDOWS:
        if not _acquire_single_instance():
            if _activate_existing_window():
                LOGGER.info("检测到已运行的实例，已切换到已有窗口。")
                return 0
            settings = store.snapshot()
            local_url = f"http://127.0.0.1:{settings.get('port', 5080)}/"
            LOGGER.info("检测到已运行的实例，重新打开现有页面：%s", local_url)
            webbrowser.open(local_url)
            return 0

    if gui_mode and not args.no_window:
        try:
            autostart.reconcile(store)
        except Exception:
            LOGGER.exception("同步开机自启设置失败")

    preferred_port = args.port
    if preferred_port is None:
        preferred_port = int(store.snapshot().get("port", 5080))
    port = network.choose_port(preferred_port, args.host)
    if port != preferred_port:
        LOGGER.info("端口 %s 正被占用，改用 %s", preferred_port, port)
    store.update({"port": port})

    stop_event = threading.Event()
    app = create_app(
        paths,
        port=port,
        settings_store=store,
        shutdown_callback=stop_event.set,
    )

    try:
        server, http_thread = _start_http_server(app, args.host, port)
    except Exception as exc:
        LOGGER.exception("HTTP 服务启动失败")
        _message_box(f"局域网服务启动失败：\n{exc}", error=True)
        return 1

    local_url = f"http://127.0.0.1:{port}/"
    desktop_url = f"http://127.0.0.1:{port}/desktop"
    upload_url = network.network_info(
        str(store.snapshot().get("lan_ip") or ""), port
    ).get("upload_url")
    LOGGER.info("白板地址：%s", desktop_url if desktop_mode else local_url)
    LOGGER.info("手机上传地址：%s", upload_url or "未检测到局域网地址")
    if args.no_window and sys.stdout is not None:
        print(f"LOCAL_URL={local_url}", flush=True)
        print(f"UPLOAD_URL={upload_url or ''}", flush=True)

    try:
        if not _wait_for_server(port):
            LOGGER.error("HTTP 服务未能在限定时间内通过健康检查")
            if not args.no_window:
                _message_box("局域网服务启动后没有响应，请查看数据目录中的日志。", error=True)
            return 1

        if args.no_window:
            try:
                while not stop_event.wait(0.5):
                    if not http_thread.is_alive():
                        break
            except KeyboardInterrupt:
                LOGGER.info("收到 Ctrl+C，正在退出。")
            return 0

        if browser_mode or not _webview2_available():
            if not browser_mode:
                if desktop_mode:
                    message = (
                        "未检测到 Microsoft Edge WebView2 运行库。\n\n"
                        "桌面悬浮便签需要 WebView2；本次将用默认浏览器打开普通窗口模式。\n"
                        "作业、手机扫码上传、预设和倒计日都可以正常使用。\n"
                        "安装 WebView2 后再打开本软件，即可显示桌面便签。\n"
                        "下载：https://developer.microsoft.com/microsoft-edge/webview2/"
                    )
                else:
                    message = (
                        "未检测到 Microsoft Edge WebView2 运行库。\n\n"
                        "本次将用默认浏览器打开白板。作业、手机扫码上传、"
                        "预设和倒计日都可以正常使用；\n"
                        "如需独立窗口、窗口置顶等功能，请安装 WebView2 后再打开本软件。\n"
                        "下载：https://developer.microsoft.com/microsoft-edge/webview2/"
                    )
                _message_box(message)
                LOGGER.warning("未检测到 WebView2，改用默认浏览器打开。")
            webbrowser.open(local_url)
            if browser_mode and sys.stdout is not None:
                print(f"已在浏览器打开：{local_url}", flush=True)
            try:
                stop_event.wait()
            except KeyboardInterrupt:
                LOGGER.info("收到 Ctrl+C，正在退出。")
            return 0

        try:
            if desktop_mode:
                return _run_desktop_window(app, store, paths, desktop_url, stop_event)
            return _run_native_window(app, store, paths, local_url, stop_event)
        except Exception as exc:
            LOGGER.exception("桌面窗口启动失败，改用默认浏览器打开")
            _message_box(
                "桌面窗口启动失败，本次将改用默认浏览器打开白板。\n\n"
                "作业、手机扫码上传、预设和倒计日仍可正常使用；"
                "关闭时请在设置中选择“退出软件”。\n\n"
                f"错误信息：{exc}"
            )
            webbrowser.open(local_url)
            try:
                stop_event.wait()
            except KeyboardInterrupt:
                LOGGER.info("收到 Ctrl+C，正在退出。")
            return 0
    except Exception as exc:
        LOGGER.exception("运行过程中发生错误")
        _message_box(f"班级作业板运行出错：\n{exc}\n\n详细信息已写入日志。", error=True)
        return 1
    finally:
        try:
            server.close()
        except Exception:
            LOGGER.debug("关闭 HTTP 服务时出错", exc_info=True)
        try:
            http_thread.join(timeout=3.0)
        except Exception:
            pass
        LOGGER.info("班级作业板已退出。")


def _run_desktop_window(
    app: Any,
    store: SettingsStore,
    paths: DataPaths,
    desktop_url: str,
    stop_event: threading.Event,
) -> int:
    """Open the compact transparent note panel at the right edge of the desktop.

    The window is frameless/transparent but NOT maximized: it leaves most of
    the desktop visible. JavaScript asks the native bridge to carve out only
    notes and floating widgets, so the rest of the panel area stays click-through.
    """
    import webview

    settings = store.snapshot()
    width, height = _desktop_geometry(store)
    bridge = NativeApi(store, paths, mode="desktop")
    window = webview.create_window(
        APP_NAME,
        desktop_url,
        js_api=bridge,
        width=width,
        height=height,
        min_size=(MIN_NOTE_WINDOW_WIDTH, MIN_NOTE_WINDOW_HEIGHT),
        resizable=False,
        frameless=True,
        on_top=bool(settings.get("on_top", False)),
        background_color="#000000",
        text_select=False,
        zoomable=False,
        confirm_close=False,
        easy_drag=False,
        shadow=False,
        transparent=True,
    )
    if window is None:
        raise RuntimeError("无法创建桌面便签窗口。")
    bridge._attach(window)

    placed = {"done": False}

    def position_once() -> None:
        if placed["done"]:
            return
        placed["done"] = _position_window_at_right(window)

    def after_loaded() -> None:
        _apply_window_icon(window)
        position_once()

    window.events.shown += position_once
    window.events.loaded += after_loaded
    LOGGER.info("打开桌面便签小窗：%s×%s（右侧半屏宽、高度贴底、透明、无边框）", width, height)
    webview.start()
    LOGGER.info("桌面便签窗口已关闭。")
    return 0


def _run_native_window(
    app: Any,
    store: SettingsStore,
    paths: DataPaths,
    local_url: str,
    stop_event: threading.Event,
) -> int:
    # Imported lazily so the headless server and tests don't need a GUI backend.
    import webview

    settings = store.snapshot()
    width, height = _fit_window_size(
        int(settings.get("window", {}).get("width", 1440)),
        int(settings.get("window", {}).get("height", 900)),
    )
    bridge = NativeApi(store, paths)
    window = webview.create_window(
        APP_NAME,
        local_url,
        js_api=bridge,
        width=width,
        height=height,
        min_size=(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT),
        resizable=True,
        on_top=bool(settings.get("on_top", False)),
        background_color="#F4EFE6",
        text_select=False,
        zoomable=False,
        confirm_close=False,
    )
    if window is None:
        raise RuntimeError("无法创建桌面窗口。")
    bridge._attach(window)

    def on_closing() -> None:
        try:
            if bridge._is_fullscreen_now:
                # Keep the last windowed size when the teacher closes the app
                # straight from fullscreen mode.
                return
            current_width = int(window.width)
            current_height = int(window.height)
            if current_width >= MIN_WINDOW_WIDTH and current_height >= MIN_WINDOW_HEIGHT:
                store.update(
                    {"window": {"width": current_width, "height": current_height}}
                )
        except Exception:
            LOGGER.debug("保存窗口尺寸失败", exc_info=True)

    def after_loaded() -> None:
        _apply_window_icon(window)

    window.events.closing += on_closing
    window.events.loaded += after_loaded
    LOGGER.info("打开桌面窗口：%s×%s", width, height)
    webview.start()
    LOGGER.info("桌面窗口已关闭。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

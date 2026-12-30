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
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Iterable

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

try:
    from homework_board import APP_NAME, AUTHOR, LICENSE_NAME, VERSION
    from homework_board import autostart, network, winwindow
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
_dpi_awareness_mode = ""
_RESTART_ENV_FLAG = "HOMEWORK_BOARD_RESTARTED"
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_PROCESS_PER_MONITOR_DPI_AWARE = 2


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


_LAUNCHER_LOG_NAME = "launcher.log"
_LAUNCHER_LOG_MAX_BYTES = 512 * 1024


def _launcher_log_path() -> Path | None:
    """Shared launcher diagnostic log path (``%LOCALAPPDATA%\\ClassHomeworkBoard``).

    Returns None when the environment variable is unavailable (e.g. tests on
    Linux with ``IS_WINDOWS`` faked); on real Windows ``LOCALAPPDATA`` is
    always set.  Deliberately no home-directory fallback so tests never write
    into the developer's profile.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("LocalAppData")
    if not base:
        return None
    return Path(base) / "ClassHomeworkBoard" / _LAUNCHER_LOG_NAME


def _log_launcher_diagnostic(message: str) -> None:
    """Append one best-effort diagnostic line to ``launcher.log``.

    ``班级作业板.exe`` writes its start / window-enumeration / activation /
    spawn events to the same file.  Recording the app-side second-instance
    activation result there means a user reporting "shortcut still does
    nothing" only needs to send one file.  Logging failures (read-only profile,
    missing env, lock race with the launcher's own rotation) are ignored and
    must never block startup.  Rotates to ``launcher.log.1`` above 512 KiB,
    matching the Go launcher.
    """
    if not IS_WINDOWS:
        return
    try:
        path = _launcher_log_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.exists() and path.stat().st_size > _LAUNCHER_LOG_MAX_BYTES:
                backup = path.with_name(path.name + ".1")
                try:
                    backup.unlink()
                except FileNotFoundError:
                    pass
                path.replace(backup)
        except OSError:
            pass
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        clean = " ".join(str(message).splitlines())
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{timestamp} app[{os.getpid()}]: {clean}\n")
    except Exception:
        pass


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
        help="用默认浏览器打开大屏模式界面，不创建独立窗口",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--classic",
        action="store_true",
        help="强制使用大屏模式（不带桌面悬浮便签层）",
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
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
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
    # Robust path: enumerate top-level windows and rank them by title suffix
    # (``<班级名> · 班级作业板``), process image and WinForms class.  This also
    # handles a cleared/changed page title, minimized/hidden/maximized/fullscreen
    # windows and a launcher process that lacks foreground permission (see
    # ``winwindow.activate_window``: AllowSetForegroundWindow,
    # BringWindowToTop, AttachThreadInput and a topmost Z-order fallback).
    try:
        if winwindow.activate_app_window(APP_NAME):
            _log_launcher_diagnostic(
                "activate: EnumWindows path activated an existing window"
            )
            return True
        _log_launcher_diagnostic(
            "activate: EnumWindows path found no window or could not raise it; "
            "trying FindWindowW fallback (details in data/logs/app.log)"
        )
    except Exception as exc:
        _log_launcher_diagnostic(
            f"activate: EnumWindows path raised {type(exc).__name__}; "
            "trying FindWindowW fallback"
        )
        LOGGER.debug("枚举顶层窗口唤起失败，尝试 FindWindowW 回退", exc_info=True)
    # Fallback: exact window title (kept for compatibility and for a window
    # whose title is still plain APP_NAME before the page changes it).
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        # Set prototypes: the default int restype truncates 64-bit HWNDs, which
        # made activation silently fail and fall back to opening a browser.
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        allow_foreground = getattr(user32, "AllowSetForegroundWindow", None)
        if allow_foreground is not None:
            allow_foreground.argtypes = [wintypes.DWORD]
            allow_foreground.restype = wintypes.BOOL
        bring_to_top = getattr(user32, "BringWindowToTop", None)
        if bring_to_top is not None:
            bring_to_top.argtypes = [wintypes.HWND]
            bring_to_top.restype = wintypes.BOOL
        hwnd = user32.FindWindowW(None, APP_NAME)
        if not hwnd:
            return False
        if allow_foreground is not None:
            allow_foreground(0xFFFFFFFF)  # ASFW_ANY
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE only when minimized
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW: keep maximized / visible state
        if bring_to_top is not None:
            bring_to_top(hwnd)
        foreground = user32.SetForegroundWindow(hwnd)
        if not foreground:
            # Same foreground-lock problem as the EnumWindows path: retry with
            # the full AttachThreadInput/topmost helper.  Returning False here
            # would let the caller keep polling and eventually show a browser
            # page instead of failing silently.
            LOGGER.info(
                "FindWindowW 回退未取得前台，尝试完整激活流程：hwnd=%s",
                int(hwnd),
            )
            return bool(winwindow.activate_window(int(hwnd)))
        LOGGER.info(
            "唤起已有窗口：hwnd=%s，前台=%s",
            int(hwnd),
            bool(foreground),
        )
        _log_launcher_diagnostic(
            f"activate: FindWindowW fallback raised hwnd=0x{int(hwnd):X} foreground={bool(foreground)}"
        )
        return True
    except Exception:
        LOGGER.debug("唤起已有窗口失败", exc_info=True)
    LOGGER.info("未能唤起已有窗口：EnumWindows 与 FindWindowW 回退均失败")
    _log_launcher_diagnostic("activate: all activation paths failed (EnumWindows + FindWindowW)")
    return False


def _release_single_instance() -> None:
    """Release the named mutex so a replacement process can start immediately."""
    global _mutex_handle
    handle = _mutex_handle
    _mutex_handle = None
    if not IS_WINDOWS or not handle:
        return
    try:
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(handle)
    except Exception:
        LOGGER.debug("释放单实例互斥体失败", exc_info=True)


def _wait_for_single_instance(
    timeout: float = 4.0, interval: float = 0.15
) -> tuple[bool, bool]:
    """Acquire the single-instance mutex, or activate a starting/running peer.

    Returns ``(acquired, activated_existing)``.  A short polling window covers
    the common race where the user relaunches immediately after switching
    modes/exiting while the old WebView2 process is still tearing down, or
    double-clicks twice during a slow startup before the first window exists.
    """
    if _acquire_single_instance():
        return True, False
    _log_launcher_diagnostic(
        "second-instance: mutex already held; attempting to raise the existing window"
    )
    if _activate_existing_window():
        _log_launcher_diagnostic("second-instance: existing window activated on first attempt")
        return False, True
    _log_launcher_diagnostic(
        f"second-instance: first activation attempt failed; polling up to {float(timeout):.1f}s"
    )
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        time.sleep(max(0.02, float(interval)))
        if _acquire_single_instance():
            _log_launcher_diagnostic(
                "second-instance: previous instance exited during poll; acquired mutex"
            )
            return True, False
        if _activate_existing_window():
            _log_launcher_diagnostic(
                "second-instance: existing window activated during poll"
            )
            return False, True
    _log_launcher_diagnostic(
        f"second-instance: existing window not activated within {float(timeout):.1f}s"
    )
    return False, False


def _query_dpi_awareness() -> str:
    """Return the current thread/process DPI awareness as a readable label."""
    if not IS_WINDOWS:
        return "non-windows"
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        get_ctx = getattr(user32, "GetThreadDpiAwarenessContext", None)
        get_awareness = getattr(user32, "GetAwarenessFromDpiAwarenessContext", None)
        are_equal = getattr(user32, "AreDpiAwarenessContextsEqual", None)
        if get_ctx is not None and get_awareness is not None:
            get_ctx.argtypes = []
            get_ctx.restype = ctypes.c_void_p
            get_awareness.argtypes = [ctypes.c_void_p]
            get_awareness.restype = ctypes.c_int
            context = get_ctx()
            if context:
                if are_equal is not None:
                    are_equal.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                    are_equal.restype = wintypes.BOOL
                    for label, raw in (
                        ("per-monitor-v2", -4),
                        ("per-monitor", -3),
                        ("system", -2),
                        ("unaware", -1),
                    ):
                        if are_equal(context, ctypes.c_void_p(raw)):
                            return label
                awareness = int(get_awareness(context))
                return {0: "unaware", 1: "system", 2: "per-monitor"}.get(
                    awareness, "unknown"
                )
    except Exception:
        LOGGER.debug("读取线程 DPI 感知上下文失败", exc_info=True)
    try:
        shcore = ctypes.WinDLL("shcore")
        getter = getattr(shcore, "GetProcessDpiAwareness", None)
        if getter is not None:
            getter.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            getter.restype = ctypes.c_long
            value = ctypes.c_int(-1)
            if int(getter(None, ctypes.byref(value))) == 0:
                return {0: "unaware", 1: "system", 2: "per-monitor"}.get(
                    int(value.value), "unknown"
                )
    except Exception:
        LOGGER.debug("读取进程 DPI 感知失败", exc_info=True)
    return "unknown"


def _set_per_monitor_v2_awareness() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        setter = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if setter is None:
            return False
        setter.argtypes = [wintypes.HANDLE]
        setter.restype = wintypes.BOOL
        return bool(
            setter(wintypes.HANDLE(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
        )
    except Exception:
        LOGGER.debug("设置 PerMonitorV2 DPI 感知失败", exc_info=True)
        return False


def _set_per_monitor_v1_awareness() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        shcore = ctypes.WinDLL("shcore")
        setter = getattr(shcore, "SetProcessDpiAwareness", None)
        if setter is None:
            return False
        setter.argtypes = [ctypes.c_int]
        setter.restype = ctypes.c_long
        return int(setter(_PROCESS_PER_MONITOR_DPI_AWARE)) == 0
    except Exception:
        LOGGER.debug("设置 Per-Monitor DPI 感知失败", exc_info=True)
        return False


def _set_system_dpi_awareness() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        setter = getattr(user32, "SetProcessDPIAware", None)
        if setter is None:
            return False
        setter.argtypes = []
        setter.restype = wintypes.BOOL
        return bool(setter())
    except Exception:
        LOGGER.debug("设置系统级 DPI 感知失败", exc_info=True)
        return False


def _enable_dpi_awareness() -> str:
    """Enable PerMonitorV2 DPI awareness before any Win32 window is created.

    A system-DPI-aware (or unaware) process is bitmap-stretched by Windows on
    displays whose effective DPI differs from the system DPI, which makes both
    text and images blurry on 4K/300% screens and mixed-DPI setups.  pywebview
    6.2.1 only calls ``SetProcessDPIAware()`` inside ``webview.start()``, so the
    app switches to PerMonitorV2 itself, falling back to Per-Monitor and then
    system DPI awareness on older/restricted systems.  Returns the label of
    the awareness actually in effect.
    """
    global _dpi_awareness_done, _dpi_awareness_mode
    if not IS_WINDOWS:
        _dpi_awareness_mode = "non-windows"
        return _dpi_awareness_mode
    if _dpi_awareness_done:
        return _dpi_awareness_mode
    _dpi_awareness_done = True
    current = _query_dpi_awareness()
    mode = current
    if current not in {"per-monitor-v2", "per-monitor"}:
        if _set_per_monitor_v2_awareness():
            mode = "per-monitor-v2"
        elif current in {"unaware", "unknown"}:
            if _set_per_monitor_v1_awareness():
                mode = "per-monitor"
            elif _set_system_dpi_awareness():
                mode = "system"
            else:
                mode = current
        else:
            # e.g. an AppCompat shim locks the process to system DPI awareness;
            # Windows does not allow upgrading once awareness has been fixed.
            mode = current
    actual = _query_dpi_awareness()
    if actual == "per-monitor-v2":
        mode = "per-monitor-v2"
    elif actual == "per-monitor" and mode != "per-monitor-v2":
        mode = actual
    elif actual in {"system", "unaware"}:
        mode = actual
    _dpi_awareness_mode = mode
    if mode == "per-monitor-v2":
        LOGGER.info("DPI 感知模式：PerMonitorV2")
    elif mode == "per-monitor":
        LOGGER.warning("DPI 感知模式：仅 Per-Monitor（非 V2）；高缩放或混合 DPI 屏幕可能模糊")
    elif mode == "system":
        LOGGER.warning(
            "DPI 感知模式：仅系统级（非 PerMonitorV2）；300% 等缩放或混合 DPI 屏幕可能模糊"
        )
    elif mode == "unaware":
        LOGGER.warning(
            "DPI 感知模式：未感知；界面会被系统拉伸变模糊（请检查应用兼容性/缩放覆盖设置）"
        )
    else:
        LOGGER.warning("DPI 感知模式未知：%s", mode)
    return mode


def _system_dpi_scale() -> float:
    """Current system DPI scale (1.0 = 96 DPI, 3.0 = 300%)."""
    if not IS_WINDOWS:
        return 1.0
    _enable_dpi_awareness()
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        getter = getattr(user32, "GetDpiForSystem", None)
        if getter is not None:
            getter.argtypes = []
            getter.restype = wintypes.UINT
            dpi = int(getter())
            if dpi > 0:
                return max(1.0, dpi / 96.0)
    except Exception:
        LOGGER.debug("GetDpiForSystem 失败", exc_info=True)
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


def _monitor_dpi(monitor: Any) -> int:
    """Effective DPI of an HMONITOR (falling back to the system/GDI DPI)."""
    if not IS_WINDOWS:
        return 96
    try:
        shcore = ctypes.WinDLL("shcore")
        getter = getattr(shcore, "GetDpiForMonitor", None)
        if getter is not None and monitor:
            getter.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_uint),
                ctypes.POINTER(ctypes.c_uint),
            ]
            getter.restype = ctypes.c_long
            dpi_x = ctypes.c_uint(0)
            dpi_y = ctypes.c_uint(0)
            if (
                int(getter(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))) == 0
                and dpi_x.value > 0
            ):
                return int(dpi_x.value)
    except Exception:
        LOGGER.debug("GetDpiForMonitor 失败", exc_info=True)
    return max(96, int(round(_system_dpi_scale() * 96.0)))


def _primary_monitor_metrics() -> tuple[int, int, int] | None:
    """Return ``(work_width, work_height, dpi)`` for the primary monitor.

    Width/height are physical pixels from ``GetMonitorInfoW`` (reliable after
    PerMonitorV2 is enabled), and DPI comes from the monitor itself so window
    sizes stay correct even when the system DPI differs from the display DPI.
    """
    if not IS_WINDOWS:
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        monitor = user32.MonitorFromPoint(POINT(0, 0), 1)  # MONITOR_DEFAULTTOPRIMARY
        if monitor:
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                width = int(info.rcWork.right - info.rcWork.left)
                height = int(info.rcWork.bottom - info.rcWork.top)
                if width > 0 and height > 0:
                    dpi = _monitor_dpi(monitor)
                    if dpi > 0:
                        return width, height, dpi
    except Exception:
        LOGGER.debug("读取主显示器 DPI/工作区失败", exc_info=True)
    return None


def _fallback_work_area_physical() -> tuple[int, int] | None:
    """Fallback physical screen area when GetMonitorInfoW is unavailable."""
    if not IS_WINDOWS:
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width > 0 and height > 0:
                return width, height
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        if width > 0 and height > 0:
            return width, height
    except Exception:
        LOGGER.debug("读取屏幕工作区失败", exc_info=True)
    return None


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

    With PerMonitorV2 enabled, the primary monitor's work area and DPI are
    queried in physical pixels and converted to logical sizes.  pywebview
    expects *logical* widths/heights and multiplies them by the window scale,
    so without this conversion 620x740 would become 1860x2220 on a 300%
    screen, i.e. taller than the 2160-pixel display.
    """
    width = max(min_width, int(width))
    height = max(min_height, int(height))
    if not IS_WINDOWS:
        return width, height
    try:
        _enable_dpi_awareness()
        metrics = _primary_monitor_metrics()
        if metrics is not None:
            physical_width, physical_height, dpi = metrics
            scale = max(1.0, dpi / 96.0)
        else:
            area = _fallback_work_area_physical()
            if area is None:
                return width, height
            physical_width, physical_height = area
            scale = _system_dpi_scale()
        logical_width = max(1, int(round(physical_width / scale)))
        logical_height = max(1, int(round(physical_height / scale)))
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


def _right_edge_xy(
    work_rect: tuple[int, int, int, int],
    window_width: int,
    window_scale: float,
    margin: int = 24,
) -> tuple[int, int]:
    """Top-right window position in physical pixels for a monitor work area."""
    scale = max(1.0, float(window_scale))
    physical_margin = int(round(margin * scale))
    x = int(work_rect[2]) - int(window_width) - physical_margin
    y = int(work_rect[1]) + physical_margin
    return x, y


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
            try:
                window_scale = max(1.0, _monitor_dpi(monitor) / 96.0)
            except Exception:
                window_scale = _system_dpi_scale()
        x, y = _right_edge_xy(
            (info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom),
            width,
            window_scale,
            margin,
        )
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
# Desktop note chrome / transparency / tray helpers
# ---------------------------------------------------------------------------
def _window_hwnd(window: Any) -> int | None:
    return winwindow.get_window_handle(window)


def _set_desktop_native_background(window: Any) -> None:
    """Run on the WinForms UI thread only (inside before_show).

    pywebview 6.2.1 leaves the Form BackColor at the WinForms default (white)
    and relies on the Show/Hide timing hack for transparency.  Setting the
    background black together with the DWM alpha enabled by
    ``winwindow.enable_dwm_transparency()`` makes non-WebView pixels transparent
    deterministically (same approach as current pywebview master).
    """
    try:
        from System.Drawing import Color

        native = getattr(window, "native", None)
        if native is None:
            return
        native.BackColor = Color.Black
        browser = getattr(native, "browser", None)
        webview_control = getattr(browser, "webview", None)
        if webview_control is not None:
            try:
                webview_control.DefaultBackgroundColor = Color.Transparent
            except Exception:
                LOGGER.debug("重设 WebView2 透明背景失败", exc_info=True)
    except Exception:
        LOGGER.debug("设置便签透明背景失败", exc_info=True)


def _apply_desktop_chrome(window: Any, *, hide_taskbar: bool = True) -> bool:
    """Apply DWM transparency, frameless polish and taskbar hiding (idempotent)."""
    hwnd = _window_hwnd(window)
    if hwnd is None:
        return False
    try:
        result = winwindow.apply_desktop_window_chrome(hwnd, hide_taskbar=hide_taskbar)
    except Exception:
        LOGGER.debug("应用便签窗口透明/无边框修复失败", exc_info=True)
        return False
    if result.get("frameless") or result.get("transparency"):
        LOGGER.debug("便签窗口 chrome：%s", result)
    else:
        LOGGER.warning("便签窗口透明/无边框修复未生效：%s", result)
    return bool(result.get("frameless") or result.get("transparency"))


def _prepare_desktop_before_show(
    window: Any,
    settings: dict[str, Any],
    position_fn: Callable[[], None],
) -> None:
    """UI-thread hook: fix backdrop/chrome before pywebview's first Show()."""
    _set_desktop_native_background(window)
    hwnd = _window_hwnd(window)
    if hwnd is not None:
        try:
            if bool(settings.get("on_top", False)):
                winwindow.set_window_topmost(hwnd, True)
        except Exception:
            LOGGER.debug("便签首次显示前置顶失败", exc_info=True)
    _apply_desktop_chrome(window, hide_taskbar=True)
    position_fn()


def _schedule_desktop_chrome_reapply(
    window: Any, delays: tuple[float, ...] = (0.35, 1.1)
) -> None:
    """Re-assert DWM/style state after WebView2 first paints (safe/idempotent)."""

    def run() -> None:
        _apply_desktop_chrome(window, hide_taskbar=True)

    for delay in delays:
        timer = threading.Timer(max(0.0, float(delay)), run)
        timer.daemon = True
        timer.start()


def _ensure_classic_taskbar_icon(window: Any) -> None:
    hwnd = _window_hwnd(window)
    if hwnd is None:
        return
    try:
        winwindow.set_taskbar_visible(hwnd, True)
    except Exception:
        LOGGER.debug("确保大屏模式任务栏图标失败", exc_info=True)


# ---------------------------------------------------------------------------
# Post-creation DPI validation (window + WebView2 host)
# ---------------------------------------------------------------------------
def _js_dpi_snapshot(window: Any) -> dict[str, Any]:
    """Read devicePixelRatio and viewport/screen metrics from the page."""
    try:
        script = (
            "({dpr: Number(window.devicePixelRatio)||0,"
            " innerWidth: Number(window.innerWidth)||0,"
            " innerHeight: Number(window.innerHeight)||0,"
            " outerWidth: Number(window.outerWidth)||0,"
            " outerHeight: Number(window.outerHeight)||0,"
            " availWidth: Number(window.screen && window.screen.availWidth)||0,"
            " availHeight: Number(window.screen && window.screen.availHeight)||0})"
        )
        data = window.evaluate_js(script)
        return data if isinstance(data, dict) else {}
    except Exception:
        LOGGER.debug("读取页面 DPI 信息失败", exc_info=True)
        return {}


def _window_dpi_metrics(window: Any) -> dict[str, Any]:
    """Win32 outer/client size and effective DPI for a pywebview window."""
    metrics: dict[str, Any] = {}
    if not IS_WINDOWS:
        return metrics
    try:
        from ctypes import wintypes

        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is None:
            return metrics
        hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
        user32 = ctypes.windll.user32
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        user32.GetDpiForWindow.restype = wintypes.UINT
        outer = wintypes.RECT()
        client = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(outer)):
            metrics["outer_size"] = (
                int(outer.right - outer.left),
                int(outer.bottom - outer.top),
            )
        if user32.GetClientRect(hwnd, ctypes.byref(client)):
            metrics["client_size"] = (
                int(client.right - client.left),
                int(client.bottom - client.top),
            )
        dpi = int(user32.GetDpiForWindow(hwnd))
        if dpi > 0:
            metrics["window_dpi"] = dpi
    except Exception:
        LOGGER.debug("读取窗口 DPI 指标失败", exc_info=True)
    return metrics


def _diagnose_dpi(
    *,
    process_mode: str,
    window_dpi: int | None,
    outer_size: tuple[int, int] | None,
    client_size: tuple[int, int] | None,
    expected_logical: tuple[int, int],
    js: dict[str, Any] | None,
    frameless: bool,
) -> tuple[list[str], dict[str, Any]]:
    """Return human-readable DPI problems and the measurements behind them."""
    issues: list[str] = []
    snapshot = dict(js or {})
    details: dict[str, Any] = {
        "process_mode": process_mode,
        "window_dpi": window_dpi,
        "window_scale": 0.0,
        "outer_size": outer_size,
        "client_size": client_size,
        "expected_logical": expected_logical,
        "js": snapshot,
        "physical_matches": False,
        "dpr_mismatch": False,
        "dpr_underscaled": False,
        "dpr_matches": False,
    }
    if process_mode and process_mode not in {"per-monitor-v2", "non-windows"}:
        issues.append(f"进程 DPI 感知为 {process_mode}（非 PerMonitorV2）")
    scale = 0.0
    if window_dpi and window_dpi > 0:
        scale = max(1.0, float(window_dpi) / 96.0)
        details["window_scale"] = scale
        target_size = client_size if frameless else outer_size
        if target_size and expected_logical:
            expected_w = expected_logical[0] * scale
            expected_h = expected_logical[1] * scale
            tolerance_w = max(8.0 if not frameless else 6.0, expected_w * 0.02)
            tolerance_h = max(8.0 if not frameless else 6.0, expected_h * 0.02)
            if (
                abs(target_size[0] - expected_w) > tolerance_w
                or abs(target_size[1] - expected_h) > tolerance_h
            ):
                issues.append(
                    f"窗口物理尺寸 {target_size[0]}x{target_size[1]} 与期望 "
                    f"{round(expected_w)}x{round(expected_h)}"
                    f"（逻辑 {expected_logical[0]}x{expected_logical[1]} × {scale:.2f}）不符"
                )
            else:
                details["physical_matches"] = True
    dpr = float(snapshot.get("dpr") or 0.0)
    details["js_dpr"] = dpr
    if scale > 0:
        if dpr <= 0:
            issues.append("页面未报告 devicePixelRatio，无法确认 WebView2 是否按高 DPI 渲染")
        elif abs(dpr - scale) > 0.05:
            details["dpr_mismatch"] = True
            if dpr < scale:
                details["dpr_underscaled"] = True
                issues.append(
                    f"WebView2 devicePixelRatio={dpr:g} 低于窗口缩放 {scale:.2f}，文字/图片会模糊"
                )
            else:
                issues.append(
                    f"WebView2 devicePixelRatio={dpr:g} 高于窗口缩放 {scale:.2f}"
                    "（可能是文本/页面缩放，不自动修改）"
                )
        else:
            details["dpr_matches"] = True
    inner_w = float(snapshot.get("innerWidth") or 0.0)
    if frameless and expected_logical and inner_w > 0:
        if abs(inner_w - expected_logical[0]) > 2:
            issues.append(
                f"页面视口宽度 {inner_w:g} 与期望逻辑宽度 {expected_logical[0]} 不一致"
            )
    if client_size and dpr > 0 and inner_w > 0:
        css_physical_w = inner_w * dpr
        if abs(css_physical_w - client_size[0]) > max(6.0, client_size[0] * 0.02):
            issues.append(
                f"页面视口×DPR={css_physical_w:g}px 与客户区物理宽度 {client_size[0]}px 不一致"
            )
    return issues, details


def _repair_webview_rasterization_scale(window: Any, scale: float) -> bool:
    """Best-effort correction of WebView2's RasterizationScale on the UI thread."""
    if not IS_WINDOWS or scale <= 0:
        return False
    native = getattr(window, "native", None)
    if native is None:
        return False
    try:
        from System import Func, Type
        from System.Reflection import BindingFlags
    except Exception:
        LOGGER.debug("无法加载 .NET 反射类型，跳过 WebView2 DPI 校正", exc_info=True)
        return False
    outcome: dict[str, Any] = {"ok": False, "old": None, "new": None, "error": ""}

    def _apply() -> None:
        try:
            browser = getattr(native, "browser", None)
            webview_control = getattr(browser, "webview", None)
            if webview_control is None:
                outcome["error"] = "webview control missing"
                return
            field = webview_control.GetType().GetField(
                "_coreWebView2Controller",
                BindingFlags.NonPublic | BindingFlags.Instance,
            )
            controller = field.GetValue(webview_control) if field is not None else None
            if controller is None:
                outcome["error"] = "controller not ready"
                return
            outcome["old"] = float(controller.RasterizationScale)
            controller.RasterizationScale = float(scale)
            outcome["new"] = float(controller.RasterizationScale)
            outcome["ok"] = True
        except Exception as exc:
            outcome["error"] = f"{type(exc).__name__}: {exc}"

    try:
        native.Invoke(Func[Type](_apply))
    except Exception:
        LOGGER.debug("WebView2 RasterizationScale 校正调用失败", exc_info=True)
        return False
    if outcome["ok"]:
        LOGGER.info(
            "WebView2 RasterizationScale 已校正：%s → %s（期望 %s）",
            outcome["old"],
            outcome["new"],
            scale,
        )
        return True
    LOGGER.debug("WebView2 RasterizationScale 校正未生效：%s", outcome["error"])
    return False


def _validate_window_dpi(
    window: Any,
    expected_width: int,
    expected_height: int,
    *,
    frameless: bool,
    label: str,
) -> dict[str, Any]:
    """Log window/WebView2 DPI state after startup and repair a clear DPR mismatch."""
    report: dict[str, Any] = {"label": label}
    try:
        process_mode = _query_dpi_awareness()
        metrics = _window_dpi_metrics(window)
        snapshot = _js_dpi_snapshot(window)
        issues, details = _diagnose_dpi(
            process_mode=process_mode,
            window_dpi=metrics.get("window_dpi"),
            outer_size=metrics.get("outer_size"),
            client_size=metrics.get("client_size"),
            expected_logical=(int(expected_width), int(expected_height)),
            js=snapshot,
            frameless=frameless,
        )
        report.update(details)
        report["issues"] = issues
        LOGGER.info(
            "DPI 校验[%s]：进程=%s，窗口 DPI=%s（×%.2f），外框=%s，客户区=%s，"
            "JS devicePixelRatio=%s，视口=%sx%s，可用屏幕=%sx%s，期望逻辑=%sx%s",
            label,
            details["process_mode"],
            details["window_dpi"],
            details["window_scale"],
            details["outer_size"],
            details["client_size"],
            details["js"].get("dpr"),
            details["js"].get("innerWidth"),
            details["js"].get("innerHeight"),
            details["js"].get("availWidth"),
            details["js"].get("availHeight"),
            expected_width,
            expected_height,
        )
        for issue in issues:
            LOGGER.warning("DPI 校验[%s]：%s", label, issue)
        if details.get("dpr_underscaled") and details.get("physical_matches"):
            report["repaired"] = _repair_webview_rasterization_scale(
                window, details["window_scale"]
            )
        return report
    except Exception:
        LOGGER.debug("DPI 校验[%s]失败", label, exc_info=True)
        return report


def _schedule_dpi_validation(
    window: Any,
    expected_width: int,
    expected_height: int,
    *,
    frameless: bool,
    label: str,
    delay: float = 0.45,
) -> None:
    """Validate DPI shortly after load without delaying the first paint."""
    def run() -> None:
        _validate_window_dpi(
            window,
            expected_width,
            expected_height,
            frameless=frameless,
            label=label,
        )

    timer = threading.Timer(max(0.0, delay), run)
    timer.daemon = True
    timer.start()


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
# Self restart (transparent note width changes)
# ---------------------------------------------------------------------------
def _restart_entry_path(entry: str | os.PathLike[str] | None = None) -> Path | None:
    """Locate the app.py / app.pyc entry that the current process was started with."""
    candidates: list[Path] = []
    if entry is not None:
        candidates.append(Path(entry))
    if sys.argv and sys.argv[0]:
        candidates.append(Path(sys.argv[0]))
    try:
        candidates.append(Path(__file__))
    except NameError:  # pragma: no cover - executed oddly
        pass
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except OSError:
            continue
        if resolved.is_file() and resolved.suffix.lower() in {".py", ".pyc", ".pyw"}:
            return resolved
    for name in ("app.py", "app.pyc", "run.py", "run.pyc"):
        fallback = APP_ROOT / name
        if fallback.is_file():
            return fallback.resolve()
    return None


def _restart_argv_for_mode(
    raw_argv: Iterable[str] | None, target_mode: str | None
) -> list[str]:
    """Build child argv for a display-mode switch.

    ``--classic`` / ``--desktop`` force a mode for one launch, so they must be
    removed before the saved ``window_mode`` setting can take effect.  A width
    restart (``target_mode is None``) keeps every original argument untouched.
    """
    args = [str(item) for item in (raw_argv or [])]
    if target_mode not in {"desktop", "classic"}:
        return args
    filtered = [item for item in args if item not in {"--classic", "--desktop"}]
    filtered.append("--desktop" if target_mode == "desktop" else "--classic")
    return filtered


def _build_restart_spec(
    raw_argv: Iterable[str] | None = None,
    *,
    executable: str | os.PathLike[str] | None = None,
    entry: str | os.PathLike[str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    frozen: bool | None = None,
) -> tuple[list[str], str] | None:
    """Build the command and working directory needed to relaunch this app."""
    args = [str(item) for item in (raw_argv or [])]
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe = str(executable if executable is not None else sys.executable)
    if not exe:
        return None
    workdir = str(cwd if cwd is not None else os.getcwd())
    if is_frozen:
        return [exe, *args], workdir
    entry_path = _restart_entry_path(entry)
    if entry_path is None:
        return None
    return [exe, str(entry_path), *args], workdir


def _spawn_restart(restart_spec: tuple[list[str], str] | None) -> bool:
    """Start the replacement process (the caller must release the mutex first)."""
    if not restart_spec:
        return False
    command, workdir = restart_spec
    env = os.environ.copy()
    env[_RESTART_ENV_FLAG] = "1"
    kwargs: dict[str, Any] = {
        "cwd": workdir,
        "env": env,
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if IS_WINDOWS and creationflags:
        kwargs["creationflags"] = creationflags
    try:
        subprocess.Popen(command, **kwargs)
    except Exception:
        LOGGER.exception("自动重启失败，命令：%s", command)
        return False
    LOGGER.info("已启动新进程（自动重启）：%s", command)
    return True


def _restart_after_exit(restart_spec: tuple[list[str], str] | None) -> bool:
    """Release the single-instance mutex, then launch the replacement process."""
    _release_single_instance()
    # Give Windows a moment to tear down the mutex object before the child calls
    # CreateMutexW; the child also retries briefly if it still sees the mutex.
    try:
        time.sleep(0.05)
    except Exception:
        pass
    return _spawn_restart(restart_spec)


# ---------------------------------------------------------------------------
# Main flows
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    _enable_dpi_awareness()
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    startup_cwd = os.getcwd()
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
    LOGGER.info(
        "进程信息：入口=%s，可执行文件=%s，参数=%s，工作目录=%s",
        sys.argv[0] if sys.argv else "",
        sys.executable,
        raw_argv,
        startup_cwd,
    )
    dpi_mode = _dpi_awareness_mode or _query_dpi_awareness()
    if dpi_mode == "per-monitor-v2":
        LOGGER.info("DPI 感知模式：PerMonitorV2")
    elif dpi_mode != "non-windows":
        LOGGER.warning("DPI 感知模式：%s（未达到 PerMonitorV2，界面可能模糊）", dpi_mode)
    if os.environ.get(_RESTART_ENV_FLAG) == "1":
        LOGGER.info("本次启动来自自动重启（窗口宽度或显示方式切换）。")
        os.environ.pop(_RESTART_ENV_FLAG, None)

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
    # Both desktop and classic window modes can auto-restart: width changes in
    # the note mode and desktop<->classic display-mode switches.
    restart_spec_builder: Callable[[str | None], tuple[list[str], str] | None] | None = None
    restart_spec: tuple[list[str], str] | None = None
    if gui_mode and not browser_mode and IS_WINDOWS:
        restart_spec = _build_restart_spec(raw_argv, cwd=startup_cwd)
        if restart_spec is not None:
            def _build_restart_for(target_mode: str | None = None):
                return _build_restart_spec(
                    _restart_argv_for_mode(raw_argv, target_mode),
                    cwd=startup_cwd,
                )

            restart_spec_builder = _build_restart_for
        else:
            LOGGER.warning("无法构建自动重启命令；窗口切换/显示方式切换将要求手动重新打开软件")
    if gui_mode:
        LOGGER.info(
            "启动方式：%s",
            "桌面悬浮便签" if desktop_mode else "大屏模式",
        )

    if args.no_window:
        LOGGER.info("无窗口模式：仅提供局域网 HTTP 服务")
    elif IS_WINDOWS:
        acquired, activated = _wait_for_single_instance()
        if activated:
            LOGGER.info("检测到已运行的实例，已切换到已有窗口。")
            _log_launcher_diagnostic(
                "second-instance: exiting 0 after activating existing window"
            )
            return 0
        if not acquired:
            settings = store.snapshot()
            local_url = f"http://127.0.0.1:{settings.get('port', 5080)}/"
            LOGGER.warning(
                "检测到已有实例的互斥体，但等待后仍未找到可唤起窗口或未能将其置前"
                "（可能正在启动/退出，或被 Windows 前台锁拒绝）；已改用浏览器打开现有页面：%s",
                local_url,
            )
            _log_launcher_diagnostic(
                f"second-instance: activation failed; opening browser fallback {local_url}"
            )
            webbrowser.open(local_url)
            return 0
        LOGGER.info("已获得单实例互斥体，继续启动。")
        _log_launcher_diagnostic(
            f"first-instance: acquired mutex; version={VERSION} argv={raw_argv} cwd={startup_cwd}"
        )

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
    pending_restart_spec: tuple[list[str], str] | None = None

    stop_event = threading.Event()
    app = create_app(
        paths,
        port=port,
        settings_store=store,
        shutdown_callback=stop_event.set,
    )
    parent_sync_service = app.extensions["homework_board"].get("parent_sync")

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
        if parent_sync_service is not None:
            try:
                parent_sync_service.start()
            except Exception:
                LOGGER.exception("启动家长页后台同步失败（不影响本地使用）")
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
                        "桌面悬浮便签需要 WebView2；本次将用默认浏览器打开大屏模式。\n"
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
                exit_code, pending_restart_spec = _run_desktop_window(
                    app,
                    store,
                    paths,
                    desktop_url,
                    stop_event,
                    restart_spec=restart_spec,
                    restart_spec_builder=restart_spec_builder,
                )
            else:
                exit_code, pending_restart_spec = _run_native_window(
                    app,
                    store,
                    paths,
                    local_url,
                    stop_event,
                    restart_spec=restart_spec,
                    restart_spec_builder=restart_spec_builder,
                )
            return exit_code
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
        if parent_sync_service is not None:
            try:
                parent_sync_service.stop()
            except Exception:
                LOGGER.debug("停止家长页后台同步时出错", exc_info=True)
        try:
            server.close()
        except Exception:
            LOGGER.debug("关闭 HTTP 服务时出错", exc_info=True)
        try:
            http_thread.join(timeout=3.0)
        except Exception:
            pass
        if pending_restart_spec:
            LOGGER.info("正在自动重启班级作业板以应用新设置……")
            if not _restart_after_exit(pending_restart_spec):
                LOGGER.error("自动重启失败，请手动重新打开班级作业板。")
                _message_box(
                    "设置已保存，但自动重启失败。\n\n请重新打开班级作业板。",
                    error=True,
                )
        LOGGER.info("班级作业板已退出。")


def _run_desktop_window(
    app: Any,
    store: SettingsStore,
    paths: DataPaths,
    desktop_url: str,
    stop_event: threading.Event,
    restart_spec: tuple[list[str], str] | None = None,
    restart_spec_builder: Callable[[str | None], tuple[list[str], str] | None] | None = None,
) -> tuple[int, tuple[list[str], str] | None]:
    """Open the compact transparent note panel at the right edge of the desktop.

    The window is frameless/transparent but NOT maximized: it leaves most of
    the desktop visible. JavaScript asks the native bridge to carve out only
    notes and floating widgets, so the rest of the panel area stays click-through.
    """
    import webview

    settings = store.snapshot()
    width, height = _desktop_geometry(store)
    state_lock = threading.Lock()
    restart_plan: dict[str, Any] = {"spec": None, "target": None}
    close_started = threading.Event()
    quit_requested = threading.Event()
    tray_state: dict[str, Any] = {"icon": None, "attempted": False}

    def make_restart_spec(target_mode: str | None):
        if restart_spec_builder is not None:
            try:
                return restart_spec_builder(target_mode)
            except Exception:
                LOGGER.exception("构建自动重启命令失败")
                return None
        return restart_spec

    def stop_tray() -> None:
        with state_lock:
            icon = tray_state["icon"]
            tray_state["icon"] = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                LOGGER.debug("清理系统托盘图标失败", exc_info=True)

    def restore_taskbar_icon() -> None:
        hwnd = _window_hwnd(window)
        if hwnd is not None:
            try:
                winwindow.set_taskbar_visible(hwnd, True)
            except Exception:
                LOGGER.debug("恢复任务栏图标失败", exc_info=True)

    def show_note() -> None:
        hwnd = _window_hwnd(window)
        if hwnd is not None and winwindow.show_and_activate(hwnd):
            return
        try:
            window.show()
        except Exception:
            LOGGER.debug("从托盘显示便签窗口失败", exc_info=True)

    def start_tray() -> None:
        with state_lock:
            if tray_state["attempted"]:
                return
            tray_state["attempted"] = True
        hwnd = _window_hwnd(window)
        if hwnd is None:
            LOGGER.warning("便签窗口尚无句柄，未创建系统托盘图标")
            return
        icon = None
        try:
            from homework_board.tray import SystemTrayIcon

            icon = SystemTrayIcon(
                on_show=show_note,
                on_quit=request_quit,
                tooltip=APP_NAME,
                icon_path=APP_ROOT / "assets" / "app.ico",
            )
            if icon.start(hwnd):
                with state_lock:
                    tray_state["icon"] = icon
                LOGGER.info("系统托盘图标已创建（左键显示便签；右键菜单：显示便签 / 退出）")
                return
            LOGGER.warning("系统托盘图标创建失败，恢复任务栏图标")
        except Exception:
            LOGGER.exception("创建系统托盘失败，恢复任务栏图标")
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
        restore_taskbar_icon()

    def request_quit() -> bool:
        with state_lock:
            quit_requested.set()
            restart_plan["spec"] = None
            restart_plan["target"] = None
            if close_started.is_set():
                return True
            close_started.set()
        LOGGER.info("正在退出班级作业板……")
        stop_tray()
        try:
            window.destroy()
        except Exception:
            with state_lock:
                close_started.clear()
            LOGGER.exception("退出时关闭窗口失败")
            return False
        return True

    def request_restart(target_mode: str | None = None) -> bool:
        normalized = (
            "desktop" if target_mode == "desktop" else ("classic" if target_mode == "classic" else None)
        )
        with state_lock:
            if quit_requested.is_set():
                return False
            if close_started.is_set():
                if normalized is not None:
                    spec = make_restart_spec(normalized)
                    if spec is not None:
                        restart_plan["spec"] = spec
                        restart_plan["target"] = normalized
                return restart_plan["spec"] is not None
            spec = make_restart_spec(normalized)
            if spec is None:
                LOGGER.error("无法构建自动重启命令，保留当前窗口")
                return False
            restart_plan["spec"] = spec
            restart_plan["target"] = normalized
            close_started.set()
        if normalized in {"desktop", "classic"}:
            label = "桌面便签" if normalized == "desktop" else "大屏模式"
            LOGGER.info("显示方式将切换为%s，正在关闭窗口并自动重启……", label)
        else:
            LOGGER.info("便签宽度已保存，正在关闭窗口并自动重启……")
        stop_tray()
        try:
            window.destroy()
        except Exception:
            with state_lock:
                close_started.clear()
                restart_plan["spec"] = None
                restart_plan["target"] = None
            LOGGER.exception("自动重启时关闭窗口失败")
            return False
        return True

    bridge = NativeApi(
        store,
        paths,
        mode="desktop",
        on_restart=(
            request_restart
            if (restart_spec is not None or restart_spec_builder is not None)
            else None
        ),
    )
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

    def before_show() -> None:
        # Runs synchronously on the WinForms UI thread before the first Show().
        try:
            _prepare_desktop_before_show(window, settings, position_once)
        except Exception:
            LOGGER.exception("便签显示前初始化透明/无边框失败")

    def on_shown() -> None:
        _apply_desktop_chrome(window, hide_taskbar=True)
        position_once()
        start_tray()

    def after_loaded() -> None:
        _apply_window_icon(window)
        _apply_desktop_chrome(window, hide_taskbar=True)
        position_once()
        _schedule_dpi_validation(
            window, width, height, frameless=True, label="桌面便签"
        )
        _schedule_desktop_chrome_reapply(window)

    def on_closed() -> None:
        stop_tray()

    if restart_spec is None and restart_spec_builder is None:
        LOGGER.warning(
            "无法构建自动重启命令，便签宽度调整将尝试在当前窗口直接生效"
        )
    window.events.before_show += before_show
    window.events.shown += on_shown
    window.events.loaded += after_loaded
    window.events.closed += on_closed
    LOGGER.info("打开桌面便签小窗：%s×%s（右侧半屏宽、高度贴底、透明、无边框）", width, height)
    try:
        webview.start()
    finally:
        stop_tray()
    LOGGER.info("桌面便签窗口已关闭。")
    return 0, restart_plan["spec"]


def _run_native_window(
    app: Any,
    store: SettingsStore,
    paths: DataPaths,
    local_url: str,
    stop_event: threading.Event,
    restart_spec: tuple[list[str], str] | None = None,
    restart_spec_builder: Callable[[str | None], tuple[list[str], str] | None] | None = None,
) -> tuple[int, tuple[list[str], str] | None]:
    # Imported lazily so the headless server and tests don't need a GUI backend.
    import webview

    settings = store.snapshot()
    width, height = _fit_window_size(
        int(settings.get("window", {}).get("width", 1440)),
        int(settings.get("window", {}).get("height", 900)),
    )
    state_lock = threading.Lock()
    restart_plan: dict[str, Any] = {"spec": None, "target": None}
    close_started = threading.Event()

    def make_restart_spec(target_mode: str | None):
        if restart_spec_builder is not None:
            try:
                return restart_spec_builder(target_mode)
            except Exception:
                LOGGER.exception("构建自动重启命令失败")
                return None
        return restart_spec

    def request_restart(target_mode: str | None = None) -> bool:
        normalized = (
            "desktop" if target_mode == "desktop" else ("classic" if target_mode == "classic" else None)
        )
        with state_lock:
            if close_started.is_set():
                return restart_plan["spec"] is not None
            spec = make_restart_spec(normalized)
            if spec is None:
                LOGGER.error("无法构建自动重启命令，保留当前窗口")
                return False
            restart_plan["spec"] = spec
            restart_plan["target"] = normalized
            close_started.set()
        if normalized in {"desktop", "classic"}:
            label = "桌面便签" if normalized == "desktop" else "大屏模式"
            LOGGER.info("显示方式将切换为%s，正在关闭窗口并自动重启……", label)
        else:
            LOGGER.info("正在关闭窗口并自动重启……")
        try:
            window.destroy()
        except Exception:
            with state_lock:
                close_started.clear()
                restart_plan["spec"] = None
                restart_plan["target"] = None
            LOGGER.exception("自动重启时关闭窗口失败")
            return False
        return True

    restart_available = restart_spec is not None or restart_spec_builder is not None
    bridge = NativeApi(
        store,
        paths,
        mode="classic",
        on_restart=request_restart if restart_available else None,
    )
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
            hwnd = _window_hwnd(window)
            if hwnd is not None and winwindow.is_window_zoomed(hwnd):
                # Do not replace the remembered windowed size with a maximized
                # work-area size; "小窗口" must restore the previous bounds.
                return
            current_width = int(window.width)
            current_height = int(window.height)
            if current_width >= MIN_WINDOW_WIDTH and current_height >= MIN_WINDOW_HEIGHT:
                store.update(
                    {"window": {"width": current_width, "height": current_height}}
                )
        except Exception:
            LOGGER.debug("保存窗口尺寸失败", exc_info=True)

    centered = {"done": False}

    def center_once() -> None:
        """Center the classic/large-screen window once, as soon as it exists.

        Called from both ``shown`` and ``loaded``: the first event may fire
        before the window handle/geometry is usable, while the second is a
        safety net.  Once centered (or once the user has maximized/fullscreen),
        later activations/focus changes must never pull the window back, so the
        flag is sticky.  Maximized and fullscreen windows are left untouched.
        """
        if centered["done"]:
            return
        if getattr(bridge, "_is_fullscreen_now", False):
            return
        hwnd = _window_hwnd(window)
        if not hwnd:
            return
        try:
            if winwindow.is_window_zoomed(hwnd):
                return
        except Exception:
            LOGGER.debug("读取窗口最大化状态失败，仍尝试居中", exc_info=True)
        if winwindow.center_window(hwnd):
            centered["done"] = True

    def on_shown() -> None:
        center_once()

    def before_show() -> None:
        _ensure_classic_taskbar_icon(window)

    def after_loaded() -> None:
        _apply_window_icon(window)
        center_once()
        _schedule_dpi_validation(
            window, width, height, frameless=False, label="大屏模式"
        )

    if not restart_available:
        LOGGER.warning(
            "无法构建自动重启命令，切换显示方式将提示手动退出后重新打开"
        )
    window.events.before_show += before_show
    window.events.shown += on_shown
    window.events.closing += on_closing
    window.events.loaded += after_loaded
    LOGGER.info("打开桌面窗口：%s×%s", width, height)
    webview.start()
    LOGGER.info("桌面窗口已关闭。")
    return 0, restart_plan["spec"]


if __name__ == "__main__":
    raise SystemExit(main())

# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Small Win32 helpers for the native pywebview window.

Only the desktop-note and tray features need these calls, so they live in a
plain ctypes module instead of an extra runtime dependency.  The functions are
all safe to call from non-UI threads (they use Win32 messages/attributes
directly and never touch WinForms properties cross-thread).

The transparency/frameless approach mirrors pywebview's own current Windows
implementation (``enable_window_transparency`` / ``remove_caption``): pywebview
6.2.1 still relies only on the startup Show/Hide hack + WebView2 transparent
background, which intermittently exposes the white WinForms/WebView2 surface.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")

# Window styles / messages.
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOW = 5
SW_RESTORE = 9

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

HWND_TOP = 0
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

# Foreground activation / window discovery constants.
ASFW_ANY = 0xFFFFFFFF
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SPI_GETWORKAREA = 0x0030

# The desktop/classic window is owned by the bundled pythonw.exe (or a source
# checkout's Python).  The launcher exe exits immediately, but include it for
# completeness and for launchers that keep a window around.
DEFAULT_APP_PROCESS_NAMES = ("pythonw.exe", "python.exe", "班级作业板.exe")
# pywebview creates a WinForms Form on Windows; its window class starts with
# "WindowsForms10." (the trailing suffix varies per .NET build).
APP_WINDOW_CLASS_HINTS = ("WindowsForms10",)

# DWM attributes (Windows 10/11; unsupported attributes simply fail and are
# ignored on older builds).
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_DONOTROUND = 1
DWMSBT_NONE = 1
DWMWA_COLOR_NONE = 0xFFFFFFFE

DWM_BB_ENABLE = 0x1
DWM_BB_BLURREGION = 0x2

LRESULT = ctypes.c_ssize_t
HWND = ctypes.c_void_p
UINT = ctypes.c_uint
INT = ctypes.c_int
BOOL = ctypes.c_int
UINT_PTR = ctypes.c_size_t


class _MARGINS(ctypes.Structure):
    # Kept for completeness with the upstream framing helpers; the current
    # approach deliberately uses an empty blur region instead of extending the
    # DWM frame into the client area.
    _fields_ = [
        ("cxLeftWidth", INT),
        ("cxRightWidth", INT),
        ("cyTopHeight", INT),
        ("cyBottomHeight", INT),
    ]


class _DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [
        ("dwFlags", ctypes.c_uint32),
        ("fEnable", BOOL),
        ("hRgnBlur", ctypes.c_void_p),
        ("fTransitionOnMaximized", BOOL),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class TopLevelWindow:
    """Snapshot of one top-level window used to identify the running app."""

    hwnd: int
    title: str = ""
    class_name: str = ""
    process_name: str = ""
    process_path: str = ""
    visible: bool = True
    pid: int = 0


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable on any platform)
# ---------------------------------------------------------------------------
def desktop_frameless_style(style: int) -> int:
    """Remove caption/resize frame leftovers from a non-resizable note window.

    Matches pywebview master's ``remove_caption(..., resizable=False,
    keep_frame=False)``: DWM otherwise paints a white strip/border/shadow
    around the transparent area.
    """
    remove = WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX
    keep = WS_SYSMENU | WS_MINIMIZEBOX
    return (int(style) & ~remove) | keep


def taskbar_exstyle(exstyle: int, visible: bool) -> int:
    """Return the extended style needed for a taskbar button or tool window."""
    style = int(exstyle)
    if visible:
        # Clearing WS_EX_TOOLWINDOW is enough for our unowned top-level window;
        # keep WS_EX_APPWINDOW intact if WinForms had already set it.
        return style & ~WS_EX_TOOLWINDOW
    return (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW


def is_topmost_exstyle(exstyle: int) -> bool:
    return bool(int(exstyle) & WS_EX_TOPMOST)


def _basename(value: str) -> str:
    """Return the final path component for both Windows and POSIX paths."""
    text = str(value or "").strip().strip('"')
    if not text:
        return ""
    return text.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _normalize_path(value: str) -> str:
    """Best-effort normalized absolute path for executable comparisons."""
    text = str(value or "").strip().strip('"').replace("\\", "/")
    if not text:
        return ""
    # QueryFullProcessImageNameW may return an extended-length path.
    if text.startswith("//?/"):
        text = text[4:]
    prefix = "//" if text.startswith("//") else ""
    body = text[2:] if prefix else text
    parts: list[str] = []
    for part in body.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            continue
        parts.append(part)
    normalized = prefix + "/".join(parts)
    return normalized.casefold()


def same_executable_path(left: str, right: str) -> bool:
    """True when two Windows/POSIX executable paths point at the same file."""
    normalized_left = _normalize_path(left)
    normalized_right = _normalize_path(right)
    return bool(normalized_left) and normalized_left == normalized_right


def process_name_matches(
    process_name: str,
    allowed: Any = DEFAULT_APP_PROCESS_NAMES,
) -> bool:
    """True when *process_name* (or a full path) is one of the app processes."""
    name = _basename(process_name).casefold()
    if not name:
        return False
    return any(name == _basename(item).casefold() for item in allowed if item)


def window_class_matches(
    class_name: str,
    hints: Any = APP_WINDOW_CLASS_HINTS,
) -> bool:
    """True when a Win32 window class looks like a pywebview WinForms window."""
    name = str(class_name or "").strip().casefold()
    if not name:
        return False
    return any(
        name.startswith(str(hint).strip().casefold())
        for hint in hints
        if str(hint or "").strip()
    )


def window_title_matches(title: str, app_name: str) -> bool:
    """True when a window title is the app title or ``<class> · <app>``.

    ``board.js`` sets ``document.title`` to ``className + " · " + APP_NAME``
    (or plain ``APP_NAME`` before a class name is configured), so the classic
    window title is normally not an exact match for ``APP_NAME``.  Both
    ``· APP_NAME`` and ``·APP_NAME`` (with arbitrary class names, including
    embedded spaces or middle dots) are accepted; browser suffixes such as
    ``" - Microsoft Edge"`` are deliberately *not* matched.
    """
    clean_title = str(title or "").strip()
    clean_app = str(app_name or "").strip()
    if not clean_title or not clean_app:
        return False
    if clean_title == clean_app:
        return True
    if "·" not in clean_title:
        return False
    _, _, suffix = clean_title.rpartition("·")
    return suffix.strip() == clean_app


def window_match_score(
    candidate: TopLevelWindow,
    app_name: str,
    *,
    allowed_processes: Any = DEFAULT_APP_PROCESS_NAMES,
    class_hints: Any = APP_WINDOW_CLASS_HINTS,
    self_executable: str = "",
) -> int:
    """Rank how likely *candidate* is this app's own window (0 = not a match).

    Title matching alone is intentionally not enough when the window clearly
    belongs to another program (a browser tab, an Explorer folder named
    ``班级作业板``, ...).  A window is accepted when:

    * its title matches and its process/class is the app's (or unknown, e.g.
      when process details cannot be read), or
    * it runs from the same executable as the current process and either has
      the WinForms class or mentions the app in its title (covers a
      cleared/changed page title while skipping hidden IME/helper windows), or
    * it is a Python/WinForms window whose title still mentions the app, or a
      WinForms window from a Python process whose title was cleared/changed.
    """
    app = str(app_name or "").strip()
    if not app:
        return 0
    title = str(candidate.title or "").strip()
    process_name = candidate.process_name or _basename(candidate.process_path)
    process_known = bool(process_name)
    class_known = bool(str(candidate.class_name or "").strip())
    proc_ok = process_name_matches(process_name, allowed_processes)
    cls_ok = window_class_matches(candidate.class_name, class_hints)
    exe_ok = bool(self_executable) and same_executable_path(
        candidate.process_path, self_executable
    )
    title_match = window_title_matches(title, app)
    title_contains = app in title

    if title_match:
        if exe_ok:
            score = 100
        elif proc_ok or cls_ok:
            score = 90
        elif not process_known and not class_known:
            # Process/class details unavailable (restricted process): the
            # title is the only signal we can use, so keep it as a last resort.
            score = 50
        else:
            # Another program carrying the app name in its title (browser tab,
            # Explorer folder, editor title, ...).
            return 0
    elif exe_ok and (cls_ok or title_contains):
        # Same runtime executable: our window even if the page title has been
        # cleared or changed.  Requiring the WinForms class (or app name in the
        # title) skips hidden helper windows owned by the same process (IME,
        # MSCTFIME, DDE, ...), which never have an app title or class.
        score = 80
    elif proc_ok and title_contains:
        score = 70
    elif cls_ok and title_contains:
        score = 65
    elif proc_ok and cls_ok:
        # pywebview WinForms window from the app runtime whose title is
        # temporarily empty or was replaced by a custom page title.
        score = 60
    else:
        return 0
    if candidate.visible:
        score += 5
    return score


def select_app_window(
    candidates: Any,
    app_name: str,
    *,
    allowed_processes: Any = DEFAULT_APP_PROCESS_NAMES,
    class_hints: Any = APP_WINDOW_CLASS_HINTS,
    self_executable: str = "",
    exclude_pid: int | None = None,
) -> int | None:
    """Pick the best matching window handle from *candidates* (pure function)."""
    best_hwnd: int | None = None
    best_key: tuple[int, int, int] | None = None
    for index, candidate in enumerate(candidates):
        if exclude_pid and int(candidate.pid or 0) == int(exclude_pid):
            continue
        if not candidate.hwnd:
            continue
        score = window_match_score(
            candidate,
            app_name,
            allowed_processes=allowed_processes,
            class_hints=class_hints,
            self_executable=self_executable,
        )
        if score <= 0:
            continue
        # Highest score first; prefer visible windows, then EnumWindows'
        # top-to-bottom Z-order (earlier windows are on top).
        key = (score, 1 if candidate.visible else 0, -index)
        if best_key is None or key > best_key:
            best_key = key
            best_hwnd = int(candidate.hwnd)
    return best_hwnd


def center_window_position(
    work_rect: tuple[int, int, int, int],
    window_width: int,
    window_height: int,
) -> tuple[int, int] | None:
    """Return ``(x, y)`` physical pixels that center a window in a work area.

    ``work_rect`` uses Win32 ``RECT`` order ``(left, top, right, bottom)`` and
    physical pixels, matching ``GetMonitorInfoW``/``GetWindowRect`` under
    PerMonitorV2.  Negative coordinates (a monitor left of/above the primary)
    are preserved.  Windows larger than the work area are pinned to the top-left
    corner so the caption stays reachable.
    """
    try:
        left, top, right, bottom = (int(value) for value in work_rect)
        width = int(window_width)
        height = int(window_height)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0 or right <= left or bottom <= top:
        return None
    work_width = right - left
    work_height = bottom - top
    x = left + max(0, (work_width - width) // 2)
    y = top + max(0, (work_height - height) // 2)
    return int(x), int(y)


# ---------------------------------------------------------------------------
# Thin Win32 wrappers (monkeypatch-friendly for tests)
# ---------------------------------------------------------------------------
def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def _dwmapi():
    return ctypes.windll.dwmapi


def _gdi32():
    return ctypes.windll.gdi32


def _get_window_long(hwnd: int, index: int) -> int:
    user32 = _user32()
    getter = None
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        getter = getattr(user32, "GetWindowLongPtrW", None)
    if getter is not None:
        getter.argtypes = [HWND, INT]
        getter.restype = ctypes.c_ssize_t
    else:
        getter = user32.GetWindowLongW
        getter.argtypes = [HWND, INT]
        getter.restype = ctypes.c_long
    return int(getter(HWND(hwnd), int(index)) or 0)


def _set_window_long(hwnd: int, index: int, value: int) -> int:
    user32 = _user32()
    setter = None
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        setter = getattr(user32, "SetWindowLongPtrW", None)
    if setter is not None:
        setter.argtypes = [HWND, INT, ctypes.c_ssize_t]
        setter.restype = ctypes.c_ssize_t
    else:
        setter = user32.SetWindowLongW
        setter.argtypes = [HWND, INT, ctypes.c_long]
        setter.restype = ctypes.c_long
    return int(setter(HWND(hwnd), int(index), int(value)) or 0)


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    user32 = _user32()
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = BOOL
    rect = wintypes.RECT()
    if not user32.GetWindowRect(HWND(hwnd), ctypes.byref(rect)):
        return None
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _is_window_visible(hwnd: int) -> bool:
    user32 = _user32()
    user32.IsWindowVisible.argtypes = [HWND]
    user32.IsWindowVisible.restype = BOOL
    return bool(user32.IsWindowVisible(HWND(hwnd)))


def _is_iconic(hwnd: int) -> bool:
    user32 = _user32()
    user32.IsIconic.argtypes = [HWND]
    user32.IsIconic.restype = BOOL
    return bool(user32.IsIconic(HWND(hwnd)))


def _is_zoomed(hwnd: int) -> bool:
    user32 = _user32()
    user32.IsZoomed.argtypes = [HWND]
    user32.IsZoomed.restype = BOOL
    return bool(user32.IsZoomed(HWND(hwnd)))


def _show_window(hwnd: int, command: int) -> bool:
    user32 = _user32()
    user32.ShowWindow.argtypes = [HWND, INT]
    user32.ShowWindow.restype = BOOL
    return bool(user32.ShowWindow(HWND(hwnd), int(command)))


def _set_foreground_window(hwnd: int) -> bool:
    user32 = _user32()
    user32.SetForegroundWindow.argtypes = [HWND]
    user32.SetForegroundWindow.restype = BOOL
    return bool(user32.SetForegroundWindow(HWND(hwnd)))


def _as_hwnd(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    inner = getattr(value, "value", None)
    if inner is not None:
        try:
            return int(inner)
        except (TypeError, ValueError):
            return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _is_window(hwnd: int) -> bool:
    user32 = _user32()
    checker = getattr(user32, "IsWindow", None)
    if checker is None:
        return bool(hwnd)
    checker.argtypes = [HWND]
    checker.restype = BOOL
    return bool(checker(HWND(hwnd)))


def _get_window_text(hwnd: int) -> str:
    user32 = _user32()
    getter = getattr(user32, "GetWindowTextW", None)
    if getter is None:
        return ""
    getter.argtypes = [HWND, wintypes.LPWSTR, INT]
    getter.restype = INT
    buffer = ctypes.create_unicode_buffer(1024)
    length = int(getter(HWND(hwnd), buffer, len(buffer)) or 0)
    if length <= 0:
        return ""
    return buffer.value[:length]


def _get_class_name(hwnd: int) -> str:
    user32 = _user32()
    getter = getattr(user32, "GetClassNameW", None)
    if getter is None:
        return ""
    getter.argtypes = [HWND, wintypes.LPWSTR, INT]
    getter.restype = INT
    buffer = ctypes.create_unicode_buffer(256)
    length = int(getter(HWND(hwnd), buffer, len(buffer)) or 0)
    if length <= 0:
        return ""
    return buffer.value[:length]


def _get_window_pid(hwnd: int) -> int:
    user32 = _user32()
    getter = getattr(user32, "GetWindowThreadProcessId", None)
    if getter is None:
        return 0
    getter.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
    getter.restype = wintypes.DWORD
    pid = wintypes.DWORD(0)
    getter(HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _get_window_thread_id(hwnd: int) -> int:
    user32 = _user32()
    getter = getattr(user32, "GetWindowThreadProcessId", None)
    if getter is None:
        return 0
    getter.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
    getter.restype = wintypes.DWORD
    return int(getter(HWND(hwnd), None) or 0)


def _get_process_image_path(pid: int) -> str:
    """Return the full executable path for a process id (best effort)."""
    if not pid:
        return ""
    try:
        kernel32 = _kernel32()
        open_process = getattr(kernel32, "OpenProcess", None)
        query = getattr(kernel32, "QueryFullProcessImageNameW", None)
        close_handle = getattr(kernel32, "CloseHandle", None)
        if open_process is None or query is None or close_handle is None:
            return ""
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        handle = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            query.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            query.restype = wintypes.BOOL
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(int(size.value))
            if query(handle, 0, buffer, ctypes.byref(size)):
                return buffer.value
            return ""
        finally:
            close_handle.argtypes = [wintypes.HANDLE]
            close_handle.restype = wintypes.BOOL
            close_handle(handle)
    except Exception:
        logger.debug("读取进程路径失败（pid=%s）", pid, exc_info=True)
        return ""


def _get_foreground_window() -> int:
    user32 = _user32()
    getter = getattr(user32, "GetForegroundWindow", None)
    if getter is None:
        return 0
    getter.argtypes = []
    getter.restype = HWND
    return _as_hwnd(getter())


def _bring_window_to_top(hwnd: int) -> bool:
    user32 = _user32()
    fn = getattr(user32, "BringWindowToTop", None)
    if fn is None:
        return False
    fn.argtypes = [HWND]
    fn.restype = BOOL
    return bool(fn(HWND(hwnd)))


def _allow_set_foreground_window(process_id: int) -> bool:
    user32 = _user32()
    fn = getattr(user32, "AllowSetForegroundWindow", None)
    if fn is None:
        return False
    fn.argtypes = [wintypes.DWORD]
    fn.restype = BOOL
    return bool(fn(int(process_id) & 0xFFFFFFFF))


def _get_current_thread_id() -> int:
    kernel32 = _kernel32()
    getter = getattr(kernel32, "GetCurrentThreadId", None)
    if getter is None:
        return 0
    getter.argtypes = []
    getter.restype = wintypes.DWORD
    return int(getter() or 0)


def _attach_thread_input(current_thread: int, target_thread: int, attach: bool) -> bool:
    user32 = _user32()
    fn = getattr(user32, "AttachThreadInput", None)
    if fn is None or not current_thread or not target_thread:
        return False
    fn.argtypes = [wintypes.DWORD, wintypes.DWORD, BOOL]
    fn.restype = BOOL
    return bool(fn(int(current_thread), int(target_thread), bool(attach)))


def _set_focus(hwnd: int) -> bool:
    user32 = _user32()
    fn = getattr(user32, "SetFocus", None)
    if fn is None:
        return False
    fn.argtypes = [HWND]
    fn.restype = HWND
    return bool(fn(HWND(hwnd)))


def _enum_top_level_windows() -> list[int]:
    """Enumerate all top-level window handles with EnumWindows."""
    user32 = _user32()
    enum_windows = getattr(user32, "EnumWindows", None)
    if enum_windows is None:
        return []
    callback_factory = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    callback_type = callback_factory(BOOL, HWND, ctypes.c_ssize_t)
    handles: list[int] = []

    def _collect(hwnd: Any, _lparam: Any) -> bool:
        try:
            value = _as_hwnd(hwnd)
            if value:
                handles.append(value)
        except Exception:
            logger.debug("EnumWindows 回调处理失败", exc_info=True)
        return True

    callback = callback_type(_collect)
    # ctypes does not keep Python callbacks alive by itself; hold the reference
    # until EnumWindows returns (and a little beyond, defensively).
    keep_alive = [callback]
    try:
        enum_windows.argtypes = [callback_type, ctypes.c_ssize_t]
        enum_windows.restype = BOOL
        enum_windows(callback, 0)
    finally:
        keep_alive.clear()
    return handles


def _get_primary_work_area() -> tuple[int, int, int, int] | None:
    try:
        user32 = _user32()
        spi = getattr(user32, "SystemParametersInfoW", None)
        if spi is None:
            return None
        spi.argtypes = [UINT, UINT, ctypes.c_void_p, UINT]
        spi.restype = BOOL
        rect = wintypes.RECT()
        if not spi(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return None
        result = (
            int(rect.left),
            int(rect.top),
            int(rect.right),
            int(rect.bottom),
        )
        if result[2] > result[0] and result[3] > result[1]:
            return result
    except Exception:
        logger.debug("读取主显示器工作区失败", exc_info=True)
    return None


def _get_monitor_work_area(hwnd: int) -> tuple[int, int, int, int] | None:
    """Work area of the monitor nearest to *hwnd* (physical pixels)."""
    try:
        user32 = _user32()
        monitor_from_window = getattr(user32, "MonitorFromWindow", None)
        get_info = getattr(user32, "GetMonitorInfoW", None)
        if monitor_from_window is not None and get_info is not None:
            monitor_from_window.argtypes = [HWND, wintypes.DWORD]
            monitor_from_window.restype = ctypes.c_void_p
            get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
            get_info.restype = BOOL
            monitor = monitor_from_window(HWND(hwnd), MONITOR_DEFAULTTONEAREST)
            if monitor:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if get_info(monitor, ctypes.byref(info)):
                    result = (
                        int(info.rcWork.left),
                        int(info.rcWork.top),
                        int(info.rcWork.right),
                        int(info.rcWork.bottom),
                    )
                    if result[2] > result[0] and result[3] > result[1]:
                        return result
    except Exception:
        logger.debug("读取当前显示器工作区失败", exc_info=True)
    return _get_primary_work_area()


def _set_window_pos(
    hwnd: int,
    insert_after: int | None,
    x: int,
    y: int,
    width: int,
    height: int,
    flags: int,
) -> bool:
    user32 = _user32()
    user32.SetWindowPos.argtypes = [HWND, HWND, INT, INT, INT, INT, UINT]
    user32.SetWindowPos.restype = BOOL
    after = (
        ctypes.c_void_p(0)
        if insert_after is None or insert_after == 0
        else ctypes.c_void_p(int(insert_after))
    )
    return bool(
        user32.SetWindowPos(
            HWND(hwnd), after, int(x), int(y), int(width), int(height), int(flags)
        )
    )


def _dwm_set_window_attribute(hwnd: int, attribute: int, value: int) -> bool:
    dwmapi = _dwmapi()
    setter = dwmapi.DwmSetWindowAttribute
    setter.argtypes = [HWND, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    setter.restype = ctypes.c_long
    data = ctypes.c_int(value)
    return int(setter(HWND(hwnd), int(attribute), ctypes.byref(data), ctypes.sizeof(data))) == 0


def _dwm_enable_blur_behind(hwnd: int, region: int) -> bool:
    dwmapi = _dwmapi()
    enable = dwmapi.DwmEnableBlurBehindWindow
    enable.argtypes = [HWND, ctypes.POINTER(_DWM_BLURBEHIND)]
    enable.restype = ctypes.c_long
    blur = _DWM_BLURBEHIND(
        dwFlags=DWM_BB_ENABLE | DWM_BB_BLURREGION,
        fEnable=1,
        hRgnBlur=ctypes.c_void_p(region),
        fTransitionOnMaximized=0,
    )
    return int(enable(HWND(hwnd), ctypes.byref(blur))) == 0


def _create_rect_region(left: int, top: int, right: int, bottom: int) -> int:
    gdi32 = _gdi32()
    gdi32.CreateRectRgn.argtypes = [INT, INT, INT, INT]
    gdi32.CreateRectRgn.restype = ctypes.c_void_p
    return int(gdi32.CreateRectRgn(int(left), int(top), int(right), int(bottom)) or 0)


def _delete_gdi_object(obj: int) -> None:
    try:
        gdi32 = _gdi32()
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = BOOL
        gdi32.DeleteObject(ctypes.c_void_p(int(obj)))
    except Exception:
        pass


def _get_dpi_for_window(hwnd: int) -> int:
    try:
        user32 = _user32()
        getter = user32.GetDpiForWindow
        getter.argtypes = [HWND]
        getter.restype = ctypes.c_uint
        dpi = int(getter(HWND(hwnd)) or 0)
        if dpi > 0:
            return dpi
    except Exception:
        logger.debug("GetDpiForWindow 失败", exc_info=True)
    return 96


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------
def get_window_handle(window: Any) -> int | None:
    """Return the native HWND of a pywebview Window (or None before creation)."""
    native = getattr(window, "native", None)
    handle = getattr(native, "Handle", None)
    if handle is None:
        return None
    try:
        return int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
    except Exception:
        return None


def set_window_topmost(hwnd: int, enabled: bool) -> bool:
    """Set topmost with Win32 SetWindowPos (thread-safe, no WinForms property)."""
    if not IS_WINDOWS or not hwnd:
        return False
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    ok = _set_window_pos(
        hwnd,
        HWND_TOPMOST if enabled else HWND_NOTOPMOST,
        0,
        0,
        0,
        0,
        flags,
    )
    if not ok:
        logger.debug("SetWindowPos(%s) 置顶=%s 失败", hwnd, enabled)
    return ok


def is_window_topmost(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return is_topmost_exstyle(_get_window_long(hwnd, GWL_EXSTYLE))
    except Exception:
        logger.debug("读取置顶样式失败", exc_info=True)
        return False


def set_taskbar_visible(hwnd: int, visible: bool) -> bool:
    """Show or hide the taskbar button for a window.

    Hidden note windows use WS_EX_TOOLWINDOW (and no WS_EX_APPWINDOW); the
    classic window clears those flags.  Switching while visible requires a
    brief hide/show for Explorer to move the button between the taskbar and the
    notification area.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        current = _get_window_long(hwnd, GWL_EXSTYLE)
        target = taskbar_exstyle(current, visible)
        if target != current:
            _set_window_long(hwnd, GWL_EXSTYLE, target)
            if _is_window_visible(hwnd):
                _show_window(hwnd, SW_HIDE)
                _show_window(hwnd, SW_SHOW)
            _set_window_pos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
        return True
    except Exception:
        logger.debug("切换任务栏图标失败（visible=%s）", visible, exc_info=True)
        return False


def remove_frameless_frame(hwnd: int) -> bool:
    """Strip caption/frame leftovers and hide the DWM border around a note."""
    if not IS_WINDOWS or not hwnd:
        return False
    ok = True
    try:
        current = _get_window_long(hwnd, GWL_STYLE)
        target = desktop_frameless_style(current)
        if target != current:
            _set_window_long(hwnd, GWL_STYLE, target)
            _set_window_pos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                SWP_FRAMECHANGED
                | SWP_NOACTIVATE
                | SWP_NOZORDER
                | SWP_NOMOVE
                | SWP_NOSIZE,
            )
        # Best effort on Windows 11; unsupported attributes fail harmlessly on
        # Windows 10.
        _dwm_set_window_attribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND)
        _dwm_set_window_attribute(hwnd, DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)
    except Exception:
        logger.debug("移除便签窗口边框失败", exc_info=True)
        ok = False
    return ok


def enable_dwm_transparency(hwnd: int) -> bool:
    """Enable per-pixel DWM alpha via an empty blur-behind region.

    With the form background set to black, DWM then treats black pixels as
    transparent.  This is the approach pywebview master adopted to make
    transparent windows reliable; it does not rely on the Show/Hide timing hack
    alone.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    region = 0
    try:
        _dwm_set_window_attribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        region = _create_rect_region(0, 0, -1, -1)
        if not region:
            return False
        return _dwm_enable_blur_behind(hwnd, region)
    except Exception:
        logger.debug("启用 DWM 透明合成失败", exc_info=True)
        return False
    finally:
        if region:
            _delete_gdi_object(region)


def apply_desktop_window_chrome(hwnd: int, *, hide_taskbar: bool = True) -> dict[str, bool]:
    """Apply all note-window chrome fixes; each step is independent and safe."""
    result: dict[str, bool] = {
        "frameless": False,
        "transparency": False,
        "taskbar_hidden": False,
    }
    if not IS_WINDOWS or not hwnd:
        return result
    try:
        result["frameless"] = remove_frameless_frame(hwnd)
    except Exception:
        logger.debug("便签窗口无边框修复失败", exc_info=True)
    try:
        result["transparency"] = enable_dwm_transparency(hwnd)
    except Exception:
        logger.debug("便签窗口透明修复失败", exc_info=True)
    if hide_taskbar:
        try:
            result["taskbar_hidden"] = set_taskbar_visible(hwnd, False)
        except Exception:
            logger.debug("隐藏便签任务栏图标失败", exc_info=True)
    return result


def show_and_activate(hwnd: int) -> bool:
    """Bring an existing note window to the foreground (used by tray click)."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        if _is_iconic(hwnd):
            _show_window(hwnd, SW_RESTORE)
        else:
            _show_window(hwnd, SW_SHOW)
        return _set_foreground_window(hwnd)
    except Exception:
        logger.debug("显示便签窗口失败", exc_info=True)
        return False


def list_top_level_windows() -> list[TopLevelWindow]:
    """Snapshot all top-level windows (title, class, process, visibility)."""
    if not IS_WINDOWS:
        return []
    try:
        handles = _enum_top_level_windows()
    except Exception:
        logger.debug("EnumWindows 枚举失败", exc_info=True)
        return []
    process_cache: dict[int, str] = {}
    windows: list[TopLevelWindow] = []
    for hwnd in handles:
        try:
            title = _get_window_text(hwnd)
            class_name = _get_class_name(hwnd)
            visible = _is_window_visible(hwnd)
            pid = _get_window_pid(hwnd)
            if pid not in process_cache:
                process_cache[pid] = _get_process_image_path(pid) if pid else ""
            process_path = process_cache[pid]
            windows.append(
                TopLevelWindow(
                    hwnd=int(hwnd),
                    title=title,
                    class_name=class_name,
                    process_name=_basename(process_path),
                    process_path=process_path,
                    visible=visible,
                    pid=int(pid),
                )
            )
        except Exception:
            logger.debug("读取顶层窗口信息失败（hwnd=%s）", hwnd, exc_info=True)
    return windows


def find_app_window(
    app_name: str,
    *,
    allowed_processes: Any = DEFAULT_APP_PROCESS_NAMES,
    class_hints: Any = APP_WINDOW_CLASS_HINTS,
    self_executable: str | None = None,
    exclude_pid: int | None = None,
    candidates: Any = None,
) -> int | None:
    """Find the running app's top-level window handle, or None.

    The page title is normally ``<班级名> · 班级作业板``; :func:`select_app_window`
    ranks matching titles together with process/class evidence so browser tabs
    and other programs are not mistaken for the app.
    """
    if candidates is None:
        if not IS_WINDOWS:
            return None
        candidates = list_top_level_windows()
    executable = sys.executable if self_executable is None else self_executable
    return select_app_window(
        candidates,
        app_name,
        allowed_processes=allowed_processes,
        class_hints=class_hints,
        self_executable=executable,
        exclude_pid=exclude_pid,
    )


def _force_foreground_window(hwnd: int) -> bool:
    """Fallback for Windows' foreground lock using AttachThreadInput."""
    try:
        current = _get_current_thread_id()
        foreground = _get_foreground_window()
        foreground_thread = _get_window_thread_id(foreground) if foreground else 0
        target_thread = _get_window_thread_id(hwnd)
        attached: list[int] = []
        for thread in (foreground_thread, target_thread):
            if thread and thread != current and thread not in attached:
                if _attach_thread_input(current, thread, True):
                    attached.append(thread)
        try:
            _bring_window_to_top(hwnd)
            ok = _set_foreground_window(hwnd)
            _set_focus(hwnd)
            return ok
        finally:
            for thread in attached:
                _attach_thread_input(current, thread, False)
    except Exception:
        logger.debug("强制前台回退失败（hwnd=%s）", hwnd, exc_info=True)
        return False


def _raise_window_zorder(hwnd: int) -> bool:
    """Bring a covered window above other non-topmost windows without focus.

    Last-resort fallback when Windows' foreground lock refuses
    ``SetForegroundWindow`` (typically when a launcher exe started this
    process).  A brief topmost round-trip raises the window in the Z-order
    without changing its permanent topmost setting.
    """
    try:
        if is_window_topmost(hwnd):
            return _bring_window_to_top(hwnd)
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        raised = _set_window_pos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        dropped = _set_window_pos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        return bool(raised and dropped)
    except Exception:
        logger.debug("提升窗口层级失败（hwnd=%s）", hwnd, exc_info=True)
        return False


def activate_window(hwnd: int) -> bool:
    """Restore/show *hwnd* and bring it to the foreground.

    A minimized window is restored (``SW_RESTORE``); otherwise ``SW_SHOW`` is
    used, which reveals hidden windows while preserving maximized/fullscreen
    state.  ``BringWindowToTop``, ``AllowSetForegroundWindow`` and an
    ``AttachThreadInput`` fallback make activation reliable when the second
    instance was started by a shortcut/launcher.  If Windows still refuses to
    give the window focus, a topmost round-trip raises it above covered
    windows.  Returns False only when the window could not be made visible or
    foreground (so the caller can fall back to opening a visible browser page
    instead of failing silently).

    A bare ``SW_RESTORE`` is not enough: if the window was minimized and is
    restored but stays covered behind another window (no foreground, no
    topmost raise), this returns False so ``_wait_for_single_instance`` keeps
    polling and finally opens the browser page instead of appearing to do
    nothing.  Hidden -> visible still counts as success because the user could
    not see the window before at all.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        if not _is_window(hwnd):
            return False
        allow = _allow_set_foreground_window(ASFW_ANY)
        minimized = _is_iconic(hwnd)
        was_visible = _show_window(hwnd, SW_RESTORE if minimized else SW_SHOW)
        brought_to_top = _bring_window_to_top(hwnd)
        foreground = _set_foreground_window(hwnd)
        if not foreground:
            foreground = _force_foreground_window(hwnd)
        already_foreground = _get_foreground_window() == hwnd
        raised = False
        if not foreground and not already_foreground:
            # Windows refuses SetForegroundWindow when a launcher exe (rather
            # than the foreground process) started this instance.  Raising the
            # Z-order still reveals a covered/maximized window.
            raised = _raise_window_zorder(hwnd)
            # The topmost round trip may change focus on some Windows builds;
            # prefer the observable foreground state over the API return value.
            if not foreground and _get_foreground_window() == hwnd:
                foreground = True
        # Verify the restore actually unminimized the window instead of
        # trusting ShowWindow's return value / the previous IsIconic state.
        try:
            still_minimized = bool(_is_iconic(hwnd))
        except Exception:
            still_minimized = minimized
        restored = bool(minimized and not still_minimized)
        try:
            now_visible = bool(_is_window_visible(hwnd))
        except Exception:
            # Minimal fakes/older Windows builds may lack IsWindowVisible; fall
            # back to what ShowWindow/IsIconic can tell us.
            now_visible = bool(was_visible or restored)
        revealed = bool((not was_visible) and now_visible)
        # Only observable foreground, a Z-order raise or hidden -> visible are
        # success.  A restored-but-covered minimized window must not stop the
        # caller's polling/fallback.
        success = bool(foreground or already_foreground or raised or revealed)
        logger.info(
            "激活已有窗口：hwnd=%s，最小化=%s，恢复=%s，仍最小化=%s，原可见=%s，现可见=%s，"
            "置顶=%s，前台=%s，允许前台=%s，提层=%s，成功=%s",
            hwnd,
            minimized,
            restored,
            still_minimized,
            was_visible,
            now_visible,
            brought_to_top,
            foreground,
            allow,
            raised,
            success,
        )
        return success
    except Exception:
        logger.debug("激活已有窗口失败（hwnd=%s）", hwnd, exc_info=True)
        return False


def activate_app_window(
    app_name: str,
    *,
    allowed_processes: Any = DEFAULT_APP_PROCESS_NAMES,
    class_hints: Any = APP_WINDOW_CLASS_HINTS,
    self_executable: str | None = None,
) -> bool:
    """Find the already-running app window and activate it."""
    if not IS_WINDOWS:
        return False
    try:
        hwnd = find_app_window(
            app_name,
            allowed_processes=allowed_processes,
            class_hints=class_hints,
            self_executable=self_executable,
            exclude_pid=os.getpid(),
        )
        if not hwnd:
            logger.debug("未找到标题/进程匹配的已有窗口：%s", app_name)
            return False
        return activate_window(hwnd)
    except Exception:
        logger.debug("枚举并激活已有窗口失败", exc_info=True)
        return False


def get_monitor_work_area(hwnd: int) -> tuple[int, int, int, int] | None:
    """Work area of the monitor nearest to *hwnd* (physical pixels)."""
    if not IS_WINDOWS or not hwnd:
        return None
    return _get_monitor_work_area(hwnd)


def center_window(hwnd: int) -> bool:
    """Center a normal window in its current monitor's work area.

    Uses physical pixels throughout (the process runs PerMonitorV2 aware, so
    ``GetWindowRect`` and ``GetMonitorInfoW`` agree), respects taskbar/desktop
    work-area offsets and multi-monitor coordinates, and skips windows that are
    maximized/fullscreen (pywebview fullscreen is a borderless maximized window).
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        try:
            if _is_zoomed(hwnd):
                logger.debug("窗口已最大化/全屏，跳过居中：hwnd=%s", hwnd)
                return False
        except Exception:
            logger.debug("读取最大化状态失败，仍尝试居中", exc_info=True)
        rect = _get_window_rect(hwnd)
        if rect is None:
            return False
        width = int(rect[2]) - int(rect[0])
        height = int(rect[3]) - int(rect[1])
        if width <= 0 or height <= 0:
            return False
        work_area = _get_monitor_work_area(hwnd)
        if work_area is None:
            return False
        position = center_window_position(work_area, width, height)
        if position is None:
            return False
        x, y = position
        ok = _set_window_pos(
            hwnd,
            None,
            x,
            y,
            0,
            0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        )
        if ok:
            logger.info(
                "窗口已居中：hwnd=%s，位置=%s,%s，尺寸=%sx%s，工作区=%s",
                hwnd,
                x,
                y,
                width,
                height,
                work_area,
            )
        else:
            logger.debug("窗口居中 SetWindowPos 失败：hwnd=%s", hwnd)
        return bool(ok)
    except Exception:
        logger.debug("窗口居中失败（hwnd=%s）", hwnd, exc_info=True)
        return False


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        return _get_window_rect(hwnd)
    except Exception:
        logger.debug("读取窗口位置失败", exc_info=True)
        return None


def get_window_dpi(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 96
    return _get_dpi_for_window(hwnd)


def get_logical_window_size(hwnd: int) -> tuple[int, int] | None:
    """Logical outer size matching pywebview's Window.width/height semantics."""
    rect = get_window_rect(hwnd)
    if rect is None:
        return None
    scale = max(1.0, get_window_dpi(hwnd) / 96.0)
    return (
        max(1, int(round((rect[2] - rect[0]) / scale))),
        max(1, int(round((rect[3] - rect[1]) / scale))),
    )


def is_window_zoomed(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return _is_zoomed(hwnd)
    except Exception:
        return False


def resize_window_logical(hwnd: int, width: int, height: int) -> bool:
    """Resize a normal window from its current top-left corner.

    Mirrors pywebview's resized framing but avoids reading WinForms Location /
    Width / Height cross-thread; the caller restores a maximized window first.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    rect = get_window_rect(hwnd)
    if rect is None:
        return False
    scale = max(1.0, get_window_dpi(hwnd) / 96.0)
    physical_width = max(1, int(round(int(width) * scale)))
    physical_height = max(1, int(round(int(height) * scale)))
    try:
        return _set_window_pos(
            hwnd,
            None,
            rect[0],
            rect[1],
            physical_width,
            physical_height,
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
    except Exception:
        logger.debug("Win32 调整窗口尺寸失败", exc_info=True)
        return False

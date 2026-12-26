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
import sys
from ctypes import wintypes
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


# ---------------------------------------------------------------------------
# Thin Win32 wrappers (monkeypatch-friendly for tests)
# ---------------------------------------------------------------------------
def _user32():
    return ctypes.windll.user32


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

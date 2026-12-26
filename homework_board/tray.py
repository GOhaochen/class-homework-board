# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Native Windows notification-area icon (no external dependencies).

The desktop note hides its taskbar button (WS_EX_TOOLWINDOW), so the tray icon
is the always-available way to bring the note back or quit the app.  Everything
is implemented with ctypes + Shell_NotifyIconW; the message loop runs on a
dedicated daemon thread and is cleaned up explicitly before exit/restart.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")

WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x1
NIF_ICON = 0x2
NIF_TIP = 0x4

MF_STRING = 0x0
MF_SEPARATOR = 0x800
TPM_RETURNCMD = 0x100
TPM_RIGHTBUTTON = 0x2

ID_SHOW = 1
ID_QUIT = 2
TRAY_UID = 1
TOOLTIP_MAX = 127

SM_CXSMICON = 49
SM_CYSMICON = 50
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
IDI_APPLICATION = 32512

LRESULT = ctypes.c_ssize_t
HWND = ctypes.c_void_p
HANDLE = ctypes.c_void_p
UINT = ctypes.c_uint
DWORD = ctypes.c_uint32
INT = ctypes.c_int
BOOL = ctypes.c_int
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
UINT_PTR = ctypes.c_size_t
HICON = ctypes.c_void_p
HINSTANCE = ctypes.c_void_p
HMENU = ctypes.c_void_p
LPCWSTR = ctypes.c_wchar_p
ATOM = ctypes.c_ushort

_WNDPROC_FACTORY = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = _WNDPROC_FACTORY(LRESULT, HWND, UINT, WPARAM, LPARAM)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD),
        ("hWnd", HWND),
        ("uID", UINT),
        ("uFlags", UINT),
        ("uCallbackMessage", UINT),
        ("hIcon", HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", DWORD),
        ("dwStateMask", DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", UINT),  # union uTimeout / uVersion
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", INT),
        ("cbWndExtra", INT),
        ("hInstance", HINSTANCE),
        ("hIcon", HICON),
        ("hCursor", HANDLE),
        ("hbrBackground", HANDLE),
        ("lpszMenuName", LPCWSTR),
        ("lpszClassName", LPCWSTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", DWORD),
        ("pt", POINT),
        ("lPrivate", DWORD),
    ]


# ---------------------------------------------------------------------------
# Win32 wrappers (monkeypatchable so the message logic is testable on Linux)
# ---------------------------------------------------------------------------
def _user32():
    return ctypes.windll.user32


def _shell32():
    return ctypes.windll.shell32


def _kernel32():
    return ctypes.windll.kernel32


def _register_window_message(name: str) -> int:
    fn = _user32().RegisterWindowMessageW
    fn.argtypes = [LPCWSTR]
    fn.restype = UINT
    return int(fn(name) or 0)


def _get_module_handle() -> int:
    fn = _kernel32().GetModuleHandleW
    fn.argtypes = [LPCWSTR]
    fn.restype = HINSTANCE
    return int(fn(None) or 0)


def _register_class(wc: WNDCLASSW) -> int:
    fn = _user32().RegisterClassW
    fn.argtypes = [ctypes.POINTER(WNDCLASSW)]
    fn.restype = ATOM
    return int(fn(ctypes.byref(wc)) or 0)


def _unregister_class(name: str, instance: int) -> None:
    fn = _user32().UnregisterClassW
    fn.argtypes = [LPCWSTR, HINSTANCE]
    fn.restype = BOOL
    fn(name, HINSTANCE(instance))


def _create_window_ex(
    exstyle: int,
    class_name: str,
    title: str,
    style: int,
    x: int,
    y: int,
    width: int,
    height: int,
    parent: int | None,
    menu: int | None,
    instance: int,
    param: int | None,
) -> int:
    fn = _user32().CreateWindowExW
    fn.argtypes = [
        DWORD,
        LPCWSTR,
        LPCWSTR,
        DWORD,
        INT,
        INT,
        INT,
        INT,
        HWND,
        HMENU,
        HINSTANCE,
        ctypes.c_void_p,
    ]
    fn.restype = HWND
    hwnd = fn(
        int(exstyle),
        class_name,
        title,
        int(style),
        int(x),
        int(y),
        int(width),
        int(height),
        HWND(parent) if parent else None,
        HMENU(menu) if menu else None,
        HINSTANCE(instance),
        ctypes.c_void_p(param) if param else None,
    )
    return int(hwnd or 0)


def _destroy_window(hwnd: int) -> None:
    fn = _user32().DestroyWindow
    fn.argtypes = [HWND]
    fn.restype = BOOL
    fn(HWND(hwnd))


def _def_window_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    fn = _user32().DefWindowProcW
    fn.argtypes = [HWND, UINT, WPARAM, LPARAM]
    fn.restype = LRESULT
    return int(fn(HWND(hwnd), int(msg), int(wparam), int(lparam)) or 0)


def _get_message(msg: MSG) -> int:
    fn = _user32().GetMessageW
    fn.argtypes = [ctypes.POINTER(MSG), HWND, UINT, UINT]
    fn.restype = BOOL
    return int(fn(ctypes.byref(msg), None, 0, 0))


def _translate_message(msg: MSG) -> None:
    fn = _user32().TranslateMessage
    fn.argtypes = [ctypes.POINTER(MSG)]
    fn.restype = BOOL
    fn(ctypes.byref(msg))


def _dispatch_message(msg: MSG) -> None:
    fn = _user32().DispatchMessageW
    fn.argtypes = [ctypes.POINTER(MSG)]
    fn.restype = LRESULT
    fn(ctypes.byref(msg))


def _post_quit_message(code: int = 0) -> None:
    fn = _user32().PostQuitMessage
    fn.argtypes = [INT]
    fn.restype = None
    fn(int(code))


def _post_message(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0) -> bool:
    fn = _user32().PostMessageW
    fn.argtypes = [HWND, UINT, WPARAM, LPARAM]
    fn.restype = BOOL
    return bool(fn(HWND(hwnd), int(msg), int(wparam), int(lparam)))


def _set_foreground_window(hwnd: int) -> bool:
    fn = _user32().SetForegroundWindow
    fn.argtypes = [HWND]
    fn.restype = BOOL
    return bool(fn(HWND(hwnd)))


def _get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    fn = _user32().GetCursorPos
    fn.argtypes = [ctypes.POINTER(POINT)]
    fn.restype = BOOL
    if not fn(ctypes.byref(pt)):
        return 0, 0
    return int(pt.x), int(pt.y)


def _create_popup_menu() -> int:
    fn = _user32().CreatePopupMenu
    fn.argtypes = []
    fn.restype = HMENU
    return int(fn() or 0)


def _append_menu_item(menu: int, flags: int, item_id: int, text: str) -> bool:
    fn = _user32().AppendMenuW
    fn.argtypes = [HMENU, UINT, UINT_PTR, LPCWSTR]
    fn.restype = BOOL
    return bool(fn(HMENU(menu), int(flags), int(item_id), text))


def _track_popup_menu(menu: int, flags: int, x: int, y: int, owner: int) -> int:
    fn = _user32().TrackPopupMenu
    fn.argtypes = [HMENU, UINT, INT, INT, INT, HWND, ctypes.c_void_p]
    fn.restype = UINT
    return int(fn(HMENU(menu), int(flags), int(x), int(y), 0, HWND(owner), None) or 0)


def _destroy_menu(menu: int) -> None:
    fn = _user32().DestroyMenu
    fn.argtypes = [HMENU]
    fn.restype = BOOL
    fn(HMENU(menu))


def _get_system_metrics(index: int) -> int:
    fn = _user32().GetSystemMetrics
    fn.argtypes = [INT]
    fn.restype = INT
    return int(fn(int(index)) or 0)


def _load_image_from_file(path: str, width: int, height: int) -> int:
    fn = _user32().LoadImageW
    fn.argtypes = [HINSTANCE, LPCWSTR, UINT, INT, INT, UINT]
    fn.restype = HICON
    icon = fn(None, path, IMAGE_ICON, int(width), int(height), LR_LOADFROMFILE)
    return int(icon or 0)


def _load_stock_icon(icon_id: int = IDI_APPLICATION) -> int:
    fn = _user32().LoadIconW
    fn.argtypes = [HINSTANCE, ctypes.c_void_p]
    fn.restype = HICON
    icon = fn(None, ctypes.c_void_p(int(icon_id)))
    return int(icon or 0)


def _destroy_icon(icon: int) -> None:
    fn = _user32().DestroyIcon
    fn.argtypes = [HICON]
    fn.restype = BOOL
    fn(HICON(icon))


def _shell_notify_icon(action: int, nid: NOTIFYICONDATAW) -> bool:
    fn = _shell32().Shell_NotifyIconW
    fn.argtypes = [DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    fn.restype = BOOL
    return bool(fn(int(action), ctypes.byref(nid)))


# ---------------------------------------------------------------------------
# Tray icon controller
# ---------------------------------------------------------------------------
class SystemTrayIcon:
    """Shell notification-area icon with a 显示便签 / 退出 context menu."""

    def __init__(
        self,
        *,
        on_show: Callable[[], None],
        on_quit: Callable[[], None],
        tooltip: str = "班级作业板",
        icon_path: str | os.PathLike[str] | None = None,
    ):
        self._on_show = on_show
        self._on_quit = on_quit
        self._tooltip = str(tooltip or "班级作业板")[:TOOLTIP_MAX]
        self._icon_path = Path(icon_path) if icon_path else None
        self._target_hwnd = 0
        self._hidden_hwnd = 0
        self._class_name = ""
        self._instance = 0
        self._icon = 0
        self._owns_icon = False
        self._icon_added = False
        self._wm_taskbar_created = 0
        self._wndproc_ref: Any = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._lock = threading.RLock()
        self._available = False

    @property
    def available(self) -> bool:
        return self._available

    # -- lifecycle -------------------------------------------------------
    def start(self, target_hwnd: int | None) -> bool:
        """Create the tray icon; returns True once NIM_ADD succeeded."""
        if not IS_WINDOWS or not target_hwnd:
            return False
        target = int(target_hwnd)
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                thread = self._thread
            else:
                self._target_hwnd = target
                self._stop_requested.clear()
                self._ready.clear()
                self._available = False
                self._hidden_hwnd = 0
                self._icon = 0
                self._owns_icon = False
                self._icon_added = False
                thread = threading.Thread(
                    target=self._thread_main,
                    name="HomeworkBoardTray",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
        self._ready.wait(3.0)
        return bool(self._available)

    def stop(self, timeout: float = 2.0) -> None:
        """Remove the icon and stop the tray message loop (idempotent)."""
        if not IS_WINDOWS:
            self._available = False
            return
        with self._lock:
            thread = self._thread
            hwnd = self._hidden_hwnd
            self._stop_requested.set()
        if hwnd and thread is threading.current_thread():
            # stop() called from a tray callback (e.g. menu 退出): remove the
            # icon right away; the message loop will exit after the callback
            # returns and processes the posted WM_CLOSE.
            try:
                self._remove_icon()
            except Exception:
                logger.debug("从托盘回调移除图标失败", exc_info=True)
        if hwnd:
            try:
                _post_message(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                logger.debug("请求托盘线程退出失败", exc_info=True)
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(max(0.0, float(timeout)))
        with self._lock:
            if self._thread is thread and not (thread and thread.is_alive()):
                self._thread = None
            self._available = False

    # -- message-loop thread --------------------------------------------
    def _thread_main(self) -> None:
        try:
            try:
                self._wm_taskbar_created = _register_window_message("TaskbarCreated")
            except Exception:
                self._wm_taskbar_created = 0
                logger.debug("注册 TaskbarCreated 消息失败", exc_info=True)
            hwnd = self._create_hidden_window()
            if not hwnd:
                logger.warning("无法创建系统托盘消息窗口")
                return
            self._hidden_hwnd = hwnd
            self._icon, self._owns_icon = self._load_icon()
            self._available = self._add_icon()
            if not self._available:
                logger.warning("Shell_NotifyIcon 添加托盘图标失败")
                return
            self._ready.set()
            if not self._stop_requested.is_set():
                self._message_loop()
        except Exception:
            logger.exception("系统托盘线程异常")
        finally:
            try:
                self._remove_icon()
            except Exception:
                logger.debug("清理托盘图标失败", exc_info=True)
            try:
                self._destroy_hidden_window()
            except Exception:
                logger.debug("销毁托盘消息窗口失败", exc_info=True)
            try:
                if self._class_name and self._instance:
                    _unregister_class(self._class_name, self._instance)
            except Exception:
                logger.debug("注销托盘窗口类失败", exc_info=True)
            if self._icon and self._owns_icon:
                try:
                    _destroy_icon(self._icon)
                except Exception:
                    logger.debug("释放托盘图标句柄失败", exc_info=True)
            self._icon = 0
            self._owns_icon = False
            self._available = False
            self._ready.set()

    def _create_hidden_window(self) -> int:
        self._instance = _get_module_handle()
        self._class_name = f"ClassHomeworkBoardTray_{os.getpid()}_{id(self)}"
        self._wndproc_ref = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc_ref
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = HINSTANCE(self._instance)
        wc.hIcon = HICON(0)
        wc.hCursor = HANDLE(0)
        wc.hbrBackground = HANDLE(0)
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        atom = _register_class(wc)
        if not atom:
            logger.warning("注册托盘窗口类失败")
            return 0
        return _create_window_ex(
            0,
            self._class_name,
            "班级作业板托盘",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            self._instance,
            None,
        )

    def _message_loop(self) -> None:
        msg = MSG()
        while _get_message(msg) > 0:
            _translate_message(msg)
            _dispatch_message(msg)

    def _destroy_hidden_window(self) -> None:
        hwnd = self._hidden_hwnd
        self._hidden_hwnd = 0
        if hwnd and IS_WINDOWS:
            _destroy_window(hwnd)

    # -- icon / menu -----------------------------------------------------
    def _load_icon(self) -> tuple[int, bool]:
        """Return (hicon, owns_handle); falls back to the stock app icon."""
        if self._icon_path is not None:
            try:
                if self._icon_path.is_file():
                    width = _get_system_metrics(SM_CXSMICON) or 16
                    height = _get_system_metrics(SM_CYSMICON) or 16
                    icon = _load_image_from_file(str(self._icon_path), width, height)
                    if icon:
                        return icon, True
                    logger.debug("从 %s 加载托盘图标失败，使用系统默认图标", self._icon_path)
            except Exception:
                logger.debug("读取托盘图标失败", exc_info=True)
        try:
            icon = _load_stock_icon(IDI_APPLICATION)
            if icon:
                return icon, False
        except Exception:
            logger.debug("加载系统默认图标失败", exc_info=True)
        return 0, False

    def _notify_data(self, flags: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = HWND(self._hidden_hwnd)
        nid.uID = TRAY_UID
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = HICON(self._icon) if self._icon else HICON(0)
        nid.szTip = self._tooltip[:TOOLTIP_MAX]
        return nid

    def _add_icon(self) -> bool:
        if not self._hidden_hwnd:
            return False
        nid = self._notify_data(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        ok = _shell_notify_icon(NIM_ADD, nid)
        self._icon_added = bool(ok)
        return bool(ok)

    def _remove_icon(self) -> None:
        hwnd = self._hidden_hwnd
        if not self._icon_added or not hwnd or not IS_WINDOWS:
            self._icon_added = False
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = HWND(hwnd)
        nid.uID = TRAY_UID
        try:
            _shell_notify_icon(NIM_DELETE, nid)
        finally:
            self._icon_added = False

    def _show_menu(self) -> None:
        menu = 0
        try:
            menu = _create_popup_menu()
            if not menu:
                return
            _append_menu_item(menu, MF_STRING, ID_SHOW, "显示便签")
            _append_menu_item(menu, MF_STRING, ID_QUIT, "退出")
            if self._hidden_hwnd:
                _set_foreground_window(self._hidden_hwnd)
            x, y = _get_cursor_pos()
            command = _track_popup_menu(
                menu,
                TPM_RETURNCMD | TPM_RIGHTBUTTON,
                x,
                y,
                self._hidden_hwnd,
            )
            if self._hidden_hwnd:
                _post_message(self._hidden_hwnd, WM_NULL, 0, 0)
        except Exception:
            logger.debug("显示托盘菜单失败", exc_info=True)
            command = 0
        finally:
            if menu:
                _destroy_menu(menu)
        if command:
            self._dispatch_menu_command(command)

    def _dispatch_menu_command(self, command: int) -> bool:
        if command == ID_SHOW:
            self._invoke(self._on_show)
            return True
        if command == ID_QUIT:
            self._invoke(self._on_quit)
            return True
        return False

    def _invoke(self, callback: Callable[[], None]) -> None:
        try:
            callback()
        except Exception:
            logger.exception("托盘菜单回调失败")

    # -- window procedure ------------------------------------------------
    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            handled, result = self._handle_message(msg, wparam, lparam)
            if handled:
                return result
        except Exception:
            logger.exception("处理托盘窗口消息失败")
        return _def_window_proc(hwnd, msg, wparam, lparam)

    def _handle_message(self, msg: int, wparam: int, lparam: int) -> tuple[bool, int]:
        """Handle one message; split out from _wndproc so it is unit-testable."""
        msg = int(msg)
        if msg == WM_TRAYICON:
            event = int(lparam) & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self._invoke(self._on_show)
            elif event == WM_RBUTTONUP:
                self._show_menu()
            return True, 0
        if msg == WM_CLOSE:
            self._remove_icon()
            self._destroy_hidden_window()
            return True, 0
        if msg == WM_DESTROY:
            _post_quit_message(0)
            return True, 0
        if self._wm_taskbar_created and msg == self._wm_taskbar_created:
            # Explorer restarted: re-register the icon.
            self._add_icon()
            return True, 0
        return False, 0

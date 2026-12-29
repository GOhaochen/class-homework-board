# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Bridge object exposed to JavaScript through pywebview.

Only this module needs to know how to talk to the native window. Keeping it
separate also makes the surrounding Flask app easy to exercise in a browser and
in tests.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from typing import Any, Callable

from .config import SettingsStore
from .paths import DataPaths
from . import winwindow

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")

MIN_WINDOW_WIDTH = 900
MIN_WINDOW_HEIGHT = 620
MIN_NOTE_WINDOW_WIDTH = 480
MIN_NOTE_WINDOW_HEIGHT = 300
RESTART_DELAY_SECONDS = 1.0
MODE_RESTART_DELAY_SECONDS = 0.45


def _normalize_folder_dialog_result(result: Any) -> str:
    """Normalise a pywebview folder-dialog result to a path string.

    Different pywebview/backend versions return ``None`` (cancel), a single
    string, or a tuple/list of paths.  A cancelled or unusable result becomes
    an empty string so callers can treat it uniformly.
    """
    if result is None:
        return ""
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, os.PathLike):
        return os.fspath(result).strip()
    if isinstance(result, (list, tuple)):
        for item in result:
            path = _normalize_folder_dialog_result(item)
            if path:
                return path
        return ""
    return ""


def _folder_dialog_type(webview_module: Any) -> int:
    """Return the folder-dialog type for the installed pywebview version."""
    file_dialog = getattr(webview_module, "FileDialog", None)
    folder = getattr(file_dialog, "FOLDER", None)
    if folder is not None:
        return int(folder)
    # pywebview < 5 exposed FOLDER_DIALOG as a module attribute (and later as a
    # deprecation shim); read it dynamically so older bundles keep working.
    legacy = getattr(webview_module, "FOLDER_DIALOG", None)
    if legacy is not None:
        return int(legacy() if callable(legacy) else legacy)
    return 20


class NativeApi:
    def __init__(
        self,
        store: SettingsStore,
        paths: DataPaths,
        mode: str = "classic",
        on_restart: Callable[[str | None], Any] | None = None,
        restart_delay: float | None = None,
        mode_restart_delay: float | None = None,
    ):
        # Keep every non-API attribute private.  pywebview's
        # generate_js_object() recursively enumerates every public attribute
        # of js_api; a public ``window`` attribute walks into the live
        # WinForms object (AccessibilityObject.Bounds...) and can hang the UI
        # thread while it holds the GIL / COM objects.
        self._store = store
        self._paths = paths
        self._mode = "desktop" if mode == "desktop" else "classic"
        self._window: Any = None
        self._lock = threading.RLock()
        self._is_fullscreen = False
        self._on_restart = on_restart
        self._restart_delay = max(
            0.0,
            float(RESTART_DELAY_SECONDS if restart_delay is None else restart_delay),
        )
        self._mode_restart_delay = max(
            0.0,
            float(
                MODE_RESTART_DELAY_SECONDS
                if mode_restart_delay is None
                else mode_restart_delay
            ),
        )
        self._restart_pending = False
        self._restart_target: str | None = None
        self._on_top = False

    @property
    def _geometry_key(self) -> str:
        return "note_window" if self._mode == "desktop" else "window"

    @property
    def _min_width(self) -> int:
        return MIN_NOTE_WINDOW_WIDTH if self._mode == "desktop" else MIN_WINDOW_WIDTH

    @property
    def _min_height(self) -> int:
        return MIN_NOTE_WINDOW_HEIGHT if self._mode == "desktop" else MIN_WINDOW_HEIGHT

    # -- helpers ---------------------------------------------------------
    def _attach(self, window: Any) -> None:
        with self._lock:
            self._window = window
        try:
            if hasattr(window, "on_top"):
                self._on_top = bool(window.on_top)
            else:
                self._on_top = bool(self._store.snapshot().get("on_top", False))
        except Exception:
            logger.debug("读取窗口置顶初始状态失败", exc_info=True)

    @staticmethod
    def _hwnd(window: Any) -> int | None:
        return winwindow.get_window_handle(window)

    def _logical_size(self, window: Any) -> tuple[int, int]:
        hwnd = self._hwnd(window)
        if IS_WINDOWS and hwnd:
            size = winwindow.get_logical_window_size(hwnd)
            if size is not None:
                return int(size[0]), int(size[1])
        return int(window.width), int(window.height)

    def _logical_width(self, window: Any) -> int:
        return self._logical_size(window)[0]

    def _require_window(self) -> Any:
        window = self._window
        if window is None:
            raise RuntimeError("桌面窗口尚未就绪。")
        return window

    def _remember_size(self, width: int, height: int) -> None:
        if self._is_fullscreen:
            return
        if width < self._min_width or height < self._min_height:
            return
        self._store.update({self._geometry_key: {"width": int(width), "height": int(height)}})

    def _schedule_restart(self, target_mode: str | None = None) -> None:
        """Ask the launcher to rebuild the transparent window in a fresh process.

        pywebview 6.2.1 creates transparent WinForms/WebView2 windows with a
        Show/Hide hack.  Resizing such a window at runtime breaks the
        transparent composition and leaves the black ``background_color``
        showing as thick borders until the process is restarted.  Recreating
        the process is the only reliable way to re-run the startup hack.
        """
        with self._lock:
            if self._on_restart is None or self._restart_pending:
                if self._restart_pending and target_mode is not None:
                    self._restart_target = target_mode
                return
            self._restart_pending = True
            self._restart_target = target_mode
            delay = (
                self._mode_restart_delay
                if target_mode is not None
                else self._restart_delay
            )
        timer = threading.Timer(delay, self._run_restart)
        timer.daemon = True
        timer.start()

    def _run_restart(self) -> None:
        with self._lock:
            callback = self._on_restart
            target = self._restart_target
            pending = self._restart_pending
        if callback is None:
            return
        if not pending:
            return
        if target is not None and target == self._mode:
            with self._lock:
                self._restart_pending = False
                self._restart_target = None
            logger.info("显示方式已切回当前窗口模式（%s），取消自动重启", self._mode)
            return
        try:
            result = callback(target)
        except Exception:
            with self._lock:
                self._restart_pending = False
                self._restart_target = None
            logger.exception("请求重启应用失败")
            return
        if result is False:
            with self._lock:
                self._restart_pending = False
                self._restart_target = None
            logger.warning("自动重启未能执行（可能无法确定入口或已请求退出）")

    def _request_mode_restart(self) -> dict[str, Any]:
        """Handle window_action('restart') after settings.window_mode changed."""
        self._require_window()
        stored = self._store.snapshot().get("window_mode", self._mode)
        target_mode = "desktop" if stored == "desktop" else "classic"
        if self._on_restart is None:
            raise RuntimeError("当前运行方式不支持自动重启，请退出后重新打开软件。")
        if target_mode == self._mode:
            # Cancel a pending switch if the user rapidly toggled back.
            with self._lock:
                if self._restart_pending and self._restart_target is not None:
                    self._restart_target = target_mode
            return {"ok": True, "restarting": False, "mode": self._mode}
        self._schedule_restart(target_mode)
        logger.info(
            "显示方式切换为 %s（当前 %s），将自动重启以应用新模式",
            target_mode,
            self._mode,
        )
        return {"ok": True, "restarting": True, "mode": target_mode}


    # -- desktop sticky-note hit regions ----------------------------------
    def set_desktop_region(self, rects: Any = None, dpr: float = 1.0) -> dict[str, Any]:
        """Clip the transparent desktop window to the given visible islands.

        JavaScript sends the bounding boxes (CSS pixels) of clickable elements:
        notes, dock, clock, QR card, countdown chips, toasts, etc. Everything
        outside them is not part of the window region, so mouse events fall
        through to the real Windows desktop / applications underneath.

        This is a best-effort enhancement: if the system rejects the region,
        the window simply remains rectangular and transparent.
        """
        if not sys.platform.startswith("win"):
            raise RuntimeError("桌面便签层只支持 Windows。")
        try:
            scale = float(dpr)
        except (TypeError, ValueError):
            scale = 1.0
        scale = max(0.5, min(4.0, scale))
        clean: list[tuple[int, int, int, int]] = []
        for item in rects or []:
            if isinstance(item, dict):
                left = item.get("left", item.get("x", 0))
                top = item.get("top", item.get("y", 0))
                right = item.get("right", float(left) + float(item.get("width", 0)))
                bottom = item.get("bottom", float(top) + float(item.get("height", 0)))
            elif isinstance(item, (list, tuple)) and len(item) == 4:
                left, top, right, bottom = item
            else:
                continue
            try:
                l = max(0, int(round(float(left) * scale)))
                t = max(0, int(round(float(top) * scale)))
                r = max(0, int(round(float(right) * scale)))
                b = max(0, int(round(float(bottom) * scale)))
            except (TypeError, ValueError):
                continue
            if r > l and b > t:
                clean.append((l, t, r, b))

        with self._lock:
            window = self._require_window()
            native = getattr(window, "native", None)
            handle = getattr(native, "Handle", None)
            if handle is None:
                raise RuntimeError("桌面便签窗口尚未就绪。")
            hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)

            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            gdi32.CreateRectRgn.argtypes = [
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
            ]
            gdi32.CreateRectRgn.restype = ctypes.c_void_p
            gdi32.CombineRgn.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
            ]
            gdi32.CombineRgn.restype = ctypes.c_int
            gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
            gdi32.DeleteObject.restype = ctypes.c_int
            user32.SetWindowRgn.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
            ]
            user32.SetWindowRgn.restype = ctypes.c_int

            if not clean:
                # No visible islands yet: remove any previous clipping so the
                # page stays usable during startup or transient states.
                if not user32.SetWindowRgn(hwnd, None, 1):
                    raise RuntimeError("无法恢复便签窗口区域。")
                return {"ok": True, "rectangles": 0}

            region = gdi32.CreateRectRgn(0, 0, 0, 0)
            if not region:
                raise RuntimeError("无法创建便签窗口区域。")
            try:
                for l, t, r, b in clean:
                    piece = gdi32.CreateRectRgn(l, t, r, b)
                    if not piece:
                        raise RuntimeError("无法创建便签窗口区域。")
                    try:
                        if gdi32.CombineRgn(region, region, piece, 2) == 0:
                            raise RuntimeError("无法合并便签窗口区域。")
                    finally:
                        gdi32.DeleteObject(piece)
                if not user32.SetWindowRgn(hwnd, region, 1):
                    raise RuntimeError("无法设置便签窗口区域。")
                # Windows owns the region after a successful SetWindowRgn.
                region = None
            finally:
                if region:
                    gdi32.DeleteObject(region)
            logger.debug("桌面便签可交互区域：%s 个矩形", len(clean))
            return {"ok": True, "rectangles": len(clean)}

    # -- methods callable from JS ---------------------------------------
    def set_topmost(self, enabled: bool) -> dict[str, Any]:
        """Toggle always-on-top immediately and persist the choice."""
        window = self._require_window()
        enabled = bool(enabled)
        hwnd = self._hwnd(window)
        applied = False
        if IS_WINDOWS and hwnd:
            # Never touch Form.TopMost from pywebview's JS-call thread: that
            # cross-thread WinForms property change can block the UI thread and
            # make the app appear "Not Responding".  SetWindowPos on the HWND
            # is thread-safe and does not hold the bridge lock.
            try:
                applied = winwindow.set_window_topmost(hwnd, enabled)
            except Exception:
                logger.debug("Win32 设置窗口置顶失败", exc_info=True)
            if not applied:
                raise RuntimeError("设置窗口置顶失败，请稍后重试。")
        else:
            # Non-Windows/tests (and a window without a native handle yet).
            window.on_top = enabled
        self._on_top = enabled
        self._store.update({"on_top": enabled})
        logger.info(
            "窗口置顶：%s（%s）",
            enabled,
            "Win32 SetWindowPos" if applied else "pywebview",
        )
        return {"ok": True, "on_top": enabled}

    def window_action(
        self,
        action: str,
        width: int | None = None,
        height: int | None = None,
    ) -> dict[str, Any]:
        """Resize / fullscreen / restart / minimize / quit the native window."""
        normalized = (action or "").strip().lower()
        if normalized == "restart":
            return self._request_mode_restart()
        with self._lock:
            window = self._require_window()
            action = normalized
            if action == "resize":
                if width is None or height is None:
                    raise ValueError("缺少窗口尺寸。")
                new_width = max(self._min_width, min(10000, int(width)))
                new_height = max(self._min_height, min(10000, int(height)))
                # A resize while fullscreen should first leave fullscreen, so the
                # remembered windowed size and the real window stay in sync.
                if self._is_fullscreen:
                    window.toggle_fullscreen()
                    self._is_fullscreen = False
                if self._mode == "desktop":
                    # The transparent note layer cannot survive SetWindowPos
                    # without losing its transparency (black borders until
                    # restart).  Persist the requested width and let the
                    # launcher rebuild the window in a fresh process.
                    if self._on_restart is not None:
                        try:
                            current_width = self._logical_width(window)
                        except Exception:
                            current_width = None
                        if current_width is not None and abs(current_width - new_width) < 1:
                            self._remember_size(new_width, new_height)
                            return {
                                "ok": True,
                                "width": current_width,
                                "height": new_height,
                                "restarting": False,
                            }
                        self._remember_size(new_width, new_height)
                        self._schedule_restart(None)
                        logger.info(
                            "便签宽度切换为 %s（原 %s），将自动重启以重建透明窗口",
                            new_width,
                            current_width,
                        )
                        return {
                            "ok": True,
                            "width": new_width,
                            "height": new_height,
                            "restarting": True,
                        }
                    # The compact note panel is anchored to the right desktop
                    # edge; keep that edge fixed when growing/shrinking.
                    try:
                        from webview.window import FixPoint

                        window.resize(
                            new_width,
                            new_height,
                            FixPoint.NORTH | FixPoint.EAST,
                        )
                    except Exception:
                        logger.debug("右锚定调整便签窗口失败，退回默认调整", exc_info=True)
                        window.resize(new_width, new_height)
                else:
                    # Classic mode can resize a normal window safely.  Prefer
                    # Win32 SetWindowPos (no cross-thread WinForms property
                    # reads) and restore first if a previous action maximized it.
                    resized = False
                    hwnd = None
                    if IS_WINDOWS:
                        hwnd = self._hwnd(window)
                        if hwnd:
                            try:
                                if winwindow.is_window_zoomed(hwnd):
                                    window.restore()
                                resized = winwindow.resize_window_logical(
                                    hwnd, new_width, new_height
                                )
                            except Exception:
                                logger.debug(
                                    "Win32 调整大屏模式窗口失败，回退 pywebview",
                                    exc_info=True,
                                )
                    if not resized:
                        window.resize(new_width, new_height)
                    # "小窗口" (and restoring from maximized/fullscreen) should
                    # land centered in the current monitor work area rather
                    # than at the old top-left corner.
                    if IS_WINDOWS and hwnd:
                        try:
                            winwindow.center_window(hwnd)
                        except Exception:
                            logger.debug("小窗口居中失败", exc_info=True)
                self._remember_size(new_width, new_height)
                return {"ok": True, "width": new_width, "height": new_height}
            if action == "fullscreen":
                if not self._is_fullscreen:
                    try:
                        self._remember_size(*self._logical_size(window))
                    except Exception:
                        logger.debug("进入全屏前保存窗口尺寸失败", exc_info=True)
                window.toggle_fullscreen()
                self._is_fullscreen = not self._is_fullscreen
                return {"ok": True, "fullscreen": self._is_fullscreen}
            if action == "maximize":
                window.maximize()
                return {"ok": True}
            if action == "restore":
                window.restore()
                return {"ok": True}
            if action == "minimize":
                window.minimize()
                return {"ok": True}
            if action == "quit":
                # An explicit quit wins over a pending width/mode restart timer.
                with self._lock:
                    self._restart_pending = False
                    self._restart_target = None
                window.destroy()
                return {"ok": True}
            raise ValueError(f"不支持的窗口操作：{action}")

    def get_window_state(self) -> dict[str, Any]:
        with self._lock:
            window = self._require_window()
            hwnd = self._hwnd(window)
            if IS_WINDOWS and hwnd:
                try:
                    width, height = self._logical_size(window)
                except Exception:
                    width, height = 0, 0
                try:
                    on_top = winwindow.is_window_topmost(hwnd)
                except Exception:
                    on_top = self._on_top
            else:
                width, height = int(window.width), int(window.height)
                on_top = bool(window.on_top)
            return {
                "width": width,
                "height": height,
                "on_top": bool(on_top),
                "fullscreen": self._is_fullscreen,
            }

    # -- native folder picker -------------------------------------------
    def choose_folder(self, initial: str = "") -> dict[str, Any]:
        """Open the native folder picker and return ``{"ok", "path"}``.

        ``initial`` is an optional starting folder.  Cancelling the dialog is
        not an error: it returns ``{"ok": True, "path": ""}``.  Any dialog
        failure surfaces as a user-facing ``RuntimeError``.
        """
        with self._lock:
            try:
                window = self._require_window()
            except RuntimeError as exc:
                raise RuntimeError("选择文件夹失败，请稍后重试。") from exc
            initial_directory = initial.strip() if isinstance(initial, str) else ""
            try:
                import webview  # type: ignore[import-not-found]
            except Exception as exc:
                logger.debug("加载 pywebview 文件夹对话框失败", exc_info=True)
                raise RuntimeError("选择文件夹失败，请稍后重试。") from exc
            dialog_type = _folder_dialog_type(webview)
            try:
                # pywebview 6.x calls os.path.exists(directory), so an empty
                # string is safer than None when no starting folder is known.
                result = window.create_file_dialog(
                    dialog_type, directory=initial_directory
                )
            except Exception as exc:
                logger.debug("打开文件夹选择对话框失败", exc_info=True)
                raise RuntimeError("选择文件夹失败，请稍后重试。") from exc
            path = _normalize_folder_dialog_result(result)
        return {"ok": True, "path": path}

    # -- properties used by the launcher --------------------------------
    @property
    def _is_fullscreen_now(self) -> bool:
        return self._is_fullscreen

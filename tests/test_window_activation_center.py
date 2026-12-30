# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for robust single-instance window activation and classic window centering.

Real Win32 APIs cannot run on Linux, so the tests fake the ctypes entry points.
The pure helpers (title matching, candidate ranking, work-area geometry) are
exercised directly, while the Win32 callbacks/prototypes and activation state
machine are driven through monkeypatched ``_user32``/``_kernel32`` objects.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes
from types import SimpleNamespace

import pytest

import app as launcher
import homework_board.bridge as bridge_module
import homework_board.winwindow as winwindow
from homework_board.bridge import NativeApi
from homework_board.config import SettingsStore
from homework_board.paths import resolve_data_dir


class FakeFn:
    """Callable stand-in for a ctypes function (argtypes/restype assignable)."""

    def __init__(self, fn):
        self.fn = fn
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.fn(*args)


def _h(value):
    """Convert ctypes HWND/c_void_p arguments back to an int handle."""
    return winwindow._as_hwnd(value)


def _cand(
    hwnd,
    *,
    title="",
    class_name="",
    process_name="",
    process_path="",
    visible=True,
    pid=0,
):
    return winwindow.TopLevelWindow(
        hwnd=hwnd,
        title=title,
        class_name=class_name,
        process_name=process_name,
        process_path=process_path,
        visible=visible,
        pid=pid,
    )


# ---------------------------------------------------------------------------
# Pure title / process / geometry helpers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "title",
    [
        "班级作业板",
        " 班级作业板 ",
        "高一(3)班 · 班级作业板",
        "高一(3)班·班级作业板",
        "高一 3 班 ·  班级作业板 ",
        "高一 · 2 班 · 班级作业板",
        "高一（3）班 · 班级作业板",
        "高一（3）班· 班级作业板",
        "  高一（3）班 · 班级作业板  ",
        "· 班级作业板",
        "班级作业板 · 班级作业板",
    ],
)
def test_window_title_matches_app_title_or_class_suffix(title):
    assert winwindow.window_title_matches(title, "班级作业板") is True


@pytest.mark.parametrize(
    "title",
    [
        "",
        "   ",
        "班级作业板2",
        "我的班级作业板",
        "高一(3)班",
        "班级作业板 · 副本",
        "班级作业板 - 记事本",
        "高一(3)班 · 班级作业板 - Microsoft Edge",
        "高一(3)班 · 道法作业",
    ],
)
def test_window_title_rejects_other_titles(title):
    assert winwindow.window_title_matches(title, "班级作业板") is False


def test_window_title_matches_requires_app_name():
    assert winwindow.window_title_matches("班级作业板", "") is False
    assert winwindow.window_title_matches("", "班级作业板") is False


def test_process_and_class_helpers():
    assert winwindow.process_name_matches(r"C:\Apps\runtime\pythonw.exe") is True
    assert winwindow.process_name_matches("python.exe") is True
    assert winwindow.process_name_matches("班级作业板.exe") is True
    assert winwindow.process_name_matches("PYTHONW.EXE") is True
    assert winwindow.process_name_matches("chrome.exe") is False
    assert winwindow.process_name_matches("") is False

    assert winwindow.window_class_matches("WindowsForms10.Window.8.app.0.abc") is True
    assert winwindow.window_class_matches("chrome_widgetwin_1") is False
    assert winwindow.window_class_matches("CabinetWClass") is False
    assert winwindow.window_class_matches("") is False


def test_same_executable_path_normalizes_case_and_separators():
    assert (
        winwindow.same_executable_path(
            r"C:\Apps\Board\runtime\pythonw.exe",
            r"\\?\c:\apps\board\RUNTIME\pythonw.exe",
        )
        is True
    )
    assert winwindow.same_executable_path(r"C:\A\pythonw.exe", r"C:\B\pythonw.exe") is False
    assert winwindow.same_executable_path("", r"C:\A\pythonw.exe") is False


@pytest.mark.parametrize(
    ("work_rect", "width", "height", "expected"),
    [
        # 1920x1080 work area, 1200x760 window.
        ((0, 0, 1920, 1080), 1200, 760, (360, 160)),
        # Work area offset by a top taskbar (40 px) -> center of rcWork, not monitor.
        ((0, 40, 1920, 1040), 1200, 760, (360, 160)),
        # Secondary monitor placed left of the primary (negative coordinates).
        ((-1920, 0, 0, 1040), 1200, 760, (-1560, 140)),
        # 200% DPI physical pixels: 1920x1040 logical work area -> 3840x2080.
        ((0, 0, 3840, 2080), 2400, 1520, (720, 280)),
        # Window wider than the work area: stay at the left edge, center vertically.
        ((0, 0, 1920, 1080), 2400, 800, (0, 140)),
        # Larger in both dimensions: pin to the top-left so the caption is visible.
        ((0, 0, 1920, 1080), 2400, 1200, (0, 0)),
    ],
)
def test_center_window_position_geometry(work_rect, width, height, expected):
    assert winwindow.center_window_position(work_rect, width, height) == expected


@pytest.mark.parametrize(
    ("work_rect", "width", "height"),
    [
        ((0, 0, 1920, 1080), 0, 760),
        ((0, 0, 1920, 1080), 1200, 0),
        ((0, 0, 0, 1080), 1200, 760),
        ((0, 100, 1920, 100), 1200, 760),
    ],
)
def test_center_window_position_invalid_geometry(work_rect, width, height):
    assert winwindow.center_window_position(work_rect, width, height) is None


# ---------------------------------------------------------------------------
# Candidate ranking / selection
# ---------------------------------------------------------------------------
APP_CLASSIC = dict(
    class_name="WindowsForms10.Window.8.app.0.141b42a_r7_ad1",
    process_name="pythonw.exe",
    process_path=r"C:\Apps\Board\runtime\pythonw.exe",
)
APP_EXE = r"C:\Apps\Board\runtime\pythonw.exe"


def test_select_app_window_matches_classic_title_suffix():
    candidates = [
        _cand(0x100, title="班级作业板", process_name="explorer.exe", class_name="CabinetWClass"),
        _cand(
            0x200,
            title="高二(1)班 · 班级作业板",
            process_name="msedge.exe",
            class_name="Chrome_WidgetWin_1",
        ),
        _cand(0x300, title="高二(1)班 · 班级作业板", **APP_CLASSIC),
        _cand(0x400, title="其他窗口", process_name="notepad.exe", class_name="Notepad"),
    ]
    assert (
        winwindow.select_app_window(
            candidates, "班级作业板", self_executable=APP_EXE
        )
        == 0x300
    )


def test_select_app_window_accepts_exact_title_with_app_process():
    candidates = [
        _cand(0x100, title="班级作业板", **APP_CLASSIC),
        _cand(0x200, title="班级作业板", process_name="notepad.exe", class_name="Notepad"),
    ]
    assert winwindow.select_app_window(candidates, "班级作业板") == 0x100


def test_select_app_window_accepts_same_executable_with_changed_or_empty_title():
    # Page has not set document.title yet (empty) or the title was customised.
    for title in ("", "欢迎使用班级作业板", "Loading..."):
        candidates = [_cand(0x111, title=title, **APP_CLASSIC)]
        assert winwindow.window_match_score(candidates[0], "班级作业板", self_executable=APP_EXE) > 0
        assert (
            winwindow.select_app_window(candidates, "班级作业板", self_executable=APP_EXE)
            == 0x111
        )


def test_select_app_window_accepts_winforms_window_with_empty_title():
    candidates = [
        _cand(
            0x123,
            title="",
            process_name="pythonw.exe",
            process_path=r"D:\OtherPython\pythonw.exe",
            class_name="WindowsForms10.Window.8.app.0.abc",
        )
    ]
    assert winwindow.select_app_window(candidates, "班级作业板") == 0x123


def test_select_app_window_ignores_hidden_process_helper_windows():
    # pywebview/pythonw also owns hidden IME/DDE/helper windows with empty or
    # generic titles.  They must never be picked instead of the real window.
    candidates = [
        _cand(
            0x100,
            title="",
            class_name="IME",
            process_name="pythonw.exe",
            process_path=APP_EXE,
            visible=False,
        ),
        _cand(
            0x200,
            title="Default IME",
            class_name="MSCTFIME UI",
            process_name="pythonw.exe",
            process_path=APP_EXE,
            visible=False,
        ),
        _cand(
            0x300,
            title="",
            class_name="Wine IME",
            process_name="pythonw.exe",
            process_path=APP_EXE,
            visible=False,
        ),
        _cand(
            0x400,
            title="",
            class_name="WindowsForms10.Window.8.app.0.abc",
            process_name="pythonw.exe",
            process_path=APP_EXE,
            visible=True,
        ),
    ]
    assert winwindow.select_app_window(candidates, "班级作业板", self_executable=APP_EXE) == 0x400
    # Without the real WinForms window, hidden helpers are not mistaken for it.
    assert (
        winwindow.select_app_window(candidates[:3], "班级作业板", self_executable=APP_EXE)
        is None
    )


def test_select_app_window_ignores_browser_tabs_explorer_and_other_apps():
    candidates = [
        # Browser window whose tab has the class name.
        _cand(
            0x100,
            title="高二(1)班 · 班级作业板 - Microsoft Edge",
            process_name="msedge.exe",
            class_name="Chrome_WidgetWin_1",
        ),
        # Browser window with an exact page title (e.g. app-mode window).
        _cand(
            0x200,
            title="高二(1)班 · 班级作业板",
            process_name="msedge.exe",
            class_name="Chrome_WidgetWin_1",
        ),
        # Explorer folder named like the app.
        _cand(
            0x300,
            title="班级作业板",
            process_name="explorer.exe",
            class_name="CabinetWClass",
        ),
        # Editor showing the app name.
        _cand(
            0x400,
            title="班级作业板 - 记事本",
            process_name="notepad.exe",
            class_name="Notepad",
        ),
        # Unrelated WinForms application (e.g. installer).
        _cand(
            0x500,
            title="安装向导",
            process_name="setup.exe",
            class_name="WindowsForms10.Window.8.app.0.abc",
        ),
        # Another python GUI window without app title/class.
        _cand(
            0x600,
            title="Python 3.12 Shell",
            process_name="python.exe",
            class_name="TkTopLevel",
        ),
    ]
    assert winwindow.select_app_window(candidates, "班级作业板", self_executable=APP_EXE) is None


def test_select_app_window_prefers_visible_window_over_hidden_duplicate():
    hidden = _cand(0x100, title="高二(1)班 · 班级作业板", visible=False, **APP_CLASSIC)
    visible = _cand(0x200, title="高二(1)班 · 班级作业板", visible=True, **APP_CLASSIC)
    assert winwindow.select_app_window([hidden, visible], "班级作业板") == 0x200
    # EnumWindows order should not let a hidden window win when both are visible
    # candidates with identical evidence.
    visible_first = _cand(0x300, title="高一(2)班 · 班级作业板", visible=True, **APP_CLASSIC)
    hidden_second = _cand(0x400, title="高一(2)班 · 班级作业板", visible=False, **APP_CLASSIC)
    assert winwindow.select_app_window([visible_first, hidden_second], "班级作业板") == 0x300


def test_select_app_window_excludes_own_process_id():
    own = _cand(0x100, title="班级作业板", pid=987654, **APP_CLASSIC)
    peer = _cand(0x200, title="高二(1)班 · 班级作业板", pid=123456, **APP_CLASSIC)
    assert (
        winwindow.select_app_window(
            [own, peer], "班级作业板", self_executable=APP_EXE, exclude_pid=987654
        )
        == 0x200
    )
    assert (
        winwindow.select_app_window([own], "班级作业板", exclude_pid=987654) is None
    )


def test_select_app_window_accepts_unknown_process_title_match_as_last_resort():
    # Process/class queries can fail for restricted processes; a clear title
    # suffix is still usable when there is no evidence of another program.
    candidate = _cand(0x100, title="高二(1)班 · 班级作业板")
    assert winwindow.select_app_window([candidate], "班级作业板") == 0x100
    # But any known non-app process/class is rejected.
    browser = _cand(
        0x200,
        title="高二(1)班 · 班级作业板",
        process_name="firefox.exe",
        class_name="MozillaWindowClass",
    )
    assert winwindow.select_app_window([browser], "班级作业板") is None


# ---------------------------------------------------------------------------
# EnumWindows / list_top_level_windows
# ---------------------------------------------------------------------------
def test_enum_top_level_windows_callback_and_keepalive(monkeypatch):
    seen_callbacks = []

    def enum_windows(callback, lparam):
        seen_callbacks.append(callback)
        assert callback(0x100, 0) == 1
        assert callback(0, 0) == 1  # null handles are ignored
        assert callback(0x200, 0) == 1
        return 1

    user32 = SimpleNamespace(EnumWindows=FakeFn(enum_windows))
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)

    assert winwindow._enum_top_level_windows() == [0x100, 0x200]
    assert user32.EnumWindows.argtypes is not None
    assert user32.EnumWindows.restype is winwindow.BOOL
    assert callable(seen_callbacks[0])


def test_enum_top_level_windows_returns_empty_without_api(monkeypatch):
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: SimpleNamespace())
    assert winwindow._enum_top_level_windows() == []


def test_list_top_level_windows_reads_titles_classes_processes_and_visibility(monkeypatch):
    windows = {
        0x100: {
            "title": "高二(1)班 · 班级作业板",
            "class": "WindowsForms10.Window.8.app.0.abc",
            "visible": True,
            "pid": 1111,
        },
        0x200: {
            "title": "高二(1)班 · 班级作业板 - Microsoft Edge",
            "class": "Chrome_WidgetWin_1",
            "visible": True,
            "pid": 2222,
        },
        0x300: {
            "title": "正在加载",
            "class": "WindowsForms10.Window.8.app.0.abc",
            "visible": False,
            "pid": 1111,
        },
    }
    enum_lparams = []

    def enum_windows(callback, lparam):
        enum_lparams.append(lparam)
        for hwnd in windows:
            callback(hwnd, 0)
        return 1

    def get_text(hwnd, buffer, size):
        text = windows[_h(hwnd)]["title"]
        buffer.value = text
        return len(text)

    def get_class(hwnd, buffer, size):
        text = windows[_h(hwnd)]["class"]
        buffer.value = text
        return len(text)

    def get_pid(hwnd, pid_ref):
        ctypes.cast(pid_ref, ctypes.POINTER(wintypes.DWORD)).contents.value = windows[
            _h(hwnd)
        ]["pid"]
        return 77

    user32 = SimpleNamespace(
        EnumWindows=FakeFn(enum_windows),
        GetWindowTextW=FakeFn(get_text),
        GetClassNameW=FakeFn(get_class),
        IsWindowVisible=FakeFn(lambda hwnd: windows[_h(hwnd)]["visible"]),
        GetWindowThreadProcessId=FakeFn(get_pid),
    )
    process_paths = {
        1111: r"C:\Apps\Board\runtime\pythonw.exe",
        2222: r"C:\Program Files\Edge\msedge.exe",
    }
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)
    monkeypatch.setattr(
        winwindow, "_get_process_image_path", lambda pid: process_paths.get(pid, "")
    )

    result = winwindow.list_top_level_windows()

    assert [window.hwnd for window in result] == [0x100, 0x200, 0x300]
    assert result[0].title == "高二(1)班 · 班级作业板"
    assert result[0].class_name.startswith("WindowsForms10")
    assert result[0].process_name == "pythonw.exe"
    assert result[0].pid == 1111
    assert result[0].visible is True
    assert result[1].process_name == "msedge.exe"
    assert result[2].title == "正在加载"
    assert result[2].visible is False
    assert enum_lparams == [0]


def test_list_top_level_windows_non_windows_is_empty(monkeypatch):
    monkeypatch.setattr(winwindow, "IS_WINDOWS", False)
    assert winwindow.list_top_level_windows() == []


def test_find_app_window_uses_enumeration_candidates(monkeypatch):
    candidates = [
        _cand(
            0x100,
            title="高二(1)班 · 班级作业板 - Microsoft Edge",
            process_name="msedge.exe",
            class_name="Chrome_WidgetWin_1",
        ),
        _cand(0x200, title="高二(1)班 · 班级作业板", **APP_CLASSIC),
    ]
    used = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(
        winwindow,
        "list_top_level_windows",
        lambda: used.append(True) or candidates,
    )
    assert (
        winwindow.find_app_window("班级作业板", self_executable=APP_EXE) == 0x200
    )
    assert used == [True]


# ---------------------------------------------------------------------------
# Activation state machine
# ---------------------------------------------------------------------------
def _install_activate_env(
    monkeypatch,
    *,
    iconic=False,
    valid=True,
    foreground=True,
    foreground_window=0,
    threads=None,
    attach_result=True,
    exstyle=0,
    set_window_pos_result=True,
):
    calls = []
    state = {"iconic": iconic}

    def is_window(hwnd):
        calls.append(("is_window", _h(hwnd)))
        return valid

    def is_iconic(hwnd):
        calls.append(("is_iconic", _h(hwnd)))
        return state["iconic"]

    def show_window(hwnd, command):
        calls.append(("show", _h(hwnd), command))
        state["iconic"] = False
        return 0

    def set_foreground(hwnd):
        calls.append(("set_foreground", _h(hwnd)))
        return foreground

    def bring_to_top(hwnd):
        calls.append(("bring_to_top", _h(hwnd)))
        return True

    def allow_foreground(pid):
        calls.append(("allow_foreground", pid))
        return True

    def get_foreground_window():
        calls.append(("get_foreground_window",))
        return foreground_window

    def get_thread(hwnd, pid_ref):
        calls.append(("get_thread", _h(hwnd)))
        return (threads or {}).get(_h(hwnd), 0)

    def attach_thread_input(current, target, attach):
        calls.append(("attach_thread_input", current, target, bool(attach)))
        return attach_result

    def set_focus(hwnd):
        calls.append(("set_focus", _h(hwnd)))
        return True

    def get_window_long(hwnd, index):
        calls.append(("get_window_long", _h(hwnd), index))
        return exstyle

    def set_window_pos(hwnd, insert_after, x, y, width, height, flags):
        after = (
            None
            if insert_after is None
            else ctypes.c_ssize_t(_h(insert_after)).value
        )
        calls.append(("set_window_pos", _h(hwnd), after, x, y, width, height, flags))
        return set_window_pos_result

    user32 = SimpleNamespace(
        IsWindow=FakeFn(is_window),
        IsIconic=FakeFn(is_iconic),
        ShowWindow=FakeFn(show_window),
        SetForegroundWindow=FakeFn(set_foreground),
        BringWindowToTop=FakeFn(bring_to_top),
        AllowSetForegroundWindow=FakeFn(allow_foreground),
        GetForegroundWindow=FakeFn(get_foreground_window),
        GetWindowThreadProcessId=FakeFn(get_thread),
        AttachThreadInput=FakeFn(attach_thread_input),
        SetFocus=FakeFn(set_focus),
        GetWindowLongPtrW=FakeFn(get_window_long),
        GetWindowLongW=FakeFn(get_window_long),
        SetWindowPos=FakeFn(set_window_pos),
    )
    kernel32 = SimpleNamespace(GetCurrentThreadId=FakeFn(lambda: 100))
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)
    monkeypatch.setattr(winwindow, "_kernel32", lambda: kernel32)
    return calls


def test_activate_window_restores_minimized_window_and_brings_to_front(monkeypatch):
    calls = _install_activate_env(monkeypatch, iconic=True)
    assert winwindow.activate_window(0x1_0000_1234) is True

    assert ("show", 0x1_0000_1234, winwindow.SW_RESTORE) in calls
    assert ("bring_to_top", 0x1_0000_1234) in calls
    assert ("set_foreground", 0x1_0000_1234) in calls
    assert ("allow_foreground", winwindow.ASFW_ANY) in calls
    assert not any(call[0] == "attach_thread_input" for call in calls)


def test_activate_window_shows_hidden_or_normal_window_without_restoring(monkeypatch):
    calls = _install_activate_env(monkeypatch, iconic=False)
    assert winwindow.activate_window(0x2222) is True
    assert ("show", 0x2222, winwindow.SW_SHOW) in calls
    assert ("show", 0x2222, winwindow.SW_RESTORE) not in calls


def test_activate_window_keeps_maximized_or_fullscreen_state(monkeypatch):
    # A fullscreen pywebview window is a borderless maximized window; SW_SHOW
    # keeps its state while still revealing/uncovering it.
    calls = _install_activate_env(monkeypatch, iconic=False)
    assert winwindow.activate_window(0x3333) is True
    assert ("show", 0x3333, winwindow.SW_SHOW) in calls
    assert ("show", 0x3333, winwindow.SW_RESTORE) not in calls


def test_activate_window_uses_thread_input_fallback_when_foreground_denied(monkeypatch):
    calls = _install_activate_env(
        monkeypatch,
        iconic=False,
        foreground=False,
        foreground_window=0x999,
        threads={0x999: 200, 0x4444: 300},
    )
    assert winwindow.activate_window(0x4444) is True

    attached = [call for call in calls if call[0] == "attach_thread_input"]
    assert ("attach_thread_input", 100, 200, True) in attached
    assert ("attach_thread_input", 100, 300, True) in attached
    assert ("attach_thread_input", 100, 200, False) in attached
    assert ("attach_thread_input", 100, 300, False) in attached
    assert ("set_focus", 0x4444) in calls


def test_activate_window_raises_zorder_when_foreground_denied(monkeypatch):
    calls = _install_activate_env(
        monkeypatch,
        iconic=False,
        foreground=False,
        foreground_window=0x999,
        threads={0x999: 200, 0x4444: 300},
        attach_result=False,
        exstyle=0,
    )
    assert winwindow.activate_window(0x4444) is True

    moves = [call for call in calls if call[0] == "set_window_pos"]
    assert moves[0][1:3] == (0x4444, winwindow.HWND_TOPMOST)
    assert moves[1][1:3] == (0x4444, winwindow.HWND_NOTOPMOST)
    expected_flags = (
        winwindow.SWP_NOMOVE | winwindow.SWP_NOSIZE | winwindow.SWP_NOACTIVATE
    )
    assert moves[0][-1] == expected_flags
    assert moves[1][-1] == expected_flags


def test_activate_window_does_not_toggle_existing_topmost_window(monkeypatch):
    calls = _install_activate_env(
        monkeypatch,
        iconic=False,
        foreground=False,
        foreground_window=0x999,
        threads={0x999: 200, 0x4444: 300},
        attach_result=False,
        exstyle=winwindow.WS_EX_TOPMOST,
    )
    assert winwindow.activate_window(0x4444) is True
    # Already topmost: do not temporarily drop/re-add topmost; just raise.
    assert not any(call[0] == "set_window_pos" for call in calls)
    assert ("bring_to_top", 0x4444) in calls


def test_activate_window_returns_false_when_foreground_and_raise_fail(monkeypatch):
    calls = _install_activate_env(
        monkeypatch,
        iconic=False,
        foreground=False,
        foreground_window=0x999,
        threads={0x999: 200, 0x4444: 300},
        attach_result=False,
        exstyle=0,
        set_window_pos_result=False,
    )
    # The fake cannot prove the window became visible (no IsWindowVisible),
    # foreground was refused and Z-order raise failed -> report failure so the
    # caller can show a browser page instead of silently doing nothing.
    assert winwindow.activate_window(0x4444) is False
    assert any(call[0] == "show" for call in calls)


def test_activate_window_returns_false_for_invalid_handle(monkeypatch):
    calls = _install_activate_env(monkeypatch, valid=False)
    assert winwindow.activate_window(0x5555) is False
    assert not any(call[0] == "show" for call in calls)


def test_activate_window_tolerates_missing_optional_win32_apis(monkeypatch):
    calls = []

    def is_iconic(hwnd):
        return False

    def show_window(hwnd, command):
        calls.append((_h(hwnd), command))
        return 1

    def set_foreground(hwnd):
        calls.append(("foreground", _h(hwnd)))
        return True

    user32 = SimpleNamespace(
        IsIconic=FakeFn(is_iconic),
        ShowWindow=FakeFn(show_window),
        SetForegroundWindow=FakeFn(set_foreground),
    )
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)
    monkeypatch.setattr(winwindow, "_kernel32", lambda: SimpleNamespace())

    assert winwindow.activate_window(0x6666) is True
    assert (0x6666, winwindow.SW_SHOW) in calls


def test_activate_app_window_finds_matching_window_and_activates(monkeypatch):
    candidates = [
        _cand(0x100, title="班级作业板", process_name="explorer.exe", class_name="CabinetWClass"),
        _cand(0x200, title="高二(1)班 · 班级作业板", **APP_CLASSIC),
    ]
    activated = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "list_top_level_windows", lambda: candidates)
    monkeypatch.setattr(
        winwindow, "activate_window", lambda hwnd: activated.append(hwnd) or True
    )
    assert winwindow.activate_app_window("班级作业板", self_executable=APP_EXE) is True
    assert activated == [0x200]


def test_activate_app_window_excludes_own_pid_and_reports_missing_window(monkeypatch):
    own = _cand(0x100, title="高二(1)班 · 班级作业板", pid=os.getpid(), **APP_CLASSIC)
    activated = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "list_top_level_windows", lambda: [own])
    monkeypatch.setattr(
        winwindow, "activate_window", lambda hwnd: activated.append(hwnd) or True
    )
    assert winwindow.activate_app_window("班级作业板", self_executable=APP_EXE) is False
    assert activated == []


def test_activate_app_window_propagates_activation_failure(monkeypatch):
    candidates = [_cand(0x200, title="高二(1)班 · 班级作业板", **APP_CLASSIC)]
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "list_top_level_windows", lambda: candidates)
    monkeypatch.setattr(winwindow, "activate_window", lambda hwnd: False)
    assert winwindow.activate_app_window("班级作业板", self_executable=APP_EXE) is False


def test_activate_app_window_non_windows_is_noop(monkeypatch):
    monkeypatch.setattr(winwindow, "IS_WINDOWS", False)
    assert winwindow.activate_app_window("班级作业板") is False


# ---------------------------------------------------------------------------
# app._activate_existing_window: EnumWindows first, FindWindowW fallback
# ---------------------------------------------------------------------------
def test_app_activate_existing_window_uses_enumwindows_path(monkeypatch):
    calls = []

    def activate(app_name):
        calls.append(app_name)
        return True

    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "activate_app_window", activate)
    assert launcher._activate_existing_window() is True
    assert calls == [launcher.APP_NAME]


def test_app_activate_existing_window_does_not_recenter_on_activation(monkeypatch):
    centered = []
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "activate_app_window", lambda app_name: True)
    monkeypatch.setattr(
        winwindow, "center_window", lambda hwnd: centered.append(hwnd) or True
    )
    assert launcher._activate_existing_window() is True
    assert centered == []


@pytest.mark.parametrize("iconic", [False, True])
def test_app_activate_existing_window_falls_back_to_findwindow(monkeypatch, iconic):
    large_hwnd = 0x1_0000_1234
    calls = []

    def find_window(cls, title):
        calls.append(("find", cls, title))
        return large_hwnd

    def show_window(hwnd, command):
        calls.append(("show", hwnd, command))
        return 1

    def set_foreground(hwnd):
        calls.append(("foreground", hwnd))
        return True

    user32 = SimpleNamespace(
        FindWindowW=FakeFn(find_window),
        IsIconic=FakeFn(lambda hwnd: iconic),
        ShowWindow=FakeFn(show_window),
        SetForegroundWindow=FakeFn(set_foreground),
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(winwindow, "activate_app_window", lambda app_name: False)

    assert launcher._activate_existing_window() is True
    assert ("find", None, launcher.APP_NAME) in calls
    expected = winwindow.SW_RESTORE if iconic else winwindow.SW_SHOW
    assert ("show", large_hwnd, expected) in calls
    assert ("foreground", large_hwnd) in calls
    assert user32.FindWindowW.argtypes is not None
    assert user32.ShowWindow.argtypes is not None
    assert user32.SetForegroundWindow.argtypes is not None


def test_app_activate_existing_window_falls_back_when_enumeration_raises(monkeypatch):
    large_hwnd = 0x1_0000_2222
    calls = []

    def boom(app_name):
        raise RuntimeError("EnumWindows unavailable")

    def find_window(cls, title):
        calls.append(("find", title))
        return large_hwnd

    user32 = SimpleNamespace(
        FindWindowW=FakeFn(find_window),
        IsIconic=FakeFn(lambda hwnd: False),
        ShowWindow=FakeFn(lambda hwnd, cmd: calls.append(("show", cmd)) or 1),
        SetForegroundWindow=FakeFn(lambda hwnd: True),
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(winwindow, "activate_app_window", boom)

    assert launcher._activate_existing_window() is True
    assert ("find", launcher.APP_NAME) in calls
    assert ("show", winwindow.SW_SHOW) in calls


@pytest.mark.parametrize("full_activation_result", [True, False])
def test_app_activate_existing_window_fallback_handles_foreground_denial(
    monkeypatch, full_activation_result
):
    large_hwnd = 0x1_0000_3333
    calls = []

    def allow(pid):
        calls.append(("allow", pid))
        return True

    def bring(hwnd):
        calls.append(("bring", _h(hwnd)))
        return True

    user32 = SimpleNamespace(
        FindWindowW=FakeFn(lambda cls, title: large_hwnd),
        IsIconic=FakeFn(lambda hwnd: False),
        ShowWindow=FakeFn(lambda hwnd, cmd: calls.append(("show", cmd)) or 1),
        SetForegroundWindow=FakeFn(lambda hwnd: False),
        AllowSetForegroundWindow=FakeFn(allow),
        BringWindowToTop=FakeFn(bring),
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    full_calls = []
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(winwindow, "activate_app_window", lambda app_name: False)
    monkeypatch.setattr(
        winwindow,
        "activate_window",
        lambda hwnd: full_calls.append(hwnd) or full_activation_result,
    )

    assert launcher._activate_existing_window() is full_activation_result
    assert ("allow", 0xFFFFFFFF) in calls
    assert ("bring", large_hwnd) in calls
    assert full_calls == [large_hwnd]
    assert user32.AllowSetForegroundWindow.argtypes is not None
    assert user32.BringWindowToTop.argtypes is not None


def test_app_activate_existing_window_returns_false_when_both_paths_fail(monkeypatch):
    user32 = SimpleNamespace(
        FindWindowW=FakeFn(lambda cls, title: 0),
        IsIconic=FakeFn(lambda hwnd: False),
        ShowWindow=FakeFn(lambda hwnd, cmd: 1),
        SetForegroundWindow=FakeFn(lambda hwnd: False),
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(winwindow, "activate_app_window", lambda app_name: False)
    assert launcher._activate_existing_window() is False


def test_app_activate_existing_window_non_windows_returns_false(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", False)
    assert launcher._activate_existing_window() is False


def test_wait_for_single_instance_polls_until_title_is_ready(monkeypatch):
    results = iter([False, False, True])

    def activate():
        return next(results)

    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.setattr(launcher, "_activate_existing_window", activate)
    assert launcher._wait_for_single_instance(timeout=1.0, interval=0.01) == (False, True)


# ---------------------------------------------------------------------------
# Centering: Win32 helper and startup / resize integration
# ---------------------------------------------------------------------------
def test_get_monitor_work_area_reads_current_monitor(monkeypatch):
    seen = {}

    def monitor_from_window(hwnd, flags):
        seen["hwnd"] = _h(hwnd)
        seen["flags"] = flags
        return 0x777

    def get_monitor_info(monitor, ptr):
        seen["monitor"] = monitor
        info = ctypes.cast(ptr, ctypes.POINTER(winwindow._MONITORINFO)).contents
        info.rcMonitor.left, info.rcMonitor.top = -1920, 0
        info.rcMonitor.right, info.rcMonitor.bottom = 0, 1080
        info.rcWork.left, info.rcWork.top = -1920, 40
        info.rcWork.right, info.rcWork.bottom = 0, 1040
        info.dwFlags = 0
        return 1

    user32 = SimpleNamespace(
        MonitorFromWindow=FakeFn(monitor_from_window),
        GetMonitorInfoW=FakeFn(get_monitor_info),
    )
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)

    assert winwindow.get_monitor_work_area(0x111) == (-1920, 40, 0, 1040)
    assert seen == {
        "hwnd": 0x111,
        "flags": winwindow.MONITOR_DEFAULTTONEAREST,
        "monitor": 0x777,
    }


def test_get_monitor_work_area_falls_back_to_primary_work_area(monkeypatch):
    calls = []

    def system_parameters(action, param, ptr, flags):
        calls.append(action)
        rect = ctypes.cast(ptr, ctypes.POINTER(wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 0, 0, 1920, 1040
        return 1

    user32 = SimpleNamespace(
        MonitorFromWindow=FakeFn(lambda hwnd, flags: 0),
        GetMonitorInfoW=FakeFn(lambda monitor, ptr: 0),
        SystemParametersInfoW=FakeFn(system_parameters),
    )
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)

    assert winwindow.get_monitor_work_area(0x111) == (0, 0, 1920, 1040)
    assert calls == [winwindow.SPI_GETWORKAREA]


def test_center_window_moves_window_to_work_area_center(monkeypatch):
    moves = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_is_zoomed", lambda hwnd: False)
    monkeypatch.setattr(winwindow, "_get_window_rect", lambda hwnd: (100, 50, 1600, 950))
    monkeypatch.setattr(
        winwindow, "_get_monitor_work_area", lambda hwnd: (0, 40, 1920, 1040)
    )
    monkeypatch.setattr(
        winwindow, "_set_window_pos", lambda *args: moves.append(args) or True
    )

    assert winwindow.center_window(0x1_0000_1234) is True
    hwnd, after, x, y, width, height, flags = moves[-1]
    # 1500x900 window inside (0,40)-(1920,1040): x=210, y=40+(1000-900)//2=90.
    assert (hwnd, after, x, y, width, height) == (0x1_0000_1234, None, 210, 90, 0, 0)
    assert flags == (
        winwindow.SWP_NOSIZE | winwindow.SWP_NOZORDER | winwindow.SWP_NOACTIVATE
    )


def test_center_window_skips_maximized_or_fullscreen(monkeypatch):
    moves = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_is_zoomed", lambda hwnd: True)
    monkeypatch.setattr(
        winwindow,
        "_get_window_rect",
        lambda hwnd: pytest.fail("maximized window must not be read/moved"),
    )
    monkeypatch.setattr(winwindow, "_set_window_pos", lambda *args: moves.append(args) or True)

    assert winwindow.center_window(0x111) is False
    assert moves == []


@pytest.mark.parametrize(
    ("rect", "work_area"),
    [
        (None, (0, 0, 1920, 1080)),
        ((0, 0, 0, 0), (0, 0, 1920, 1080)),
        ((0, 0, 1200, 760), None),
    ],
)
def test_center_window_returns_false_without_geometry(monkeypatch, rect, work_area):
    moves = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_is_zoomed", lambda hwnd: False)
    monkeypatch.setattr(winwindow, "_get_window_rect", lambda hwnd: rect)
    monkeypatch.setattr(winwindow, "_get_monitor_work_area", lambda hwnd: work_area)
    monkeypatch.setattr(winwindow, "_set_window_pos", lambda *args: moves.append(args) or True)
    assert winwindow.center_window(0x111) is False
    assert moves == []


def test_center_window_non_windows_is_noop(monkeypatch):
    monkeypatch.setattr(winwindow, "IS_WINDOWS", False)
    assert winwindow.center_window(0x111) is False


class _FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        for handler in list(self.handlers):
            handler()


class _FakeWindow:
    def __init__(self, width=1200, height=760, *, hwnd=0x1234):
        self._width = width
        self._height = height
        self.native = (
            SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: hwnd))
            if hwnd is not None
            else None
        )
        self.events = SimpleNamespace(
            before_show=_FakeEvent(),
            shown=_FakeEvent(),
            loaded=_FakeEvent(),
            closing=_FakeEvent(),
            closed=_FakeEvent(),
        )
        self.fullscreen_toggles = 0
        self.restore_calls = 0
        self.resized = []
        self.destroyed = threading.Event()

    @property
    def width(self):
        return self._width

    @property
    def height(self):
        return self._height

    @property
    def on_top(self):
        return False

    def restore(self):
        self.restore_calls += 1

    def resize(self, width, height, fix_point=None):
        self._width, self._height = width, height
        self.resized.append((width, height))

    def toggle_fullscreen(self):
        self.fullscreen_toggles += 1

    def maximize(self):
        pass

    def minimize(self):
        pass

    def show(self):
        pass

    def destroy(self):
        self.destroyed.set()


def _make_store(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    return paths, SettingsStore(paths.settings)


def _fake_webview(fake_window):
    captured = {}

    def create_window(*args, **kwargs):
        captured["window"] = fake_window
        captured["bridge"] = kwargs["js_api"]
        return fake_window

    def start():
        raise AssertionError("test must provide fake start")

    return SimpleNamespace(create_window=create_window, start=start), captured


def _run_native_with_events(tmp_path, monkeypatch, fake_window, trigger):
    fake_webview, captured = _fake_webview(fake_window)
    fake_webview.start = lambda: trigger(fake_window, captured["bridge"])
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(launcher, "_ensure_classic_taskbar_icon", lambda window: None)
    monkeypatch.setattr(launcher, "_apply_window_icon", lambda window: None)
    monkeypatch.setattr(launcher, "_schedule_dpi_validation", lambda *a, **k: None)
    paths, store = _make_store(tmp_path)
    return launcher._run_native_window(
        None,
        store,
        paths,
        "http://127.0.0.1:5080/",
        threading.Event(),
    )


def test_run_native_window_centers_once_on_first_shown(tmp_path, monkeypatch):
    centered = []
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: False)
    monkeypatch.setattr(
        winwindow, "center_window", lambda hwnd: centered.append(hwnd) or True
    )
    fake_window = _FakeWindow(hwnd=0x2222)

    def trigger(window, bridge):
        window.events.before_show.fire()
        window.events.shown.fire()
        window.events.loaded.fire()
        window.events.shown.fire()  # repeated events must not recenter

    code, pending = _run_native_with_events(tmp_path, monkeypatch, fake_window, trigger)
    assert (code, pending) == (0, None)
    assert centered == [0x2222]


def test_run_native_window_retries_center_on_loaded_when_handle_not_ready(tmp_path, monkeypatch):
    centered = []
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: False)
    monkeypatch.setattr(
        winwindow, "center_window", lambda hwnd: centered.append(hwnd) or True
    )
    fake_window = _FakeWindow(hwnd=None)

    def trigger(window, bridge):
        window.events.shown.fire()  # handle is not available yet
        assert centered == []
        window.native = SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0x3333))
        window.events.loaded.fire()
        window.events.loaded.fire()

    code, pending = _run_native_with_events(tmp_path, monkeypatch, fake_window, trigger)
    assert (code, pending) == (0, None)
    assert centered == [0x3333]


def test_run_native_window_skips_centering_when_maximized_or_fullscreen(tmp_path, monkeypatch):
    centered = []
    monkeypatch.setattr(winwindow, "center_window", lambda hwnd: centered.append(hwnd) or True)

    # Maximized classic window: never recenter.
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: True)
    fake_window = _FakeWindow(hwnd=0x4444)

    def trigger_maximized(window, bridge):
        window.events.shown.fire()
        window.events.loaded.fire()

    code, pending = _run_native_with_events(
        tmp_path, monkeypatch, fake_window, trigger_maximized
    )
    assert (code, pending) == (0, None)
    assert centered == []

    # Fullscreen tracked by the bridge: never recenter either.
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: False)
    fake_window2 = _FakeWindow(hwnd=0x5555)

    def trigger_fullscreen(window, bridge):
        bridge._is_fullscreen = True
        window.events.shown.fire()
        window.events.loaded.fire()

    code, pending = _run_native_with_events(
        tmp_path, monkeypatch, fake_window2, trigger_fullscreen
    )
    assert (code, pending) == (0, None)
    assert centered == []


def _make_classic_bridge(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    return NativeApi(store, paths, mode="classic"), store


def test_classic_small_window_resize_restores_and_centers(monkeypatch, tmp_path):
    bridge, store = _make_classic_bridge(tmp_path)
    window = _FakeWindow(width=1440, height=900)
    bridge._attach(window)
    calls = []
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: True)
    monkeypatch.setattr(
        winwindow,
        "resize_window_logical",
        lambda hwnd, width, height: calls.append(("resize", hwnd, width, height)) or True,
    )
    monkeypatch.setattr(
        winwindow,
        "center_window",
        lambda hwnd: calls.append(("center", hwnd)) or True,
    )

    result = bridge.window_action("resize", 1200, 760)

    assert result == {"ok": True, "width": 1200, "height": 760}
    assert window.restore_calls == 1
    assert calls == [("resize", 0x1234, 1200, 760), ("center", 0x1234)]
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}


def test_classic_small_window_resize_from_fullscreen_centers(monkeypatch, tmp_path):
    bridge, store = _make_classic_bridge(tmp_path)
    window = _FakeWindow(width=1440, height=900)
    bridge._attach(window)
    bridge._is_fullscreen = True
    calls = []
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: False)
    monkeypatch.setattr(
        winwindow,
        "resize_window_logical",
        lambda hwnd, width, height: calls.append(("resize", hwnd, width, height)) or True,
    )
    monkeypatch.setattr(
        winwindow,
        "center_window",
        lambda hwnd: calls.append(("center", hwnd)) or True,
    )

    result = bridge.window_action("resize", 1200, 760)

    assert result == {"ok": True, "width": 1200, "height": 760}
    assert bridge._is_fullscreen is False
    assert window.fullscreen_toggles == 1
    assert calls == [("resize", 0x1234, 1200, 760), ("center", 0x1234)]
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}


# ---------------------------------------------------------------------------
# v1.5.1: stricter activation success + shared launcher diagnostic log
# ---------------------------------------------------------------------------
def _install_full_activate_env(monkeypatch, *, iconic, visible):
    """Install a complete fake user32 for visible-state tracking tests."""
    calls = []
    state = {"iconic": iconic, "visible": visible}

    def is_window(hwnd):
        return True

    def is_iconic(hwnd):
        return state["iconic"]

    def is_window_visible(hwnd):
        return state["visible"]

    def show_window(hwnd, command):
        calls.append(("show", _h(hwnd), command))
        previous = state["visible"]
        if command == winwindow.SW_RESTORE:
            state["iconic"] = False
        elif command == winwindow.SW_SHOW:
            state["visible"] = True
        return 1 if previous else 0

    def set_foreground(hwnd):
        calls.append(("set_foreground", _h(hwnd)))
        return False  # Windows refuses the foreground lock

    def get_foreground():
        return 0x999

    def attach(current, target, attach):
        calls.append(("attach", current, target, bool(attach)))
        return False  # AttachThreadInput also refused

    def set_window_pos(hwnd, insert_after, x, y, width, height, flags):
        calls.append(("set_window_pos", _h(hwnd), flags))
        return False  # topmost round-trip fails

    user32 = SimpleNamespace(
        IsWindow=FakeFn(is_window),
        IsIconic=FakeFn(is_iconic),
        IsWindowVisible=FakeFn(is_window_visible),
        ShowWindow=FakeFn(show_window),
        SetForegroundWindow=FakeFn(set_foreground),
        BringWindowToTop=FakeFn(lambda hwnd: True),
        AllowSetForegroundWindow=FakeFn(lambda pid: True),
        GetForegroundWindow=FakeFn(get_foreground),
        GetWindowThreadProcessId=FakeFn(
            lambda hwnd, pid_ref: {0x999: 200, 0x4444: 300}.get(_h(hwnd), 0)
        ),
        AttachThreadInput=FakeFn(attach),
        SetFocus=FakeFn(lambda hwnd: True),
        GetWindowLongPtrW=FakeFn(lambda hwnd, index: 0),
        GetWindowLongW=FakeFn(lambda hwnd, index: 0),
        SetWindowPos=FakeFn(set_window_pos),
    )
    kernel32 = SimpleNamespace(GetCurrentThreadId=FakeFn(lambda: 100))
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_user32", lambda: user32)
    monkeypatch.setattr(winwindow, "_kernel32", lambda: kernel32)
    return calls, state


def test_activate_window_bare_minimized_restore_is_not_success(monkeypatch):
    # The window is minimized and gets restored, but Windows refuses both
    # SetForegroundWindow and the topmost raise.  Returning True here would
    # make _wait_for_single_instance stop polling and never open the browser
    # fallback, i.e. "nothing happened" for the user.
    calls, state = _install_full_activate_env(
        monkeypatch, iconic=True, visible=True
    )
    assert winwindow.activate_window(0x4444) is False
    assert ("show", 0x4444, winwindow.SW_RESTORE) in calls
    assert state["iconic"] is False  # restored, but still covered/not foreground
    assert any(call[0] == "set_window_pos" for call in calls)


def test_activate_window_hidden_to_visible_counts_as_revealed(monkeypatch):
    # A fully hidden window that becomes visible is a real success even when
    # foreground/raise are refused: the user could not see it before.
    calls, state = _install_full_activate_env(
        monkeypatch, iconic=False, visible=False
    )
    assert winwindow.activate_window(0x4444) is True
    assert ("show", 0x4444, winwindow.SW_SHOW) in calls
    assert state["visible"] is True


def test_activate_window_visible_covered_without_raise_is_failure(monkeypatch):
    calls, _state = _install_full_activate_env(
        monkeypatch, iconic=False, visible=True
    )
    assert winwindow.activate_window(0x4444) is False
    assert ("show", 0x4444, winwindow.SW_SHOW) in calls


def test_activate_window_logs_formatted_activation_result(monkeypatch, caplog):
    # v1.5.0's log call had more placeholders than arguments, so logging raised
    # TypeError inside emit and the activation diagnostic never reached
    # app.log.  Keep the format string and arguments in sync.
    caplog.set_level(logging.INFO, logger="homework_board.winwindow")
    _install_activate_env(monkeypatch, iconic=True)
    assert winwindow.activate_window(0x7777) is True
    messages = []
    for record in caplog.records:
        if "激活已有窗口" in record.getMessage():
            messages.append(record.getMessage())
    assert messages, "激活已有窗口 log record missing"
    assert any("成功=True" in message for message in messages)
    assert any("仍最小化=False" in message for message in messages)
    assert any("hwnd=30583" in message for message in messages)  # 0x7777


def test_launcher_diagnostic_log_writes_and_rotates(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log_path = tmp_path / "ClassHomeworkBoard" / "launcher.log"

    launcher._log_launcher_diagnostic("second-instance: hello\ncontinued")
    text = log_path.read_text(encoding="utf-8")
    assert f"app[{os.getpid()}]:" in text
    assert "second-instance: hello continued" in text

    # >512 KiB rotates to launcher.log.1 and starts a fresh file.
    log_path.write_text("OLD\n" + "x" * (600 * 1024), encoding="utf-8")
    launcher._log_launcher_diagnostic("after rotation")
    backup = tmp_path / "ClassHomeworkBoard" / "launcher.log.1"
    assert backup.exists()
    assert backup.read_text(encoding="utf-8").startswith("OLD\n")
    assert backup.stat().st_size > 512 * 1024
    assert log_path.stat().st_size < 512 * 1024
    assert "after rotation" in log_path.read_text(encoding="utf-8")


def test_launcher_diagnostic_log_skips_when_localappdata_missing(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("LocalAppData", raising=False)
    assert launcher._launcher_log_path() is None
    launcher._log_launcher_diagnostic("must not raise")  # silently ignored


def test_wait_for_single_instance_logs_activation_diagnostics(monkeypatch):
    messages = []
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.setattr(launcher, "_activate_existing_window", lambda: True)
    monkeypatch.setattr(launcher, "_log_launcher_diagnostic", messages.append)

    assert launcher._wait_for_single_instance(timeout=0.1, interval=0.01) == (False, True)
    assert any("mutex already held" in item for item in messages)
    assert any("activated on first attempt" in item for item in messages)


def test_wait_for_single_instance_logs_failure_for_browser_fallback(monkeypatch):
    messages = []
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.setattr(launcher, "_activate_existing_window", lambda: False)
    monkeypatch.setattr(launcher, "_log_launcher_diagnostic", messages.append)

    assert launcher._wait_for_single_instance(timeout=0.05, interval=0.01) == (False, False)
    assert any("first activation attempt failed" in item for item in messages)
    assert any("not activated within" in item for item in messages)


def test_app_activate_existing_window_logs_enumwindows_fallback(monkeypatch):
    messages = []
    large_hwnd = 0x1_0000_4444
    called = []

    def fake_activate(app_name):
        return False

    def find_window(cls, title):
        called.append(("find", title))
        return large_hwnd

    user32 = SimpleNamespace(
        FindWindowW=FakeFn(find_window),
        IsIconic=FakeFn(lambda hwnd: False),
        ShowWindow=FakeFn(lambda hwnd, cmd: 1),
        SetForegroundWindow=FakeFn(lambda hwnd: True),
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(winwindow, "activate_app_window", fake_activate)
    monkeypatch.setattr(launcher, "_log_launcher_diagnostic", messages.append)

    assert launcher._activate_existing_window() is True
    assert any("EnumWindows path" in item for item in messages)
    assert any("FindWindowW fallback raised" in item for item in messages)

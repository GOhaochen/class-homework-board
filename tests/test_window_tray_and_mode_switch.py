# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for window chrome/topmost fixes, tray icon, mode-switch restart and
single-instance wait logic.  Real Win32 calls are faked on Linux; the tests
exercise the decision logic, message handling and restart plumbing.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import app as launcher
import homework_board.bridge as bridge_module
import homework_board.tray as tray_module
import homework_board.winwindow as winwindow
from homework_board.bridge import NativeApi
from homework_board.config import SettingsStore
from homework_board.paths import resolve_data_dir


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        for handler in list(self.handlers):
            handler()


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


class _FakeWindow:
    def __init__(self, width: int = 1440, height: int = 900, *, hwnd: int | None = 0x1234):
        self._width = width
        self._height = height
        self._on_top = False
        self.resized: list[tuple[int, int]] = []
        self.restore_calls = 0
        self.destroyed = threading.Event()
        self.show_calls = 0
        self.native = (
            SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: hwnd))
            if hwnd is not None
            else None
        )
        self.events = SimpleNamespace(
            before_show=FakeEvent(),
            shown=FakeEvent(),
            loaded=FakeEvent(),
            closing=FakeEvent(),
            closed=FakeEvent(),
        )

    @property
    def width(self):
        return self._width

    @property
    def height(self):
        return self._height

    @property
    def on_top(self):
        return self._on_top

    @on_top.setter
    def on_top(self, value):
        self._on_top = bool(value)

    def resize(self, width, height, fix_point=None):
        self._width, self._height = width, height
        self.resized.append((width, height))

    def restore(self):
        self.restore_calls += 1

    def toggle_fullscreen(self):
        pass

    def maximize(self):
        pass

    def minimize(self):
        pass

    def show(self):
        self.show_calls += 1

    def destroy(self):
        for handler in list(self.events.closing.handlers):
            handler()
        for handler in list(self.events.closed.handlers):
            handler()
        self.destroyed.set()


def _make_store(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    return paths, SettingsStore(paths.settings)


def _make_bridge(
    tmp_path,
    *,
    mode="desktop",
    on_restart=None,
    restart_delay=0.02,
    mode_restart_delay=0.02,
):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(
        store,
        paths,
        mode=mode,
        on_restart=on_restart,
        restart_delay=restart_delay,
        mode_restart_delay=mode_restart_delay,
    )
    return bridge, store


# ---------------------------------------------------------------------------
# winwindow helpers
# ---------------------------------------------------------------------------
def test_desktop_frameless_style_strips_frame_and_keeps_commands():
    style = (
        winwindow.WS_CAPTION
        | winwindow.WS_THICKFRAME
        | winwindow.WS_MAXIMIZEBOX
        | winwindow.WS_SYSMENU
        | winwindow.WS_MINIMIZEBOX
    )
    result = winwindow.desktop_frameless_style(style)
    assert result & winwindow.WS_CAPTION == 0
    assert result & winwindow.WS_THICKFRAME == 0
    assert result & winwindow.WS_MAXIMIZEBOX == 0
    assert result & winwindow.WS_SYSMENU
    assert result & winwindow.WS_MINIMIZEBOX


def test_taskbar_exstyle_hides_and_restores_button():
    base = 0x00000100
    hidden = winwindow.taskbar_exstyle(base, False)
    assert hidden & winwindow.WS_EX_TOOLWINDOW
    assert hidden & winwindow.WS_EX_APPWINDOW == 0
    restored = winwindow.taskbar_exstyle(hidden | winwindow.WS_EX_APPWINDOW, True)
    assert restored & winwindow.WS_EX_TOOLWINDOW == 0
    assert restored & winwindow.WS_EX_APPWINDOW
    assert winwindow.is_topmost_exstyle(winwindow.WS_EX_TOPMOST) is True
    assert winwindow.is_topmost_exstyle(0) is False


def test_apply_desktop_window_chrome_runs_independent_steps(monkeypatch):
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(
        winwindow, "remove_frameless_frame", lambda hwnd: calls.append(("frame", hwnd)) or True
    )
    monkeypatch.setattr(
        winwindow,
        "enable_dwm_transparency",
        lambda hwnd: calls.append(("dwm", hwnd)) or True,
    )
    monkeypatch.setattr(
        winwindow,
        "set_taskbar_visible",
        lambda hwnd, visible: calls.append(("taskbar", hwnd, visible)) or True,
    )
    result = winwindow.apply_desktop_window_chrome(0x111, hide_taskbar=True)
    assert result == {"frameless": True, "transparency": True, "taskbar_hidden": True}
    assert calls == [("frame", 0x111), ("dwm", 0x111), ("taskbar", 0x111, False)]

    calls.clear()
    winwindow.apply_desktop_window_chrome(0x222, hide_taskbar=False)
    assert calls == [("frame", 0x222), ("dwm", 0x222)]


def test_enable_dwm_transparency_uses_empty_region_and_cleans_up(monkeypatch):
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "HWND_TOP", winwindow.HWND_TOP)
    monkeypatch.setattr(
        winwindow,
        "_dwm_set_window_attribute",
        lambda hwnd, attr, value: calls.append(("attr", hwnd, attr, value)) or True,
    )
    monkeypatch.setattr(
        winwindow,
        "_create_rect_region",
        lambda l, t, r, b: calls.append(("region", l, t, r, b)) or 0x99,
    )
    monkeypatch.setattr(
        winwindow,
        "_dwm_enable_blur_behind",
        lambda hwnd, region: calls.append(("blur", hwnd, region)) or True,
    )
    monkeypatch.setattr(
        winwindow, "_delete_gdi_object", lambda obj: calls.append(("delete", obj))
    )

    assert winwindow.enable_dwm_transparency(0x111) is True
    assert ("region", 0, 0, -1, -1) in calls
    assert ("blur", 0x111, 0x99) in calls
    assert ("delete", 0x99) in calls
    assert ("attr", 0x111, winwindow.DWMWA_SYSTEMBACKDROP_TYPE, winwindow.DWMSBT_NONE) in calls


def test_set_taskbar_visible_refreshes_visible_shell_button(monkeypatch):
    state = {"exstyle": 0x100, "visible": True}
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_get_window_long", lambda hwnd, idx: state["exstyle"])
    monkeypatch.setattr(
        winwindow,
        "_set_window_long",
        lambda hwnd, idx, value: state.update(exstyle=value) or value,
    )
    monkeypatch.setattr(winwindow, "_is_window_visible", lambda hwnd: state["visible"])
    monkeypatch.setattr(
        winwindow, "_show_window", lambda hwnd, cmd: calls.append(("show", cmd)) or True
    )
    monkeypatch.setattr(
        winwindow,
        "_set_window_pos",
        lambda *args: calls.append(("pos", args)) or True,
    )
    assert winwindow.set_taskbar_visible(0x111, False) is True
    assert state["exstyle"] & winwindow.WS_EX_TOOLWINDOW
    assert ("show", winwindow.SW_HIDE) in calls and ("show", winwindow.SW_SHOW) in calls
    assert calls[-1][0] == "pos"


def test_set_window_topmost_uses_win32_setwindowpos(monkeypatch):
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(
        winwindow,
        "_set_window_pos",
        lambda *args: calls.append(args) or True,
    )
    assert winwindow.set_window_topmost(0x111, True) is True
    assert calls[-1][0] == 0x111
    assert calls[-1][1] == winwindow.HWND_TOPMOST
    assert calls[-1][-1] == (
        winwindow.SWP_NOMOVE | winwindow.SWP_NOSIZE | winwindow.SWP_NOACTIVATE
    )
    assert winwindow.set_window_topmost(0x111, False) is True
    assert calls[-1][1] == winwindow.HWND_NOTOPMOST


def test_resize_window_logical_uses_dpi_scale_and_origin(monkeypatch):
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "get_window_rect", lambda hwnd: (100, 50, 1600, 950))
    monkeypatch.setattr(winwindow, "get_window_dpi", lambda hwnd: 192)
    monkeypatch.setattr(
        winwindow, "_set_window_pos", lambda *args: calls.append(args) or True
    )
    assert winwindow.resize_window_logical(0x111, 1200, 760) is True
    hwnd, after, x, y, width, height, flags = calls[-1]
    assert (hwnd, after, x, y, width, height) == (0x111, None, 100, 50, 2400, 1520)
    assert flags == winwindow.SWP_NOZORDER | winwindow.SWP_NOACTIVATE


def test_show_and_activate_restores_iconic_window(monkeypatch):
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "_is_iconic", lambda hwnd: True)
    monkeypatch.setattr(
        winwindow, "_show_window", lambda hwnd, cmd: calls.append(cmd) or True
    )
    monkeypatch.setattr(winwindow, "_set_foreground_window", lambda hwnd: True)
    assert winwindow.show_and_activate(0x111) is True
    assert calls == [winwindow.SW_RESTORE]


def test_get_logical_window_size_rounds_by_dpi(monkeypatch):
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "get_window_rect", lambda hwnd: (0, 0, 1860, 1968))
    monkeypatch.setattr(winwindow, "get_window_dpi", lambda hwnd: 288)
    assert winwindow.get_logical_window_size(0x111) == (620, 656)


def test_get_window_handle_supports_intptr_and_integer():
    assert winwindow.get_window_handle(SimpleNamespace(native=None)) is None
    win = SimpleNamespace(
        native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0xABC))
    )
    assert winwindow.get_window_handle(win) == 0xABC
    assert winwindow.get_window_handle(SimpleNamespace(native=SimpleNamespace(Handle=42))) == 42


# ---------------------------------------------------------------------------
# Bridge: topmost via Win32, restart action, classic resize
# ---------------------------------------------------------------------------
class _OnTopRejectingWindow(_FakeWindow):
    def __init__(self, hwnd=0xABC):
        self.topmost_set_calls = []
        super().__init__(hwnd=hwnd)

    @property
    def on_top(self):
        return False

    @on_top.setter
    def on_top(self, value):
        self.topmost_set_calls.append(value)
        raise AssertionError("set_topmost must not mutate WinForms TopMost")


def test_set_topmost_win32_avoids_winforms_property(monkeypatch, tmp_path):
    paths, store = _make_store(tmp_path)
    bridge = NativeApi(store, paths, mode="classic")
    window = _OnTopRejectingWindow(hwnd=0xABC)
    bridge._attach(window)
    calls = []
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(
        winwindow,
        "set_window_topmost",
        lambda hwnd, enabled: calls.append((hwnd, enabled)) or True,
    )
    monkeypatch.setattr(winwindow, "get_logical_window_size", lambda hwnd: (1440, 900))
    monkeypatch.setattr(winwindow, "is_window_topmost", lambda hwnd: True)

    result = bridge.set_topmost(True)

    assert result == {"ok": True, "on_top": True}
    assert calls == [(0xABC, True)]
    assert window.topmost_set_calls == []
    assert store.snapshot()["on_top"] is True
    assert bridge.get_window_state()["on_top"] is True


def test_set_topmost_win32_failure_raises_without_persisting(monkeypatch, tmp_path):
    paths, store = _make_store(tmp_path)
    bridge = NativeApi(store, paths, mode="classic")
    window = _FakeWindow()
    bridge._attach(window)
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "set_window_topmost", lambda hwnd, enabled: False)

    with pytest.raises(RuntimeError):
        bridge.set_topmost(True)

    assert store.snapshot()["on_top"] is False
    assert window.on_top is False


def test_window_action_restart_switches_desktop_to_classic(tmp_path):
    restarted = threading.Event()
    targets = []

    def on_restart(target=None):
        targets.append(target)
        restarted.set()
        return True

    bridge, store = _make_bridge(tmp_path, mode="desktop", on_restart=on_restart)
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)
    store.update({"window_mode": "classic"})

    result = bridge.window_action("restart")

    assert result == {"ok": True, "restarting": True, "mode": "classic"}
    assert restarted.wait(2.0)
    assert targets == ["classic"]
    assert window.resized == []


def test_window_action_restart_switches_classic_to_desktop(tmp_path):
    restarted = threading.Event()
    targets = []

    def on_restart(target=None):
        targets.append(target)
        restarted.set()
        return True

    bridge, store = _make_bridge(tmp_path, mode="classic", on_restart=on_restart)
    bridge._attach(_FakeWindow(width=1200, height=760))
    store.update({"window_mode": "desktop"})

    result = bridge.window_action("restart")

    assert result["restarting"] is True and result["mode"] == "desktop"
    assert restarted.wait(2.0)
    assert targets == ["desktop"]


def test_window_action_restart_noop_when_target_matches_current(tmp_path):
    calls = []
    bridge, store = _make_bridge(
        tmp_path,
        mode="classic",
        on_restart=lambda target=None: calls.append(target),
    )
    bridge._attach(_FakeWindow(width=1200, height=760))
    store.update({"window_mode": "classic"})

    result = bridge.window_action("restart")

    assert result == {"ok": True, "restarting": False, "mode": "classic"}
    assert not _wait_until(lambda: bool(calls), timeout=0.12)


def test_window_action_restart_without_callback_raises(tmp_path):
    bridge, store = _make_bridge(tmp_path, mode="desktop", on_restart=None)
    bridge._attach(_FakeWindow(width=620, height=656))
    store.update({"window_mode": "classic"})
    with pytest.raises(RuntimeError):
        bridge.window_action("restart")


def test_window_action_restart_cancelled_after_toggling_back(tmp_path):
    calls = []
    bridge, store = _make_bridge(
        tmp_path,
        mode="desktop",
        on_restart=lambda target=None: calls.append(target) or True,
        mode_restart_delay=0.12,
    )
    bridge._attach(_FakeWindow(width=620, height=656))
    store.update({"window_mode": "classic"})
    assert bridge.window_action("restart")["restarting"] is True
    store.update({"window_mode": "desktop"})
    assert bridge.window_action("restart")["restarting"] is False
    assert _wait_until(lambda: not bridge._restart_pending, timeout=1.0)
    assert calls == []


def test_mode_restart_target_wins_over_pending_width_restart(tmp_path):
    restarted = threading.Event()
    targets = []

    def on_restart(target=None):
        targets.append(target)
        restarted.set()
        return True

    bridge, store = _make_bridge(
        tmp_path,
        mode="desktop",
        on_restart=on_restart,
        restart_delay=0.12,
        mode_restart_delay=0.12,
    )
    bridge._attach(_FakeWindow(width=620, height=656))

    assert bridge.window_action("resize", 560, 656)["restarting"] is True
    store.update({"window_mode": "classic"})
    assert bridge.window_action("restart")["restarting"] is True

    assert restarted.wait(2.0)
    assert targets == ["classic"]
    assert store.snapshot()["note_window"]["width"] == 560


def test_explicit_quit_cancels_pending_restart(tmp_path):
    calls = []
    bridge, _store = _make_bridge(
        tmp_path,
        mode="desktop",
        on_restart=lambda target=None: calls.append(target),
        restart_delay=0.1,
    )
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)
    assert bridge.window_action("resize", 560, 656)["restarting"] is True
    bridge.window_action("quit")
    assert window.destroyed.is_set()
    assert not _wait_until(lambda: bool(calls), timeout=0.2)


def test_classic_resize_uses_win32_and_restores_maximized(monkeypatch, tmp_path):
    bridge, store = _make_bridge(tmp_path, mode="classic")
    window = _FakeWindow(width=1440, height=900)
    bridge._attach(window)
    calls = []
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: True)
    monkeypatch.setattr(
        winwindow,
        "resize_window_logical",
        lambda hwnd, w, h: calls.append((hwnd, w, h)) or True,
    )

    result = bridge.window_action("resize", 1200, 760)

    assert result == {"ok": True, "width": 1200, "height": 760}
    assert window.restore_calls == 1
    assert calls == [(0x1234, 1200, 760)]
    assert window.resized == []
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}


def test_classic_resize_falls_back_to_pywebview(monkeypatch, tmp_path):
    bridge, store = _make_bridge(tmp_path, mode="classic")
    window = _FakeWindow(width=1440, height=900)
    bridge._attach(window)
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "is_window_zoomed", lambda hwnd: False)
    monkeypatch.setattr(winwindow, "resize_window_logical", lambda hwnd, w, h: False)
    bridge.window_action("resize", 1200, 760)
    assert window.resized == [(1200, 760)]
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}


def test_get_window_state_uses_win32_without_property_reads(monkeypatch, tmp_path):
    bridge, store = _make_bridge(tmp_path, mode="classic")

    class Win:
        native = SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0x777))
        on_top = False

        @property
        def width(self):
            raise AssertionError("must not read WinForms width cross-thread")

        @property
        def height(self):
            raise AssertionError("must not read WinForms height cross-thread")

    window = Win()
    bridge._attach(window)
    monkeypatch.setattr(bridge_module, "IS_WINDOWS", True)
    monkeypatch.setattr(winwindow, "get_logical_window_size", lambda hwnd: (1232, 632))
    monkeypatch.setattr(winwindow, "is_window_topmost", lambda hwnd: True)

    state = bridge.get_window_state()

    assert state == {
        "width": 1232,
        "height": 632,
        "on_top": True,
        "fullscreen": False,
    }


# ---------------------------------------------------------------------------
# Launcher restart / mode flags / single-instance wait
# ---------------------------------------------------------------------------
def test_restart_argv_for_mode_switches_flags_only():
    raw = ["--classic", "--data-dir", "D", "--port", "5080"]
    assert launcher._restart_argv_for_mode(raw, "desktop") == [
        "--data-dir",
        "D",
        "--port",
        "5080",
        "--desktop",
    ]
    assert launcher._restart_argv_for_mode(["--desktop", "--verbose"], "classic") == [
        "--verbose",
        "--classic",
    ]
    assert launcher._restart_argv_for_mode(raw, None) == raw
    assert launcher._restart_argv_for_mode(raw, "bogus") == raw


def test_restart_spec_for_mode_switch_uses_pyc_and_target_flag(tmp_path, monkeypatch):
    entry = tmp_path / "app.pyc"
    entry.write_bytes(b"bytecode")
    monkeypatch.setattr(launcher.sys, "argv", [str(entry)])
    argv = launcher._restart_argv_for_mode(["--classic", "--data-dir", "D"], "desktop")
    spec = launcher._build_restart_spec(
        argv, executable="pythonw.exe", entry=entry, cwd=tmp_path, frozen=False
    )
    assert spec == (
        [
            "pythonw.exe",
            str(entry.resolve()),
            "--data-dir",
            "D",
            "--desktop",
        ],
        str(tmp_path),
    )


def test_restart_entry_accepts_pyw_and_run_fallback(tmp_path, monkeypatch):
    entry = tmp_path / "app.pyw"
    entry.write_text("", encoding="utf-8")
    assert launcher._restart_entry_path(entry) == entry.resolve()

    (tmp_path / "run.pyc").write_bytes(b"bytecode")
    monkeypatch.setattr(launcher, "APP_ROOT", tmp_path)
    monkeypatch.setattr(launcher, "__file__", str(tmp_path / "missing.py"))
    monkeypatch.setattr(launcher.sys, "argv", ["pythonw.exe"])
    assert launcher._restart_entry_path() == (tmp_path / "run.pyc").resolve()


def test_wait_for_single_instance_waits_for_old_process_or_window(monkeypatch):
    acquired = iter([False, False, True])
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: next(acquired))
    monkeypatch.setattr(launcher, "_activate_existing_window", lambda: False)
    assert launcher._wait_for_single_instance(timeout=0.5, interval=0.01) == (True, False)


def test_wait_for_single_instance_activates_existing_window(monkeypatch):
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.setattr(launcher, "_activate_existing_window", lambda: True)
    assert launcher._wait_for_single_instance(timeout=0.5, interval=0.01) == (False, True)


def test_wait_for_single_instance_times_out(monkeypatch):
    calls = {"acquire": 0, "activate": 0}

    def acquire():
        calls["acquire"] += 1
        return False

    def activate():
        calls["activate"] += 1
        return False

    monkeypatch.setattr(launcher, "_acquire_single_instance", acquire)
    monkeypatch.setattr(launcher, "_activate_existing_window", activate)
    assert launcher._wait_for_single_instance(timeout=0.03, interval=0.01) == (False, False)
    assert calls["acquire"] >= 2
    assert calls["activate"] >= 2


# ---------------------------------------------------------------------------
# App: desktop chrome / tray / mode-switch wiring
# ---------------------------------------------------------------------------
def test_set_desktop_native_background_sets_black_and_transparent(monkeypatch):
    system_mod = types.ModuleType("System")
    system_mod.__path__ = []
    drawing_mod = types.ModuleType("System.Drawing")

    class Color:
        Black = "BLACK"
        Transparent = "TRANSPARENT"

    drawing_mod.Color = Color
    system_mod.Drawing = drawing_mod
    monkeypatch.setitem(sys.modules, "System", system_mod)
    monkeypatch.setitem(sys.modules, "System.Drawing", drawing_mod)

    native = SimpleNamespace(
        BackColor=None,
        browser=SimpleNamespace(
            webview=SimpleNamespace(DefaultBackgroundColor=None)
        ),
    )
    launcher._set_desktop_native_background(SimpleNamespace(native=native))
    assert native.BackColor == "BLACK"
    assert native.browser.webview.DefaultBackgroundColor == "TRANSPARENT"


def test_prepare_desktop_before_show_orders_background_topmost_chrome_position(monkeypatch):
    calls = []
    fake_window = SimpleNamespace(
        native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0x1234))
    )
    monkeypatch.setattr(
        launcher, "_set_desktop_native_background", lambda w: calls.append("background")
    )
    monkeypatch.setattr(
        launcher,
        "_apply_desktop_chrome",
        lambda w, hide_taskbar=True: calls.append("chrome") or True,
    )
    monkeypatch.setattr(
        winwindow,
        "set_window_topmost",
        lambda hwnd, enabled: calls.append(("topmost", hwnd, enabled)) or True,
    )
    launcher._prepare_desktop_before_show(
        fake_window, {"on_top": True}, lambda: calls.append("position")
    )
    assert calls == [
        "background",
        ("topmost", 0x1234, True),
        "chrome",
        "position",
    ]

    calls.clear()
    launcher._prepare_desktop_before_show(
        fake_window, {"on_top": False}, lambda: calls.append("position")
    )
    assert calls == ["background", "chrome", "position"]


def test_apply_desktop_chrome_calls_winwindow(monkeypatch):
    calls = []
    fake_window = SimpleNamespace(
        native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0x2345))
    )
    monkeypatch.setattr(
        winwindow,
        "apply_desktop_window_chrome",
        lambda hwnd, hide_taskbar=True: calls.append((hwnd, hide_taskbar))
        or {"frameless": True, "transparency": True, "taskbar_hidden": True},
    )
    assert launcher._apply_desktop_chrome(fake_window, hide_taskbar=True) is True
    assert calls == [(0x2345, True)]


def test_ensure_classic_taskbar_icon(monkeypatch):
    calls = []
    fake_window = SimpleNamespace(
        native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0x3456))
    )
    monkeypatch.setattr(
        winwindow,
        "set_taskbar_visible",
        lambda hwnd, visible: calls.append((hwnd, visible)) or True,
    )
    launcher._ensure_classic_taskbar_icon(fake_window)
    assert calls == [(0x3456, True)]


def _fake_webview(fake_window, bridge_store):
    captured = {}

    def create_window(*args, **kwargs):
        captured["window"] = fake_window
        captured["bridge"] = kwargs["js_api"]
        return fake_window

    def start():
        raise AssertionError("test should provide fake_start")

    return SimpleNamespace(create_window=create_window, start=start), captured


def test_run_desktop_window_tray_lifecycle(tmp_path, monkeypatch):
    tray_instances = []

    class FakeTray:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.started_hwnd = None
            self.stopped = 0
            tray_instances.append(self)

        def start(self, hwnd):
            self.started_hwnd = hwnd
            return True

        def stop(self):
            self.stopped += 1

    monkeypatch.setattr(tray_module, "SystemTrayIcon", FakeTray)
    order = []
    monkeypatch.setattr(
        launcher,
        "_prepare_desktop_before_show",
        lambda window, settings, position: order.append("before_show") or position(),
    )
    monkeypatch.setattr(
        launcher,
        "_apply_desktop_chrome",
        lambda window, hide_taskbar=True: order.append("chrome") or True,
    )
    monkeypatch.setattr(
        launcher, "_position_window_at_right", lambda window, margin=24: True
    )
    monkeypatch.setattr(launcher, "_apply_window_icon", lambda window: None)
    monkeypatch.setattr(
        launcher, "_schedule_dpi_validation", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        launcher, "_schedule_desktop_chrome_reapply", lambda *args, **kwargs: None
    )

    fake_window = _FakeWindow(width=620, height=656)
    fake_webview, captured = _fake_webview(fake_window, None)

    def fake_start():
        fake_window.events.before_show.fire()
        fake_window.events.shown.fire()
        fake_window.events.loaded.fire()
        tray = tray_instances[0]
        assert tray.started_hwnd == 0x1234
        tray.kwargs["on_show"]()
        assert fake_window.show_calls == 1
        tray.kwargs["on_quit"]()

    fake_webview.start = fake_start
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    paths, store = _make_store(tmp_path)
    spec = (["pythonw", "app.pyc"], str(tmp_path))
    code, pending = launcher._run_desktop_window(
        None,
        store,
        paths,
        "http://127.0.0.1:5080/desktop",
        threading.Event(),
        restart_spec=spec,
    )

    assert code == 0
    assert pending is None
    assert order.count("before_show") == 1
    assert order.count("chrome") >= 2
    assert tray_instances and tray_instances[0].stopped >= 1
    assert fake_window.destroyed.is_set()


def test_run_desktop_window_tray_failure_restores_taskbar(tmp_path, monkeypatch):
    class FailingTray:
        def __init__(self, **kwargs):
            pass

        def start(self, hwnd):
            return False

        def stop(self):
            pass

    monkeypatch.setattr(tray_module, "SystemTrayIcon", FailingTray)
    taskbar_calls = []
    monkeypatch.setattr(
        winwindow,
        "set_taskbar_visible",
        lambda hwnd, visible: taskbar_calls.append((hwnd, visible)) or True,
    )
    monkeypatch.setattr(launcher, "_prepare_desktop_before_show", lambda *a: None)
    monkeypatch.setattr(launcher, "_apply_desktop_chrome", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "_position_window_at_right", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "_apply_window_icon", lambda *a: None)
    monkeypatch.setattr(launcher, "_schedule_dpi_validation", lambda *a, **k: None)
    monkeypatch.setattr(
        launcher, "_schedule_desktop_chrome_reapply", lambda *a, **k: None
    )

    fake_window = _FakeWindow(width=620, height=656)
    fake_webview, captured = _fake_webview(fake_window, None)

    def fake_start():
        fake_window.events.before_show.fire()
        fake_window.events.shown.fire()

    fake_webview.start = fake_start
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    paths, store = _make_store(tmp_path)
    code, pending = launcher._run_desktop_window(
        None, store, paths, "http://127.0.0.1:5080/desktop", threading.Event()
    )
    assert code == 0 and pending is None
    assert taskbar_calls == [(0x1234, True)]


def test_run_native_window_mode_restart_returns_target_spec(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge_module, "MODE_RESTART_DELAY_SECONDS", 0.02)
    fake_window = _FakeWindow(width=1200, height=760, hwnd=None)
    fake_webview, captured = _fake_webview(fake_window, None)
    builder_targets = []

    def fake_start():
        bridge = captured["bridge"]
        result = bridge.window_action("restart")
        assert result["restarting"] is True
        assert fake_window.destroyed.wait(2.0)

    fake_webview.start = fake_start
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(launcher, "_ensure_classic_taskbar_icon", lambda w: None)
    monkeypatch.setattr(launcher, "_apply_window_icon", lambda w: None)
    monkeypatch.setattr(launcher, "_schedule_dpi_validation", lambda *a, **k: None)

    paths, store = _make_store(tmp_path)
    store.update({"window_mode": "desktop"})
    spec = (["pythonw", "app.pyc", "--desktop"], str(tmp_path))

    def builder(target):
        builder_targets.append(target)
        return spec

    code, pending = launcher._run_native_window(
        None,
        store,
        paths,
        "http://127.0.0.1:5080/",
        threading.Event(),
        restart_spec_builder=builder,
    )
    assert code == 0
    assert pending == spec
    assert builder_targets == ["desktop"]
    assert store.snapshot()["window_mode"] == "desktop"


def test_run_desktop_window_mode_restart_uses_target_builder(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge_module, "MODE_RESTART_DELAY_SECONDS", 0.02)
    fake_window = _FakeWindow(width=620, height=656)
    fake_webview, captured = _fake_webview(fake_window, None)
    builder_targets = []
    spec = (["pythonw", "app.pyc", "--classic"], str(tmp_path))

    class FakeTray:
        def __init__(self, **kwargs):
            self.stopped = 0

        def start(self, hwnd):
            return True

        def stop(self):
            self.stopped += 1

    monkeypatch.setattr(tray_module, "SystemTrayIcon", FakeTray)
    monkeypatch.setattr(launcher, "_prepare_desktop_before_show", lambda *a: None)
    monkeypatch.setattr(launcher, "_apply_desktop_chrome", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "_position_window_at_right", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "_apply_window_icon", lambda *a: None)
    monkeypatch.setattr(launcher, "_schedule_dpi_validation", lambda *a, **k: None)
    monkeypatch.setattr(
        launcher, "_schedule_desktop_chrome_reapply", lambda *a, **k: None
    )

    def fake_start():
        fake_window.events.before_show.fire()
        fake_window.events.shown.fire()
        store.update({"window_mode": "classic"})
        result = captured["bridge"].window_action("restart")
        assert result["restarting"] is True
        assert fake_window.destroyed.wait(2.0)

    fake_webview.start = fake_start
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    paths, store = _make_store(tmp_path)

    def builder(target):
        builder_targets.append(target)
        return spec

    code, pending = launcher._run_desktop_window(
        None,
        store,
        paths,
        "http://127.0.0.1:5080/desktop",
        threading.Event(),
        restart_spec_builder=builder,
    )
    assert code == 0
    assert pending == spec
    assert builder_targets == ["classic"]


def test_activate_existing_window_uses_full_hwnd_prototypes(monkeypatch):
    calls = []
    large_hwnd = 0x1_0000_1234

    class FakeFn:
        def __init__(self, fn):
            self.fn = fn
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            calls.append(args)
            return self.fn(*args)

    find = FakeFn(lambda cls, title: large_hwnd)
    iconic = FakeFn(lambda hwnd: False)
    show = FakeFn(lambda hwnd, cmd: True)
    foreground = FakeFn(lambda hwnd: True)
    user32 = SimpleNamespace(
        FindWindowW=find,
        IsIconic=iconic,
        ShowWindow=show,
        SetForegroundWindow=foreground,
    )
    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(user32=user32), c_int=ctypes.c_int
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)

    assert launcher._activate_existing_window() is True
    assert show.argtypes is not None
    assert foreground.argtypes is not None
    assert any(args == (large_hwnd, 5) for args in calls)


# ---------------------------------------------------------------------------
# Tray module logic
# ---------------------------------------------------------------------------
def test_tray_non_windows_start_is_noop(monkeypatch):
    monkeypatch.setattr(tray_module, "IS_WINDOWS", False)
    tray = tray_module.SystemTrayIcon(on_show=lambda: None, on_quit=lambda: None)
    assert tray.start(1234) is False
    tray.stop()
    assert tray.available is False


def test_tray_message_dispatch(monkeypatch):
    calls = []
    tray = tray_module.SystemTrayIcon(
        on_show=lambda: calls.append("show"), on_quit=lambda: calls.append("quit")
    )
    tray._wm_taskbar_created = 0x4321
    monkeypatch.setattr(tray, "_add_icon", lambda: calls.append("add") or True)
    monkeypatch.setattr(tray, "_remove_icon", lambda: calls.append("remove"))
    monkeypatch.setattr(tray, "_destroy_hidden_window", lambda: calls.append("destroy"))
    monkeypatch.setattr(tray, "_show_menu", lambda: calls.append("menu"))
    monkeypatch.setattr(tray_module, "_post_quit_message", lambda code: calls.append(("quit_msg", code)))

    assert tray._handle_message(tray_module.WM_TRAYICON, 1, tray_module.WM_LBUTTONUP) == (True, 0)
    assert tray._handle_message(tray_module.WM_TRAYICON, 1, tray_module.WM_LBUTTONDBLCLK) == (True, 0)
    assert tray._handle_message(tray_module.WM_TRAYICON, 1, tray_module.WM_RBUTTONUP) == (True, 0)
    assert tray._handle_message(0x4321, 0, 0) == (True, 0)
    assert tray._handle_message(tray_module.WM_CLOSE, 0, 0) == (True, 0)
    assert tray._handle_message(tray_module.WM_DESTROY, 0, 0) == (True, 0)
    assert tray._handle_message(0x1234, 0, 0) == (False, 0)
    assert calls == ["show", "show", "menu", "add", "remove", "destroy", ("quit_msg", 0)]


def test_tray_menu_commands(monkeypatch):
    calls = []
    tray = tray_module.SystemTrayIcon(
        on_show=lambda: calls.append("show"), on_quit=lambda: calls.append("quit")
    )
    tray._hidden_hwnd = 0x55
    menu_items = []
    track_calls = []
    monkeypatch.setattr(tray_module, "_create_popup_menu", lambda: 0x66)
    monkeypatch.setattr(
        tray_module,
        "_append_menu_item",
        lambda menu, flags, item_id, text: menu_items.append((menu, item_id, text)) or True,
    )
    monkeypatch.setattr(tray_module, "_set_foreground_window", lambda hwnd: True)
    monkeypatch.setattr(tray_module, "_get_cursor_pos", lambda: (10, 20))
    monkeypatch.setattr(
        tray_module,
        "_post_message",
        lambda hwnd, msg, wp=0, lp=0: True,
    )
    monkeypatch.setattr(tray_module, "_destroy_menu", lambda menu: None)
    monkeypatch.setattr(
        tray_module,
        "_track_popup_menu",
        lambda menu, flags, x, y, owner: track_calls.append((menu, flags, x, y, owner))
        or tray_module.ID_QUIT,
    )

    tray._show_menu()
    assert row_texts(menu_items) == ["显示便签", "退出"]
    assert track_calls[0][1] == tray_module.TPM_RETURNCMD | tray_module.TPM_RIGHTBUTTON
    assert track_calls[0][2:] == (10, 20, 0x55)
    assert calls == ["quit"]

    monkeypatch.setattr(
        tray_module,
        "_track_popup_menu",
        lambda *args: tray_module.ID_SHOW,
    )
    tray._show_menu()
    assert calls == ["quit", "show"]


def row_texts(items):
    return [item[2] for item in items]


def test_tray_icon_add_remove_and_taskbar_created(monkeypatch):
    monkeypatch.setattr(tray_module, "IS_WINDOWS", True)
    events = []
    monkeypatch.setattr(
        tray_module,
        "_shell_notify_icon",
        lambda action, nid: events.append((action, nid)) or True,
    )
    tray = tray_module.SystemTrayIcon(on_show=lambda: None, on_quit=lambda: None, tooltip="班级作业板")
    tray._hidden_hwnd = 0x55
    tray._icon = 0x77
    assert tray._add_icon() is True
    action, nid = events[-1]
    assert action == tray_module.NIM_ADD
    assert nid.cbSize == 976 if sys.platform == "win32" else nid.cbSize > 0
    assert nid.hWnd == 0x55
    assert nid.uID == tray_module.TRAY_UID
    assert nid.uFlags == (
        tray_module.NIF_MESSAGE | tray_module.NIF_ICON | tray_module.NIF_TIP
    )
    assert nid.uCallbackMessage == tray_module.WM_TRAYICON
    assert nid.hIcon == 0x77
    assert nid.szTip == "班级作业板"

    tray._remove_icon()
    action, nid = events[-1]
    assert action == tray_module.NIM_DELETE
    count = len(events)
    tray._remove_icon()
    assert len(events) == count


def test_tray_load_icon_prefers_app_icon_and_falls_back(tmp_path, monkeypatch):
    icon = tmp_path / "app.ico"
    icon.write_bytes(b"ico")
    calls = []
    monkeypatch.setattr(winwindow, "IS_WINDOWS", True)
    monkeypatch.setattr(tray_module, "_get_system_metrics", lambda index: 16)
    monkeypatch.setattr(
        tray_module,
        "_load_image_from_file",
        lambda path, w, h: calls.append(("file", path, w, h)) or 0xAA,
    )
    tray = tray_module.SystemTrayIcon(
        on_show=lambda: None, on_quit=lambda: None, icon_path=icon
    )
    assert tray._load_icon() == (0xAA, True)
    assert calls and calls[0][0] == "file"

    monkeypatch.setattr(tray_module, "_load_image_from_file", lambda *args: 0)
    monkeypatch.setattr(tray_module, "_load_stock_icon", lambda icon_id=0: 0xBB)
    assert tray._load_icon() == (0xBB, False)


def test_tray_thread_start_stop_cleans_up(monkeypatch):
    monkeypatch.setattr(tray_module, "IS_WINDOWS", True)
    events = []
    msg_ready = threading.Event()
    monkeypatch.setattr(tray_module, "_register_window_message", lambda name: 0x4321)
    monkeypatch.setattr(tray_module, "_get_module_handle", lambda: 0x111)
    monkeypatch.setattr(tray_module, "_register_class", lambda wc: 1)
    monkeypatch.setattr(
        tray_module,
        "_create_window_ex",
        lambda *args: events.append("create_window") or 0x999,
    )
    monkeypatch.setattr(tray_module, "_get_system_metrics", lambda index: 16)
    monkeypatch.setattr(tray_module, "_load_image_from_file", lambda *args: 0x777)
    monkeypatch.setattr(tray_module, "_load_stock_icon", lambda icon_id=0: 0)
    monkeypatch.setattr(
        tray_module,
        "_shell_notify_icon",
        lambda action, nid: events.append(("notify", action)) or True,
    )
    monkeypatch.setattr(
        tray_module,
        "_post_message",
        lambda hwnd, msg, wp=0, lp=0: (msg == tray_module.WM_CLOSE and msg_ready.set()) or True,
    )
    monkeypatch.setattr(
        tray_module,
        "_get_message",
        lambda msg: 0 if msg_ready.wait(1.0) else 0,
    )
    monkeypatch.setattr(tray_module, "_translate_message", lambda msg: None)
    monkeypatch.setattr(tray_module, "_dispatch_message", lambda msg: None)
    monkeypatch.setattr(
        tray_module, "_destroy_window", lambda hwnd: events.append("destroy_window")
    )
    monkeypatch.setattr(
        tray_module, "_unregister_class", lambda name, instance: events.append("unregister")
    )
    monkeypatch.setattr(tray_module, "_destroy_icon", lambda icon: events.append("destroy_icon"))

    tray = tray_module.SystemTrayIcon(
        on_show=lambda: None, on_quit=lambda: None, icon_path="missing.ico"
    )
    tray._icon_path = None
    # Use the fake file loader via an existing icon path check disabled:
    tray._load_icon = lambda: (0x777, True)
    assert tray.start(0x1234) is True
    assert tray.available is True
    tray.stop(timeout=2.0)
    assert tray.available is False
    assert ("notify", tray_module.NIM_ADD) in events
    assert ("notify", tray_module.NIM_DELETE) in events
    assert "destroy_window" in events
    assert "destroy_icon" in events
    assert "unregister" in events

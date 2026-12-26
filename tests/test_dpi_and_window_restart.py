# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for PerMonitorV2 DPI handling and transparent-window width switching.

The Windows GUI code cannot run in the Linux test environment, so these tests
exercise the decision logic, ctypes fallback ordering, geometry conversion and
the bridge/launcher restart hand-off with fakes.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import app as launcher
from homework_board.bridge import NativeApi
from homework_board.config import SettingsStore
from homework_board.paths import resolve_data_dir


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


class _FakeWindowsCall:
    def __init__(self, fn):
        self.fn = fn
        self.argtypes = None
        self.restype = None
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.fn(*args)


def _fake_ctypes_module(user32, shcore=None):
    def win_dll(name):
        if name == "shcore" and shcore is not None:
            return shcore
        raise OSError(name)

    return SimpleNamespace(
        c_void_p=ctypes.c_void_p,
        c_int=ctypes.c_int,
        c_uint=ctypes.c_uint,
        c_long=ctypes.c_long,
        byref=ctypes.byref,
        POINTER=ctypes.POINTER,
        Structure=ctypes.Structure,
        sizeof=ctypes.sizeof,
        windll=SimpleNamespace(user32=user32),
        WinDLL=win_dll,
    )


@pytest.fixture
def windows_dpi(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_dpi_awareness_done", False)
    monkeypatch.setattr(launcher, "_dpi_awareness_mode", "")
    return launcher


class _FakeWindow:
    def __init__(self, width: int = 620, height: int = 656):
        self._width = width
        self._height = height
        self.on_top = False
        self.fullscreen = False
        self.resized: list[tuple[int, int]] = []
        self.fix_point = None
        self.destroyed = False
        self.destroyed_event = threading.Event()

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    def resize(self, width, height, fix_point=None):
        self._width, self._height = width, height
        self.resized.append((width, height))
        self.fix_point = fix_point

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen

    def destroy(self):
        self.destroyed = True
        self.destroyed_event.set()

    def minimize(self):
        pass

    def maximize(self):
        pass

    def restore(self):
        pass


# ---------------------------------------------------------------------------
# DPI awareness selection / fallback chain
# ---------------------------------------------------------------------------
def test_set_per_monitor_v2_passes_negative_four_context(monkeypatch):
    setter = _FakeWindowsCall(lambda context: 1)
    user32 = SimpleNamespace(SetProcessDpiAwarenessContext=setter)
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", _fake_ctypes_module(user32))

    assert launcher._set_per_monitor_v2_awareness() is True
    assert len(setter.calls) == 1
    context = setter.calls[0][0]
    assert (context.value & 0xFFFFFFFF) == 0xFFFFFFFC


def test_query_dpi_awareness_detects_per_monitor_v2_context(monkeypatch):
    get_ctx = _FakeWindowsCall(lambda: 0x1234)
    get_awareness = _FakeWindowsCall(lambda context: 2)
    are_equal = _FakeWindowsCall(
        lambda context, raw: (raw.value & 0xFFFFFFFF) == 0xFFFFFFFC
    )
    user32 = SimpleNamespace(
        GetThreadDpiAwarenessContext=get_ctx,
        GetAwarenessFromDpiAwarenessContext=get_awareness,
        AreDpiAwarenessContextsEqual=are_equal,
    )
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "ctypes", _fake_ctypes_module(user32))

    assert launcher._query_dpi_awareness() == "per-monitor-v2"
    assert len(are_equal.calls) == 1


def test_enable_dpi_awareness_prefers_per_monitor_v2(windows_dpi, monkeypatch, caplog):
    queries = iter(["unaware", "per-monitor-v2"])
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: next(queries))
    calls: list[str] = []
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v2_awareness", lambda: calls.append("pmv2") or True
    )
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v1_awareness", lambda: calls.append("pmv1") or False
    )
    monkeypatch.setattr(
        launcher, "_set_system_dpi_awareness", lambda: calls.append("system") or False
    )
    with caplog.at_level(logging.INFO, logger="homework_board.launcher"):
        assert launcher._enable_dpi_awareness() == "per-monitor-v2"
        # Idempotent: a second call must not touch the Win32 APIs again.
        assert launcher._enable_dpi_awareness() == "per-monitor-v2"
    assert calls == ["pmv2"]
    assert "PerMonitorV2" in caplog.text


def test_enable_dpi_awareness_falls_back_to_per_monitor_v1(
    windows_dpi, monkeypatch, caplog
):
    queries = iter(["unaware", "per-monitor"])
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: next(queries))
    calls: list[str] = []
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v2_awareness", lambda: calls.append("pmv2") or False
    )
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v1_awareness", lambda: calls.append("pmv1") or True
    )
    monkeypatch.setattr(
        launcher, "_set_system_dpi_awareness", lambda: calls.append("system") or False
    )
    with caplog.at_level(logging.WARNING, logger="homework_board.launcher"):
        assert launcher._enable_dpi_awareness() == "per-monitor"
    assert calls == ["pmv2", "pmv1"]
    assert "Per-Monitor" in caplog.text


def test_enable_dpi_awareness_falls_back_to_system(windows_dpi, monkeypatch, caplog):
    queries = iter(["unaware", "system"])
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: next(queries))
    calls: list[str] = []
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v2_awareness", lambda: calls.append("pmv2") or False
    )
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v1_awareness", lambda: calls.append("pmv1") or False
    )
    monkeypatch.setattr(
        launcher, "_set_system_dpi_awareness", lambda: calls.append("system") or True
    )
    with caplog.at_level(logging.WARNING, logger="homework_board.launcher"):
        assert launcher._enable_dpi_awareness() == "system"
    assert calls == ["pmv2", "pmv1", "system"]
    assert "系统级" in caplog.text


def test_enable_dpi_awareness_respects_appcompat_system_lock(
    windows_dpi, monkeypatch, caplog
):
    # If an AppCompat shim already fixed the process to system awareness, the
    # PerMonitorV2 call fails and the older fallbacks must not downgrade it.
    queries = iter(["system", "system"])
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: next(queries))
    calls: list[str] = []
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v2_awareness", lambda: calls.append("pmv2") or False
    )
    monkeypatch.setattr(
        launcher, "_set_per_monitor_v1_awareness", lambda: calls.append("pmv1") or True
    )
    monkeypatch.setattr(
        launcher, "_set_system_dpi_awareness", lambda: calls.append("system") or True
    )
    with caplog.at_level(logging.WARNING, logger="homework_board.launcher"):
        assert launcher._enable_dpi_awareness() == "system"
    assert calls == ["pmv2"]
    assert "系统级" in caplog.text


def test_enable_dpi_awareness_reports_unaware_when_everything_fails(
    windows_dpi, monkeypatch, caplog
):
    queries = iter(["unaware", "unaware"])
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: next(queries))
    monkeypatch.setattr(launcher, "_set_per_monitor_v2_awareness", lambda: False)
    monkeypatch.setattr(launcher, "_set_per_monitor_v1_awareness", lambda: False)
    monkeypatch.setattr(launcher, "_set_system_dpi_awareness", lambda: False)
    with caplog.at_level(logging.WARNING, logger="homework_board.launcher"):
        assert launcher._enable_dpi_awareness() == "unaware"
    assert "未感知" in caplog.text


def test_enable_dpi_awareness_is_noop_off_windows(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", False)
    monkeypatch.setattr(launcher, "_dpi_awareness_done", False)
    monkeypatch.setattr(launcher, "_dpi_awareness_mode", "")
    assert launcher._enable_dpi_awareness() == "non-windows"


# ---------------------------------------------------------------------------
# Logical window sizing under PerMonitorV2
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("metrics", "expected_note", "expected_wide", "expected_classic"),
    [
        ((3840, 2040, 288), (620, 656), (640, 656), (1232, 632)),
        ((1920, 1040, 96), (620, 1016), (960, 1016), (1440, 900)),
        ((2560, 1400, 192), (620, 676), (640, 676), (1232, 652)),
    ],
)
def test_fit_window_size_uses_primary_monitor_metrics(
    monkeypatch, metrics, expected_note, expected_wide, expected_classic
):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_enable_dpi_awareness", lambda: "per-monitor-v2")
    monkeypatch.setattr(launcher, "_primary_monitor_metrics", lambda: metrics)
    assert launcher._fit_window_size(
        620,
        740,
        launcher.MIN_NOTE_WINDOW_WIDTH,
        launcher.MIN_NOTE_WINDOW_HEIGHT,
        note=True,
    ) == expected_note
    assert launcher._fit_window_size(
        1600,
        900,
        launcher.MIN_NOTE_WINDOW_WIDTH,
        launcher.MIN_NOTE_WINDOW_HEIGHT,
        note=True,
    ) == expected_wide
    assert launcher._fit_window_size(1440, 900) == expected_classic


def test_fit_window_size_fallback_uses_physical_work_area(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_enable_dpi_awareness", lambda: "system")
    monkeypatch.setattr(launcher, "_primary_monitor_metrics", lambda: None)
    monkeypatch.setattr(launcher, "_fallback_work_area_physical", lambda: (3840, 2040))
    monkeypatch.setattr(launcher, "_system_dpi_scale", lambda: 3.0)
    assert launcher._fit_window_size(
        620,
        740,
        launcher.MIN_NOTE_WINDOW_WIDTH,
        launcher.MIN_NOTE_WINDOW_HEIGHT,
        note=True,
    ) == (620, 656)


def test_right_edge_position_scales_logical_margin():
    # 3840x2160 at 300%: 24 logical px margin = 72 physical px; note width
    # 620 logical (1860 physical), work area 3840x2040 (120px taskbar).
    assert launcher._right_edge_xy((0, 0, 3840, 2040), 1860, 3.0) == (1908, 72)
    # 1080p at 100%: width 620, margin 24.
    assert launcher._right_edge_xy((0, 0, 1920, 1040), 620, 1.0) == (1276, 24)
    # Work area on a secondary monitor keeps its virtual-desktop origin.
    assert launcher._right_edge_xy((3840, 0, 5760, 1040), 620, 1.0) == (5116, 24)


# ---------------------------------------------------------------------------
# Post-creation DPI diagnostics
# ---------------------------------------------------------------------------
def test_diagnose_dpi_accepts_correct_per_monitor_v2_metrics():
    issues, details = launcher._diagnose_dpi(
        process_mode="per-monitor-v2",
        window_dpi=288,
        outer_size=(1860, 1968),
        client_size=(1860, 1968),
        expected_logical=(620, 656),
        js={
            "dpr": 3,
            "innerWidth": 620,
            "innerHeight": 656,
            "availWidth": 1280,
            "availHeight": 680,
        },
        frameless=True,
    )
    assert issues == []
    assert details["physical_matches"] is True
    assert details["dpr_matches"] is True


def test_diagnose_dpi_flags_system_awareness_and_dpr_mismatch():
    issues, details = launcher._diagnose_dpi(
        process_mode="system",
        window_dpi=288,
        outer_size=(1860, 1968),
        client_size=(1860, 1968),
        expected_logical=(620, 656),
        js={"dpr": 1, "innerWidth": 1860, "innerHeight": 1968},
        frameless=True,
    )
    assert any("非 PerMonitorV2" in issue for issue in issues)
    assert any("devicePixelRatio" in issue for issue in issues)
    assert any("视口宽度" in issue for issue in issues)
    assert details["dpr_mismatch"] is True
    assert details["physical_matches"] is True


def test_diagnose_dpi_flags_unscaled_window():
    issues, details = launcher._diagnose_dpi(
        process_mode="per-monitor-v2",
        window_dpi=288,
        outer_size=(620, 656),
        client_size=(620, 656),
        expected_logical=(620, 656),
        js={"dpr": 1, "innerWidth": 620, "innerHeight": 656},
        frameless=True,
    )
    assert any("物理尺寸" in issue for issue in issues)
    assert details["physical_matches"] is False
    assert details["dpr_mismatch"] is True


def test_diagnose_dpi_does_not_treat_higher_dpr_as_blur():
    issues, details = launcher._diagnose_dpi(
        process_mode="per-monitor-v2",
        window_dpi=288,
        outer_size=(1860, 1968),
        client_size=(1860, 1968),
        expected_logical=(620, 656),
        js={"dpr": 3.75, "innerWidth": 496, "innerHeight": 524},
        frameless=True,
    )
    assert details["dpr_underscaled"] is False
    assert any("高于窗口缩放" in issue for issue in issues)


def test_validate_window_dpi_repairs_dpr_mismatch_only_when_size_matches(monkeypatch):
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_query_dpi_awareness", lambda: "per-monitor-v2")
    repaired: list[float] = []
    monkeypatch.setattr(
        launcher,
        "_repair_webview_rasterization_scale",
        lambda window, scale: repaired.append(scale) or True,
    )

    class FakeWindow:
        def __init__(self, dpr, inner_width):
            self.dpr = dpr
            self.inner_width = inner_width

        def evaluate_js(self, script):
            return {
                "dpr": self.dpr,
                "innerWidth": self.inner_width,
                "innerHeight": 1968,
                "availWidth": 1280,
                "availHeight": 680,
            }

    monkeypatch.setattr(
        launcher,
        "_window_dpi_metrics",
        lambda window: {
            "window_dpi": 288,
            "outer_size": (1860, 1968),
            "client_size": (1860, 1968),
        },
    )
    report = launcher._validate_window_dpi(
        FakeWindow(1, 1860), 620, 656, frameless=True, label="test"
    )
    assert report["dpr_mismatch"] is True
    assert repaired == [3.0]
    assert report["repaired"] is True

    # A correct DPR must not touch WebView2 internals.
    report_ok = launcher._validate_window_dpi(
        FakeWindow(3, 620), 620, 656, frameless=True, label="test"
    )
    assert report_ok["issues"] == []
    assert repaired == [3.0]

    # If the window itself is not scaled, changing RasterizationScale alone
    # cannot be trusted; log the mismatch and leave WebView2 alone.
    monkeypatch.setattr(
        launcher,
        "_window_dpi_metrics",
        lambda window: {
            "window_dpi": 288,
            "outer_size": (620, 656),
            "client_size": (620, 656),
        },
    )
    report_bad_size = launcher._validate_window_dpi(
        FakeWindow(1, 620), 620, 656, frameless=True, label="test"
    )
    assert report_bad_size["physical_matches"] is False
    assert "repaired" not in report_bad_size
    assert repaired == [3.0]


# ---------------------------------------------------------------------------
# Transparent note width switching -> bridge restart hand-off
# ---------------------------------------------------------------------------
def _make_bridge(tmp_path, *, mode="desktop", on_restart=None, restart_delay=0.02):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(
        store,
        paths,
        mode=mode,
        on_restart=on_restart,
        restart_delay=restart_delay,
    )
    return bridge, store


def test_desktop_width_change_requests_restart_instead_of_resizing(tmp_path):
    restarted = threading.Event()
    calls: list[int] = []

    def on_restart(target=None):
        calls.append(target)
        restarted.set()

    bridge, store = _make_bridge(tmp_path, on_restart=on_restart)
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)

    result = bridge.window_action("resize", 560, 656)

    assert result == {
        "ok": True,
        "width": 560,
        "height": 656,
        "restarting": True,
    }
    assert window.resized == []
    assert store.snapshot()["note_window"]["width"] == 560
    assert restarted.wait(2.0)
    assert calls == [None]


def test_desktop_same_width_does_not_restart(tmp_path):
    calls: list[int] = []
    bridge, store = _make_bridge(
        tmp_path, on_restart=lambda target=None: calls.append(1), restart_delay=0.03
    )
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)

    result = bridge.window_action("resize", 620, 656)

    assert result["restarting"] is False
    assert window.resized == []
    assert store.snapshot()["note_window"]["width"] == 620
    assert not _wait_until(lambda: bool(calls), timeout=0.15)


def test_desktop_rapid_width_clicks_schedule_one_restart(tmp_path):
    restarted = threading.Event()
    calls: list[int] = []

    def on_restart(target=None):
        calls.append(target)
        restarted.set()

    bridge, store = _make_bridge(tmp_path, on_restart=on_restart, restart_delay=0.08)
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)

    assert bridge.window_action("resize", 560, 656)["restarting"] is True
    assert bridge.window_action("resize", 640, 656)["restarting"] is True

    assert restarted.wait(2.0)
    assert calls == [None]
    assert store.snapshot()["note_window"]["width"] == 640


def test_desktop_restart_callback_failure_can_be_retried(tmp_path):
    calls: list[int] = []
    second_attempt = threading.Event()

    def on_restart(target=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("window already closing")
        second_attempt.set()

    bridge, _store = _make_bridge(tmp_path, on_restart=on_restart, restart_delay=0.01)
    bridge._attach(_FakeWindow(width=620, height=656))

    bridge.window_action("resize", 560, 656)
    assert _wait_until(lambda: len(calls) == 1 and not bridge._restart_pending)
    bridge.window_action("resize", 600, 656)
    assert second_attempt.wait(2.0)
    assert calls == [1, 1]


def test_classic_resize_still_uses_native_resize(tmp_path):
    calls: list[int] = []
    bridge, store = _make_bridge(
        tmp_path, mode="classic", on_restart=lambda target=None: calls.append(1)
    )
    window = _FakeWindow(width=1200, height=760)
    bridge._attach(window)

    result = bridge.window_action("resize", 1200, 760)

    assert result["ok"] is True
    assert "restarting" not in result
    assert window.resized == [(1200, 760)]
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}
    assert calls == []


def test_desktop_without_restart_callback_keeps_direct_resize(tmp_path):
    bridge, store = _make_bridge(tmp_path, on_restart=None)
    window = _FakeWindow(width=620, height=656)
    bridge._attach(window)

    bridge.window_action("resize", 560, 656)

    assert window.resized == [(560, 656)]
    assert window.fix_point is not None
    assert store.snapshot()["note_window"]["width"] == 560


# ---------------------------------------------------------------------------
# Launcher restart plumbing
# ---------------------------------------------------------------------------
def test_build_restart_spec_uses_pyc_entry_and_preserves_args(tmp_path):
    entry = tmp_path / "app.pyc"
    entry.write_bytes(b"bytecode")
    data_dir = tmp_path / "data"
    spec = launcher._build_restart_spec(
        ["--classic", "--data-dir", str(data_dir)],
        executable="/opt/runtime/pythonw.exe",
        entry=entry,
        cwd=tmp_path,
        frozen=False,
    )
    assert spec == (
        [
            "/opt/runtime/pythonw.exe",
            str(entry.resolve()),
            "--classic",
            "--data-dir",
            str(data_dir),
        ],
        str(tmp_path),
    )


def test_build_restart_spec_supports_frozen_app():
    spec = launcher._build_restart_spec(
        ["--desktop"],
        executable=r"C:\Apps\Board\班级作业板.exe",
        cwd=r"C:\Apps\Board",
        frozen=True,
    )
    assert spec == ([r"C:\Apps\Board\班级作业板.exe", "--desktop"], r"C:\Apps\Board")


def test_build_restart_spec_returns_none_when_entry_missing(monkeypatch):
    monkeypatch.setattr(launcher, "_restart_entry_path", lambda entry=None: None)
    assert (
        launcher._build_restart_spec(
            ["--desktop"], executable="pythonw", cwd=".", frozen=False
        )
        is None
    )


def test_restart_entry_prefers_argv0_pyc(tmp_path, monkeypatch):
    entry = tmp_path / "app.pyc"
    entry.write_bytes(b"bytecode")
    monkeypatch.setattr(launcher.sys, "argv", [str(entry), "--desktop"])
    assert launcher._restart_entry_path() == entry.resolve()


def test_restart_after_exit_releases_mutex_before_spawning(monkeypatch):
    order: list[str] = []
    monkeypatch.setattr(
        launcher, "_release_single_instance", lambda: order.append("release")
    )
    monkeypatch.setattr(
        launcher, "_spawn_restart", lambda spec: order.append("spawn") or True
    )
    assert launcher._restart_after_exit((["python", "app.py"], "/tmp")) is True
    assert order == ["release", "spawn"]


def test_spawn_restart_detaches_stdio_and_marks_restart(monkeypatch):
    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return object()

    fake_subprocess = SimpleNamespace(
        Popen=fake_popen,
        DEVNULL=-3,
        CREATE_NO_WINDOW=0x08000000,
    )
    monkeypatch.setattr(launcher, "subprocess", fake_subprocess)
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    assert launcher._spawn_restart((["pythonw", "app.pyc"], r"C:\Board")) is True
    assert captured["command"] == ["pythonw", "app.pyc"]
    kwargs = captured["kwargs"]
    assert kwargs["cwd"] == r"C:\Board"
    assert kwargs["stdin"] == -3 and kwargs["stdout"] == -3 and kwargs["stderr"] == -3
    assert kwargs["close_fds"] is True
    assert kwargs["creationflags"] == 0x08000000
    assert kwargs["env"][launcher._RESTART_ENV_FLAG] == "1"


def test_spawn_restart_reports_failure_instead_of_raising(monkeypatch):
    def failing_popen(command, **kwargs):
        raise OSError("no runtime")

    monkeypatch.setattr(
        launcher, "subprocess", SimpleNamespace(Popen=failing_popen, DEVNULL=-3)
    )
    assert launcher._spawn_restart((["pythonw", "app.pyc"], "/tmp")) is False


def test_release_single_instance_closes_handle_once(monkeypatch):
    closed: list[tuple] = []

    class FakeKernel32:
        class CloseHandle:
            argtypes = None
            restype = None

            def __call__(self, handle):
                closed.append((handle,))
                return 1

    fake_ctypes = SimpleNamespace(
        windll=SimpleNamespace(kernel32=SimpleNamespace(CloseHandle=FakeKernel32.CloseHandle()))
    )
    monkeypatch.setattr(launcher, "ctypes", fake_ctypes)
    monkeypatch.setattr(launcher, "IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "_mutex_handle", 4242)

    launcher._release_single_instance()
    launcher._release_single_instance()

    assert closed == [(4242,)]
    assert launcher._mutex_handle is None


def test_run_desktop_window_wires_restart_callback(tmp_path, monkeypatch):
    """A desktop width change must close the window and report restart=True."""
    import homework_board.bridge as bridge_module

    monkeypatch.setattr(bridge_module, "RESTART_DELAY_SECONDS", 0.02)
    events: dict[str, object] = {}

    class FakeEvent:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

    class FakeWindow:
        def __init__(self):
            self.events = SimpleNamespace(
                before_show=FakeEvent(),
                shown=FakeEvent(),
                loaded=FakeEvent(),
                closing=FakeEvent(),
                closed=FakeEvent(),
            )
            self.destroyed = threading.Event()
            self._width = 620
            self._height = 656
            self.on_top = False

        @property
        def width(self):
            return self._width

        @property
        def height(self):
            return self._height

        def destroy(self):
            self.destroyed.set()

        def resize(self, *args, **kwargs):  # pragma: no cover - must not be used
            raise AssertionError("desktop width switch must not resize in place")

    fake_window = FakeWindow()

    def fake_create_window(*args, **kwargs):
        events["bridge"] = kwargs["js_api"]
        return fake_window

    def fake_start():
        bridge = events["bridge"]
        result = bridge.window_action("resize", 560, 656)
        assert result["restarting"] is True
        assert fake_window.destroyed.wait(2.0)

    fake_webview = SimpleNamespace(create_window=fake_create_window, start=fake_start)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    spec = (["pythonw", "app.pyc"], str(tmp_path))
    code, pending_spec = launcher._run_desktop_window(
        None, store, paths, "http://127.0.0.1:5080/desktop", threading.Event(), restart_spec=spec
    )

    assert code == 0
    assert pending_spec == spec
    assert store.snapshot()["note_window"]["width"] == 560

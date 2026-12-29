# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
from __future__ import annotations

import json
import socket

import pytest

from homework_board.bridge import NativeApi
from homework_board.config import SettingsStore
from homework_board.network import (
    build_upload_url,
    choose_port,
    is_usable_ipv4,
    network_info,
)
from homework_board.paths import resolve_data_dir


class FakeWindow:
    def __init__(self, width=1440, height=900):
        self._width = width
        self._height = height
        self.on_top = False
        self.fullscreen = False
        self.resized = []
        self.destroyed = False
        self.minimized = False

    @property
    def width(self):
        return self._width

    @property
    def height(self):
        return self._height

    def resize(self, width, height, fix_point=None):
        self._width, self._height = width, height
        self.resized.append((width, height))
        self.fix_point = fix_point

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen

    def destroy(self):
        self.destroyed = True

    def minimize(self):
        self.minimized = True

    def maximize(self):
        pass

    def restore(self):
        pass


def test_js_api_public_surface_never_exposes_the_native_window(tmp_path):
    from homework_board.bridge import NativeApi

    paths = resolve_data_dir(tmp_path / "data")
    bridge = NativeApi(SettingsStore(paths.settings), paths)
    bridge._attach(FakeWindow())
    public = {name for name in dir(bridge) if not name.startswith("_")}
    assert public == {
        "choose_folder",
        "get_window_state",
        "set_desktop_region",
        "set_topmost",
        "window_action",
    }
    assert "window" not in public


def make_api(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(store, paths)
    window = FakeWindow()
    bridge._attach(window)
    return bridge, window, store


def test_dpi_aware_window_fit_against_3840x2160_at_300_percent():
    from app import _fit_note_window_to_work_area, _fit_window_to_work_area

    # 3840x2160 at 300% is a logical ~1280x680 work area.  The note is a
    # full-height strip on the right: at most half the width, and the bottom
    # edge reaches the work-area bottom (24px top margin only), so 620x656.
    note = _fit_note_window_to_work_area(620, 1280, 680)
    assert note == (620, 656)

    classic = _fit_window_to_work_area(
        1440,
        900,
        min_width=900,
        min_height=620,
        available_width=1280,
        available_height=680,
    )
    assert classic == (1232, 632)

    # The classic window keeps the ordinary work-area fit.
    classic_1080 = _fit_window_to_work_area(
        1440,
        900,
        min_width=900,
        min_height=620,
        available_width=1920,
        available_height=1040,
    )
    assert classic_1080 == (1440, 900)

    # 1080p: full-height note = 1040 - 24 = 1016; width stays compact.
    assert _fit_note_window_to_work_area(620, 1920, 1040) == (620, 1016)


def test_note_window_half_width_and_full_height():
    from app import _fit_note_window_to_work_area

    # A persisted oversized width (e.g. "wide" preset) is capped at half the
    # work area; height always reaches the bottom (24px top margin only).
    assert _fit_note_window_to_work_area(1600, 1920, 1040) == (960, 1016)
    assert _fit_note_window_to_work_area(800, 1280, 680) == (640, 656)
    # Tiny screens never drop below the explicit width minimum.
    assert _fit_note_window_to_work_area(620, 800, 560) == (480, 536)
    # A persisted half-height value from an earlier layout is ignored so the
    # dock cannot be lifted back into the middle of the screen.
    assert _fit_note_window_to_work_area(620, 1280, 680) == (620, 656)


def test_window_defaults_stay_compact_and_respect_minimums(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    assert store.snapshot()["window"] == {"width": 1440, "height": 900}
    assert store.snapshot()["note_window"] == {"width": 620, "height": 740}

    paths.settings.write_text(
        json.dumps(
            {
                "window": {"width": 100, "height": 100},
                "note_window": {"width": 100, "height": 100},
            }
        ),
        encoding="utf-8",
    )
    reloaded = SettingsStore(paths.settings)
    assert reloaded.snapshot()["window"] == {"width": 900, "height": 620}
    assert reloaded.snapshot()["note_window"] == {"width": 480, "height": 300}


def test_desktop_note_geometry_and_resize_are_mode_specific(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(store, paths, mode="desktop")
    window = FakeWindow(width=620, height=740)
    bridge._attach(window)

    bridge.window_action("resize", 100, 100)
    assert window.width >= 480 and window.height >= 300
    assert store.snapshot()["note_window"] == {"width": 480, "height": 300}
    # Classic window geometry is untouched by desktop note resizing.
    assert store.snapshot()["window"] == {"width": 1440, "height": 900}
    assert window.fix_point is not None


def test_topmost_is_applied_and_persisted(tmp_path):
    bridge, window, store = make_api(tmp_path)
    result = bridge.set_topmost(True)
    assert result == {"ok": True, "on_top": True}
    assert window.on_top is True
    assert store.snapshot()["on_top"] is True

    bridge.set_topmost(False)
    assert window.on_top is False
    assert store.snapshot()["on_top"] is False


def test_resize_persists_window_size(tmp_path):
    bridge, window, store = make_api(tmp_path)
    result = bridge.window_action("resize", 1200, 760)
    assert result["ok"] is True
    assert window.width == 1200 and window.height == 760
    assert store.snapshot()["window"] == {"width": 1200, "height": 760}

    # Minimum bounds are enforced for accidental tiny sizes.
    bridge.window_action("resize", 10, 10)
    assert window.width >= 900 and window.height >= 620


def test_fullscreen_keeps_last_windowed_size(tmp_path):
    bridge, window, store = make_api(tmp_path)
    bridge.window_action("resize", 1500, 850)
    first = bridge.window_action("fullscreen")
    assert first["fullscreen"] is True
    assert window.fullscreen is True
    # Fullscreen should not replace the remembered windowed dimensions.
    assert bridge.get_window_state()["fullscreen"] is True
    window._width, window._height = 1920, 1080
    second = bridge.window_action("fullscreen")
    assert second["fullscreen"] is False
    assert window.fullscreen is False
    assert store.snapshot()["window"]["width"] == 1500


def test_quit_and_invalid_action(tmp_path):
    bridge, window, _store = make_api(tmp_path)
    with pytest.raises(ValueError):
        bridge.window_action("dance")
    bridge.window_action("quit")
    assert window.destroyed is True


def test_network_helpers():
    assert is_usable_ipv4("192.168.1.20")
    assert is_usable_ipv4("10.0.0.5")
    assert not is_usable_ipv4("127.0.0.1")
    assert not is_usable_ipv4("169.254.1.2")
    assert not is_usable_ipv4("not-an-ip")
    assert not is_usable_ipv4("::1")
    assert build_upload_url("192.168.1.20", 5080) == "http://192.168.1.20:5080/upload"

    info = network_info("", 5080, ips=["192.168.1.20", "10.0.0.5"])
    assert info["selected_ip"] == "192.168.1.20"
    assert info["upload_url"] == "http://192.168.1.20:5080/upload"
    assert info["available"] is True

    overridden = network_info("10.0.0.99", 5080, ips=["192.168.1.20"])
    assert overridden["selected_ip"] == "10.0.0.99"
    assert overridden["upload_url"].endswith("10.0.0.99:5080/upload")
    assert "10.0.0.99" in overridden["ips"]

    offline = network_info("", 5080, ips=[])
    assert offline["upload_url"] is None
    assert offline["available"] is False

    assert choose_port(0) > 0

    # Pick a port that is currently occupied and make sure a different one is
    # offered rather than crashing.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    occupied = sock.getsockname()[1]
    try:
        assert choose_port(occupied, host="127.0.0.1", attempts=5) != occupied
    finally:
        sock.close()


def test_native_api_requires_window(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    bridge = NativeApi(SettingsStore(paths.settings), paths)
    with pytest.raises(RuntimeError):
        bridge.set_topmost(True)


class FolderDialogWindow(FakeWindow):
    """Fake pywebview window recording ``create_file_dialog`` calls."""

    def __init__(self, result=None, error=None):
        super().__init__()
        self.result = result
        self.error = error
        self.dialog_calls = []

    def create_file_dialog(self, dialog_type, directory="", **kwargs):
        self.dialog_calls.append(
            {"dialog_type": dialog_type, "directory": directory, "kwargs": kwargs}
        )
        if self.error is not None:
            raise self.error
        return self.result


def _make_bridge(tmp_path, window):
    paths = resolve_data_dir(tmp_path / "data")
    bridge = NativeApi(SettingsStore(paths.settings), paths)
    bridge._attach(window)
    return bridge


def _fake_webview_module(**attrs):
    import types

    module = types.ModuleType("webview")
    for name, value in attrs.items():
        setattr(module, name, value)
    return module


def test_choose_folder_opens_native_folder_dialog_with_initial_directory(
    tmp_path, monkeypatch
):
    import sys

    fake_webview = _fake_webview_module(
        FileDialog=type("FileDialog", (), {"FOLDER": 20})
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    window = FolderDialogWindow(result=("/tmp/选中的文件夹",))
    bridge = _make_bridge(tmp_path, window)

    result = bridge.choose_folder(" /tmp/起始目录 ")

    assert result == {"ok": True, "path": "/tmp/选中的文件夹"}
    assert len(window.dialog_calls) == 1
    call = window.dialog_calls[0]
    assert call["dialog_type"] == 20  # webview.FileDialog.FOLDER
    assert call["directory"] == "/tmp/起始目录"


@pytest.mark.parametrize(
    ("raw_result", "expected"),
    [
        (None, ""),
        ("", ""),
        ([], ""),
        ((), ""),
        (("/tmp/a",), "/tmp/a"),
        (["/tmp/a", "/tmp/b"], "/tmp/a"),
        ("/tmp/direct", "/tmp/direct"),
        (("", "/tmp/fallback"), "/tmp/fallback"),
        (123, ""),
    ],
)
def test_choose_folder_normalizes_dialog_results(tmp_path, monkeypatch, raw_result, expected):
    import sys

    from homework_board.bridge import _normalize_folder_dialog_result

    assert _normalize_folder_dialog_result(raw_result) == expected
    fake_webview = _fake_webview_module(
        FileDialog=type("FileDialog", (), {"FOLDER": 20})
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    window = FolderDialogWindow(result=raw_result)
    bridge = _make_bridge(tmp_path, window)

    assert bridge.choose_folder() == {"ok": True, "path": expected}
    assert bridge.choose_folder(None)["ok"] is True  # non-string initial -> ""
    assert window.dialog_calls[0]["directory"] == ""


def test_choose_folder_supports_legacy_folder_dialog_constant(tmp_path, monkeypatch):
    import sys

    fake_webview = _fake_webview_module(FOLDER_DIALOG=20)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    window = FolderDialogWindow(result=("/tmp/legacy",))
    bridge = _make_bridge(tmp_path, window)

    assert bridge.choose_folder() == {"ok": True, "path": "/tmp/legacy"}
    assert window.dialog_calls[0]["dialog_type"] == 20

    # Older pywebview builds exposed a callable accessor as well.
    fake_webview.FOLDER_DIALOG = lambda: 20
    assert bridge.choose_folder() == {"ok": True, "path": "/tmp/legacy"}


def test_choose_folder_wraps_dialog_and_window_failures(tmp_path, monkeypatch):
    import sys

    fake_webview = _fake_webview_module(
        FileDialog=type("FileDialog", (), {"FOLDER": 20})
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    window = FolderDialogWindow(error=OSError("dialog boom"))
    bridge = _make_bridge(tmp_path, window)
    with pytest.raises(RuntimeError, match="选择文件夹失败，请稍后重试。"):
        bridge.choose_folder()

    # No attached window (e.g. a stray browser call) reports the same message.
    paths = resolve_data_dir(tmp_path / "no-window")
    detached = NativeApi(SettingsStore(paths.settings), paths)
    with pytest.raises(RuntimeError, match="选择文件夹失败，请稍后重试。"):
        detached.choose_folder()

    # pywebview failing to import must not crash the bridge.
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(RuntimeError, match="选择文件夹失败，请稍后重试。"):
        bridge.choose_folder()


def test_lan_detection_never_blocks_a_request_on_slow_enumeration(monkeypatch):
    import threading
    import time

    from homework_board import network

    network.clear_cache()
    started = threading.Event()
    release = threading.Event()

    def slow_detect():
        started.set()
        release.wait(3.0)
        return ["192.168.77.88"]

    monkeypatch.setattr(network, "_default_route_ip", lambda: None)
    monkeypatch.setattr(network, "detect_lan_ips", slow_detect)
    begin = time.monotonic()
    first = network.get_lan_ips()
    elapsed = time.monotonic() - begin
    try:
        assert elapsed < 0.5
        assert first == []
        assert started.wait(1.0)
        # A second call must also return immediately with the previous cache.
        begin = time.monotonic()
        assert network.get_lan_ips() == []
        assert time.monotonic() - begin < 0.5
        release.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "192.168.77.88" not in network.get_lan_ips():
            time.sleep(0.02)
        assert "192.168.77.88" in network.get_lan_ips()
    finally:
        release.set()
        network.wait_for_refresh(2.0)
        network.clear_cache()


def test_autostart_entry_supports_source_and_compiled_builds(tmp_path):
    from homework_board.autostart import _app_entry

    # Both entries present: app.pyc wins (a stale app.py must not shadow it).
    (tmp_path / "app.py").write_text("# source", encoding="utf-8")
    (tmp_path / "app.pyc").write_bytes(b"\x00")
    assert _app_entry(tmp_path) == tmp_path / "app.pyc"

    # Only compiled entry -> use app.pyc.
    (tmp_path / "app.py").unlink()
    assert _app_entry(tmp_path) == tmp_path / "app.pyc"

    # Source checkout without bytecode -> fall back to app.py.
    (tmp_path / "app.pyc").unlink()
    (tmp_path / "app.py").write_text("# source", encoding="utf-8")
    assert _app_entry(tmp_path) == tmp_path / "app.py"

    # Neither exists: return the source path (previous fallback behaviour).
    (tmp_path / "app.py").unlink()
    assert _app_entry(tmp_path) == tmp_path / "app.py"


def test_official_holiday_calendar_and_makeup_workdays():
    from datetime import date

    from homework_board.holidays import COVERED_YEARS, is_workday, next_workday

    assert {2026, 2027} <= set(COVERED_YEARS)
    assert not is_workday(date(2027, 1, 1))
    assert next_workday(date(2027, 1, 4)) == date(2027, 1, 4)
    assert next_workday(date(2027, 1, 1)) == date(2027, 1, 4)
    # 2026 Spring Festival makeup Saturday is a workday; the holiday itself ends
    # on Feb 23 and the next working day starts Feb 24.
    assert is_workday(date(2026, 2, 14))
    assert next_workday(date(2026, 2, 14)) == date(2026, 2, 14)
    assert next_workday(date(2026, 2, 15)) == date(2026, 2, 24)
    # 2027 National Day makeup Sunday is a workday; the holiday ends on Oct 7.
    assert is_workday(date(2027, 9, 26))
    assert next_workday(date(2027, 10, 1)) == date(2027, 10, 8)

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


def make_api(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(store, paths)
    window = FakeWindow()
    bridge.attach(window)
    return bridge, window, store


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
    assert reloaded.snapshot()["note_window"] == {"width": 520, "height": 520}


def test_desktop_note_geometry_and_resize_are_mode_specific(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    bridge = NativeApi(store, paths, mode="desktop")
    window = FakeWindow(width=620, height=740)
    bridge.attach(window)

    bridge.window_action("resize", 100, 100)
    assert window.width >= 520 and window.height >= 520
    assert store.snapshot()["note_window"] == {"width": 520, "height": 520}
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

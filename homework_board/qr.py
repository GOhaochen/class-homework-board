# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Offline QR code generation (nothing is sent to a third-party service)."""

from __future__ import annotations

import io
import threading

import segno

_cache_lock = threading.Lock()
_cache: dict[str, str] = {}


def qr_svg(data: str) -> str:
    """Return a high-contrast SVG QR code for *data*.

    The result is cached by content so repeated board polls do not re-encode the
    same address. Encoding is local via segno; no image CDN is involved.
    """
    with _cache_lock:
        cached = _cache.get(data)
        if cached is not None:
            return cached
    qr = segno.make(data, error="m", micro=False)
    buffer = io.BytesIO()
    qr.save(
        buffer,
        kind="svg",
        scale=8,
        border=2,
        dark="#153f37",
        light="#ffffff",
        xmldecl=False,
    )
    svg = buffer.getvalue().decode("utf-8")
    with _cache_lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[data] = svg
    return svg

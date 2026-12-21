# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""LAN address discovery, port selection and upload URL construction."""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 20.0
_cache_lock = threading.Lock()
_cache: tuple[float, tuple[str, ...]] | None = None

IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def is_usable_ipv4(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return (
        address.version == 4
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_unspecified
        and not address.is_reserved
    )


def _default_route_ip() -> str | None:
    """IP of the interface Windows/Linux would use for an outside packet.

    Connecting a UDP socket performs no traffic; it only asks the routing table.
    """
    for target in (("10.255.255.255", 1), ("8.8.8.8", 80), ("192.168.1.1", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.4)
            sock.connect(target)
            ip = sock.getsockname()[0]
            if is_usable_ipv4(ip):
                return ip
        except OSError:
            continue
        finally:
            sock.close()
    return None


def _windows_ips() -> list[str]:
    command = (
        "Get-NetIPAddress -AddressFamily IPv4 | "
        "Where-Object { $_.AddressState -eq 'Preferred' } | "
        "Select-Object -ExpandProperty IPAddress"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=flags,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("PowerShell 网络地址枚举失败：%s", exc)
        return []
    return IPV4_RE.findall(result.stdout or "")


def _posix_ips() -> list[str]:
    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    try:
        result = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=3, check=False
        )
        found.extend(IPV4_RE.findall(result.stdout or ""))
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        value = (value or "").strip()
        if not value or value in seen or not is_usable_ipv4(value):
            continue
        seen.add(value)
        output.append(value)
    return output


def detect_lan_ips() -> list[str]:
    """All likely LAN addresses, best first (default-route interface first)."""
    route_ip = None
    try:
        route_ip = _default_route_ip()
    except Exception:  # pragma: no cover - very defensive around socket APIs
        logger.debug("默认路由地址探测失败", exc_info=True)
    candidates: list[str] = []
    if route_ip:
        candidates.append(route_ip)
    candidates.extend(_windows_ips() if os.name == "nt" else _posix_ips())
    return _dedupe(candidates)


def get_lan_ips(*, use_cache: bool = True) -> list[str]:
    global _cache
    now = time.monotonic()
    with _cache_lock:
        if use_cache and _cache is not None and now - _cache[0] < _CACHE_TTL_SECONDS:
            return list(_cache[1])
    detected = detect_lan_ips()
    with _cache_lock:
        if detected:
            _cache = (now, tuple(detected))
        elif _cache is not None:
            # Keep the last known good addresses during a brief network drop,
            # but don't refresh the timestamp, so the next request retries.
            return list(_cache[1])
    return detected


def clear_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def build_upload_url(ip: str, port: int) -> str:
    return f"http://{ip}:{port}/upload"


def _input_ips(ips: Iterable[str] | None, resolver: Callable[[], Iterable[str]] | None) -> list[str]:
    if ips is not None:
        return _dedupe(ips)
    if resolver is not None:
        return _dedupe(resolver())
    return get_lan_ips()


def network_info(
    ip_override: str,
    port: int,
    *,
    ips: Iterable[str] | None = None,
    resolver: Callable[[], Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Everything the frontend needs to display the QR / upload URL."""
    detected = _input_ips(ips, resolver)
    override = (ip_override or "").strip()
    override_valid = bool(override) and is_usable_ipv4(override)
    all_ips = list(detected)
    if override_valid and override not in all_ips:
        all_ips.insert(0, override)
    primary = detected[0] if detected else None
    selected = override if override_valid else primary
    upload_url = build_upload_url(selected, port) if selected else None
    return {
        "ips": all_ips,
        "primary_ip": primary,
        "selected_ip": selected,
        "override_ip": override if override_valid else "",
        "upload_url": upload_url,
        "port": port,
        "available": upload_url is not None,
    }


def port_is_available(port: int, host: str = "0.0.0.0") -> bool:
    try:
        # Deliberately no SO_REUSEADDR here: on Windows it can make an already
        # occupied port look free, hiding the conflict instead of avoiding it.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port))
        return True
    except OSError:
        return False


def choose_port(preferred: int, host: str = "0.0.0.0", attempts: int = 50) -> int:
    """Return the preferred port, or the next free one in a small range."""
    preferred = int(preferred)
    if preferred <= 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])
    for candidate in range(preferred, min(65536, preferred + max(1, attempts) + 1)):
        if port_is_available(candidate, host):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])

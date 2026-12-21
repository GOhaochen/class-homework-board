# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
from __future__ import annotations

import pytest

from homework_board.server import create_app

HEADERS = {"X-Homework-Board": "1"}
FAKE_IPS = ["192.168.10.20"]


@pytest.fixture
def app(tmp_path):
    def ips_provider():
        return list(FAKE_IPS)

    return create_app(tmp_path / "data", port=5080, ips_provider=ips_provider)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def hw(app):
    return app.extensions["homework_board"]

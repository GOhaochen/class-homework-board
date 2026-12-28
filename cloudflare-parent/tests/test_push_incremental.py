# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Run the offline Node protocol tests for POST /api/push (full + incremental)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLOUDFLARE_DIR = ROOT / "cloudflare-parent"
NODE_TEST_FILE = Path(__file__).resolve().parent / "push_incremental.test.mjs"


def test_push_incremental_protocol_node_suite():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the Cloudflare push.js protocol tests")
    assert NODE_TEST_FILE.is_file()
    result = subprocess.run(
        [node, str(NODE_TEST_FILE)],
        cwd=CLOUDFLARE_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"Node push protocol tests failed:\n{result.stdout}\n{result.stderr}"
    assert "fail 0" in result.stdout

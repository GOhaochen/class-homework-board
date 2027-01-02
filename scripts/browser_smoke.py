#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Browser smoke test for the board and phone-upload UI.

Requires the development extras (requirements-dev.txt) and a Playwright browser:

    python -m playwright install chromium
    python scripts/browser_smoke.py

The script starts a temporary headless server, drives the real UI with Chromium,
and verifies the main teacher/student flows plus responsive rendering.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if (ROOT / ".browsers").is_dir():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".browsers"))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_health(port: int, timeout: float = 20.0) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/healthz"
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=0.5) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("开发服务器未能在限定时间内启动")


def fetch_json(url: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_until(predicate, timeout: float = 15.0, interval: float = 0.1):
    """Poll *predicate* until it returns a truthy value."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("等待条件超时")


def weather_mock_payload() -> dict:
    """Deterministic 3-day forecast for the 今日天时 / 未来天气 checks."""
    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    today = date.today()
    forecast = []
    for index, (condition, category, high, low, precip) in enumerate(
        [
            ("晴", "sun", 9.4, -1.2, 10),
            ("小雨", "rain", 7.3, 0.0, 80),
            ("阴", "cloud", 5.0, -3.6, 42),
        ]
    ):
        day = today + timedelta(days=index)
        forecast.append(
            {
                "date": day.isoformat(),
                "weekday": weekdays[day.weekday()],
                "condition": condition,
                "category": category,
                "high": high,
                "low": low,
                "precipitation_probability": precip,
            }
        )
    return {
        "available": True,
        "city": "北京",
        "temperature": 7.2,
        "high": 9.4,
        "low": -1.2,
        "condition": "多云",
        "category": "cloud",
        "forecast": forecast,
        "updated_at": "2026-12-29T21:00:00+08:00",
        "stale": False,
        "provider": "open-meteo",
    }


def install_weather_mock(context) -> None:
    payload = json.dumps(weather_mock_payload(), ensure_ascii=False)

    def handler(route) -> None:
        route.fulfill(status=200, content_type="application/json", body=payload)

    context.route("**/api/weather*", handler)


class ParentPushMock:
    """Local stand-in for the Cloudflare parent portal.

    It records every ``POST /api/push`` request (headers + JSON body) so the
    smoke test can verify the auth header, custom User-Agent, expired-homework
    filtering and that no token leaks into the payload or UI.  It supports
    both full snapshots and revision-based incremental pushes (v1.4.0).  It
    never talks to the real production portal.
    """

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        self.revision = 0
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, body: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                record = {
                    "method": "POST",
                    "path": self.path,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                    "body": raw,
                }
                with mock.lock:
                    mock.requests.append(record)
                if self.path == "/api/push":
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except ValueError:
                        payload = {}
                    if payload.get("mode") == "incremental":
                        with mock.lock:
                            current = mock.revision
                            base = payload.get("base_revision")
                            if base != current:
                                record["status"] = 409
                                body = json.dumps(
                                    {
                                        "error": "revision_conflict",
                                        "message": "云端快照已更新，请进行全量同步。",
                                        "revision": current,
                                    },
                                    ensure_ascii=False,
                                ).encode("utf-8")
                                self._send(409, body, "application/json; charset=utf-8")
                                return
                            mock.revision = current + 1
                            revision = mock.revision
                        record["status"] = 200
                        response = {
                            "ok": True,
                            "mode": "incremental",
                            "revision": revision,
                            "class_name": payload.get("class_name") or "班级作业板",
                            "assignments": len(payload.get("order") or []),
                            "images": len(payload.get("images") or {}),
                        }
                        self._send(
                            200,
                            json.dumps(response, ensure_ascii=False).encode("utf-8"),
                            "application/json; charset=utf-8",
                        )
                        return
                    with mock.lock:
                        mock.revision += 1
                        revision = mock.revision
                    record["status"] = 200
                    response = {
                        "ok": True,
                        "mode": "full",
                        "revision": revision,
                        "class_name": payload.get("class_name") or "班级作业板",
                        "assignments": len(payload.get("assignments") or []),
                        "images": len(payload.get("images") or {}),
                    }
                    self._send(
                        200,
                        json.dumps(response, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8",
                    )
                else:
                    self._send(404, b'{"error":"not_found"}', "application/json; charset=utf-8")

            def do_GET(self) -> None:  # noqa: N802 - http.server API
                body = (
                    "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
                    "<title>班级作业板模拟</title><p>parent portal mock</p></html>"
                ).encode("utf-8")
                self._send(200, body, "text/html; charset=utf-8")

            def log_message(self, *args) -> None:  # keep test output clean
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        try:
            self.server.shutdown()
        finally:
            self.server.server_close()

    def push_requests(self) -> list[dict]:
        with self.lock:
            return [item for item in self.requests if item["path"] == "/api/push"]


def main() -> int:
    from playwright.sync_api import sync_playwright

    port = free_port()
    parent_mock = ParentPushMock()
    parent_mock.start()
    with tempfile.TemporaryDirectory(prefix="homework-board-smoke-") as tmp:
        data_dir = Path(tmp) / "data"
        proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "app.py"),
                "--no-window",
                "--port",
                str(port),
                "--data-dir",
                str(data_dir),
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for_health(port)
            base = f"http://127.0.0.1:{port}"
            board_meta = fetch_json(base + "/api/board")
            assert board_meta["app"]["version"] == "1.6.0"
            assert board_meta["default_due_time"] == "07:50"
            assert board_meta["settings"]["default_due_time"] == "07:50"
            # Give the board a class name so the classic topbar swap can be
            # verified (class name as h1, “班级作业板” as subtitle).
            set_class = urllib.request.Request(
                base + "/api/settings",
                data=json.dumps({"class_name": "高二（3）班"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Homework-Board": "1"},
                method="PUT",
            )
            with urllib.request.urlopen(set_class, timeout=10) as response:
                response.read()
            past_day = (date.today() - timedelta(days=2)).isoformat()
            future_day = (date.today() + timedelta(days=3)).isoformat()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                desktop = browser.new_context(
                    viewport={"width": 1920, "height": 1080},
                    reduced_motion="reduce",
                    permissions=["clipboard-read", "clipboard-write"],
                )
                install_weather_mock(desktop)
                page = desktop.new_page()
                page.set_default_timeout(15000)
                errors: list[str] = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

                page.goto(base + "/", wait_until="networkidle")
                # First run: onboarding opens automatically.
                page.wait_for_function("document.querySelector('#guideDialog')?.open === true")
                assert page.locator(".guide-step.is-active").count() == 1
                assert page.locator("#guideProgress").inner_text() == "1 / 4"
                # Guide supports clickable dots and left/right swipe.
                assert page.locator("#guideDots .guide-dot").count() == 4
                page.locator('[data-guide-dot="2"]').click()
                page.wait_for_timeout(120)
                assert page.locator("#guideProgress").inner_text() == "3 / 4"
                page.locator('[data-guide-dot="0"]').click()
                page.wait_for_timeout(120)
                guide_box = page.locator(".guide-body").bounding_box()
                assert guide_box
                page.evaluate(
                    """(box) => {
                        const el = document.querySelector('.guide-body');
                        const make = (type, x) => new PointerEvent(type, {
                            bubbles: true, cancelable: true, pointerId: 11,
                            pointerType: 'touch', clientX: x, clientY: box.y + 90, button: 0,
                        });
                        el.dispatchEvent(make('pointerdown', box.x + box.width * 0.8));
                        el.dispatchEvent(make('pointerup', box.x + box.width * 0.2));
                    }""",
                    guide_box,
                )
                page.wait_for_timeout(220)
                assert page.locator("#guideProgress").inner_text() == "2 / 4"
                page.locator('[data-guide-dot="0"]').click()
                page.wait_for_timeout(120)
                assert page.locator("#guideProgress").inner_text() == "1 / 4"
                page.locator("#guideNextBtn").click()
                page.wait_for_timeout(120)
                assert page.locator("#guideProgress").inner_text() == "2 / 4"
                page.locator("#guideNextBtn").click()
                page.locator("#guideNextBtn").click()
                page.wait_for_timeout(120)
                assert page.locator("#guideProgress").inner_text() == "4 / 4"
                assert page.locator("#guideDoneBtn").is_visible()
                page.locator("#guideDoneBtn").click()
                page.wait_for_timeout(600)
                assert not page.locator("#guideDialog").evaluate("el => el.open")

                # v1.5.0: classic (“大屏模式”) topbar shows the class name as
                # the main title and “班级作业板” as subtitle; the old “天时”
                # buttons are gone and the clock itself is clickable.
                assert page.locator("#brandTitle").inner_text() == "高二（3）班"
                assert page.locator("#brandSub").inner_text() == "班级作业板"
                assert page.locator("#clockAlmanacBtn").count() == 0
                assert page.locator("#clockBox").get_attribute("role") == "button"
                # v1.5.1: no visible “点击卡片查看今日天时” hint anywhere; the
                # clock time is enlarged and centred in the classic topbar.
                assert page.locator(".clock-hint").count() == 0
                assert "点击卡片查看今日天时" not in page.locator("body").inner_text()
                classic_clock = page.evaluate(
                    """() => {
                        const box = document.querySelector("#clockBox").getBoundingClientRect();
                        const time = document.querySelector("#timeText");
                        const rect = time.getBoundingClientRect();
                        return {
                            fontSize: parseFloat(getComputedStyle(time).fontSize),
                            dx: Math.abs((rect.left + rect.right) / 2 - (box.left + box.right) / 2),
                            dateVisible: Boolean(document.querySelector("#dateText")?.offsetParent),
                        };
                    }"""
                )
                assert classic_clock["fontSize"] >= 34, classic_clock
                assert classic_clock["dx"] <= 2.5, classic_clock
                # v1.6.0 unslop-ui gates: no cream/gradient/grid/tape/spark/
                # decorative eyebrow/entry animations; deep-green topbar anchor;
                # readable type scale; no horizontal overflow.
                ui_gate = page.evaluate(
                    """() => {
                        const visible = (el) => {
                            const r = el.getBoundingClientRect();
                            const s = getComputedStyle(el);
                            return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
                        };
                        const els = [...document.querySelectorAll('body *')].filter(visible);
                        const grads = els.filter((el) => getComputedStyle(el).backgroundImage.includes('gradient')).length;
                        const fonts = [...new Set(els.filter((el) => el.childElementCount === 0 && el.textContent.trim())
                            .map((el) => Math.round(parseFloat(getComputedStyle(el).fontSize) * 10) / 10))].sort((a, b) => a - b);
                        const top = getComputedStyle(document.querySelector('.topbar'));
                        const grid = getComputedStyle(document.querySelector('.assignment-grid')).gridTemplateColumns.split(' ').length;
                        return {
                            grads,
                            fonts,
                            topBg: top.backgroundColor,
                            topImg: top.backgroundImage,
                            eyebrow: document.querySelectorAll('.eyebrow, .empty-kicker').length,
                            spark: document.querySelectorAll('use[href="#icon-spark"]').length,
                            grid,
                            overflow: document.documentElement.scrollWidth > innerWidth,
                        };
                    }"""
                )
                assert ui_gate["grads"] == 0, ui_gate
                assert ui_gate["topBg"] == "rgb(22, 63, 53)" and ui_gate["topImg"] == "none", ui_gate
                assert ui_gate["eyebrow"] == 0 and ui_gate["spark"] == 0, ui_gate
                assert min(ui_gate["fonts"]) >= 12, ui_gate
                assert len(ui_gate["fonts"]) <= 7, ui_gate
                assert not ui_gate["overflow"], ui_gate
                # 1920×1080 big screen must use at most 4 columns (not 5).
                page.set_viewport_size({"width": 1920, "height": 1080})
                page.wait_for_timeout(350)
                assert page.evaluate(
                    "getComputedStyle(document.querySelector('#assignmentGrid')).gridTemplateColumns.split(' ').length"
                ) <= 4
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                page.wait_for_timeout(350)
                assert page.locator(".nav-item").count() == 10
                assert page.locator(".empty-state").is_visible()
                assert page.locator("#emptyGuideBtn").is_visible()
                page.locator("#emptyGuideBtn").click()
                page.wait_for_timeout(250)
                assert page.locator("#guideDialog").evaluate("el => el.open")
                page.locator("#guideDialog [data-close-dialog]").click()
                page.wait_for_timeout(350)
                assert not page.locator("#guideDialog").evaluate("el => el.open")

                # 1) Add an all-subject homework with an image attachment.
                page.locator("#addAssignmentBtn").click()
                page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                page.wait_for_timeout(280)
                # v1.5.0: a new assignment starts from presets (focus + first
                # section), not from a pre-selected subject; the level picker
                # sits directly below the subject picker.
                assert page.locator("#assignmentSubjects .is-active").count() == 0
                assert page.evaluate(
                    "() => Boolean(document.activeElement && document.activeElement.closest('#assignmentPresets'))"
                ), "新建作业应默认聚焦预设区"
                page.locator("#assignmentSubjects [data-subject-pick='math']").click()
                page.wait_for_timeout(150)
                assert page.locator("#assignmentLevelField").is_visible()
                order = page.evaluate(
                    """() => {
                        const panel = document.querySelector("#assignmentPresetPanel");
                        const scope = document.querySelector("#assignmentScope");
                        const subject = document.querySelector("#assignmentSubjectField");
                        const level = document.querySelector("#assignmentLevelField");
                        const before = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
                        return {
                            presetBeforeScope: before(panel, scope),
                            scopeBeforeSubject: before(scope, subject),
                            subjectBeforeLevel: before(subject, level),
                            subjectTop: subject.getBoundingClientRect().top,
                            subjectBottom: subject.getBoundingClientRect().bottom,
                            levelTop: level.getBoundingClientRect().top,
                        };
                    }"""
                )
                assert order["presetBeforeScope"] and order["scopeBeforeSubject"] and order["subjectBeforeLevel"], order
                assert order["levelTop"] >= order["subjectBottom"] - 1, order
                # A 全科通用 preset must be usable for any subject and must not
                # switch the publish scope; only the scope control does that.
                page.locator("#assignmentPresets .preset-chip").filter(has_text="练习册").first.click()
                assert page.locator("#assignmentScope .is-active").inner_text() == "单科"
                assert page.locator("#assignmentTitle").input_value() == "练习册"
                page.locator("#assignmentScope [data-scope='all']").click()
                page.locator("#assignmentPresets .preset-chip").filter(has_text="练习册").first.click()
                assert page.locator("#assignmentScope .is-active").inner_text() == "全科"
                page.locator("#assignmentContent").fill("P12 第 1—5 题")
                page.locator("#assignmentFilesInput").set_input_files(str(ROOT / "assets" / "app-icon.png"))
                page.locator("#assignmentSaveBtn").click()
                page.locator(".assignment-card").filter(has_text="练习册").first.wait_for()
                attachment_card = page.locator(".assignment-card").filter(has_text="练习册").first
                attachment_card.locator(".att-thumb").wait_for()
                assert attachment_card.locator(".att-thumb").count() == 1

                # 2) Add a math A-level homework and verify the A/B filter.
                page.locator("#addAssignmentBtn").click()
                page.locator("#assignmentSubjects [data-subject-pick='math']").click()
                page.locator("#assignmentLevel [data-level='A']").click()
                page.locator("#assignmentTitle").fill("函数专题")
                page.locator("#assignmentContent").fill("P18 第 1—3 题")
                page.locator("#assignmentSaveBtn").click()
                page.locator(".assignment-card").filter(has_text="函数专题").first.wait_for()
                page.locator(".nav-item[data-subject='math']").click()
                page.locator(".layer-chip[data-layer='A']").click()
                assert page.locator(".assignment-card").filter(has_text="函数专题").count() == 1
                page.locator(".nav-item[data-subject='all']").click()
                # v1.6.0: cards are fully keyboard accessible: tabIndex=0, no
                # entry animation (so hover/focus is not swallowed), focus ring
                # visible, Enter opens the editor; only one dialog is open.
                # Reach the first card with real keyboard Tab so :focus-visible
                # is applied (a JS .focus() after pointer clicks would not).
                page.evaluate("document.activeElement?.blur()")
                reached_card = False
                for _ in range(90):
                    page.keyboard.press("Tab")
                    if page.evaluate("document.activeElement?.matches('.assignment-card') === true"):
                        reached_card = True
                        break
                assert reached_card, "键盘 Tab 应能到达作业卡"
                card_gate = page.evaluate(
                    """() => {
                        const card = document.activeElement;
                        const s = getComputedStyle(card);
                        return {
                            tabIndex: card.tabIndex,
                            animation: s.animationName,
                            outlineWidth: s.outlineWidth,
                            outlineStyle: s.outlineStyle,
                            label: card.getAttribute('aria-label') || '',
                        };
                    }"""
                )
                assert card_gate["tabIndex"] == 0, card_gate
                assert card_gate["animation"] == "none", card_gate
                assert card_gate["outlineStyle"] == "solid" and card_gate["outlineWidth"] != "0px", card_gate
                assert card_gate["label"], card_gate
                page.keyboard.press("Enter")
                page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                assert page.evaluate("document.querySelectorAll('dialog[open]').length") == 1
                page.keyboard.press("Escape")
                page.wait_for_function("!document.querySelector('#assignmentDialog')?.open")
                page.wait_for_timeout(150)

                # 3) Add a countdown: the date field is a text YYYY/MM/DD input
                # (the old native date input showed YYYY/MM/日 in Chinese Windows).
                page.locator("#countdownBtn").click()
                page.locator("#countdownTitleInput").fill("期末考试")
                countdown_date = page.locator("#countdownDateInput")
                assert countdown_date.get_attribute("type") == "text"
                assert countdown_date.get_attribute("placeholder") == "YYYY/MM/DD"
                countdown_date.fill("2026/13/40")
                page.locator("#countdownSaveBtn").click()
                page.wait_for_timeout(350)
                assert page.locator("#countdownError").is_visible()
                assert "YYYY/MM/DD" in page.locator("#countdownError").inner_text()
                countdown_target = date.today() + timedelta(days=6)
                countdown_label = (
                    f"{countdown_target.year}/{countdown_target.month:02d}/"
                    f"{countdown_target.day:02d}"
                )
                countdown_date.fill(countdown_label)
                page.locator("#countdownSaveBtn").click()
                page.locator(".countdown-card").filter(has_text="期末考试").first.wait_for()
                countdowns_now = fetch_json(base + "/api/board")["countdowns"]
                assert any(
                    item["title"] == "期末考试"
                    and item["target_date"] == countdown_target.isoformat()
                    for item in countdowns_now
                ), "倒计日应按 YYYY-MM-DD 保存"
                page.locator("#countdownDialog [data-close-dialog]").first.click()

                # 4) Settings: recommended font presets (90/100/115/130, no 145).
                page.locator("#settingsBtn").click()
                assert page.locator("#fontPresets button").all_inner_texts() == [
                    "小字 90%", "标准 100%", "大字 115%", "特大 130%"
                ]
                page.locator('#fontPresets [data-font-scale="0.9"]').click()
                page.wait_for_timeout(120)
                assert page.locator("#fontScaleReadout").inner_text() == "90%"
                page.locator('#fontPresets [data-font-scale="1"]').click()
                page.wait_for_timeout(120)
                assert page.locator("#fontScaleReadout").inner_text() == "100%"
                page.locator("#fontIncreaseBtn").click()
                page.locator("#fontIncreaseBtn").click()
                page.wait_for_timeout(150)
                assert page.locator("#fontScaleReadout").inner_text() == "110%"
                assert page.evaluate("getComputedStyle(document.documentElement).fontSize") == "17.6px"
                # Restore 100% so the note density check uses the standard size.
                page.locator("#fontDecreaseBtn").click()
                page.locator("#fontDecreaseBtn").click()
                page.wait_for_timeout(150)
                assert page.locator("#fontScaleReadout").inner_text() == "100%"
                # Classic window buttons: 小窗口 / 最大化 / 全屏.
                assert page.locator("#windowSmallBtn").inner_text() == "小窗口"
                assert page.locator("#windowLargeBtn").inner_text() == "最大化"
                assert page.locator("#windowFullscreenBtn").inner_text() == "全屏"
                # Default due time can be changed in settings.
                assert page.locator("#defaultDueTimeInput").input_value() == "07:50"
                page.locator("#defaultDueTimeInput").fill("08:30")
                page.locator("#saveDefaultDueTimeBtn").click()
                page.wait_for_function(
                    "document.querySelector('#defaultDueTimeHint').textContent.includes('08:30')"
                )
                assert "08:30" in page.locator("#defaultDueTimeHint").inner_text()
                page.locator('[data-settings-tab="network"]').click()
                assert page.locator("#exportImageBtn").is_visible()
                assert "未截止" in page.locator("#exportImageBtn").inner_text()
                assert "已截止" in page.locator("#exportImageBtn").get_attribute("title")
                # Export directory: browser mode can type a path; saving it
                # makes "导出作业图片" write directly to that folder.
                assert page.locator("#exportChooseFolderBtn").is_disabled()
                assert page.locator("#exportBrowserNote").is_visible()
                export_dir = Path(tmp) / "export-check"
                page.locator("#exportDirInput").fill(str(export_dir))
                page.locator("#exportSaveDirBtn").click()
                page.wait_for_function(
                    "document.querySelector('#exportEffectivePath')?.textContent.includes('export-check')"
                )
                page.locator("#exportImageBtn").click()
                page.wait_for_function(
                    "document.querySelector('#toastStack')?.textContent.includes('已导出未截止作业到')",
                    timeout=25000,
                )
                exported_files = sorted(export_dir.glob("*.png"))
                assert exported_files, "自定义导出路径应生成 PNG 文件"
                assert exported_files[0].read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                page.locator("#exportResetDirBtn").click()
                page.wait_for_function(
                    "!document.querySelector('#exportEffectivePath')?.textContent.includes('export-check')"
                )
                page.locator('[data-settings-tab="display"]').click()
                page.locator("#defaultDueTimeInput").fill("07:50")
                page.locator("#saveDefaultDueTimeBtn").click()
                page.wait_for_function(
                    "document.querySelector('#defaultDueTimeHint').textContent.includes('07:50')"
                )
                page.locator('[data-settings-tab="about"]').click()
                assert page.locator("#aboutVersionInline").inner_text() == "1.6.0"
                # v1.6.0: 关于 → 更新日志 is inline (no modal-on-modal), shows
                # only the latest two versions by default, folds technical
                # details, and can expand older versions.
                assert page.locator("#changelogDialog").count() == 0
                page.locator("#aboutChangelogBtn").click()
                page.wait_for_function("document.querySelector('#changelogBody')?.textContent.includes('1.5.1')")
                assert page.locator("#changelogInline").is_visible()
                assert page.locator("#aboutChangelogBtn").get_attribute("aria-expanded") == "true"
                assert page.evaluate("document.querySelectorAll('dialog[open]').length") == 1
                assert page.locator("#changelogBody .changelog-version").count() == 2
                default_changelog = page.locator("#changelogBody").inner_text()
                assert "1.6.0" in default_changelog and "1.5.1" in default_changelog
                for dev_term in ("pytest", "passed", "%LOCALAPPDATA%", "Wine", "4K 300%", "desktopBalanceKey", "verify-release"):
                    assert dev_term not in default_changelog, (dev_term, default_changelog[:400])
                assert page.locator("#changelogOlderBtn").get_attribute("aria-expanded") == "false"
                page.locator("#changelogOlderBtn").click()
                page.wait_for_function("document.querySelector('#changelogBody')?.innerText.includes('1.4.0')")
                older_changelog = page.locator("#changelogBody").inner_text()
                assert "1.5.0" in older_changelog and "1.4.0" in older_changelog
                page.locator("#aboutChangelogBtn").click()
                assert not page.locator("#changelogInline").is_visible()
                # Settings → network → QR must close settings first so only one
                # modal is open at a time.
                page.locator('[data-settings-tab="network"]').click()
                page.locator("#settingsQrBtn").click()
                page.wait_for_function("document.querySelector('#qrDialog')?.open === true")
                assert page.evaluate(
                    "[...document.querySelectorAll('dialog[open]')].map((d) => d.id)"
                ) == ["qrDialog"]
                page.locator("#qrDialog [data-close-dialog]").first.click()
                page.wait_for_function("!document.querySelector('#qrDialog')?.open")
                page.wait_for_timeout(150)
                assert page.locator(".brand-version").count() == 0
                assert page.locator("#historyBtn").is_visible()

                # 5) QR dialog displays a local upload URL and image.
                page.locator("#uploadCard").click()
                assert page.locator("#qrDialog").evaluate("el => el.open")
                assert "/upload" in page.locator("#qrDialogUrl").inner_text()
                assert page.locator("#qrDialogImage").get_attribute("src").startswith("/api/qr.svg")
                page.locator("#qrDialog [data-close-dialog]").first.click()

                # 6) Phone upload page at a phone viewport.
                phone = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=2,
                    is_mobile=True,
                    has_touch=True,
                    reduced_motion="reduce",
                )
                phone_page = phone.new_page()
                phone_page.set_default_timeout(15000)
                phone_page.on("pageerror", lambda exc: errors.append(str(exc)))
                phone_page.goto(base + "/upload", wait_until="networkidle")
                # v1.5.0: upload due date is text YYYY/MM/DD (not native date).
                upload_due = phone_page.locator("#uploadDue")
                assert upload_due.get_attribute("type") == "text"
                assert upload_due.get_attribute("placeholder") == "YYYY/MM/DD"
                phone_due = date.today() + timedelta(days=10)
                phone_due_display = phone_due.strftime("%Y/%m/%d")
                upload_due.fill(phone_due_display)
                upload_due.blur()
                phone_page.wait_for_timeout(200)
                phone_page.locator("#uploadPresets .preset-chip").filter(has_text="背诵单词").click()
                phone_page.locator("#uploadContent").fill("Unit 3 单词表")
                phone_page.locator("#uploadSubmit").click()
                phone_page.locator("#uploadSuccess").wait_for(state="visible")
                assert "背诵单词" in phone_page.locator("#uploadSuccessSummary").inner_text()

                # The board polls and should show the phone submission; the
                # typed YYYY/MM/DD date is stored as ISO YYYY-MM-DD.
                page.locator(".assignment-card").filter(has_text="背诵单词").first.wait_for()
                assert page.locator(".assignment-card").count() >= 3
                upload_assignments = [
                    item for item in fetch_json(base + "/api/board")["assignments"]
                    if item.get("title") == "背诵单词" and item.get("content") == "Unit 3 单词表"
                ]
                assert upload_assignments and upload_assignments[-1]["due_date"] == phone_due.isoformat()

                # 6b) Ensure the note density check has at least 8 *active*
                # assignments, including a long title that must auto-shrink
                # instead of ellipsis.  A second set of already-expired items
                # verifies they are hidden from the board and only live in
                # History.
                seed_titles = [
                    "寒假阅读清单（推荐书目与读后感要求）",
                    "密度测试 2",
                    "密度测试 3",
                    "密度测试 4",
                    "密度测试 5",
                ]
                long_content = (
                    "长内容完整显示验证："
                    + "请逐条完成下列任务并写清过程与依据，不得省略步骤；"
                    * 9
                    + "全部完成后交课代表检查。"
                )
                for title in seed_titles:
                    seed = json.dumps({
                        "title": title,
                        "scope": "all",
                        "content": long_content if title == "密度测试 5" else "用于验证便签一次完整显示 8 张卡片。",
                        "due_date": future_day,
                        "due_time": "07:50",
                    }).encode("utf-8")
                    request = urllib.request.Request(
                        base + "/api/assignments",
                        data=seed,
                        headers={"Content-Type": "application/json", "X-Homework-Board": "1"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        response.read()
                expired_seed_titles = [
                    "历史归档 1",
                    "历史归档 2",
                    "历史归档 3",
                    "历史归档 4",
                    "历史归档 5",
                ]
                for title in expired_seed_titles:
                    seed = json.dumps({
                        "title": title,
                        "scope": "all",
                        "content": "已截止作业只在历史中显示。",
                        "due_date": past_day,
                        "due_time": "07:50",
                    }).encode("utf-8")
                    request = urllib.request.Request(
                        base + "/api/assignments",
                        data=seed,
                        headers={"Content-Type": "application/json", "X-Homework-Board": "1"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        response.read()

                # Export endpoints return real PNG attachments (all + history).
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                for scope in ("all", "history"):
                    with opener.open(base + "/api/export/image?scope=" + scope, timeout=25) as response:
                        export_bytes = response.read()
                        assert response.headers.get_content_type() == "image/png"
                        assert "attachment" in (response.headers.get("Content-Disposition") or "")
                    assert export_bytes.startswith(b"\x89PNG\r\n\x1a\n")
                    assert len(export_bytes) > 5000

                # 6c) 设置 → 三方共阅: write-only token, save-and-sync against a
                # local mock portal, incremental push on edits + hourly full
                # calibration toggle, forced full push, status, copy/open link,
                # and no token echo anywhere.  The public H5 itself stays
                # “班级作业板” (no “三方共阅”/“家长查看”).
                fake_token = "smoke-" + secrets.token_hex(12)
                mock_url = f"http://127.0.0.1:{parent_mock.port}"
                page.locator("#settingsBtn").click()
                page.wait_for_function("document.querySelector('#settingsDialog')?.open === true")
                page.locator('[data-settings-tab="parent"]').click()
                page.locator('[data-settings-panel="parent"]').wait_for(state="visible")
                parent_panel_text = page.locator('[data-settings-panel="parent"]').inner_text()
                assert "三方共阅" in parent_panel_text
                assert "家长页" not in parent_panel_text
                assert page.locator("#parentSyncUrlInput").input_value() == "https://homework.fire-tnt.cn"
                assert page.locator("#parentSyncTokenInput").get_attribute("type") == "password"
                assert page.locator("#parentSyncSaveBtnText").inner_text() == "保存并同步"
                assert page.locator("#parentSyncRunBtnText").inner_text() == "立即同步"
                assert "打开三方共阅" in page.locator("#parentOpenPageBtn").inner_text()
                assert page.locator("#parentOpenPageBtn").get_attribute("href") == "https://homework.fire-tnt.cn/"
                assert page.locator("#parentSyncHourlySwitch").get_attribute("aria-checked") == "true"
                assert "尚未配置" in page.locator("#parentSyncTokenState").text_content()
                # Saving without a token is rejected before any network push.
                page.locator("#parentSyncSaveBtn").click()
                page.wait_for_function(
                    "document.querySelector('#parentSyncError')?.textContent.includes('推送令牌')"
                )
                assert "推送令牌" in page.locator("#parentSyncError").text_content()
                assert not parent_mock.push_requests()
                # Invalid URL is rejected client-side and never sends the token.
                page.locator("#parentSyncUrlInput").fill("ftp://example.com")
                page.locator("#parentSyncTokenInput").fill(fake_token)
                page.locator("#parentSyncSaveBtn").click()
                page.wait_for_function(
                    "document.querySelector('#parentSyncError')?.textContent.includes('http')"
                )
                assert "http" in page.locator("#parentSyncError").text_content()
                assert not parent_mock.push_requests()
                # Password field can be revealed for typing then masked again.
                page.locator("#parentSyncTokenToggleBtn").click()
                assert page.locator("#parentSyncTokenInput").get_attribute("type") == "text"
                assert page.locator("#parentSyncTokenInput").input_value() == fake_token
                page.locator("#parentSyncTokenToggleBtn").click()
                assert page.locator("#parentSyncTokenInput").get_attribute("type") == "password"
                # Save and sync to the local mock endpoint.
                page.locator("#parentSyncUrlInput").fill(mock_url)
                page.locator("#parentSyncSaveBtn").click()
                page.wait_for_function(
                    "document.querySelector('#parentSyncStatusTitle')?.textContent === '同步成功'",
                    timeout=25000,
                )
                pushes = wait_until(lambda: parent_mock.push_requests() or None, timeout=15)
                first_push = pushes[0]
                assert first_push["headers"].get("authorization") == "Bearer " + fake_token
                assert first_push["headers"].get("user-agent") == "ClassHomeworkBoard-ParentSync/1.0"
                assert "application/json" in (first_push["headers"].get("content-type") or "")
                payload = json.loads(first_push["body"].decode("utf-8"))
                payload_titles = [item["title"] for item in payload["assignments"]]
                assert "练习册" in payload_titles and "背诵单词" in payload_titles
                # Expired homework (seeded with a past due date) must never be
                # uploaded; the public page only shows unexpired assignments.
                expired_titles = [
                    title for title in payload_titles
                    if title.startswith("历史归档")
                ]
                assert not expired_titles, "已截止作业不应上传到三方共阅：" + str(expired_titles)
                assert "寒假阅读清单（推荐书目与读后感要求）" in payload_titles
                today_iso = date.today().isoformat()
                for item in payload["assignments"]:
                    assert not item["due_date"] or item["due_date"] >= today_iso
                    assert "author" not in item
                    assert "storage_name" not in item and "upload_dir" not in item
                payload_text = json.dumps(payload, ensure_ascii=False)
                assert fake_token not in payload_text
                assert "uploads" not in payload_text.lower()
                assert payload["class_name"]
                assert payload["images"], "带图作业应上传压缩后的图片"
                assert all(value["content_type"] == "image/jpeg" for value in payload["images"].values())
                # Token is write-only: input cleared, never echoed or stored.
                assert page.locator("#parentSyncTokenInput").input_value() == ""
                assert page.locator("#parentSyncTokenInput").get_attribute("type") == "password"
                assert "已配置" in page.locator("#parentSyncTokenState").text_content()
                assert fake_token not in page.content()
                storage_dump = page.evaluate(
                    "() => JSON.stringify({local: {...localStorage}, session: {...sessionStorage}})"
                )
                assert fake_token not in storage_dump
                assert page.locator("#parentSyncEnabledSwitch").get_attribute("aria-checked") == "true"
                assert page.locator("#parentOpenPageBtn").get_attribute("href") == mock_url + "/"
                meta_text = page.locator("#parentSyncStatusMeta").text_content()
                assert "作业" in meta_text and "图片" in meta_text
                assert page.locator("#parentSyncStatusTime").text_content().startswith("最后同步：")
                assert "从未同步" not in page.locator("#parentSyncStatusTime").text_content()
                # v1.5.0: relative sync time (刚刚 / N 秒前 / N 分钟前 …)
                # instead of an absolute timestamp; exact time stays in title.
                rel_time = page.locator("#parentSyncStatusTime").text_content().strip()
                assert re.match(r"^最后同步：(刚刚|\d+ 秒前|\d+ 分钟前)$", rel_time), rel_time
                assert page.locator("#parentSyncStatusTime").get_attribute("title"), "应保留精确同步时间提示"
                # Server responses never include the token.
                status = fetch_json(base + "/api/parent-sync/status")
                assert status["enabled"] is True and status["token_configured"] is True
                assert status["last"]["ok"] is True and status["last"]["skipped"] is False
                assert status["last"]["mode"] == "full"
                assert status["last"]["bytes"] > 1000
                assert fake_token not in json.dumps(status, ensure_ascii=False)
                settings_now = fetch_json(base + "/api/settings")
                assert settings_now["parent_sync_enabled"] is True
                assert settings_now["parent_sync_configured"] is True
                assert settings_now["parent_sync_hourly_full"] is True
                assert "parent_sync_token" not in settings_now
                assert fake_token not in json.dumps(settings_now, ensure_ascii=False)
                # Hourly full calibration is an optional persisted switch.  Toggle
                # it off and back on; the incremental checks below rely on it
                # being on (not due for another hour anyway).
                hourly = page.locator("#parentSyncHourlySwitch")
                hourly.click()
                wait_until(
                    lambda: fetch_json(base + "/api/settings")["parent_sync_hourly_full"] is False,
                    timeout=10,
                )
                hourly.click()
                wait_until(
                    lambda: fetch_json(base + "/api/settings")["parent_sync_hourly_full"] is True,
                    timeout=10,
                )
                assert hourly.get_attribute("aria-checked") == "true"
                # A local edit is pushed incrementally (only changed rows).
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                before = len(parent_mock.push_requests())
                base_revision = parent_mock.revision
                create_request = urllib.request.Request(
                    base + "/api/assignments",
                    data=json.dumps({
                        "title": "增量同步测试",
                        "scope": "all",
                        "content": "用于验证修改后及时增量推送。",
                        "due_date": future_day,
                        "due_time": "07:50",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Homework-Board": "1"},
                    method="POST",
                )
                with opener.open(create_request, timeout=10) as response:
                    created = json.loads(response.read())
                wait_until(lambda: len(parent_mock.push_requests()) > before, timeout=20)
                inc_payload = json.loads(parent_mock.push_requests()[-1]["body"].decode("utf-8"))
                assert inc_payload.get("mode") == "incremental"
                assert inc_payload.get("base_revision") == base_revision
                assert any(item["title"] == "增量同步测试" for item in inc_payload.get("upserts") or [])
                assert created["id"] in [
                    int(item) for item in inc_payload.get("order") or [] if str(item).isdigit()
                ]
                wait_until(
                    lambda: fetch_json(base + "/api/parent-sync/status")["last"]["mode"] == "incremental",
                    timeout=10,
                )
                inc_status = fetch_json(base + "/api/parent-sync/status")
                assert inc_status["last"]["ok"] is True and inc_status["last"]["bytes"] < 5000
                # Deleting an item is incremental too (deletes list).
                before = len(parent_mock.push_requests())
                base_revision = parent_mock.revision
                delete_request = urllib.request.Request(
                    base + "/api/assignments/" + str(created["id"]),
                    headers={"X-Homework-Board": "1"},
                    method="DELETE",
                )
                with opener.open(delete_request, timeout=10) as response:
                    response.read()
                wait_until(lambda: len(parent_mock.push_requests()) > before, timeout=20)
                del_payload = json.loads(parent_mock.push_requests()[-1]["body"].decode("utf-8"))
                assert del_payload.get("mode") == "incremental"
                assert del_payload.get("base_revision") == base_revision
                assert created["id"] in [
                    int(item) for item in del_payload.get("deletes") or [] if str(item).isdigit()
                ]
                # “立即同步” forces another push even when content is unchanged.
                before = len(parent_mock.push_requests())
                page.locator("#parentSyncRunBtn").click()
                wait_until(lambda: len(parent_mock.push_requests()) > before, timeout=15)
                page.wait_for_function(
                    "document.querySelector('#parentSyncStatusTitle')?.textContent === '同步成功'",
                    timeout=25000,
                )
                force_payload = json.loads(parent_mock.push_requests()[-1]["body"].decode("utf-8"))
                assert force_payload.get("mode") in (None, "full")
                assert "assignments" in force_payload
                wait_until(
                    lambda: fetch_json(base + "/api/parent-sync/status")["last"]["mode"] == "full",
                    timeout=10,
                )
                # “复制链接” copies the configured three-party-view root link.
                page.locator("#parentCopyUrlBtn").click()
                page.wait_for_function(
                    "document.querySelector('#toastStack')?.textContent.includes('三方共阅链接已复制')"
                )
                copied = page.evaluate("() => navigator.clipboard.readText()")
                assert copied == mock_url + "/"
                # “打开三方共阅” opens the configured URL in a new tab.
                with page.context.expect_page(timeout=10000) as popup_info:
                    page.locator("#parentOpenPageBtn").click()
                popup = popup_info.value
                popup.wait_for_load_state("domcontentloaded")
                assert popup.url == mock_url + "/"
                popup.close()
                # Turning the switch off stops syncing; “立即同步” explains why.
                page.locator("#parentSyncEnabledSwitch").click()
                page.wait_for_function(
                    "document.querySelector('#parentSyncEnabledSwitch')?.getAttribute('aria-checked') === 'false'"
                )
                page.wait_for_function(
                    "document.querySelector('#parentSyncStatusNote')?.textContent.includes('当前未启用')"
                )
                page.locator("#parentSyncRunBtn").click()
                page.wait_for_function(
                    "document.querySelector('#parentSyncError')?.textContent.includes('尚未启用')"
                )
                page.locator("#settingsDialog [data-close-dialog]").first.click()
                page.wait_for_timeout(250)

                # 7) Narrow desktop viewport must not cause horizontal overflow.
                desktop.close()
                narrow = browser.new_context(viewport={"width": 1366, "height": 768}, reduced_motion="reduce")
                narrow_page = narrow.new_page()
                narrow_page.goto(base + "/", wait_until="networkidle")
                narrow_page.wait_for_timeout(400)
                assert narrow_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                narrow_page.locator("#settingsBtn").click()
                narrow_page.locator("#settingsDialog [data-close-dialog]").first.click()
                narrow.close()

                # 8) Desktop sticky-note window: compact right-side panel, no chrome.
                # 3840×2160 at Windows 300% scaling: logical work area is about
                # 1280×680; the note is 620 logical px wide and 656 tall.  v1.4.0
                # keeps the width, stacks the full-width date + countdown bars,
                # and auto-fits the note height inside the selected tier.
                note = browser.new_context(viewport={"width": 620, "height": 656}, reduced_motion="reduce")
                install_weather_mock(note)
                note_page = note.new_page()
                note_page.set_default_timeout(15000)
                note_page.on("pageerror", lambda exc: errors.append(str(exc)))
                note_page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                note_page.goto(base + "/desktop", wait_until="networkidle")
                note_page.wait_for_timeout(400)
                assert note_page.locator(".desktop-page").count() == 1
                assert not note_page.locator("#guideDialog").evaluate("el => el.open")
                assert not note_page.locator(".topbar").is_visible()
                assert not note_page.locator(".sidebar").is_visible()
                assert note_page.locator(".desktop-clock").is_visible()
                assert note_page.locator("#desktopDock").is_visible()
                # The compact upload QR + caption “扫描二维码上传作业” sits at
                # the bottom-left and never overlaps the dock.
                assert note_page.locator("#desktopQrCard").is_visible()
                assert note_page.locator("#desktopQr").get_attribute("src").startswith("/api/qr.svg")
                qr_caption = note_page.locator(".desktop-qr-caption")
                assert qr_caption.is_visible()
                assert qr_caption.inner_text().strip() == "扫描二维码上传作业"
                qr_box = note_page.locator("#desktopQrCard").bounding_box()
                dock_box = note_page.locator("#desktopDock").bounding_box()
                assert qr_box and dock_box and qr_box["x"] + qr_box["width"] <= dock_box["x"]
                assert note_page.locator(".desktop-drag-grip").count() == 1
                assert note_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                # Archived homework is gone from the live note; only active
                # cards remain (8 active items were seeded).
                note_cards = note_page.locator(".assignment-card")
                assert note_cards.count() >= 8
                card_texts = note_cards.all_inner_texts()
                assert not any("历史归档" in text for text in card_texts), "已截止作业不应出现在便签"
                assert not any("已截止" in text for text in card_texts)
                # v1.5.0: each assignment card auto-selects a height tier
                # (medium=2U / large=3U / xlarge=4U, U = date-bar height) and
                # grows beyond 4U when needed to keep content complete.  The
                # two columns are balanced by real card heights (an odd card
                # count may leave one tier of difference).
                card_metrics = note_page.evaluate(
                    """() => {
                        const unit = document.querySelector("#desktopClock").getBoundingClientRect().height;
                        const cards = [...document.querySelectorAll(".assignment-card")];
                        const columns = [...document.querySelectorAll(".desktop-column")]
                            .map((node) => node.getBoundingClientRect().height);
                        return {
                            unit,
                            columns,
                            heights: cards.map((card) => card.getBoundingClientRect().height),
                        };
                    }"""
                )
                assert len(card_metrics["columns"]) == 2
                unit = card_metrics["unit"]
                assert abs(unit - 59.1875) <= 1.5, unit
                max_card = max(card_metrics["heights"])
                # Greedy two-column balancing must stay within one tallest card.
                assert abs(card_metrics["columns"][0] - card_metrics["columns"][1]) <= max_card + 4, card_metrics
                for height in card_metrics["heights"]:
                    assert height >= 2 * unit - 2, f"作业卡不应低于中档 2U：{height}"
                    snapped = min((2, 3, 4), key=lambda k: abs(height - k * unit))
                    assert abs(height - snapped * unit) <= 2.5 or height > 4 * unit - 2, (
                        f"作业卡高度应为 U 的整数倍（2U/3U/4U）或超过 4U 自然增高：{height} U={unit}"
                    )
                assert any(
                    abs(height - 2 * unit) <= 2.5
                    for height in card_metrics["heights"]
                ), card_metrics["heights"]
                assert any(
                    abs(height - 3 * unit) <= 2.5 or abs(height - 4 * unit) <= 2.5
                    for height in card_metrics["heights"]
                ), card_metrics["heights"]
                note_fit = note_page.evaluate(
                    """() => {
                        const page = document.querySelector(".desktop-page");
                        const content = document.querySelector("#contentMain");
                        const style = getComputedStyle(page);
                        const main = content.getBoundingClientRect();
                        const cards = [...document.querySelectorAll(".assignment-card")];
                        return {
                            noteH: parseFloat(style.getPropertyValue("--note-height")),
                            noteB: parseFloat(style.getPropertyValue("--note-bottom")),
                            gridScroll: content.scrollHeight,
                            gridClient: content.clientHeight,
                            fullCards: cards.filter((card) => {
                                const rect = card.getBoundingClientRect();
                                return rect.top >= main.top - 1 && rect.bottom <= main.bottom + 1;
                            }).length,
                        };
                    }"""
                )
                # v1.5.1: the note window fills the work area (fixed bottom at
                # 656 - 8 = 648), the dock/QR are pinned to that bottom edge and
                # overflowing cards scroll inside the content area.
                assert abs(note_fit["noteH"] - 632) <= 1.5, note_fit
                assert abs(note_fit["noteB"] - 648) <= 1.5, note_fit
                assert note_fit["fullCards"] >= 1, note_fit
                assert note_fit["gridScroll"] > note_fit["gridClient"] + 20, note_fit
                # Titles and bodies are shown in full (no ellipsis/clamp).
                title_fit = note_page.evaluate(
                    """() => {
                        const cards = [...document.querySelectorAll(".assignment-card")];
                        const card = cards.find((item) => item.textContent.includes("寒假阅读清单"));
                        if (!card) return null;
                        const title = card.querySelector(".card-title");
                        const body = card.querySelector(".card-content");
                        const read = (node) => {
                            if (!node) return null;
                            const style = getComputedStyle(node);
                            return {
                                scrollWidth: node.scrollWidth,
                                clientWidth: node.clientWidth,
                                scrollHeight: node.scrollHeight,
                                clientHeight: node.clientHeight,
                                textOverflow: style.textOverflow,
                                lineClamp: style.webkitLineClamp,
                            };
                        };
                        return {title: read(title), body: read(body), text: card.innerText};
                    }"""
                )
                assert title_fit, "没有找到长标题卡片"
                assert title_fit["title"]["scrollWidth"] <= title_fit["title"]["clientWidth"] + 1
                assert title_fit["title"]["scrollHeight"] <= title_fit["title"]["clientHeight"] + 1
                assert title_fit["title"]["textOverflow"] != "ellipsis"
                assert title_fit["title"]["lineClamp"] in ("none", "0", "unset", "")
                assert "用于验证便签一次完整显示" in title_fit["text"]
                assert title_fit["body"]["scrollHeight"] <= title_fit["body"]["clientHeight"] + 1
                long_fit = note_page.evaluate(
                    """() => {
                        const card = [...document.querySelectorAll(".assignment-card")]
                            .find((item) => item.textContent.includes("长内容完整显示验证"));
                        if (!card) return null;
                        const body = card.querySelector(".card-content");
                        return {
                            height: card.getBoundingClientRect().height,
                            bodyScroll: body.scrollHeight,
                            bodyClient: body.clientHeight,
                            text: card.innerText,
                        };
                    }"""
                )
                assert long_fit, "没有找到长正文卡片"
                assert long_fit["height"] > 4 * unit - 2, f"长正文卡片应超过 4U 完整显示：{long_fit}"
                assert long_fit["bodyScroll"] <= long_fit["bodyClient"] + 1
                assert "全部完成后交课代表检查" in long_fit["text"]
                top_boxes = note_page.evaluate(
                    """() => {
                        const rect = (node) => {
                            const box = node.getBoundingClientRect();
                            return {left: box.left, right: box.right, top: box.top, bottom: box.bottom, width: box.width};
                        };
                        const cards = [...document.querySelectorAll(".assignment-card")];
                        const grid = document.querySelector("#assignmentGrid");
                        return {
                            clock: rect(document.querySelector("#desktopClock")),
                            countdown: rect(document.querySelector("#countdownStrip")),
                            countdownCard: rect(document.querySelector(".countdown-card")),
                            firstCard: rect(cards[0]),
                            secondCard: rect(cards[1]),
                            grid: rect(grid),
                            mainTop: document.querySelector("#contentMain").getBoundingClientRect().top,
                        };
                    }"""
                )
                # Both top bars and the two-column card grid share the full
                # note content width (no more half-width side-by-side bars).
                for key in ("clock", "countdown"):
                    assert abs(top_boxes[key]["width"] - top_boxes["grid"]["width"]) <= 1
                    assert abs(top_boxes[key]["left"] - top_boxes["grid"]["left"]) <= 1
                    assert abs(top_boxes[key]["right"] - top_boxes["grid"]["right"]) <= 1
                clock_height = top_boxes["clock"]["bottom"] - top_boxes["clock"]["top"]
                countdown_height = top_boxes["countdown"]["bottom"] - top_boxes["countdown"]["top"]
                assert abs(clock_height - countdown_height) <= 1
                assert abs(clock_height - (top_boxes["countdownCard"]["bottom"] - top_boxes["countdownCard"]["top"])) <= 1
                assert top_boxes["clock"]["bottom"] < top_boxes["mainTop"]
                assert top_boxes["countdown"]["bottom"] < top_boxes["mainTop"]
                # Countdown strip sits below the date bar (stacked, not beside).
                assert top_boxes["clock"]["top"] < top_boxes["countdown"]["top"]
                assert abs(top_boxes["clock"]["left"] - top_boxes["countdown"]["left"]) <= 1
                assert note_page.locator(".card-inline-media").count() >= 1
                assert note_page.locator(".card-inline-thumb").first.is_visible()
                assert note_page.locator(".card-attachments").count() == 0
                date_row = note_page.evaluate(
                    """() => {
                        const date = document.querySelector("#desktopDateText");
                        const weather = document.querySelector("#desktopWeather");
                        return {
                            sameParent: date.parentElement === weather.parentElement,
                            rowClass: date.parentElement.className,
                            dateTop: date.getBoundingClientRect().top,
                            weatherTop: weather.getBoundingClientRect().top,
                            weatherHidden: weather.hidden,
                        };
                    }"""
                )
                assert date_row["sameParent"] and "desktop-date-row" in date_row["rowClass"]
                if not date_row["weatherHidden"]:
                    assert abs(date_row["dateTop"] - date_row["weatherTop"]) <= 8
                # Note cards have no edit/delete buttons and no lock icon;
                # clicking the card opens the editor, where lock/unlock lives.
                first_card = note_page.locator(".assignment-card").first
                assert first_card.locator(".card-actions").is_hidden()
                assert note_page.locator(".assignment-card .card-lock").count() == 0
                first_card.locator(".card-title").click()
                note_page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                assert note_page.locator("#assignmentDeleteBtn").is_visible()
                assert note_page.locator("#assignmentLockBtn").is_visible()
                assert note_page.locator("#assignmentLockBtnText").inner_text() == "锁定此作业"
                note_page.locator("#assignmentLockBtn").click()
                note_page.wait_for_function(
                    "document.querySelector('#assignmentLockBtnText')?.textContent === '解锁'"
                )
                assert note_page.locator("#assignmentLockNotice").is_visible()
                assert not note_page.locator("#assignmentSaveBtn").is_visible()
                assert not note_page.locator("#assignmentDeleteBtn").is_visible()
                assert note_page.locator("#assignmentBody").evaluate("el => el.inert") is True
                note_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(250)
                note_page.locator(".assignment-card.is-locked").wait_for()
                locked_card = note_page.locator(".assignment-card.is-locked").first
                assert locked_card.get_attribute("data-locked") == "1"
                assert locked_card.locator(".tag-locked").count() == 1
                # v1.5.0: the locked tag is an icon, not the “已锁定” text.
                locked_tag = locked_card.locator(".tag-locked").first
                assert locked_tag.locator("svg").count() == 1
                assert locked_tag.inner_text().strip() == ""
                assert locked_tag.get_attribute("aria-label") == "已锁定"
                assert "已锁定" not in locked_card.inner_text()
                locked_card.locator(".card-title").click()
                note_page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                assert note_page.locator("#assignmentLockBtnText").inner_text() == "解锁"
                assert note_page.locator("#assignmentLockNotice").is_visible()
                assert not note_page.locator("#assignmentSaveBtn").is_visible()
                assert not note_page.locator("#assignmentDeleteBtn").is_visible()
                assert note_page.locator("#assignmentBody").evaluate("el => el.inert") is True
                note_page.locator("#assignmentLockBtn").click()
                note_page.wait_for_function(
                    "document.querySelector('#assignmentLockBtnText')?.textContent === '锁定此作业'"
                )
                assert note_page.locator("#assignmentSaveBtn").is_visible()
                assert note_page.locator("#assignmentDeleteBtn").is_visible()
                assert note_page.locator("#assignmentBody").evaluate("el => el.inert") is False
                note_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(250)
                assert note_page.locator(".assignment-card.is-locked").count() == 0

                # 8b) v1.5.0 removed the window-height tier selector: the
                # window auto-fits its content, while each assignment card
                # picks its own tier (verified above).  The date/time card is
                # clickable and the old “天时” buttons are gone.
                note_page.locator("#desktopSettingsBtn").click()
                note_page.wait_for_function("document.querySelector('#settingsDialog')?.open === true")
                note_page.locator('[data-settings-tab="display"]').click()
                display_text = note_page.locator('[data-settings-panel="display"]').inner_text()
                assert "大屏模式" in display_text
                assert "普通窗口" not in display_text
                assert "便签高度" not in display_text
                assert note_page.locator("#noteHeightControl").count() == 0
                assert note_page.locator("#noteHeightReadout").count() == 0
                assert "自动" in display_text
                note_page.locator("#settingsDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(500)
                assert note_page.locator("#desktopAlmanacBtn").count() == 0
                assert note_page.locator(".desktop-clock").get_attribute("role") == "button"
                # v1.5.1 removed the visible “点击卡片查看今日天时” hint; the
                # whole clock card remains clickable.  Its time is enlarged and
                # horizontally centred in the note's date/time bar.
                assert note_page.locator(".desktop-clock-hint").count() == 0
                assert "点击卡片查看今日天时" not in note_page.locator("body").inner_text()
                note_clock = note_page.evaluate(
                    """() => {
                        const box = document.querySelector("#desktopClock").getBoundingClientRect();
                        const time = document.querySelector("#desktopTimeText");
                        const rect = time.getBoundingClientRect();
                        const cls = document.querySelector("#desktopClassName").getBoundingClientRect();
                        return {
                            fontSize: parseFloat(getComputedStyle(time).fontSize),
                            dx: Math.abs((rect.left + rect.right) / 2 - (box.left + box.right) / 2),
                            overlap: Math.min(rect.left, cls.right) > Math.max(rect.right, cls.left),
                            clockH: box.height,
                        };
                    }"""
                )
                assert note_clock["fontSize"] >= 30, note_clock
                assert note_clock["dx"] <= 2.5, note_clock
                assert not note_clock["overlap"], note_clock
                assert abs(note_clock["clockH"] - 59.2) <= 2, note_clock

                # 8c) Clicking the date/time card opens the offline almanac
                # (lunar date, solar term, sun position, geography fact) and
                # the v1.5.0 three-day weather forecast.
                note_page.locator("#desktopClock").click()
                note_page.wait_for_function("document.querySelector('#almanacDialog')?.open === true")
                note_page.wait_for_function(
                    "document.querySelector('#almanacBody')?.textContent.includes('太阳位置')",
                    timeout=15000,
                )
                almanac_text = note_page.locator("#almanacBody").inner_text()
                for needle in ("农历", "节气", "太阳位置", "日出", "日落", "正午太阳高度", "地理小知识", "未来天气", "今天", "明天", "后天"):
                    assert needle in almanac_text, f"今日天时缺少：{needle}"
                assert "生肖" in almanac_text
                assert "9°" in almanac_text or "9.4" in almanac_text or "最高" in almanac_text
                note_page.keyboard.press("Escape")
                note_page.wait_for_function("!document.querySelector('#almanacDialog')?.open")
                note_page.wait_for_timeout(250)

                # Card heights and the note's bottom edge stay consistent after
                # opening/closing the almanac; dock/QR follow the content edge.
                settled = note_page.evaluate(
                    """() => {
                        const page = document.querySelector(".desktop-page");
                        const style = getComputedStyle(page);
                        const box = (sel) => {
                            const r = document.querySelector(sel).getBoundingClientRect();
                            return {x: r.x, y: r.y, w: r.width, h: r.height, b: r.bottom, r: r.right, top: r.top};
                        };
                        return {
                            noteH: parseFloat(style.getPropertyValue("--note-height")),
                            noteB: parseFloat(style.getPropertyValue("--note-bottom")),
                            clock: box("#desktopClock"),
                            countdown: box("#countdownStrip"),
                            grid: box("#assignmentGrid"),
                            dock: box("#desktopDock"),
                            qr: box("#desktopQrCard"),
                        };
                    }"""
                )
                assert abs(settled["clock"]["top"] - 16) <= 1, "便签顶部应固定"
                assert abs(settled["countdown"]["w"] - settled["clock"]["w"]) <= 1
                assert abs(settled["grid"]["w"] - settled["clock"]["w"]) <= 1
                assert abs(settled["dock"]["b"] - 648) <= 2, "工具条应固定在便签/窗口底部"
                assert abs(settled["qr"]["b"] - 648) <= 2, "二维码应固定在便签/窗口底部"
                assert abs(settled["dock"]["b"] - settled["qr"]["b"]) <= 2, "工具条与二维码底边应对齐"
                assert abs(settled["noteB"] - 648) <= 1.5, settled

                # Dock and QR are attached to the note's bottom edge, which is
                # above the window bottom after auto-fit.
                dock_box = note_page.locator("#desktopDock").bounding_box()
                note_bottom = settled["noteB"]
                assert dock_box and abs((dock_box["y"] + dock_box["height"]) - note_bottom) <= 2
                assert note_bottom <= 656
                # v1.6.0: the modal mask is a solid tint, not a gradient.
                mask = note_page.evaluate(
                    "getComputedStyle(document.documentElement).getPropertyValue('--mask-gradient')"
                )
                assert "gradient" not in mask and "rgba" in mask
                assert note_page.locator("#desktopDock").is_visible()

                note_page.locator("#desktopAddBtn").click()
                dialog_box = note_page.locator("#assignmentDialog").bounding_box()
                assert dialog_box
                assert dialog_box["x"] >= 0 and dialog_box["y"] >= 0
                assert dialog_box["x"] + dialog_box["width"] <= 620
                assert dialog_box["y"] + dialog_box["height"] <= 656
                assert note_page.locator("#assignmentAuthor").count() == 0
                assert note_page.locator("#assignmentDueTime").input_value() == "07:50"
                assert note_page.locator("#assignmentDue").input_value() != ""
                # Invalid minute / six-digit year input is corrected instead of saved.
                due_time_input = note_page.locator("#assignmentDueTime")
                due_time_input.click()
                note_page.keyboard.press("Control+A")
                note_page.keyboard.type("1299")
                note_page.keyboard.press("Tab")
                note_page.wait_for_timeout(250)
                time_parts = due_time_input.input_value().split(":")
                assert len(time_parts) == 2
                assert 0 <= int(time_parts[0]) <= 23 and 0 <= int(time_parts[1]) <= 59
                due_date_input = note_page.locator("#assignmentDue")
                # All date inputs are text YYYY/MM/DD now (the old native date
                # input displayed YYYY/MM/日 in Chinese Windows).
                assert due_date_input.get_attribute("type") == "text"
                assert due_date_input.get_attribute("placeholder") == "YYYY/MM/DD"
                due_date_input.click()
                note_page.keyboard.press("Control+A")
                note_page.keyboard.type("2026/13/40")
                note_page.keyboard.press("Tab")
                note_page.wait_for_timeout(300)
                date_value = due_date_input.input_value()
                assert len(date_value) == 10 and date_value[4] == "/" and date_value[7] == "/"
                assert 2000 <= int(date_value[:4]) <= 2100
                assert "日期无效" in note_page.locator("#toastStack").inner_text()
                # Single-digit month/day typing (2027/2/3) is valid and is
                # clamped to 2027/02/03 on blur instead of being rejected.
                due_date_input.click()
                note_page.keyboard.press("Control+A")
                note_page.keyboard.type("2027/2/3")
                note_page.keyboard.press("Tab")
                note_page.wait_for_timeout(300)
                assert due_date_input.input_value() == "2027/02/03", due_date_input.input_value()
                assert due_date_input.get_attribute("data-invalid") in (None, "")
                assert "日期无效" not in note_page.locator("#formError").inner_text()
                # A valid typed YYYY/MM/DD value is accepted and shown in the
                # same format.
                due_date_input.click()
                note_page.keyboard.press("Control+A")
                note_page.keyboard.type("2027/01/15")
                note_page.keyboard.press("Tab")
                note_page.wait_for_timeout(250)
                assert due_date_input.input_value() == "2027/01/15"
                # "今天" + default 07:50 would already be expired when the
                # smoke runs in the evening; expired items are intentionally
                # hidden from the board, so pick tomorrow to keep it active.
                note_page.locator('[data-due-quick="tomorrow"]').click()
                note_page.locator('[data-time-quick="default"]').click()
                note_page.locator("#assignmentPresets .preset-chip").filter(has_text="练习册").click()
                # v1.5.0: a new assignment starts without a default subject;
                # pick one (or switch to 全科) after starting from the preset.
                note_page.locator("#assignmentSubjects [data-subject-pick='chinese']").click()
                note_page.locator("#assignmentContent").fill("桌面便签测试")
                note_page.locator("#assignmentSaveBtn").click()
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.wait_for()
                # v1.5.1: after adding homework the note must settle instantly —
                # no flicker/opacity fade, no note-height oscillation, no card
                # layout dance.  Sample the live layout for ~2.6s across the
                # 2.5s board poll boundary.
                flicker = note_page.evaluate(
                    """async () => {
                        const frames = [];
                        const t0 = performance.now();
                        while (performance.now() - t0 < 2600) {
                            const page = document.querySelector(".desktop-page");
                            const style = getComputedStyle(page);
                            const cards = [...document.querySelectorAll(".assignment-card")];
                            frames.push({
                                noteH: parseFloat(style.getPropertyValue("--note-height")),
                                noteB: parseFloat(style.getPropertyValue("--note-bottom")),
                                count: cards.length,
                                opacities: cards.map((card) => getComputedStyle(card).opacity),
                                heights: cards.map((card) => Math.round(card.getBoundingClientRect().height * 10) / 10),
                            });
                            await new Promise((resolve) => setTimeout(resolve, 80));
                        }
                        return frames;
                    }"""
                )
                assert len(flicker) >= 20, len(flicker)
                assert {round(frame["noteH"], 1) for frame in flicker} == {632.0}, sorted({f["noteH"] for f in flicker})
                assert {round(frame["noteB"], 1) for frame in flicker} == {648.0}, sorted({f["noteB"] for f in flicker})
                assert all(op == "1" for frame in flicker for op in frame["opacities"]), "卡片不应反复淡入淡出"
                assert len({tuple(frame["heights"]) for frame in flicker}) == 1, "添加后卡片高度不应持续抖动"
                # Delete is available inside the edit dialog (no trash button on the note).
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.locator(".card-content").click()
                note_page.locator("#assignmentDeleteBtn").click()
                assert note_page.locator("#confirmDialog").evaluate("el => el.open")
                note_page.locator("#confirmOkBtn").click()
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.wait_for(state="detached")

                # History timeline: the archived expired items live here (and
                # were absent from the live note above), PNG export, opening.
                note_page.locator("#desktopHistoryBtn").click()
                note_page.wait_for_function("document.querySelector('#historyDialog')?.open === true")
                assert note_page.locator(".history-item").count() >= 5
                assert "已截止" in note_page.locator("#historyCount").inner_text()
                assert "历史时间轴" in note_page.locator("#historyExportBtn").inner_text()
                assert "仅包含已截止" in note_page.locator("#historyDialog").inner_text()
                history_text = note_page.locator(".history-item").all_inner_texts()
                for title in ("历史归档 1", "历史归档 2", "历史归档 3", "历史归档 4", "历史归档 5"):
                    assert any(title in text for text in history_text), f"历史中缺少 {title}"
                # v1.5.0: polling must not re-render the open history dialog or
                # reset its scroll position / focus.
                hist_state = note_page.evaluate(
                    """() => {
                        const body = document.querySelector("#historyBody");
                        body.scrollTop = 120;
                        const first = document.querySelector(".history-item");
                        first.focus();
                        window.__historyMutations = 0;
                        window.__historyObserver = new MutationObserver((records) => {
                            window.__historyMutations += records.length;
                        });
                        window.__historyObserver.observe(body, {childList: true, subtree: true});
                        return {scrollTop: body.scrollTop, active: document.activeElement === first};
                    }"""
                )
                note_page.wait_for_timeout(3400)
                hist_after = note_page.evaluate(
                    """() => {
                        window.__historyObserver.disconnect();
                        return {
                            mutations: window.__historyMutations,
                            scrollTop: document.querySelector("#historyBody").scrollTop,
                            active: document.activeElement === document.querySelector(".history-item"),
                        };
                    }"""
                )
                assert hist_after["mutations"] == 0, f"历史弹窗不应轮询重绘：{hist_after}"
                assert abs(hist_after["scrollTop"] - hist_state["scrollTop"]) <= 2, (hist_state, hist_after)
                assert hist_after["active"], "历史重绘后焦点应保持"
                with note_page.expect_download(timeout=20000) as history_download:
                    note_page.locator("#historyExportBtn").click()
                assert history_download.value.suggested_filename.endswith(".png")
                note_page.locator(".history-item").first.click()
                note_page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                assert not note_page.locator("#historyDialog").evaluate("el => el.open")
                note_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(250)

                note_page.locator("#desktopSettingsBtn").click()
                assert note_page.locator("#windowModeControl").is_visible()
                assert "大屏模式" in note_page.locator("#windowModeControl").inner_text()
                assert "普通窗口" not in note_page.locator("#windowModeControl").inner_text()
                assert note_page.locator(".window-size-section").is_visible()
                assert not note_page.locator("#windowFullscreenBtn").is_visible()
                assert note_page.locator("#weatherCityInput").count() == 1
                feedback = note_page.locator(".settings-tab-external")
                assert feedback.get_attribute("href") == "https://support.fire-tnt.cn/class"
                assert feedback.get_attribute("target") == "_blank"
                note_page.locator('[data-settings-tab="about"]').click()
                assert note_page.locator('.about-item[href*="support"]').count() == 0
                assert note_page.locator(".about-author-logo").get_attribute("href") == "https://fire-tnt.cn"
                assert note_page.locator(".about-author-logo img").get_attribute("src").startswith(
                    "/static/img/bd1bwg-wordmark.svg"
                )
                note_page.locator("#settingsDialog [data-close-dialog]").first.click()
                # Re-open onboarding from settings.
                note_page.locator("#desktopSettingsBtn").click()
                note_page.wait_for_function("document.querySelector('#settingsDialog')?.open === true")
                note_page.locator("#settingsGuideBtn").click()
                note_page.wait_for_function("document.querySelector('#guideDialog')?.open === true")
                assert not note_page.locator("#settingsDialog").evaluate("el => el.open")
                note_page.locator("#guideDialog [data-close-dialog]").click()
                note_page.wait_for_timeout(300)

                note_page.locator("#desktopQrCard").click()
                assert note_page.locator("#qrDialog").evaluate("el => el.open")
                note_page.locator("#qrDialog [data-close-dialog]").first.click()
                note_page.locator("#desktopQrBtn").click()
                assert note_page.locator("#qrDialog").evaluate("el => el.open")
                note_page.locator("#qrDialog [data-close-dialog]").first.click()
                note.close()

                # v1.5.0: with no homework the note must shrink to its content
                # and keep the dock + QR at the note's bottom edge (not pinned
                # to the screen bottom).  Uses a second isolated empty server.
                empty_port = free_port()
                empty_proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(ROOT / "app.py"),
                        "--no-window",
                        "--port",
                        str(empty_port),
                        "--data-dir",
                        str(Path(tmp) / "empty-data"),
                    ],
                    cwd=ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                try:
                    wait_for_health(empty_port)
                    empty_ctx = browser.new_context(viewport={"width": 620, "height": 656}, reduced_motion="reduce")
                    empty_page = empty_ctx.new_page()
                    empty_page.set_default_timeout(15000)
                    empty_page.on("pageerror", lambda exc: errors.append(str(exc)))
                    empty_page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                    empty_page.goto(f"http://127.0.0.1:{empty_port}/desktop", wait_until="networkidle")
                    empty_page.wait_for_timeout(650)
                    assert empty_page.locator(".empty-state").is_visible()
                    empty_layout = empty_page.evaluate(
                        """() => {
                            const page = document.querySelector(".desktop-page");
                            const style = getComputedStyle(page);
                            const box = (sel) => {
                                const r = document.querySelector(sel).getBoundingClientRect();
                                return {b: r.bottom, top: r.top, h: r.height};
                            };
                            return {
                                noteH: parseFloat(style.getPropertyValue("--note-height")),
                                noteB: parseFloat(style.getPropertyValue("--note-bottom")),
                                dock: box("#desktopDock"),
                                qr: box("#desktopQrCard"),
                                empty: box(".empty-state"),
                            };
                        }"""
                    )
                    # v1.5.1: even with no homework, the window fills the work
                    # area and the dock + QR stay pinned to its bottom edge.
                    assert abs(empty_layout["noteH"] - 632) <= 1.5, empty_layout
                    assert abs(empty_layout["noteB"] - 648) <= 1.5, empty_layout
                    assert empty_layout["empty"]["b"] < empty_layout["dock"]["top"] + 20, empty_layout
                    assert abs(empty_layout["dock"]["b"] - 648) <= 2, empty_layout
                    assert abs(empty_layout["qr"]["b"] - 648) <= 2, empty_layout
                    assert "点击卡片查看今日天时" not in empty_page.locator("body").inner_text()
                    empty_ctx.close()
                finally:
                    empty_proc.terminate()
                    try:
                        empty_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        empty_proc.kill()

                # v1.5.0 大屏模式 (classic) checks on a fresh 1440×900 context:
                # class name main title / brand subtitle, enlarged tags, click
                # card to edit, clock card opens 今日天时 with forecast, and the
                # sidebar+QR hide/show toggle persisted via classic_sidebar_hidden.
                classic = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    reduced_motion="reduce",
                )
                install_weather_mock(classic)
                classic_page = classic.new_page()
                classic_page.set_default_timeout(15000)
                classic_page.on("pageerror", lambda exc: errors.append(str(exc)))
                classic_page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                classic_page.goto(base + "/", wait_until="networkidle")
                classic_page.wait_for_timeout(800)
                assert classic_page.locator("#brandTitle").inner_text() == "高二（3）班"
                assert classic_page.locator("#brandSub").inner_text() == "班级作业板"
                assert classic_page.locator("#clockAlmanacBtn").count() == 0
                classic_tag_font = classic_page.evaluate(
                    """() => {
                        const tag = document.querySelector(".assignment-card .tag-subject");
                        return tag ? parseFloat(getComputedStyle(tag).fontSize) : 0;
                    }"""
                )
                assert classic_tag_font >= 12.5, f"大屏模式标签应放大：{classic_tag_font}"
                # Clicking a card (body) opens the editor; the edit/delete
                # controls stop propagation so they keep working.
                classic_card = classic_page.locator(".assignment-card").filter(has_text="函数专题").first
                classic_card.locator(".card-content").click()
                classic_page.wait_for_function("document.querySelector('#assignmentDialog')?.open === true")
                classic_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                classic_page.wait_for_timeout(250)
                # Clock card click opens 今日天时 (no “天时” button) + forecast.
                classic_page.locator("#clockBox").click()
                classic_page.wait_for_function("document.querySelector('#almanacDialog')?.open === true")
                classic_page.wait_for_function(
                    "document.querySelector('#almanacBody')?.textContent.includes('未来天气')",
                    timeout=15000,
                )
                classic_almanac = classic_page.locator("#almanacBody").inner_text()
                assert "太阳位置" in classic_almanac and "今天" in classic_almanac and "后天" in classic_almanac
                classic_page.keyboard.press("Escape")
                classic_page.wait_for_function("!document.querySelector('#almanacDialog')?.open")
                classic_page.wait_for_timeout(200)
                # Hide/show sidebar + QR and persist across reload.
                assert classic_page.locator(".sidebar").is_visible()
                assert classic_page.locator("#uploadCard").is_visible()
                width_before = classic_page.locator("#assignmentGrid").bounding_box()["width"]
                assert classic_page.locator("#sidebarToggleBtn").get_attribute("aria-pressed") == "false"
                classic_page.locator("#sidebarToggleBtn").click()
                classic_page.wait_for_function("document.body.classList.contains('is-sidebar-hidden')")
                classic_page.wait_for_timeout(300)
                assert not classic_page.locator(".sidebar").is_visible()
                assert not classic_page.locator("#uploadCard").is_visible()
                assert classic_page.locator("#sidebarToggleBtn").get_attribute("aria-pressed") == "true"
                assert "显示侧边栏" in classic_page.locator("#sidebarToggleBtn").get_attribute("title")
                width_after = classic_page.locator("#assignmentGrid").bounding_box()["width"]
                assert width_after > width_before + 80, (width_before, width_after)
                assert classic_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                classic_page.reload(wait_until="networkidle")
                classic_page.wait_for_timeout(700)
                assert classic_page.evaluate("document.body.classList.contains('is-sidebar-hidden')")
                assert not classic_page.locator(".sidebar").is_visible()
                assert classic_page.locator("#sidebarToggleBtn").get_attribute("aria-pressed") == "true"
                classic_page.locator("#sidebarToggleBtn").click()
                classic_page.wait_for_function("!document.body.classList.contains('is-sidebar-hidden')")
                classic_page.wait_for_timeout(250)
                assert classic_page.locator(".sidebar").is_visible()
                assert classic_page.locator("#uploadCard").is_visible()
                assert classic_page.locator("#sidebarToggleBtn").get_attribute("aria-pressed") == "false"
                classic.close()

                if errors:
                    raise AssertionError("浏览器控制台出现错误：" + "\n".join(errors))
                browser.close()
            print("BROWSER_SMOKE_OK")
            return 0
        finally:
            parent_mock.stop()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())

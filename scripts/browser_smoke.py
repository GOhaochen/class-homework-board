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
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, timedelta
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


def main() -> int:
    from playwright.sync_api import sync_playwright

    port = free_port()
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
            assert board_meta["app"]["version"] == "1.2.0"
            assert board_meta["default_due_time"] == "07:50"
            assert board_meta["settings"]["default_due_time"] == "07:50"
            past_day = (date.today() - timedelta(days=2)).isoformat()
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                desktop = browser.new_context(viewport={"width": 1920, "height": 1080}, reduced_motion="reduce")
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

                # 3) Add a countdown.
                page.locator("#countdownBtn").click()
                page.locator("#countdownTitleInput").fill("期末考试")
                page.locator("#countdownDateInput").fill("2026-12-28")
                page.locator("#countdownSaveBtn").click()
                page.locator(".countdown-card").filter(has_text="期末考试").first.wait_for()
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
                page.locator('[data-settings-tab="display"]').click()
                page.locator("#defaultDueTimeInput").fill("07:50")
                page.locator("#saveDefaultDueTimeBtn").click()
                page.wait_for_function(
                    "document.querySelector('#defaultDueTimeHint').textContent.includes('07:50')"
                )
                page.locator('[data-settings-tab="about"]').click()
                assert page.locator("#aboutVersionInline").inner_text() == "1.2.0"
                page.locator("#settingsDialog [data-close-dialog]").first.click()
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
                phone_page.locator("#uploadPresets .preset-chip").filter(has_text="背诵单词").click()
                phone_page.locator("#uploadContent").fill("Unit 3 单词表")
                phone_page.locator("#uploadSubmit").click()
                phone_page.locator("#uploadSuccess").wait_for(state="visible")
                assert "背诵单词" in phone_page.locator("#uploadSuccessSummary").inner_text()

                # The board polls and should show the phone submission.
                page.locator(".assignment-card").filter(has_text="背诵单词").first.wait_for()
                assert page.locator(".assignment-card").count() >= 3

                # 6b) Ensure the note density check has at least 8 assignments,
                # including a long title that must auto-shrink instead of ellipsis.
                seed_titles = [
                    "寒假阅读清单（推荐书目与读后感要求）",
                    "密度测试 2",
                    "密度测试 3",
                    "密度测试 4",
                    "密度测试 5",
                ]
                for title in seed_titles:
                    seed = json.dumps({
                        "title": title,
                        "scope": "all",
                        "content": "用于验证便签一次完整显示 8 张卡片。",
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
                # 1280×680. The note is a full-height right strip: at most half
                # the width (620) and 656 tall (24px top margin, bottom flush).
                note = browser.new_context(viewport={"width": 620, "height": 656}, reduced_motion="reduce")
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
                # The compact upload QR is pinned to the bottom-left and never
                # overlaps the dock; the dock button still opens the dialog.
                assert note_page.locator("#desktopQrCard").is_visible()
                assert note_page.locator("#desktopQr").get_attribute("src").startswith("/api/qr.svg")
                qr_box = note_page.locator("#desktopQrCard").bounding_box()
                dock_box = note_page.locator("#desktopDock").bounding_box()
                assert qr_box and dock_box and qr_box["x"] + qr_box["width"] <= dock_box["x"]
                assert note_page.locator(".desktop-drag-grip").count() == 1
                assert note_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                full_cards = note_page.evaluate(
                    """() => {
                        const main = document.querySelector("#contentMain").getBoundingClientRect();
                        return [...document.querySelectorAll(".assignment-card")].filter((card) => {
                            const rect = card.getBoundingClientRect();
                            return rect.top >= main.top - 1 && rect.bottom <= main.bottom + 1;
                        }).length;
                    }"""
                )
                assert full_cards >= 8, f"便签只完整显示 {full_cards} 张卡片，标准要求至少 8 张"
                title_fit = note_page.evaluate(
                    """() => {
                        const node = [...document.querySelectorAll(".card-title")]
                            .find((item) => item.textContent.includes("寒假阅读清单"));
                        if (!node) return null;
                        const style = getComputedStyle(node);
                        return {
                            scrollWidth: node.scrollWidth,
                            clientWidth: node.clientWidth,
                            fontSize: parseFloat(style.fontSize),
                            textOverflow: style.textOverflow,
                            wrapped: node.classList.contains("is-title-wrapped"),
                        };
                    }"""
                )
                assert title_fit, "没有找到长标题卡片"
                assert title_fit["scrollWidth"] <= title_fit["clientWidth"] + 1
                assert title_fit["fontSize"] < 16
                assert title_fit["textOverflow"] != "ellipsis"
                assert not title_fit["wrapped"]
                top_boxes = note_page.evaluate(
                    """() => {
                        const rect = (node) => {
                            const box = node.getBoundingClientRect();
                            return {left: box.left, right: box.right, top: box.top, bottom: box.bottom, width: box.width};
                        };
                        const cards = [...document.querySelectorAll(".assignment-card")];
                        return {
                            clock: rect(document.querySelector("#desktopClock")),
                            countdown: rect(document.querySelector("#countdownStrip")),
                            countdownCard: rect(document.querySelector(".countdown-card")),
                            firstCard: rect(cards[0]),
                            secondCard: rect(cards[1]),
                            mainTop: document.querySelector("#contentMain").getBoundingClientRect().top,
                        };
                    }"""
                )
                assert abs(top_boxes["clock"]["width"] - top_boxes["firstCard"]["width"]) <= 1
                assert abs(top_boxes["countdown"]["width"] - top_boxes["firstCard"]["width"]) <= 1
                assert abs(top_boxes["clock"]["left"] - top_boxes["firstCard"]["left"]) <= 1
                assert abs(top_boxes["countdown"]["right"] - top_boxes["secondCard"]["right"]) <= 1
                clock_height = top_boxes["clock"]["bottom"] - top_boxes["clock"]["top"]
                countdown_height = top_boxes["countdown"]["bottom"] - top_boxes["countdown"]["top"]
                assert abs(clock_height - countdown_height) <= 1
                assert abs(clock_height - (top_boxes["countdownCard"]["bottom"] - top_boxes["countdownCard"]["top"])) <= 1
                assert top_boxes["clock"]["bottom"] < top_boxes["mainTop"]
                assert top_boxes["countdown"]["bottom"] < top_boxes["mainTop"]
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
                # Dock is attached to the bottom edge of the note window.
                dock_box = note_page.locator("#desktopDock").bounding_box()
                assert dock_box and abs((dock_box["y"] + dock_box["height"]) - 656) <= 1
                # The modal mask is a gradient, not a black overlay.
                mask = note_page.evaluate(
                    "getComputedStyle(document.documentElement).getPropertyValue('--mask-gradient')"
                )
                assert "linear-gradient" in mask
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
                due_date_input.click()
                note_page.keyboard.press("Control+A")
                note_page.keyboard.type("1234561201")
                note_page.keyboard.press("Tab")
                note_page.wait_for_timeout(300)
                date_value = due_date_input.input_value()
                assert len(date_value) == 10 and date_value[4] == "-" and date_value[7] == "-"
                assert 2000 <= int(date_value[:4]) <= 2100
                assert "日期无效" in note_page.locator("#toastStack").inner_text()
                note_page.locator('[data-due-quick="today"]').click()
                note_page.locator('[data-time-quick="default"]').click()
                note_page.locator("#assignmentPresets .preset-chip").filter(has_text="练习册").click()
                note_page.locator("#assignmentContent").fill("桌面便签测试")
                note_page.locator("#assignmentSaveBtn").click()
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.wait_for()
                # Delete is available inside the edit dialog (no trash button on the note).
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.locator(".card-content").click()
                note_page.locator("#assignmentDeleteBtn").click()
                assert note_page.locator("#confirmDialog").evaluate("el => el.open")
                note_page.locator("#confirmOkBtn").click()
                note_page.locator(".assignment-card").filter(has_text="桌面便签测试").first.wait_for(state="detached")

                # History timeline: expired items, PNG export and opening one.
                note_page.locator("#desktopHistoryBtn").click()
                note_page.wait_for_function("document.querySelector('#historyDialog')?.open === true")
                assert note_page.locator(".history-item").count() >= 5
                assert "已截止" in note_page.locator("#historyCount").inner_text()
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

                if errors:
                    raise AssertionError("浏览器控制台出现错误：" + "\n".join(errors))
                browser.close()
            print("BROWSER_SMOKE_OK")
            return 0
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())

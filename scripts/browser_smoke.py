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
                page.locator("#settingsDialog [data-close-dialog]").first.click()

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
                        "due_date": "2026-12-23",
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
                # The floating QR card is hidden in the dense note; the dock
                # button remains the way to open it at the screen bottom.
                assert not note_page.locator("#desktopQrCard").is_visible()
                assert note_page.locator("#desktopQr").get_attribute("src").startswith("/api/qr.svg")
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
                assert top_boxes["clock"]["bottom"] < top_boxes["mainTop"]
                assert top_boxes["countdown"]["bottom"] < top_boxes["mainTop"]
                assert note_page.locator(".tag-att-count").count() >= 1
                assert note_page.locator(".tag-att-count").first.is_visible()
                assert not note_page.locator(".card-attachments").first.is_visible()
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
                # Note cards: no edit/delete buttons; click edits; lock prevents it.
                first_card = note_page.locator(".assignment-card").first
                assert first_card.locator(".card-actions").is_hidden()
                assert first_card.locator(".card-lock").is_visible()
                first_card.locator(".card-content").click()
                assert note_page.locator("#assignmentDialog").evaluate("el => el.open")
                assert note_page.locator("#assignmentDeleteBtn").is_visible()
                note_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(200)
                first_card.locator(".card-lock").click()
                note_page.locator(".assignment-card.is-locked").wait_for()
                locked_card = note_page.locator(".assignment-card.is-locked").first
                assert locked_card.get_attribute("data-locked") == "1"
                locked_card.locator(".card-content").click()
                note_page.wait_for_timeout(300)
                assert not note_page.locator("#assignmentDialog").evaluate("el => el.open")
                assert "已锁定" in note_page.locator("#toastStack").inner_text()
                locked_card.locator(".card-lock").click()
                note_page.wait_for_function("() => !document.querySelector('.assignment-card.is-locked')")
                note_page.wait_for_timeout(250)
                note_page.locator(".assignment-card").first.locator(".card-content").click()
                assert note_page.locator("#assignmentDialog").evaluate("el => el.open")
                note_page.locator("#assignmentDialog [data-close-dialog]").first.click()
                note_page.wait_for_timeout(200)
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

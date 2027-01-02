# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Static checks for the parent page brand cleanup and BD1BWG footer branding."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CF = ROOT / "cloudflare-parent"
PUBLIC = CF / "public"
FUNCTIONS = CF / "functions"
REPO_WORDMARK = ROOT / "homework_board" / "static" / "img" / "bd1bwg-wordmark.svg"
UPLOAD_HTML = ROOT / "homework_board" / "templates" / "upload.html"
UPLOAD_CSS = ROOT / "homework_board" / "static" / "css" / "upload.css"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_parent_h5_brand_and_footer():
    html = read(PUBLIC / "parent.html")
    css = read(PUBLIC / "parent.css")

    # The parent page keeps only the product name; the old suffix and the
    # settings-only rename must not leak into the H5 page.
    assert "<title>班级作业板</title>" in html
    assert (
        '<span class="brand"><img src="/icon.png" alt="" width="28" height="28"><span>班级作业板</span></span>'
        in html
    )
    for term in ("家长查看", "家长只读", "家长页", "家长端", "三方共阅", "家长 · 学生 · 老师 共用"):
        assert term not in html

    # v1.6: flat deep-green hero, no gradients/glow, no decorative kicker,
    # no fake online dot, and no duplicated count badge / colored left bar.
    assert "--topbar-bg: #163F35" in css
    assert "--paper: #F1F4F1" in css
    assert "--surface: #FFFFFF" in css
    assert "--brand: #1B4D3F" in css
    assert "linear-gradient" not in css
    assert "radial-gradient" not in css
    assert "hero-glow" not in html and "hero-glow" not in css
    assert "hero-kicker" not in html and "hero-kicker" not in css
    assert "今日作业" not in html
    assert "sync-dot" not in html and "sync-dot" not in css
    assert "activeBadge" not in html
    assert "count-badge" not in css
    assert ".card::before" not in css
    assert "card-in" not in css and "lightbox-in" not in css
    assert "animation: card-in" not in css

    # Hero stats: plain count + plain sync text from real snapshot data.
    # The fallback title is a page title, not a second product name (the brand
    # row above already carries 班级作业板).
    assert '<h1 id="className">作业查看</h1>' in html
    assert (
        '<span class="stat" id="activeStat" hidden><strong id="activeCount">0</strong> 项待完成</span>'
        in html
    )
    assert '<span class="sync-text" id="syncChip"><span id="syncText">正在同步…</span></span>' in html
    assert 'class="refresh-btn" id="refreshBtn"' in html
    assert ".refresh-btn:focus-visible" in css

    # Cards: white surface, plain due text (today/tomorrow emphasized), no
    # colored left bar, no subject-tinted card background.
    assert "background: var(--surface)" in css
    assert ".due-time.is-today" in css and ".due-time.is-soon" in css
    assert ".due-time.is-overdue { color: var(--danger); }" in css
    assert "--subject-ink" in css
    assert ".card-images" in css

    # Mobile 1 column, desktop 2 columns; footer facts use flex gap instead of "·".
    assert "grid-template-columns: minmax(0, 1fr)" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in css
    assert ">只读<" in html
    assert ">仅显示未截止作业<" in html
    assert ">不展示学生个人信息<" in html
    assert "仅查看 · " not in html
    assert "最后同步" not in html  # sync time lives once, in the hero
    assert "footer-sync" not in html and "footer-sync" not in css
    assert ".footer-facts" in css
    assert "gap: 2px 14px" in css

    # Empty and error states stay explicit; refresh/retry actions stay reachable.
    assert "暂无待完成作业" in html
    assert "已截止的作业不会显示" in html
    assert 'id="retryBtn"' in html and "重新加载" in html
    assert 'id="emptyRetryBtn"' in html

    # Footer brand row: local wordmark, safe external link, readable label.
    assert "Made by" in html
    assert 'href="https://fire-tnt.cn"' in html
    assert 'target="_blank"' in html and 'rel="noopener"' in html
    assert 'aria-label="BD1BWG，点击访问 fire-tnt.cn"' in html
    assert 'src="/bd1bwg-wordmark.svg"' in html
    assert 'alt="BD1BWG"' in html
    assert ".footer-brand" in css and ".footer-brand-link img" in css
    assert ".brand-sub" not in css and ".brand-text" not in css


def test_parent_h5_static_csp_compatible():
    html = read(PUBLIC / "parent.html")
    # No inline scripts/handlers or external CSS/JS/fonts: the page must work
    # with the strict CSP served by the /p/<token> function and static host.
    assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) is None
    assert re.search(r"\son[a-z]+\s*=", html, re.I) is None
    for src in re.findall(r'(?:src|href)="([^"]+)"', html):
        if src.startswith("https://fire-tnt.cn"):
            continue  # brand link only; no external resources are loaded
        assert src.startswith("/"), src
    assert html.count("<script src=\"/parent.js\"></script>") == 1


def test_wordmark_asset_is_local_safe_and_csp_allowed():
    public_wordmark = PUBLIC / "bd1bwg-wordmark.svg"
    assert public_wordmark.is_file()
    assert public_wordmark.read_bytes() == REPO_WORDMARK.read_bytes()

    svg = read(public_wordmark)
    lowered = svg.lower()
    assert "<script" not in lowered
    assert "javascript:" not in lowered
    assert "<foreignobject" not in lowered
    assert not re.search(r'(?:href|src)\s*=\s*["\']https?://', svg, re.I)
    assert not re.search(r"\son[a-z]+\s*=", svg, re.I)

    # Both the static host rule and the /p/<token> function allow same-origin images.
    headers = read(PUBLIC / "_headers")
    page_fn = read(FUNCTIONS / "p" / "[token].js")
    for policy in (headers, page_fn):
        assert re.search(r"img-src\s+'self'", policy)


def test_parent_js_copy_is_neutral():
    js = read(PUBLIC / "parent.js")
    assert "家长" not in js
    assert "三方共阅" not in js
    assert 'document.title = className + " · 作业"' in js
    assert "已截止的作业不会显示" in js
    assert "暂无待完成作业" in js
    assert "同步于 " in js
    assert "最后同步" not in js  # only one sync time on the page (hero)
    assert "footerSync" not in js
    assert "activeStat.hidden = true" in js  # no fake 0 when the first load fails
    assert "已截止 · " not in js  # metadata no longer stacks "·" separators
    assert js.count(" · ") == 1  # only the browser tab title keeps the test contract
    assert "链接无效或已更新，请联系老师获取新的链接。" in js
    assert "链接已失效" in js


def test_upload_page_has_made_by_brand_footer():
    html = read(UPLOAD_HTML)
    css = read(UPLOAD_CSS)

    assert "Made by" in html
    assert 'href="https://fire-tnt.cn"' in html
    assert 'target="_blank"' in html and 'rel="noopener"' in html
    assert 'aria-label="BD1BWG，点击访问 fire-tnt.cn"' in html
    assert "img/bd1bwg-wordmark.svg" in html
    assert 'alt="BD1BWG"' in html
    # The existing safety note stays visible.
    assert "只在教室内网传输，作业信息只保存在白板电脑上。" in html
    for term in ("家长", "三方共阅"):
        assert term not in html
    assert ".upload-brand-foot" in css and ".upload-brand-link img" in css

    # v1.6 unslop pass: deep-green top bar, white cards, real step numbers,
    # no decorative eyebrow/gradient/beige, and the single primary action.
    assert "{% block title %}上传作业 · 班级作业板{% endblock %}" in html
    assert "手机上传" not in html
    assert "把作业发到白板上" not in html
    assert 'class="eyebrow"' not in html
    assert "rise-in" not in css
    assert "linear-gradient" not in css and "radial-gradient" not in css
    assert "var(--topbar-bg)" in css
    assert "var(--paper)" in css
    assert "var(--surface)" in css
    assert "var(--brand)" in css
    for step in ("1", "2", "3"):
        assert re.search(r'class="step-badge"[^>]*>' + step + "<", html), step
    assert "发布到白板" in html
    assert "单个文件不超过 40 MB，每次最多 8 个文件。" in html
    assert 'placeholder="YYYY/MM/DD"' in html
    assert 'id="uploadDue"' in html and 'inputmode="numeric"' in html
    assert 'id="uploadSubmit"' in html
    assert 'id="uploadSuccess"' in html


def test_cloudflare_functions_and_cli_copy_is_neutral():
    api_fn = read(FUNCTIONS / "api" / "parent" / "[token].js")
    index_fn = read(FUNCTIONS / "index.js")
    page_fn = read(FUNCTIONS / "p" / "[token].js")
    sync_cli = read(CF / "scripts" / "sync_parent.py")

    assert "链接无效或已更新，请联系老师获取新的链接。" in api_fn
    assert "尚未配置班级链接。" in api_fn
    for old in ("家长链接", "家长端", "家长页", "家长查看", "三方共阅"):
        assert old not in api_fn

    assert "<title>班级作业板</title>" in index_fn
    assert "作业查看页尚未完成配置" in index_fn
    assert "可通过班级链接" in index_fn
    for old in ("家长端", "家长页", "家长查看", "三方共阅"):
        assert old not in index_fn
    # v1.6.0: the fallback landing page uses the same palette as the H5 and
    # carries the shared read-only/privacy note plus BD1BWG wordmark footer.
    assert "#F1F4F1" in index_fn and "#163F35" in index_fn
    assert "#FFFFFF" in index_fn and "#1B4D3F" in index_fn
    assert "linear-gradient" not in index_fn and "radial-gradient" not in index_fn
    for old in ("#f6f1e7", "#fffdf8", "#e7ddca", "#1d4e42"):
        assert old not in index_fn
    assert "只读" in index_fn and "仅显示未截止作业" in index_fn
    assert "不展示学生个人信息" in index_fn
    assert "Made by" in index_fn
    assert 'src="/bd1bwg-wordmark.svg"' in index_fn
    assert 'href="https://fire-tnt.cn"' in index_fn
    assert 'target="_blank"' in index_fn and 'rel="noopener"' in index_fn
    assert 'aria-label="BD1BWG，点击访问 fire-tnt.cn"' in index_fn
    assert "<script" not in index_fn

    assert "作业页加载失败" in page_fn
    for old in ("家长页", "家长端", "家长查看", "三方共阅"):
        assert old not in page_fn

    assert 'description="把班级作业板快照推送到 Cloudflare 作业查看页"' in sync_cli
    assert "作业查看页地址" in sync_cli
    assert "无法连接作业查看页服务" in sync_cli
    assert "已同步到作业查看页：" in sync_cli
    for old in ("Cloudflare 家长页", "家长页地址", "无法连接家长页服务", "已同步到家长页", "三方共阅"):
        assert old not in sync_cli

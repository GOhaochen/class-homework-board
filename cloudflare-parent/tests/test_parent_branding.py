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

    # Footer brand row: local wordmark, safe external link, readable label.
    assert "Made by" in html
    assert 'href="https://fire-tnt.cn"' in html
    assert 'target="_blank"' in html and 'rel="noopener"' in html
    assert 'aria-label="BD1BWG，点击访问 fire-tnt.cn"' in html
    assert 'src="/bd1bwg-wordmark.svg"' in html
    assert 'alt="BD1BWG"' in html
    assert ".footer-brand" in css and ".footer-brand-link img" in css
    assert ".brand-sub" not in css and ".brand-text" not in css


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

    assert "作业页加载失败" in page_fn
    for old in ("家长页", "家长端", "家长查看", "三方共阅"):
        assert old not in page_fn

    assert 'description="把班级作业板快照推送到 Cloudflare 作业查看页"' in sync_cli
    assert "作业查看页地址" in sync_cli
    assert "无法连接作业查看页服务" in sync_cli
    assert "已同步到作业查看页：" in sync_cli
    for old in ("Cloudflare 家长页", "家长页地址", "无法连接家长页服务", "已同步到家长页", "三方共阅"):
        assert old not in sync_cli

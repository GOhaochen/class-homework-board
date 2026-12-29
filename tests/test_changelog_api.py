# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for CHANGELOG.md parsing and ``GET /api/changelog`` (About → 更新日志).

The contract consumed by the frontend is::

    {"ok": true, "versions": [
        {"version": "1.4.0", "date": "2026-12-29", "summary": "...",
         "sections": [{"heading": "...", "items": ["..."]}]}
    ]}

with newest versions first and at most 10 entries.  The endpoint is local-only
and never cached.
"""

from __future__ import annotations

import re

from homework_board import server as server_module
from homework_board.server import (
    CHANGELOG_MAX_VERSIONS,
    CHANGELOG_PATH,
    load_changelog,
    parse_changelog_markdown,
)

from conftest import HEADERS

REMOTE = {"REMOTE_ADDR": "203.0.113.50"}


def test_changelog_path_is_at_application_root():
    expected = (
        server_module.Path(server_module.__file__).resolve().parent.parent
        / "CHANGELOG.md"
    )
    assert CHANGELOG_PATH == expected
    assert CHANGELOG_PATH.is_file()
    assert CHANGELOG_PATH.name == "CHANGELOG.md"


# ---------------------------------------------------------------------------
# Real CHANGELOG.md
# ---------------------------------------------------------------------------
def test_parse_real_changelog_into_readable_versions():
    text = CHANGELOG_PATH.read_text(encoding="utf-8")
    versions = parse_changelog_markdown(text)

    assert isinstance(versions, list)
    assert 4 <= len(versions) <= CHANGELOG_MAX_VERSIONS
    names = [entry["version"] for entry in versions]
    assert names == sorted(names, key=lambda item: tuple(int(p) for p in item.split(".")), reverse=True)
    assert "1.4.0" in names

    by_version = {entry["version"]: entry for entry in versions}
    v14 = by_version["1.4.0"]
    assert v14["date"] == "2026-12-29"
    assert v14["summary"].startswith("版本 1.4.0：")
    assert "便签布局大改" in v14["summary"]
    headings = [section["heading"] for section in v14["sections"]]
    assert "Bug 修复" in headings
    assert "体验优化" in headings
    assert "全量数据量估算（A 及 2/3/5 倍）" in headings
    items = [item for section in v14["sections"] for item in section["items"]]
    assert len(items) >= 30
    assert any("倒计日日期输入格式错误" in item for item in items)
    assert any("http" in item for item in items)

    # A date heading with trailing revision notes still yields the ISO date.
    v11 = by_version["1.1.0"]
    assert v11["date"] == "2026-12-21"
    assert "\n" in v11["summary"]  # two blockquote paragraphs kept separate
    assert v11["sections"][0]["heading"] == "2026-12-23 修订"

    # 1.2.0 has a two-paragraph blockquote summary.
    v12 = by_version["1.2.0"]
    assert "\n" in v12["summary"]
    assert "版本 1.2.0" in v12["summary"]
    assert "测试：154 passed" in v12["summary"]

    # 1.0.0 has no blockquote; its intro paragraph becomes the summary and its
    # loose bullets land in a fallback "更新内容" section.
    v10 = by_version["1.0.0"]
    assert v10["summary"] == "首个公开版本（桌面便签界面修订）。"
    assert v10["sections"][0]["heading"] == "更新内容"
    assert len(v10["sections"][0]["items"]) >= 10

    # No raw Markdown remains in the rendered strings.
    all_text = "\n".join(
        [entry["summary"] for entry in versions]
        + [section["heading"] for entry in versions for section in entry["sections"]]
        + [item for entry in versions for section in entry["sections"] for item in section["items"]]
    )
    assert re.search(r"\*\*(?!\*)[^*\n]+\*\*", all_text) is None
    assert "`" not in all_text
    assert "](" not in all_text
    assert "<https://" not in all_text
    assert "| ---" not in all_text and "|---" not in all_text
    assert "\n\n" not in all_text

    # Readable plain-text extras survive: code identifiers, inline angle
    # brackets (escaped by the frontend), URLs and redaction asterisks.
    assert "parent_sync_*" in all_text
    assert "<title>" in all_text
    assert "https://github.com/GOhaochen/class-homework-board" in all_text
    assert "***" in all_text

    # Every entry follows the exact contract shape and is non-empty.
    for entry in versions:
        assert set(entry) == {"version", "date", "summary", "sections"}
        assert re.fullmatch(r"\d+\.\d+(?:\.\d+)*", entry["version"])
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"])
        assert isinstance(entry["summary"], str)
        assert isinstance(entry["sections"], list)
        for section in entry["sections"]:
            assert set(section) == {"heading", "items"}
            assert isinstance(section["heading"], str) and section["heading"]
            assert isinstance(section["items"], list)
            for item in section["items"]:
                assert isinstance(item, str)
                assert item and item == item.strip()
                assert not item.startswith("|")

    # The Markdown table in 1.4.0 is converted into readable key：value items.
    estimate = next(
        section
        for section in v14["sections"]
        if section["heading"] == "全量数据量估算（A 及 2/3/5 倍）"
    )
    for item in estimate["items"]:
        assert not item.startswith("|")
        assert " | " not in item  # table pipes were converted to text
    assert any(
        item.startswith("估算口径：") for item in estimate["items"]
    )
    assert any(
        "场景：A：1 张 photo 压缩图" in item and "本版本实测" in item
        for item in estimate["items"]
    )
    # The trailing prose paragraph after the table is kept too.
    assert any("增量单条实测" in item for item in estimate["items"])


# ---------------------------------------------------------------------------
# Parser: samples, continuations, Markdown stripping, limits, bad input
# ---------------------------------------------------------------------------
SAMPLE = """# 更新记录

## 1.5.0 — 2026-12-30

> 摘要含 **加粗**、`代码`、[链接](https://example.com/a)、![图](x.png) 与 <https://fire-tnt.cn>。

### 新功能

- 第一条第一行
  第一条第二行
- 第二条 `inline` 与 `parent_sync_*`
  以及续行
  - 嵌套条目

### 修复

- 修复 A
  保留 <title> 与 `__init__.py` 纯文本
- 修复 B（含转义 \\*星号\\*）

## 1.4.0 — 2026-12-29
> 旧摘要
### 分组
- 旧条目
"""


def test_parse_sample_markdown_strips_markdown_and_merges_continuations():
    versions = parse_changelog_markdown(SAMPLE)
    assert [entry["version"] for entry in versions] == ["1.5.0", "1.4.0"]
    newest = versions[0]
    assert newest == {
        "version": "1.5.0",
        "date": "2026-12-30",
        "summary": "摘要含 加粗、代码、链接、图 与 https://fire-tnt.cn。",
        "sections": [
            {
                "heading": "新功能",
                "items": [
                    "第一条第一行 第一条第二行",
                    "第二条 inline 与 parent_sync_* 以及续行",
                    "嵌套条目",
                ],
            },
            {
                "heading": "修复",
                "items": [
                    "修复 A 保留 <title> 与 __init__.py 纯文本",
                    "修复 B（含转义 *星号*）",
                ],
            },
        ],
    }
    older = versions[1]
    assert older == {
        "version": "1.4.0",
        "date": "2026-12-29",
        "summary": "旧摘要",
        "sections": [{"heading": "分组", "items": ["旧条目"]}],
    }


def test_parse_summary_variants():
    # Multi-paragraph blockquote summary uses one newline per paragraph.
    multi = """## 2.0.0 — 2027-01-01

> 第一段 **重点**。
>
> 第二段 `code`。

### 新增

- 条目
"""
    parsed = parse_changelog_markdown(multi)
    assert parsed[0]["summary"] == "第一段 重点。\n第二段 code。"
    assert parsed[0]["sections"] == [{"heading": "新增", "items": ["条目"]}]

    # A plain leading paragraph becomes the summary when there is no quote.
    plain = """## 1.0.0 — 2026-12-17

首个公开版本（桌面便签界面修订）。

- 条目一
- 条目二
"""
    parsed = parse_changelog_markdown(plain)
    assert parsed[0]["summary"] == "首个公开版本（桌面便签界面修订）。"
    assert parsed[0]["sections"] == [
        {"heading": "更新内容", "items": ["条目一", "条目二"]}
    ]

    # No summary at all is an empty string, never None.
    bare = """## 1.2.0 — 2026-12-26

### 修复

- 修复
"""
    parsed = parse_changelog_markdown(bare)
    assert parsed[0]["summary"] == ""
    assert parsed[0]["sections"] == [{"heading": "修复", "items": ["修复"]}]

    # A quote appearing after sections becomes an item of the current section.
    trailing = """## 1.2.0 — 2026-12-26

### 已知事项

- 事项一

> 以下为历史记录。
"""
    parsed = parse_changelog_markdown(trailing)
    assert parsed[0]["summary"] == ""
    assert parsed[0]["sections"][0]["items"] == ["事项一", "以下为历史记录。"]


def test_parse_table_and_horizontal_rule_handling():
    sample = """## 1.4.0 — 2026-12-29

### 估算

| 场景 | 图片数 | 实测 |
| --- | --- | --- |
| 无图 | 0 | 2 KB |
| 1 张图 | 1 | 300 KB |

---

- 后续条目
"""
    parsed = parse_changelog_markdown(sample)
    assert parsed[0]["sections"] == [
        {
            "heading": "估算",
            "items": [
                "场景：无图；图片数：0；实测：2 KB",
                "场景：1 张图；图片数：1；实测：300 KB",
                "后续条目",
            ],
        }
    ]


def test_parse_handles_malformed_headings_and_empty_input():
    assert parse_changelog_markdown("") == []
    assert parse_changelog_markdown("   \n\n") == []
    assert parse_changelog_markdown("# 更新记录\n\n只有说明，没有版本。\n") == []
    assert parse_changelog_markdown("## 不是版本号\n\n- 忽略\n") == []

    # Version without date, version with v prefix, dash variants and CRLF.
    sample = "## v1.6.0\r\n\r\n- 无日期条目\r\n\r\n## 1.5.0 - 2026-12-30\r\n\r\n- 条目\r\n"
    parsed = parse_changelog_markdown(sample)
    assert [(entry["version"], entry["date"]) for entry in parsed] == [
        ("1.6.0", ""),
        ("1.5.0", "2026-12-30"),
    ]
    assert parsed[0]["sections"] == [
        {"heading": "更新内容", "items": ["无日期条目"]}
    ]

    # A heading with no items keeps the section shape instead of crashing.
    heading_only = "## 1.0.0 — 2026-12-17\n\n### 空分组\n"
    parsed = parse_changelog_markdown(heading_only)
    assert parsed == [
        {
            "version": "1.0.0",
            "date": "2026-12-17",
            "summary": "",
            "sections": [{"heading": "空分组", "items": []}],
        }
    ]

    # Broken input is parsed best-effort (callers wrap it defensively too).
    weird = "## 1.0.0 — 2026-12-17\n\n> 摘要\n- 条目\n\n####### 不是标题\n"
    parsed = parse_changelog_markdown(weird)
    assert parsed[0]["summary"] == "摘要"
    assert parsed[0]["sections"][0]["items"][0] == "条目"


def test_versions_are_sorted_newest_first_and_capped():
    blocks = []
    for index in (12, 9, 10, 1, 11, 2, 8, 3, 7, 4, 6, 5):
        blocks.append(
            f"## 1.{index}.0 — 2026-12-{index:02d}\n\n- 第 {index} 版条目\n"
        )
    parsed = parse_changelog_markdown("\n".join(blocks))
    assert len(parsed) == CHANGELOG_MAX_VERSIONS == 10
    assert [entry["version"] for entry in parsed] == [
        "1.12.0",
        "1.11.0",
        "1.10.0",
        "1.9.0",
        "1.8.0",
        "1.7.0",
        "1.6.0",
        "1.5.0",
        "1.4.0",
        "1.3.0",
    ]
    assert parsed[0]["sections"][0]["items"] == ["第 12 版条目"]

    # Semantic (numeric) ordering, not lexical: 1.10.0 > 1.9.0.
    parsed = parse_changelog_markdown("\n".join(blocks), limit=3)
    assert [entry["version"] for entry in parsed] == ["1.12.0", "1.11.0", "1.10.0"]
    assert parse_changelog_markdown("\n".join(blocks), limit=0) == []
    assert parse_changelog_markdown("\n".join(blocks), limit=-3) == []


def test_load_changelog_handles_missing_and_unreadable_files(tmp_path):
    assert load_changelog(tmp_path / "missing.md") == []
    assert load_changelog(tmp_path) == []  # directory, not a file

    broken = tmp_path / "broken.md"
    broken.write_bytes(b"\xff\xfe\x00\x01")
    assert load_changelog(broken) == []

    empty = tmp_path / "empty.md"
    empty.write_text("", encoding="utf-8")
    assert load_changelog(empty) == []

    sample = tmp_path / "sample.md"
    sample.write_text(SAMPLE, encoding="utf-8")
    assert [entry["version"] for entry in load_changelog(sample)] == ["1.5.0", "1.4.0"]
    assert [entry["version"] for entry in load_changelog(sample, limit=1)] == ["1.5.0"]


# ---------------------------------------------------------------------------
# HTTP endpoint
# ---------------------------------------------------------------------------
def test_changelog_endpoint_serves_real_changelog(client):
    response = client.get("/api/changelog")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert "no-store" in response.headers["Cache-Control"]
    payload = response.get_json()
    assert set(payload) == {"ok", "versions"}
    assert payload["ok"] is True
    versions = payload["versions"]
    assert isinstance(versions, list)
    assert versions
    assert len(versions) <= CHANGELOG_MAX_VERSIONS
    assert all(set(entry) == {"version", "date", "summary", "sections"} for entry in versions)
    assert "1.4.0" in [entry["version"] for entry in versions]
    newest_versions = [
        entry["version"] for entry in versions
    ]
    assert newest_versions == sorted(
        newest_versions,
        key=lambda item: tuple(int(part) for part in item.split(".")),
        reverse=True,
    )

    # Remote visitors (upload page / LAN devices) cannot read the local About
    # changelog; the endpoint is local-only like the rest of the admin API.
    remote = client.get("/api/changelog", environ_base=REMOTE)
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    assert "versions" not in remote.get_json()


def test_changelog_endpoint_handles_missing_and_custom_files(client, monkeypatch, tmp_path):
    # Missing file: graceful empty list, never a 500.
    monkeypatch.setattr(server_module, "CHANGELOG_PATH", tmp_path / "nope.md")
    missing = client.get("/api/changelog")
    assert missing.status_code == 200
    assert missing.get_json() == {"ok": True, "versions": []}
    assert "no-store" in missing.headers["Cache-Control"]

    # Corrupt/empty file: same graceful empty list.
    bad = tmp_path / "bad.md"
    bad.write_text("没有版本标题的坏文件\n", encoding="utf-8")
    monkeypatch.setattr(server_module, "CHANGELOG_PATH", bad)
    corrupt = client.get("/api/changelog")
    assert corrupt.status_code == 200
    assert corrupt.get_json() == {"ok": True, "versions": []}

    # A 12-version sample is capped at the newest 10 entries.
    blocks = [
        f"## 1.{index}.0 — 2026-12-{index:02d}\n\n> 第 {index} 版摘要\n\n### 新功能\n\n- 条目 {index}\n"
        for index in range(12, 0, -1)
    ]
    sample = tmp_path / "many.md"
    sample.write_text("\n".join(blocks), encoding="utf-8")
    monkeypatch.setattr(server_module, "CHANGELOG_PATH", sample)
    response = client.get("/api/changelog")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert len(payload["versions"]) == CHANGELOG_MAX_VERSIONS == 10
    assert payload["versions"][0]["version"] == "1.12.0"
    assert payload["versions"][0]["summary"] == "第 12 版摘要"
    assert payload["versions"][0]["sections"] == [
        {"heading": "新功能", "items": ["条目 12"]}
    ]
    assert payload["versions"][-1]["version"] == "1.3.0"


def test_changelog_endpoint_requires_local_and_is_never_cached(client):
    # GET works locally even without the custom write header (read-only API).
    local = client.get("/api/changelog")
    assert local.status_code == 200
    assert "no-store" in local.headers["Cache-Control"]

    # Non-local address that is not the detected LAN IP is rejected.
    remote = client.get(
        "/api/changelog",
        headers=HEADERS,
        environ_base={"REMOTE_ADDR": "198.51.100.7"},
    )
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"

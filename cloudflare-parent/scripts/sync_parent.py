#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Push a read-only homework snapshot from the local board to the Cloudflare parent portal.

This tool is deliberately independent of the Flask server: it reads the same
SQLite database and uploads directory, compresses previewable images, and POSTs
a snapshot to the Cloudflare Pages Function at ``/api/push``.

Typical use (inside the installed 班级作业板 folder):

    runtime\\python.exe sync_parent.py --data-dir data --save-config --url https://homework.fire-tnt.cn --token <PUSH_TOKEN>

After the first push, schedule it every 2 minutes (or run it manually).  The
script only uploads when the snapshot changed (or when the last successful push
is older than --max-age, or --force is given).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

DEFAULT_URL = "https://homework.fire-tnt.cn"
DEFAULT_MAX_AGE = 4 * 3600
IMAGE_MAX_EDGE = 1280
IMAGE_QUALITY = 78
MAX_IMAGE_BYTES = 2_800_000
MAX_IMAGES = 60

ALL_SUBJECT = {
    "key": "",
    "name": "全科",
    "short": "全",
    "color": "#9b7a36",
    "soft": "#f3e6ce",
}


def log(message: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="把班级作业板快照推送到 Cloudflare 作业查看页",
    )
    parser.add_argument("--app-root", help="班级作业板程序目录（默认自动查找）")
    parser.add_argument("--data-dir", help="数据目录（默认自动查找 data 文件夹）")
    parser.add_argument("--url", help=f"作业查看页地址（默认 {DEFAULT_URL}）")
    parser.add_argument("--token", help="推送令牌 PUSH_TOKEN（建议写入配置或环境变量）")
    parser.add_argument("--config", help="配置文件路径（默认 <data>/parent-sync.json）")
    parser.add_argument("--state-file", help="同步状态文件（默认 <data>/parent-sync-state.json）")
    parser.add_argument("--save-config", action="store_true", help="把 --url/--token 保存到配置文件")
    parser.add_argument("--force", action="store_true", help="即使内容未变化也推送")
    parser.add_argument("--max-age", type=int, default=DEFAULT_MAX_AGE, help="相同内容最长多久强制重推一次（秒）")
    parser.add_argument("--dry-run", action="store_true", help="只生成快照并打印摘要，不联网")
    parser.add_argument("--quiet", action="store_true", help="成功且跳过时尽量少输出（适合任务计划）")
    parser.add_argument("--timeout", type=float, default=45.0, help="HTTP 超时（秒）")
    return parser.parse_args(list(argv) if argv is not None else None)


def app_root_candidates(explicit: str | None) -> list[Path]:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    here = Path(__file__).resolve()
    candidates.extend([here.parents[2] if len(here.parents) > 2 else here.parent, here.parent, Path.cwd()])
    # Walk up from the script and cwd to support copying this file into the
    # installed app folder (where only app.pyc + homework_board/*.pyc exist).
    for base in list(candidates):
        for parent in [base, *base.parents][:4]:
            candidates.append(parent)
    return candidates


def find_app_root(explicit: str | None) -> Path:
    seen: set[Path] = set()
    for candidate in app_root_candidates(explicit):
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "homework_board").is_dir() and (
            (resolved / "app.py").is_file() or (resolved / "app.pyc").is_file()
        ):
            return resolved
    raise RuntimeError("找不到班级作业板安装目录；请用 --app-root 指定包含 app.py/app.pyc 的目录。")


def load_app_modules(app_root: Path):
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))
    from homework_board.config import SettingsStore  # noqa: PLC0415
    from homework_board.constants import LEVELS, SUBJECT_BY_KEY  # noqa: PLC0415
    from homework_board.db import Database  # noqa: PLC0415
    from homework_board.paths import resolve_data_dir  # noqa: PLC0415

    return Database, SettingsStore, resolve_data_dir, SUBJECT_BY_KEY, LEVELS


def read_config_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def image_bytes(path: Path) -> tuple[bytes, str] | None:
    """Compress an image to a parent-friendly JPEG; returns (bytes, mime)."""
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415
    except Exception:
        return None
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
                rgba = image.convert("RGBA")
                canvas = Image.new("RGB", rgba.size, (255, 253, 248))
                canvas.paste(rgba, mask=rgba.split()[-1])
                image = canvas
            else:
                image = image.convert("RGB")
            image.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE), Image.Resampling.LANCZOS)
            quality = IMAGE_QUALITY
            while True:
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality, optimize=True, progressive=True)
                data = buffer.getvalue()
                if len(data) <= MAX_IMAGE_BYTES or quality <= 45:
                    return data, "image/jpeg"
                quality -= 8
    except Exception:
        return None


def is_expired_assignment(assignment: dict[str, Any], now: datetime) -> bool:
    """Expired homework is never uploaded to the parent portal."""
    due_date = str(assignment.get("due_date") or "")
    try:
        day = datetime.strptime(due_date, "%Y-%m-%d").date()
    except ValueError:
        return False
    due_time = str(assignment.get("due_time") or "")
    local_now = now if now.tzinfo is not None else now.astimezone()
    if due_time:
        try:
            clock = datetime.strptime(due_time, "%H:%M").time()
        except ValueError:
            clock = None
        if clock is not None:
            due_at = datetime.combine(day, clock, tzinfo=local_now.tzinfo)
            return local_now >= due_at
    # Date-only deadlines stay visible until the end of that local day.
    return local_now.date() > day


def build_snapshot(
    Database: Any,
    SettingsStore: Any,
    paths: Any,
    SUBJECT_BY_KEY: dict[str, dict[str, Any]],
    LEVELS: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    database = Database(paths.db)
    settings = SettingsStore(paths.settings).snapshot()
    reference_now = now or datetime.now().astimezone()
    assignments = [
        item
        for item in database.list_assignments()
        if not is_expired_assignment(item, reference_now)
    ]
    level_names = {item["key"]: item["name"] for item in LEVELS}
    class_name = str(settings.get("class_name") or "").strip() or "班级作业板"

    normalized: list[dict[str, Any]] = []
    images: dict[str, dict[str, str]] = {}
    image_count = 0

    for assignment in assignments:
        scope = "all" if assignment.get("scope") == "all" else "subject"
        if scope == "all":
            meta = ALL_SUBJECT
        else:
            meta = SUBJECT_BY_KEY.get(str(assignment.get("subject") or ""), {
                "name": "作业", "color": "#1d4e42", "soft": "#e8efe9",
            })
        attachments: list[dict[str, Any]] = []
        for attachment in assignment.get("attachments", []):
            mime = str(attachment.get("mime") or "").lower()
            item = {
                "id": str(attachment["id"]),
                "name": str(attachment.get("original_name") or "附件")[:160],
                "is_image": False,
            }
            if mime.startswith("image/") and image_count < MAX_IMAGES:
                source = None
                for field in ("thumb_name", "stored_name"):
                    name = attachment.get(field)
                    if not name:
                        continue
                    candidate = paths.uploads / Path(str(name)).name
                    if candidate.is_file():
                        source = candidate
                        break
                result = image_bytes(source) if source is not None else None
                if result is not None:
                    data, content_type = result
                    images[item["id"]] = {
                        "data": base64.b64encode(data).decode("ascii"),
                        "content_type": content_type,
                    }
                    item["is_image"] = True
                    image_count += 1
            attachments.append(item)

        normalized.append({
            "id": str(assignment["id"]),
            "title": str(assignment.get("title") or "")[:120],
            "content": str(assignment.get("content") or ""),
            "scope": scope,
            "subject_key": meta.get("key", "") if scope == "subject" else "",
            "subject_name": meta.get("name", "作业") if scope == "subject" else "全科",
            "subject_color": meta.get("color", "#1d4e42"),
            "subject_soft": meta.get("soft", "#e8efe9"),
            "level_name": level_names.get(str(assignment.get("level") or ""), ""),
            "due_date": str(assignment.get("due_date") or ""),
            "due_time": str(assignment.get("due_time") or ""),
            "locked": bool(assignment.get("locked")),
            "created_at": str(assignment.get("created_at") or ""),
            "updated_at": str(assignment.get("updated_at") or ""),
            "attachments": attachments,
        })

    generated_at = reference_now.astimezone().isoformat(timespec="seconds")
    payload = {
        "schema": 1,
        "class_name": class_name,
        "generated_at": generated_at,
        "assignments": normalized,
        "images": images,
    }
    return payload, {"assignments": len(normalized), "images": len(images), "images_bytes": sum(len(v["data"]) for v in images.values())}


def payload_hash(payload: dict[str, Any]) -> str:
    clone = {key: value for key, value in payload.items() if key not in {"generated_at"}}
    canonical = json.dumps(clone, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def push_payload(url: str, token: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    endpoint = url.rstrip("/") + "/api/push"
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "ClassHomeworkBoard-ParentSync/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {"ok": True}
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise RuntimeError(f"推送失败 HTTP {error.code}：{detail or error.reason}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"无法连接作业查看页服务：{error.reason}") from error


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        app_root = find_app_root(args.app_root)
        Database, SettingsStore, resolve_data_dir, SUBJECT_BY_KEY, LEVELS = load_app_modules(app_root)
        paths = resolve_data_dir(args.data_dir)
        # Prefer <data>/parent-sync.json, but also accept a config that was
        # copied next to the app (as in the "家长页同步" bundle), so teachers
        # can drop the kit into the program folder without moving files.
        if args.config:
            config_path = Path(args.config).expanduser()
        else:
            config_path = paths.root / "parent-sync.json"
            if not config_path.is_file():
                bundled = app_root / "parent-sync.json"
                if bundled.is_file():
                    config_path = bundled
        state_path = Path(args.state_file).expanduser() if args.state_file else paths.root / "parent-sync-state.json"
        config = read_config_file(config_path)
        url = str(args.url or os.environ.get("HOMEWORK_BOARD_PARENT_URL") or config.get("url") or DEFAULT_URL).rstrip("/")
        token = str(args.token or os.environ.get("HOMEWORK_BOARD_PARENT_PUSH_TOKEN") or config.get("push_token") or config.get("token") or "").strip()
        if args.save_config:
            if not token:
                raise RuntimeError("保存配置需要 --token 或 HOMEWORK_BOARD_PARENT_PUSH_TOKEN。")
            write_json_atomic(config_path, {"url": url, "push_token": token})
            log(f"已保存配置：{config_path}")
        if not token and not args.dry_run:
            raise RuntimeError("缺少推送令牌：请用 --token、--config 或环境变量 HOMEWORK_BOARD_PARENT_PUSH_TOKEN 提供。")
        payload, summary = build_snapshot(
            Database, SettingsStore, paths, SUBJECT_BY_KEY, LEVELS,
        )
        digest = payload_hash(payload)
        fp = token_fingerprint(token) if token else ""
        if args.dry_run:
            print(json.dumps({"url": url, "data_dir": str(paths.root), "hash": digest, **summary}, ensure_ascii=False, indent=2))
            return 0
        state = read_config_file(state_path)
        same = bool(
            state.get("hash") == digest
            and state.get("url") == url
            and state.get("token_fp") == fp
        )
        if same and not args.force:
            try:
                age = time.time() - float(state.get("pushed_at_epoch") or 0)
            except (TypeError, ValueError):
                age = 1e12
            if age < max(0, args.max_age):
                if not args.quiet:
                    log(f"内容未变化，跳过推送（{int(age)} 秒前已同步）。")
                return 0
        response = push_payload(url, token, payload, args.timeout)
        now = datetime.now().astimezone()
        write_json_atomic(state_path, {
            "url": url,
            "hash": digest,
            "token_fp": fp,
            "pushed_at": now.isoformat(timespec="seconds"),
            "pushed_at_epoch": time.time(),
            "assignments": summary["assignments"],
            "images": summary["images"],
        })
        if not args.quiet:
            log(
                "已同步到作业查看页："
                f"作业 {summary['assignments']} 项，图片 {summary['images']} 张"
                f"（响应：{json.dumps(response, ensure_ascii=False)[:160]}）"
            )
        return 0
    except Exception as error:  # noqa: BLE001 - CLI boundary
        log(f"错误：{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

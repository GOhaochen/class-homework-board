// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// GET /api/parent/<class-token> — read-only snapshot for the parent H5 page.
import {
  classTokenMatches,
  json,
  methodNotAllowed,
} from "../../_shared.js";

const SHANGHAI_OFFSET_MS = 8 * 60 * 60 * 1000;

/**
 * Expired homework is never shown to parents. The desktop app already filters
 * expired items when building a snapshot, but older snapshots (or a deadline
 * that passed while the school PC was off) may still contain them, so the
 * public API filters again using Asia/Shanghai wall-clock time.
 */
function isExpired(item, nowMs) {
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(item.due_date || ""));
  if (!dateMatch) return false;
  const year = Number(dateMatch[1]);
  const month = Number(dateMatch[2]);
  const day = Number(dateMatch[3]);
  const timeMatch = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(String(item.due_time || ""));
  if (timeMatch) {
    const dueMs = Date.UTC(
      year,
      month - 1,
      day,
      Number(timeMatch[1]),
      Number(timeMatch[2]),
      0,
      0,
    ) - SHANGHAI_OFFSET_MS;
    return nowMs >= dueMs;
  }
  // Date-only deadlines remain visible through the end of that local day.
  const nextDayStartMs = Date.UTC(year, month - 1, day + 1, 0, 0, 0, 0) - SHANGHAI_OFFSET_MS;
  return nowMs >= nextDayStartMs;
}

export async function onRequestGet(context) {
  const { request, env, params } = context;
  const token = decodeURIComponent(String(params.token || ""));
  if (env.CLASS_TOKEN && !classTokenMatches(env, token)) {
    return json({ error: "invalid_link", message: "链接无效或已更新，请联系老师获取新的家长链接。" }, 401);
  }
  if (!env.CLASS_TOKEN) {
    return json({ error: "class_not_configured", message: "家长端尚未配置班级链接。" }, 503);
  }
  if (!env.KV || typeof env.KV.get !== "function") {
    return json({ error: "storage_not_configured", message: "服务端未绑定存储。" }, 500);
  }
  let snapshot = null;
  try {
    const raw = await env.KV.get("snapshot");
    if (raw) snapshot = JSON.parse(raw);
  } catch (error) {
    return json({ error: "snapshot_corrupted", message: "作业快照读取失败，请稍后重试。" }, 500);
  }
  if (!snapshot || !Array.isArray(snapshot.assignments)) {
    return json({ error: "not_synced", message: "老师尚未同步作业，请稍后再试。" }, 404);
  }
  const imageBase = `/api/parent/${encodeURIComponent(token)}/image/`;
  const nowMs = Date.now();
  const assignments = snapshot.assignments
    .filter((item) => item && typeof item === "object" && !isExpired(item, nowMs))
    .map((item) => ({
    ...item,
    attachments: Array.isArray(item.attachments)
      ? item.attachments.map((attachment) => ({
          ...attachment,
          image_url: attachment.is_image && attachment.id
            ? imageBase + encodeURIComponent(attachment.id)
            : null,
        }))
      : [],
    }));
  const body = {
    schema: snapshot.schema || 1,
    class_name: snapshot.class_name || "班级作业板",
    generated_at: snapshot.generated_at || "",
    synced_at: snapshot.synced_at || "",
    server_time: new Date().toISOString(),
    assignments,
  };
  return json(body, 200, {
    "Cache-Control": "no-store, max-age=0",
  });
}

export async function onRequest(context) {
  if (context.request.method === "GET" || context.request.method === "HEAD") {
    return onRequestGet(context);
  }
  return methodNotAllowed(["GET", "HEAD"]);
}

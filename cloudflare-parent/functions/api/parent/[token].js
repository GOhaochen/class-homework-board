// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// GET /api/parent/<class-token> — read-only snapshot for the parent H5 page.
import {
  classTokenMatches,
  json,
  methodNotAllowed,
} from "../../_shared.js";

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
  const assignments = snapshot.assignments.map((item) => ({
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

// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// GET /api/parent/<class-token>/image/<image-id> — serve a compressed image from KV.
import {
  classTokenMatches,
  json,
  methodNotAllowed,
  safeSegment,
} from "../../../../_shared.js";

export async function onRequestGet(context) {
  const { env, params } = context;
  const token = decodeURIComponent(String(params.token || ""));
  if (!env.CLASS_TOKEN || !classTokenMatches(env, token)) {
    return json({ error: "invalid_link", message: "链接无效或已更新。" }, 401);
  }
  if (!env.KV || typeof env.KV.getWithMetadata !== "function") {
    return json({ error: "storage_not_configured", message: "服务端未绑定存储。" }, 500);
  }
  const id = safeSegment(decodeURIComponent(String(params.id || "")), 64);
  if (!id) return json({ error: "invalid_image_id" }, 404);
  let entry;
  try {
    entry = await env.KV.getWithMetadata(`image:${id}`, { type: "arrayBuffer" });
  } catch (error) {
    return json({ error: "image_read_failed" }, 500);
  }
  if (!entry || !entry.value) return json({ error: "image_not_found" }, 404);
  const contentType = (entry.metadata && entry.metadata.contentType) || "image/jpeg";
  return new Response(entry.value, {
    status: 200,
    headers: {
      "Content-Type": contentType,
      "Content-Length": String(entry.value.byteLength || 0),
      "Cache-Control": "public, max-age=86400, immutable",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
      "X-Robots-Tag": "noindex, nofollow",
    },
  });
}

export async function onRequest(context) {
  if (context.request.method === "GET" || context.request.method === "HEAD") {
    return onRequestGet(context);
  }
  return methodNotAllowed(["GET", "HEAD"]);
}

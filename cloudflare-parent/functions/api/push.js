// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// POST /api/push — school desktop app pushes a read-only snapshot + compressed images.
// Auth: Authorization: Bearer <PUSH_TOKEN>
import {
  bearerToken,
  isHexColor,
  isHhMm,
  isIsoDate,
  isoOrEmpty,
  json,
  methodNotAllowed,
  normalizeText,
  safeEqual,
  safeSegment,
} from "../_shared.js";

const MAX_BODY_BYTES = 25 * 1024 * 1024;
const MAX_ASSIGNMENTS = 300;
const MAX_ATTACHMENTS = 30;
const MAX_IMAGES = 60;
const MAX_IMAGE_BYTES = 3 * 1024 * 1024;
const ALLOWED_IMAGE_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

function decodeBase64Image(value) {
  let text = String(value || "").trim();
  const dataUrl = /^data:[^;]+;base64,(.*)$/s.exec(text);
  if (dataUrl) text = dataUrl[1];
  text = text.replace(/\s+/g, "");
  if (!text || text.length > Math.ceil((MAX_IMAGE_BYTES * 4) / 3) + 8) {
    throw new Error("image_too_large");
  }
  let binary;
  try {
    binary = atob(text);
  } catch (error) {
    throw new Error("image_base64_invalid");
  }
  if (binary.length > MAX_IMAGE_BYTES) throw new Error("image_too_large");
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function normalizeScope(value) {
  return value === "all" ? "all" : "subject";
}

export async function onRequestPost(context) {
  const { request, env } = context;
  if (!env.KV || typeof env.KV.put !== "function") {
    return json({ error: "storage_not_configured", message: "服务端未绑定 KV 存储。" }, 500);
  }
  const expectedPush = typeof env.PUSH_TOKEN === "string" ? env.PUSH_TOKEN : "";
  if (expectedPush.length < 8) {
    return json({ error: "push_not_configured", message: "服务端未配置 PUSH_TOKEN。" }, 500);
  }
  if (!safeEqual(bearerToken(request), expectedPush)) {
    return json({ error: "unauthorized", message: "推送令牌无效。" }, 401);
  }
  const contentLength = Number(request.headers.get("content-length") || 0);
  if (Number.isFinite(contentLength) && contentLength > MAX_BODY_BYTES) {
    return json({ error: "payload_too_large", message: "快照过大（上限 25 MB），请压缩图片后重试。" }, 413);
  }

  let payload;
  try {
    payload = await request.json();
  } catch (error) {
    return json({ error: "invalid_json", message: "请求体不是合法 JSON。" }, 400);
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return json({ error: "invalid_payload", message: "快照格式不正确。" }, 400);
  }
  if (!Array.isArray(payload.assignments)) {
    return json({ error: "invalid_payload", message: "快照缺少 assignments 数组。" }, 400);
  }

  // 1) Decode and validate images first.
  const rawImages = payload.images && typeof payload.images === "object" && !Array.isArray(payload.images)
    ? payload.images
    : {};
  const imageEntries = Object.entries(rawImages);
  if (imageEntries.length > MAX_IMAGES) {
    return json({ error: "too_many_images", message: `图片数量超过上限（${MAX_IMAGES} 张）。` }, 413);
  }
  const pendingImages = [];
  for (const [rawId, rawImage] of imageEntries) {
    const id = safeSegment(rawId, 64);
    if (!id) return json({ error: "invalid_image_id", message: "图片 ID 不合法。" }, 400);
    if (!rawImage || typeof rawImage !== "object") {
      return json({ error: "invalid_image", message: "图片数据格式不正确。" }, 400);
    }
    const contentType = normalizeText(rawImage.content_type || rawImage.contentType, 40).toLowerCase();
    if (!ALLOWED_IMAGE_TYPES.has(contentType)) {
      return json({ error: "invalid_image_type", message: "仅支持 JPEG / PNG / WebP 图片。" }, 400);
    }
    let bytes;
    try {
      bytes = decodeBase64Image(rawImage.data);
    } catch (error) {
      const code = error && error.message === "image_too_large" ? "image_too_large" : "invalid_image";
      return json({ error: code, message: "图片数据无效或超过单张 3 MB 上限。" }, 413);
    }
    pendingImages.push({ id, bytes, contentType });
  }

  // 2) Normalize assignments (only the fields the parent page needs).
  if (payload.assignments.length > MAX_ASSIGNMENTS) {
    return json({ error: "too_many_assignments", message: `作业数量超过上限（${MAX_ASSIGNMENTS} 项）。` }, 413);
  }
  const availableImageIds = new Set(pendingImages.map((item) => item.id));
  const usedImageIds = new Set();
  let assignments;
  try {
    assignments = payload.assignments.map((raw, index) => {
      if (!raw || typeof raw !== "object") throw new Error("assignment_invalid");
      const title = normalizeText(raw.title, 120);
      if (!title) throw new Error("title_required");
      const scope = normalizeScope(raw.scope);
      const rawAttachments = Array.isArray(raw.attachments) ? raw.attachments.slice(0, MAX_ATTACHMENTS) : [];
      const attachments = rawAttachments.map((item) => {
        if (!item || typeof item !== "object") return null;
        const id = safeSegment(item.id, 64);
        if (!id) return null;
        const wantsImage = Boolean(item.is_image) && availableImageIds.has(id);
        if (wantsImage) usedImageIds.add(id);
        return {
          id,
          name: normalizeText(item.name, 160),
          is_image: wantsImage,
        };
      }).filter(Boolean);
      return {
        id: safeSegment(raw.id, 64) || String(index + 1),
        title,
        content: normalizeText(raw.content, 4000),
        scope,
        subject_key: normalizeText(raw.subject_key, 40),
        subject_name: normalizeText(raw.subject_name, 20) || (scope === "all" ? "全科" : "作业"),
        subject_color: isHexColor(raw.subject_color, scope === "all" ? "#9b7a36" : "#1d4e42"),
        subject_soft: isHexColor(raw.subject_soft, scope === "all" ? "#f3e6ce" : "#e8efe9"),
        level_name: normalizeText(raw.level_name, 20),
        due_date: isIsoDate(raw.due_date) ? raw.due_date : "",
        due_time: isHhMm(raw.due_time) ? raw.due_time : "",
        locked: Boolean(raw.locked),
        created_at: isoOrEmpty(raw.created_at),
        updated_at: isoOrEmpty(raw.updated_at),
        attachments,
      };
    });
  } catch (error) {
    const message = error && error.message === "title_required" ? "存在缺少标题的作业。" : "作业数据格式不正确。";
    return json({ error: "invalid_assignment", message }, 400);
  }

  const usedImages = pendingImages.filter((item) => usedImageIds.has(item.id));
  const snapshot = {
    schema: 1,
    class_name: normalizeText(payload.class_name, 60) || "班级作业板",
    generated_at: isoOrEmpty(payload.generated_at) || new Date().toISOString(),
    synced_at: new Date().toISOString(),
    assignments,
    image_ids: Array.from(usedImageIds),
  };

  // 3) Write images, snapshot, then clean up unreferenced images.
  for (const image of usedImages) {
    await env.KV.put(`image:${image.id}`, image.bytes, {
      metadata: { contentType: image.contentType },
    });
  }
  await env.KV.put("snapshot", JSON.stringify(snapshot));

  try {
    const stale = [];
    let cursor;
    do {
      const listed = await env.KV.list({ prefix: "image:", cursor });
      for (const key of listed.keys || []) {
        const id = key.name.slice("image:".length);
        if (!usedImageIds.has(id)) stale.push(key.name);
      }
      cursor = listed.list_complete ? undefined : listed.cursor;
    } while (cursor);
    for (const key of stale) await env.KV.delete(key);
  } catch (error) {
    // Cleanup is best-effort; never fail a valid snapshot because of it.
  }

  return json({
    ok: true,
    class_name: snapshot.class_name,
    assignments: assignments.length,
    images: usedImages.length,
    generated_at: snapshot.generated_at,
    synced_at: snapshot.synced_at,
  });
}

export async function onRequestDelete(context) {
  const { request, env } = context;
  const expectedPush = typeof env.PUSH_TOKEN === "string" ? env.PUSH_TOKEN : "";
  if (expectedPush.length < 8 || !safeEqual(bearerToken(request), expectedPush)) {
    return json({ error: "unauthorized", message: "推送令牌无效。" }, 401);
  }
  if (!env.KV) return json({ error: "storage_not_configured" }, 500);
  try {
    await env.KV.delete("snapshot");
    let cursor;
    do {
      const listed = await env.KV.list({ prefix: "image:", cursor });
      for (const key of listed.keys || []) await env.KV.delete(key.name);
      cursor = listed.list_complete ? undefined : listed.cursor;
    } while (cursor);
  } catch (error) {
    return json({ error: "cleanup_failed", message: "清理云端快照失败。" }, 500);
  }
  return json({ ok: true, cleared: true });
}

export async function onRequest(context) {
  if (context.request.method === "POST") return onRequestPost(context);
  if (context.request.method === "DELETE") return onRequestDelete(context);
  return methodNotAllowed(["POST", "DELETE"]);
}

// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// POST /api/push — school desktop app pushes a read-only snapshot + compressed images.
// Supports the original full snapshot push and revision-based incremental pushes.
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

class PushError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = "PushError";
    this.status = status;
    this.code = code;
  }
}

function pushError(status, code, message) {
  return new PushError(status, code, message);
}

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

function rawImageMap(payload) {
  return payload.images && typeof payload.images === "object" && !Array.isArray(payload.images)
    ? payload.images
    : {};
}

function normalizeImages(rawImages) {
  const imageEntries = Object.entries(rawImages);
  if (imageEntries.length > MAX_IMAGES) {
    throw pushError(413, "too_many_images", `图片数量超过上限（${MAX_IMAGES} 张）。`);
  }
  const pendingImages = [];
  for (const [rawId, rawImage] of imageEntries) {
    const id = safeSegment(rawId, 64);
    if (!id) throw pushError(400, "invalid_image_id", "图片 ID 不合法。");
    if (!rawImage || typeof rawImage !== "object") {
      throw pushError(400, "invalid_image", "图片数据格式不正确。");
    }
    const contentType = normalizeText(rawImage.content_type || rawImage.contentType, 40).toLowerCase();
    if (!ALLOWED_IMAGE_TYPES.has(contentType)) {
      throw pushError(400, "invalid_image_type", "仅支持 JPEG / PNG / WebP 图片。");
    }
    let bytes;
    try {
      bytes = decodeBase64Image(rawImage.data);
    } catch (error) {
      const code = error && error.message === "image_too_large" ? "image_too_large" : "invalid_image";
      throw pushError(413, code, "图片数据无效或超过单张 3 MB 上限。");
    }
    pendingImages.push({ id, bytes, contentType });
  }
  return pendingImages;
}

// Normalize one assignment without resolving whether its image attachments exist
// yet, so validation errors can be reported before touching KV.
function normalizeAssignment(raw, index) {
  if (!raw || typeof raw !== "object") {
    throw pushError(400, "invalid_assignment", "作业数据格式不正确。");
  }
  const title = normalizeText(raw.title, 120);
  if (!title) throw pushError(400, "invalid_assignment", "存在缺少标题的作业。");
  const scope = normalizeScope(raw.scope);
  const rawAttachments = Array.isArray(raw.attachments) ? raw.attachments.slice(0, MAX_ATTACHMENTS) : [];
  const attachments = rawAttachments.map((item) => {
    if (!item || typeof item !== "object") return null;
    const id = safeSegment(item.id, 64);
    if (!id) return null;
    return {
      id,
      name: normalizeText(item.name, 160),
      wants_image: Boolean(item.is_image),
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
}

function resolveAssignment(normalized, availableImageIds) {
  return {
    ...normalized,
    attachments: normalized.attachments.map((attachment) => ({
      id: attachment.id,
      name: attachment.name,
      is_image: Boolean(attachment.wants_image) && availableImageIds.has(attachment.id),
    })),
  };
}

function collectReferencedImageIds(assignments) {
  const ids = new Set();
  for (const item of assignments) {
    if (!item || typeof item !== "object" || !Array.isArray(item.attachments)) continue;
    for (const attachment of item.attachments) {
      if (!attachment || typeof attachment !== "object" || !attachment.is_image) continue;
      const id = safeSegment(attachment.id, 64);
      if (id) ids.add(id);
    }
  }
  return ids;
}

function snapshotImageIds(snapshot) {
  const ids = new Set();
  if (snapshot && Array.isArray(snapshot.image_ids)) {
    for (const raw of snapshot.image_ids) {
      const id = safeSegment(raw, 64);
      if (id) ids.add(id);
    }
    return ids;
  }
  // Very old snapshots may not have image_ids; fall back to attachment refs.
  for (const item of snapshot && Array.isArray(snapshot.assignments) ? snapshot.assignments : []) {
    if (!item || typeof item !== "object" || !Array.isArray(item.attachments)) continue;
    for (const attachment of item.attachments) {
      if (attachment && attachment.is_image) {
        const id = safeSegment(attachment.id, 64);
        if (id) ids.add(id);
      }
    }
  }
  return ids;
}

function revisionOf(snapshot) {
  const value = snapshot && snapshot.revision;
  return Number.isInteger(value) && value >= 0 ? value : 0;
}

function normalizeDeletes(rawDeletes) {
  const ids = new Set();
  for (const raw of rawDeletes) {
    const id = safeSegment(raw, 64);
    if (!id) throw pushError(400, "invalid_payload", "删除列表包含不合法的作业 ID。");
    ids.add(id);
  }
  return ids;
}

// Merge existing assignments with upserts/deletes, then reorder by `order`.
// Existing assignments keep their relative order; replacements stay in place;
// new upserts are appended before the final order pass.
function mergeAssignments(existingAssignments, upserts, deleteIds, order) {
  const upsertMap = new Map();
  const upsertOrder = [];
  for (const item of upserts) {
    if (!upsertMap.has(item.id)) upsertOrder.push(item.id);
    upsertMap.set(item.id, item);
  }

  const entries = [];
  const seen = new Set();
  existingAssignments.forEach((item, index) => {
    if (!item || typeof item !== "object") return;
    const key = safeSegment(item.id, 64) || String(index + 1);
    if (deleteIds.has(key) || seen.has(key)) return;
    seen.add(key);
    entries.push({ key, item: upsertMap.get(key) || item });
  });
  for (const key of upsertOrder) {
    if (seen.has(key)) continue;
    seen.add(key);
    entries.push({ key, item: upsertMap.get(key) });
  }

  const positions = new Map();
  for (const raw of order) {
    const key = safeSegment(raw, 64);
    if (key && !positions.has(key)) positions.set(key, positions.size);
  }
  if (positions.size) {
    entries.sort((left, right) => {
      const leftPos = positions.has(left.key) ? positions.get(left.key) : Number.MAX_SAFE_INTEGER;
      const rightPos = positions.has(right.key) ? positions.get(right.key) : Number.MAX_SAFE_INTEGER;
      return leftPos - rightPos;
    });
  }
  return entries.map((entry) => entry.item);
}

async function readSnapshot(env) {
  if (!env.KV || typeof env.KV.get !== "function") return null;
  let raw;
  try {
    raw = await env.KV.get("snapshot");
  } catch (error) {
    return null;
  }
  if (!raw) return null;
  if (typeof raw === "object") return Array.isArray(raw) ? null : raw;
  if (typeof raw !== "string") return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch (error) {
    return null;
  }
}

async function writeSnapshotAndImages(env, snapshot, pendingImages, usedImageIds) {
  const usedPendingImages = pendingImages.filter((image) => usedImageIds.has(image.id));
  for (const image of usedPendingImages) {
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
}

async function handleFullPush(env, payload) {
  // 1) Decode and validate images first (same order as the original API).
  const pendingImages = normalizeImages(rawImageMap(payload));

  // 2) Normalize assignments (only the fields the parent page needs).
  if (payload.assignments.length > MAX_ASSIGNMENTS) {
    throw pushError(413, "too_many_assignments", `作业数量超过上限（${MAX_ASSIGNMENTS} 项）。`);
  }
  const pendingIds = new Set(pendingImages.map((image) => image.id));
  const assignments = payload.assignments.map((raw, index) => (
    resolveAssignment(normalizeAssignment(raw, index), pendingIds)
  ));
  const usedImageIds = collectReferencedImageIds(assignments);

  const existing = await readSnapshot(env);
  const revision = revisionOf(existing) + 1;
  const generatedAt = isoOrEmpty(payload.generated_at) || new Date().toISOString();
  const syncedAt = new Date().toISOString();
  const snapshot = {
    schema: 1,
    revision,
    class_name: normalizeText(payload.class_name, 60) || "班级作业板",
    generated_at: generatedAt,
    synced_at: syncedAt,
    assignments,
    image_ids: Array.from(usedImageIds),
  };

  await writeSnapshotAndImages(env, snapshot, pendingImages, usedImageIds);

  return json({
    ok: true,
    mode: "full",
    revision: snapshot.revision,
    class_name: snapshot.class_name,
    assignments: assignments.length,
    images: usedImageIds.size,
    generated_at: snapshot.generated_at,
    synced_at: snapshot.synced_at,
  });
}

async function handleIncrementalPush(env, payload) {
  if (!Number.isInteger(payload.base_revision) || payload.base_revision < 0) {
    throw pushError(400, "invalid_payload", "base_revision 不合法。");
  }

  const existing = await readSnapshot(env);
  const hasSnapshot = Boolean(existing && Array.isArray(existing.assignments));
  let currentRevision = 0;
  if (hasSnapshot) {
    currentRevision = revisionOf(existing);
    if (payload.base_revision !== currentRevision) {
      return json(
        { error: "revision_conflict", message: "快照版本冲突，请基于最新版本重试。", revision: currentRevision },
        409,
      );
    }
  }

  // Validate the request before writing anything (and before reporting a missing
  // snapshot), so malformed pushes always get a 400 instead of a misleading 409.
  if (!Array.isArray(payload.upserts)) {
    throw pushError(400, "invalid_payload", "增量数据缺少 upserts 数组。");
  }
  if (!Array.isArray(payload.deletes)) {
    throw pushError(400, "invalid_payload", "增量数据缺少 deletes 数组。");
  }
  if (!Array.isArray(payload.order)) {
    throw pushError(400, "invalid_payload", "增量数据缺少 order 数组。");
  }
  const pendingImages = normalizeImages(rawImageMap(payload));
  const normalizedUpserts = payload.upserts.map((raw, index) => normalizeAssignment(raw, index));
  const deleteIds = normalizeDeletes(payload.deletes);

  if (!hasSnapshot) {
    return json({ error: "snapshot_missing", message: "云端还没有可用快照，请先执行全量推送。" }, 409);
  }

  const existingImageIds = snapshotImageIds(existing);
  const pendingIds = new Set(pendingImages.map((image) => image.id));
  const availableImageIds = new Set([...existingImageIds, ...pendingIds]);
  const upserts = normalizedUpserts.map((item) => resolveAssignment(item, availableImageIds));
  const merged = mergeAssignments(existing.assignments, upserts, deleteIds, payload.order);
  if (merged.length > MAX_ASSIGNMENTS) {
    throw pushError(413, "too_many_assignments", `作业数量超过上限（${MAX_ASSIGNMENTS} 项）。`);
  }
  const usedImageIds = collectReferencedImageIds(merged);

  // Best-effort concurrency guard: abort if another push bumped the snapshot
  // while this request was being validated/merged.
  const latest = await readSnapshot(env);
  if (!latest || !Array.isArray(latest.assignments)) {
    return json({ error: "snapshot_missing", message: "云端还没有可用快照，请先执行全量推送。" }, 409);
  }
  const latestRevision = revisionOf(latest);
  if (latestRevision !== currentRevision) {
    return json(
      { error: "revision_conflict", message: "快照版本冲突，请基于最新版本重试。", revision: latestRevision },
      409,
    );
  }

  const generatedAt = isoOrEmpty(payload.generated_at) || new Date().toISOString();
  const syncedAt = new Date().toISOString();
  const hasClassName = Object.prototype.hasOwnProperty.call(payload, "class_name");
  const className = hasClassName
    ? (normalizeText(payload.class_name, 60) || "班级作业板")
    : (normalizeText(existing.class_name, 60) || "班级作业板");
  const snapshot = {
    schema: existing.schema || 1,
    revision: currentRevision + 1,
    class_name: className,
    generated_at: generatedAt,
    synced_at: syncedAt,
    assignments: merged,
    image_ids: Array.from(usedImageIds),
  };

  await writeSnapshotAndImages(env, snapshot, pendingImages, usedImageIds);

  return json({
    ok: true,
    mode: "incremental",
    revision: snapshot.revision,
    class_name: snapshot.class_name,
    assignments: merged.length,
    images: usedImageIds.size,
    generated_at: snapshot.generated_at,
    synced_at: snapshot.synced_at,
  });
}

export async function onRequestPost(context) {
  const { request, env } = context;
  try {
    if (!env.KV || typeof env.KV.put !== "function") {
      throw pushError(500, "storage_not_configured", "服务端未绑定 KV 存储。");
    }
    const expectedPush = typeof env.PUSH_TOKEN === "string" ? env.PUSH_TOKEN : "";
    if (expectedPush.length < 8) {
      throw pushError(500, "push_not_configured", "服务端未配置 PUSH_TOKEN。");
    }
    if (!safeEqual(bearerToken(request), expectedPush)) {
      throw pushError(401, "unauthorized", "推送令牌无效。");
    }
    const contentLength = Number(request.headers.get("content-length") || 0);
    if (Number.isFinite(contentLength) && contentLength > MAX_BODY_BYTES) {
      throw pushError(413, "payload_too_large", "快照过大（上限 25 MB），请压缩图片后重试。");
    }

    let payload;
    try {
      payload = await request.json();
    } catch (error) {
      throw pushError(400, "invalid_json", "请求体不是合法 JSON。");
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw pushError(400, "invalid_payload", "快照格式不正确。");
    }

    const mode = payload.mode === undefined || payload.mode === null || payload.mode === ""
      ? "full"
      : payload.mode;
    if (mode === "incremental") return await handleIncrementalPush(env, payload);
    if (mode !== "full") {
      throw pushError(400, "invalid_payload", "不支持的推送模式。");
    }
    if (!Array.isArray(payload.assignments)) {
      throw pushError(400, "invalid_payload", "快照缺少 assignments 数组。");
    }
    return await handleFullPush(env, payload);
  } catch (error) {
    if (error instanceof PushError) {
      return json({ error: error.code, message: error.message }, error.status);
    }
    throw error;
  }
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

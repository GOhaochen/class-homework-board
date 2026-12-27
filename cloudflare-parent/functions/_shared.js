// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// Shared helpers for the parent read-only Cloudflare Pages Functions.

export const SERVICE_VERSION = "1.0.0";

const COMMON_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "X-Robots-Tag": "noindex, nofollow",
  "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
};

export function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...COMMON_HEADERS,
      ...extraHeaders,
    },
  });
}

export function html(body, status = 200, extraHeaders = {}) {
  return new Response(body, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      ...COMMON_HEADERS,
      ...extraHeaders,
    },
  });
}

export function bearerToken(request) {
  const header = request.headers.get("Authorization") || "";
  const match = /^Bearer\s+(.+)$/i.exec(header.trim());
  return match ? match[1].trim() : "";
}

function encodeUtf8(value) {
  return new TextEncoder().encode(String(value || ""));
}

/** Constant-time-ish comparison so token prefix timing does not leak. */
export function safeEqual(left, right) {
  const a = encodeUtf8(left);
  const b = encodeUtf8(right);
  if (a.length !== b.length || a.length === 0) return false;
  let diff = 0;
  for (let index = 0; index < a.length; index += 1) diff |= a[index] ^ b[index];
  return diff === 0;
}

export function classTokenMatches(env, supplied) {
  const expected = typeof env.CLASS_TOKEN === "string" ? env.CLASS_TOKEN : "";
  if (expected.length < 8) return false;
  return safeEqual(supplied, expected);
}

export function methodNotAllowed(allowed) {
  return json({ error: "method_not_allowed" }, 405, { Allow: allowed.join(", ") });
}

export function normalizeText(value, maxLength) {
  return String(value == null ? "" : value)
    .replace(/\u0000/g, "")
    .trim()
    .slice(0, maxLength);
}

export function isIsoDate(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(String(value || ""));
}

export function isHhMm(value) {
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(value || ""));
}

export function isHexColor(value, fallback) {
  return /^#[0-9a-fA-F]{6}$/.test(String(value || "")) ? String(value) : fallback;
}

export function isoOrEmpty(value) {
  const text = normalizeText(value, 40);
  if (!text) return "";
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

export function safeSegment(value, maxLength = 64) {
  const text = String(value || "");
  return /^[A-Za-z0-9_-]{1,64}$/.test(text) ? text.slice(0, maxLength) : "";
}

export function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

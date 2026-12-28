// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// GET /p/<class-token> — serve the static parent shell while keeping the token in the URL.
import { methodNotAllowed } from "../_shared.js";

const CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

export async function onRequestGet(context) {
  const { request, env } = context;
  try {
    const assetUrl = new URL("/parent.html", request.url);
    const response = await env.ASSETS.fetch(new Request(assetUrl.toString(), { method: "GET" }));
    if (!response.ok) throw new Error("asset_status_" + response.status);
    return new Response(await response.text(), {
      status: 200,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
        "Content-Security-Policy": CSP,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "X-Robots-Tag": "noindex, nofollow",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
      },
    });
  } catch (error) {
    return new Response("作业页加载失败，请稍后重试。", {
      status: 500,
      headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
    });
  }
}

export async function onRequest(context) {
  if (context.request.method === "GET" || context.request.method === "HEAD") return onRequestGet(context);
  return methodNotAllowed(["GET", "HEAD"]);
}

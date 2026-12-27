// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
import { html, methodNotAllowed } from "./_shared.js";

function landing() {
  return html(`<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>班级作业板 · 家长端</title>
<style>body{margin:0;font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif;background:#f6f1e7;color:#22302c;display:grid;place-items:center;min-height:100vh;padding:24px}main{max-width:420px;background:#fffdf8;border:1px solid #e7ddca;border-radius:20px;padding:28px 24px;box-shadow:0 12px 36px rgba(40,48,42,.08)}h1{font-size:1.25rem;margin:0 0 10px}p{line-height:1.7;color:#5f6d67;margin:8px 0;font-size:.92rem}code{background:#eef5f1;color:#1d4e42;padding:2px 6px;border-radius:6px;font-size:.85rem}</style></head>
<body><main><h1>家长端尚未完成配置</h1><p>请管理员在 Cloudflare Pages 项目中设置 <code>CLASS_TOKEN</code> 与 <code>PUSH_TOKEN</code> 环境变量，然后重新部署。</p><p>配置完成后，家长通过班级链接（<code>/p/&lt;班级令牌&gt;</code>）查看作业。</p></main></body></html>`);
}

export async function onRequestGet(context) {
  const token = typeof context.env.CLASS_TOKEN === "string" ? context.env.CLASS_TOKEN.trim() : "";
  if (!token || context.env.ROOT_REDIRECT === "0") return landing();
  const target = new URL(`/p/${encodeURIComponent(token)}`, context.request.url);
  return Response.redirect(target.toString(), 302);
}

export async function onRequest(context) {
  if (context.request.method === "GET" || context.request.method === "HEAD") {
    return onRequestGet(context);
  }
  return methodNotAllowed(["GET", "HEAD"]);
}

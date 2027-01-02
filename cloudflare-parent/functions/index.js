// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
import { html, methodNotAllowed } from "./_shared.js";

// Fallback page when CLASS_TOKEN is not configured (or ROOT_REDIRECT=0).
// Visuals follow the v1.6.0 parent H5 tokens: deep-green top bar, neutral
// paper canvas, white card, brand green; no external assets beyond same-origin
// icon/wordmark already served from public/.
function landing() {
  return html(`<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#163F35"><title>班级作业板</title>
<style>
:root{--paper:#F1F4F1;--surface:#FFFFFF;--ink:#14231F;--ink-soft:#33443F;--muted:#5E6F69;--line:#DCE4DF;--brand:#1B4D3F;--brand-soft:#E4EFEA;--topbar:#163F35;--topbar-ink:#F6F8F6;--topbar-muted:rgba(246,248,246,.74)}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;background:var(--paper);color:var(--ink);font-family:"Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC","Noto Sans SC","PingFang SC",system-ui,sans-serif;line-height:1.55;-webkit-font-smoothing:antialiased}
.topbar{background:var(--topbar);color:var(--topbar-ink);padding:14px 16px}
.topbar-inner{display:flex;align-items:center;gap:8px;max-width:480px;margin:0 auto;color:var(--topbar-muted);font-size:.875rem;font-weight:600}
.topbar-inner img{display:block;width:28px;height:28px;border-radius:8px;box-shadow:0 0 0 1px rgba(246,248,246,.22)}
main{flex:1;width:100%;max-width:480px;margin:24px auto 0;padding:0 16px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:22px 20px;box-shadow:0 1px 2px rgba(16,32,27,.06)}
h1{margin:0 0 8px;color:var(--ink);font-size:20px;font-weight:700;line-height:1.35}
p{margin:8px 0;color:var(--muted);font-size:14px;line-height:1.7}
code{padding:2px 6px;border-radius:6px;background:var(--brand-soft);color:var(--brand);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
.foot{width:100%;max-width:480px;margin:0 auto;padding:16px 16px 24px;color:var(--muted);font-size:12px;line-height:1.7}
.foot p{margin:0;font-size:12px}
.foot .hint{margin-bottom:10px;color:var(--muted)}
.brand-row{display:flex;align-items:center;gap:8px;padding-top:10px;border-top:1px solid var(--line);color:var(--muted);font-weight:600;letter-spacing:.01em;line-height:1}
.brand-row a{display:inline-flex;align-items:center;min-height:44px;padding:0 6px;border-radius:8px;text-decoration:none}
.brand-row img{display:block;width:auto;height:22px}
a:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
</style></head>
<body>
<header class="topbar"><div class="topbar-inner"><img src="/icon.png" alt="" width="28" height="28"><span>班级作业板</span></div></header>
<main><div class="card"><h1>作业查看页尚未完成配置</h1><p>请管理员在 Cloudflare Pages 项目中设置 <code>CLASS_TOKEN</code> 与 <code>PUSH_TOKEN</code> 环境变量，然后重新部署。</p><p>配置完成后，可通过班级链接（<code>/p/&lt;班级令牌&gt;</code>）查看作业。</p></div></main>
<footer class="foot"><p class="hint">配置完成后，作业查看页只读、仅显示未截止作业、不展示学生个人信息。</p><div class="brand-row"><span>Made by</span><a href="https://fire-tnt.cn" target="_blank" rel="noopener" aria-label="BD1BWG，点击访问 fire-tnt.cn" title="点击访问 fire-tnt.cn"><img src="/bd1bwg-wordmark.svg" alt="BD1BWG" width="510" height="175"></a></div></footer>
</body></html>`);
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

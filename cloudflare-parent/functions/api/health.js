// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
import { json, methodNotAllowed, SERVICE_VERSION } from "../_shared.js";

export async function onRequestGet(context) {
  const { env } = context;
  return json({
    ok: true,
    service: "class-homework-parent",
    version: SERVICE_VERSION,
    class_configured: typeof env.CLASS_TOKEN === "string" && env.CLASS_TOKEN.length >= 8,
    push_configured: typeof env.PUSH_TOKEN === "string" && env.PUSH_TOKEN.length >= 8,
    storage_configured: Boolean(env.KV),
  });
}

export async function onRequest(context) {
  if (context.request.method === "GET") return onRequestGet(context);
  return methodNotAllowed(["GET"]);
}

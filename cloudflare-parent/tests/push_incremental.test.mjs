// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
// Offline protocol tests for POST /api/push (full + incremental snapshot sync).
import test from "node:test";
import assert from "node:assert/strict";

import { onRequest, onRequestDelete, onRequestPost } from "../functions/api/push.js";
import { onRequestGet as getParentSnapshot } from "../functions/api/parent/[token].js";

const PUSH_TOKEN = "test-push-token-123456";
const CLASS_TOKEN = "test-class-token-123456";
const PUSH_URL = "https://example.test/api/push";

function createKV({ pageSize = 100 } = {}) {
  const store = new Map();
  const log = { gets: [], puts: [], deletes: [], lists: [] };
  return {
    store,
    log,
    async get(key) {
      log.gets.push(key);
      return store.has(key) ? store.get(key) : null;
    },
    async put(key, value, options) {
      log.puts.push({ key, options });
      store.set(key, value);
    },
    async delete(key) {
      log.deletes.push(key);
      store.delete(key);
    },
    async list({ prefix = "", cursor } = {}) {
      log.lists.push({ prefix, cursor });
      const names = [...store.keys()].filter((name) => name.startsWith(prefix)).sort();
      const start = cursor ? Number(cursor) : 0;
      const page = names.slice(start, start + pageSize);
      const next = start + pageSize < names.length ? String(start + pageSize) : undefined;
      const result = { keys: page.map((name) => ({ name })), list_complete: next === undefined };
      if (next !== undefined) result.cursor = next;
      return result;
    },
  };
}

function requestFor(body, { token = PUSH_TOKEN, method = "POST" } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token !== null) headers.Authorization = `Bearer ${token}`;
  return new Request(PUSH_URL, {
    method,
    headers,
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

function fakeRequest({ headers = {}, body = {}, method = "POST" } = {}) {
  const map = new Map(Object.entries(headers).map(([key, value]) => [key.toLowerCase(), String(value)]));
  return {
    method,
    headers: { get: (name) => map.get(String(name).toLowerCase()) ?? null },
    json: async () => body,
  };
}

async function callPush(kv, body, options = {}) {
  const env = { KV: kv, PUSH_TOKEN: options.pushToken ?? PUSH_TOKEN, CLASS_TOKEN };
  if (options.env) Object.assign(env, options.env);
  const request = options.request || requestFor(body, options);
  const response = await onRequestPost({ request, env });
  const text = await response.text();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    parsed = text;
  }
  return { status: response.status, body: parsed, headers: response.headers };
}

function assignment(id, title, overrides = {}) {
  return {
    id: String(id),
    title,
    content: `内容-${title}`,
    scope: "all",
    subject_key: "",
    subject_name: "全科",
    subject_color: "#9b7a36",
    subject_soft: "#f3e6ce",
    level_name: "",
    // Far future so the H5 API's expiry filter never makes tests date-dependent.
    due_date: "2999-12-31",
    due_time: "07:50",
    locked: false,
    created_at: "2026-12-28T04:00:00.000Z",
    updated_at: "2026-12-28T04:00:00.000Z",
    attachments: [],
    ...overrides,
  };
}

function attachment(id, name, isImage = true) {
  return { id: String(id), name, is_image: isImage };
}

function image(label, contentType = "image/jpeg") {
  return { content_type: contentType, data: Buffer.from(`image-data:${label}`, "utf8").toString("base64") };
}

function fullPayload(assignments, images = {}, extra = {}) {
  return {
    schema: 1,
    class_name: "高二（3）班",
    generated_at: "2026-12-28T12:00:00+08:00",
    assignments,
    images,
    ...extra,
  };
}

function incrementalPayload(baseRevision, options = {}) {
  return {
    schema: 1,
    mode: "incremental",
    base_revision: baseRevision,
    class_name: options.class_name ?? "高二（3）班",
    generated_at: options.generated_at ?? "2026-12-28T12:05:00+08:00",
    upserts: options.upserts ?? [],
    deletes: options.deletes ?? [],
    order: options.order ?? [],
    images: options.images ?? {},
  };
}

function storedSnapshot(kv) {
  return JSON.parse(kv.store.get("snapshot"));
}

test("full push stays backward compatible and bumps revision", async () => {
  const kv = createKV();
  const first = await callPush(kv, fullPayload(
    [
      assignment("1", "物理实验报告", { attachments: [attachment("img1", "实验数据.png")] }),
      assignment("2", "寒假阅读清单"),
    ],
    { img1: image("img1") },
  ));
  assert.equal(first.status, 200);
  assert.equal(first.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(first.headers.get("cache-control"), "no-store");
  assert.equal(first.headers.get("x-content-type-options"), "nosniff");
  assert.equal(first.body.ok, true);
  assert.equal(first.body.mode, "full");
  assert.equal(first.body.revision, 1);
  assert.equal(first.body.class_name, "高二（3）班");
  assert.equal(first.body.assignments, 2);
  assert.equal(first.body.images, 1);
  assert.equal(first.body.generated_at, "2026-12-28T04:00:00.000Z");
  assert.equal(typeof first.body.synced_at, "string");

  const snap1 = storedSnapshot(kv);
  assert.equal(snap1.schema, 1);
  assert.equal(snap1.revision, 1);
  assert.deepEqual(snap1.image_ids, ["img1"]);
  assert.equal(snap1.assignments.length, 2);
  assert.deepEqual(snap1.assignments[0].attachments, [{ id: "img1", name: "实验数据.png", is_image: true }]);
  assert.equal(kv.store.get("image:img1") instanceof Uint8Array, true);
  const put = kv.log.puts.find((entry) => entry.key === "image:img1");
  assert.equal(put.options.metadata.contentType, "image/jpeg");

  const second = await callPush(kv, fullPayload(
    [assignment("3", "数学练习册")],
    {},
    { mode: "full", class_name: "高三（1）班", generated_at: "2026-12-28T13:00:00+08:00" },
  ));
  assert.equal(second.status, 200);
  assert.equal(second.body.mode, "full");
  assert.equal(second.body.revision, 2);
  assert.equal(second.body.assignments, 1);
  assert.equal(second.body.images, 0);
  assert.equal(second.body.class_name, "高三（1）班");
  assert.equal(second.body.generated_at, "2026-12-28T05:00:00.000Z");

  const snap2 = storedSnapshot(kv);
  assert.equal(snap2.revision, 2);
  assert.equal(snap2.class_name, "高三（1）班");
  assert.deepEqual(snap2.image_ids, []);
  assert.deepEqual(snap2.assignments.map((item) => item.id), ["3"]);
  assert.equal(kv.store.has("image:img1"), false);
});

test("incremental merges upserts/deletes, sorts by order, updates class_name and images", async () => {
  const kv = createKV();
  const seed = await callPush(kv, fullPayload(
    [
      assignment("1", "旧物理", { attachments: [attachment("img1", "旧图.png")] }),
      assignment("2", "阅读", { attachments: [attachment("img2", "阅读图.png")] }),
      assignment("3", "数学"),
    ],
    { img1: image("img1"), img2: image("img2") },
  ));
  assert.equal(seed.status, 200);
  assert.equal(seed.body.revision, 1);

  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [
      assignment("1", "物理实验报告（修改）", { attachments: [attachment("img1", "旧图.png")] }),
      assignment("4", "英语单词", { attachments: [attachment("img3", "新图.png")] }),
    ],
    deletes: ["2"],
    order: ["4", "1", "3"],
    images: { img3: image("img3") },
    class_name: "高三（1）班",
    generated_at: "2026-12-28T12:05:00+08:00",
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.ok, true);
  assert.equal(inc.body.mode, "incremental");
  assert.equal(inc.body.revision, 2);
  assert.equal(inc.body.class_name, "高三（1）班");
  assert.equal(inc.body.assignments, 3);
  assert.equal(inc.body.images, 2);
  assert.equal(inc.body.generated_at, "2026-12-28T04:05:00.000Z");

  const snap = storedSnapshot(kv);
  assert.equal(snap.revision, 2);
  assert.equal(snap.schema, 1);
  assert.equal(snap.class_name, "高三（1）班");
  assert.equal(snap.generated_at, "2026-12-28T04:05:00.000Z");
  assert.equal(snap.synced_at, inc.body.synced_at);
  assert.deepEqual(snap.assignments.map((item) => item.id), ["4", "1", "3"]);
  assert.equal(snap.assignments[0].title, "英语单词");
  assert.equal(snap.assignments[1].title, "物理实验报告（修改）");
  assert.equal(snap.assignments[2].title, "数学");
  // Existing image reference survives without being re-uploaded; new image is stored.
  assert.deepEqual(snap.assignments[1].attachments, [{ id: "img1", name: "旧图.png", is_image: true }]);
  assert.deepEqual(snap.assignments[0].attachments, [{ id: "img3", name: "新图.png", is_image: true }]);
  assert.deepEqual(new Set(snap.image_ids), new Set(["img1", "img3"]));
  assert.equal(kv.store.has("image:img1"), true);
  assert.equal(kv.store.has("image:img3"), true);
  assert.equal(kv.store.has("image:img2"), false);
});

test("incremental resolves existing/new/unknown image references", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [assignment("1", "A", { attachments: [attachment("img1", "a.png")] })],
    { img1: image("img1") },
  ));

  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [
      assignment("1", "A", {
        attachments: [
          attachment("img1", "existing.png"),
          attachment("img2", "new.png"),
          attachment("imgGhost", "ghost.png"),
          attachment("file1", "doc.pdf", false),
        ],
      }),
    ],
    order: ["1"],
    images: { img2: image("img2") },
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.images, 2);

  const snap = storedSnapshot(kv);
  assert.deepEqual(snap.assignments[0].attachments, [
    { id: "img1", name: "existing.png", is_image: true },
    { id: "img2", name: "new.png", is_image: true },
    { id: "imgGhost", name: "ghost.png", is_image: false },
    { id: "file1", name: "doc.pdf", is_image: false },
  ]);
  assert.deepEqual(snap.image_ids, ["img1", "img2"]);
  assert.equal(kv.store.has("image:img1"), true);
  assert.equal(kv.store.has("image:img2"), true);
  assert.equal(kv.store.has("image:imgGhost"), false);
});

test("incremental cleans unreferenced images and ignores unreferenced new images", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [
      assignment("1", "A", { attachments: [attachment("img1", "a.png")] }),
      assignment("2", "B", { attachments: [attachment("img2", "b.png")] }),
    ],
    { img1: image("img1"), img2: image("img2") },
  ));

  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("1", "A（图片已移除）")],
    deletes: ["2"],
    order: ["1"],
    images: { imgOrphan: image("orphan") },
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.images, 0);

  const snap = storedSnapshot(kv);
  assert.deepEqual(snap.image_ids, []);
  assert.deepEqual(snap.assignments.map((item) => item.id), ["1"]);
  assert.equal(kv.store.has("image:img1"), false);
  assert.equal(kv.store.has("image:img2"), false);
  assert.equal(kv.store.has("image:imgOrphan"), false);
});

test("incremental tolerates an existing image being re-sent by the client", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [assignment("1", "A", { attachments: [attachment("img1", "a.png")] })],
    { img1: image("img1") },
  ));
  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("1", "A（改标题）", { attachments: [attachment("img1", "a.png")] })],
    order: ["1"],
    images: { img1: image("img1") },
  }));
  assert.equal(inc.status, 200);
  const snap = storedSnapshot(kv);
  assert.equal(snap.assignments[0].title, "A（改标题）");
  assert.deepEqual(snap.image_ids, ["img1"]);
  assert.equal(kv.store.has("image:img1"), true);
});

test("incremental keeps replacement in place, appends new upserts, and allows class_name-only updates", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload([assignment("1", "A"), assignment("2", "B")]));

  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("3", "C"), assignment("2", "B（改）")],
    order: [],
    class_name: "新班级",
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.class_name, "新班级");
  assert.deepEqual(storedSnapshot(kv).assignments.map((item) => item.id), ["1", "2", "3"]);
  assert.deepEqual(storedSnapshot(kv).assignments.map((item) => item.title), ["A", "B（改）", "C"]);

  const renamed = await callPush(kv, incrementalPayload(2, {
    upserts: [],
    deletes: [],
    order: ["1", "2", "3"],
    class_name: "再改一次",
  }));
  assert.equal(renamed.status, 200);
  assert.equal(renamed.body.mode, "incremental");
  assert.equal(renamed.body.revision, 3);
  assert.equal(renamed.body.class_name, "再改一次");
  assert.equal(renamed.body.assignments, 3);
  assert.equal(storedSnapshot(kv).class_name, "再改一次");
});

test("revision conflict returns 409 with current revision and writes nothing", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload([assignment("1", "A")]));
  const beforeSnapshot = kv.store.get("snapshot");
  const putsBefore = kv.log.puts.length;
  const deletesBefore = kv.log.deletes.length;

  const inc = await callPush(kv, incrementalPayload(0, {
    upserts: [assignment("2", "B")],
    order: ["1", "2"],
    images: { imgNew: image("new") },
  }));
  assert.equal(inc.status, 409);
  assert.equal(inc.body.error, "revision_conflict");
  assert.equal(inc.body.revision, 1);
  assert.equal(kv.store.get("snapshot"), beforeSnapshot);
  assert.equal(kv.log.puts.length, putsBefore);
  assert.equal(kv.log.deletes.length, deletesBefore);
  assert.equal(kv.store.has("image:imgNew"), false);

  // A stale base revision is reported before optional incremental fields are validated.
  const minimalConflict = await callPush(kv, { mode: "incremental", base_revision: 0 });
  assert.equal(minimalConflict.status, 409);
  assert.equal(minimalConflict.body.error, "revision_conflict");
  assert.equal(minimalConflict.body.revision, 1);
  assert.equal(kv.store.get("snapshot"), beforeSnapshot);
});

test("snapshot_missing is returned when there is no snapshot", async () => {
  const kv = createKV();
  const inc = await callPush(kv, incrementalPayload(0, {
    upserts: [assignment("1", "A")],
    order: ["1"],
  }));
  assert.equal(inc.status, 409);
  assert.equal(inc.body.error, "snapshot_missing");
  assert.equal(kv.log.puts.length, 0);
  assert.equal(kv.store.has("snapshot"), false);
});

test("legacy snapshots without revision are treated as revision 0", async () => {
  const kv = createKV();
  const legacy = {
    schema: 1,
    class_name: "旧班级",
    generated_at: "2026-12-27T04:00:00.000Z",
    synced_at: "2026-12-27T04:00:00.000Z",
    assignments: [assignment("1", "旧作业", { attachments: [attachment("img1", "旧图.png")] })],
    image_ids: ["img1"],
  };
  kv.store.set("snapshot", JSON.stringify(legacy));
  kv.store.set("image:img1", new Uint8Array([1, 2, 3]));

  const conflict = await callPush(kv, incrementalPayload(1, { order: ["1"] }));
  assert.equal(conflict.status, 409);
  assert.equal(conflict.body.error, "revision_conflict");
  assert.equal(conflict.body.revision, 0);

  const inc = await callPush(kv, incrementalPayload(0, {
    upserts: [assignment("2", "新作业")],
    order: ["1", "2"],
    class_name: "新班级",
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.revision, 1);
  assert.equal(inc.body.class_name, "新班级");
  const snap = storedSnapshot(kv);
  assert.equal(snap.revision, 1);
  assert.equal(snap.class_name, "新班级");
  assert.deepEqual(snap.assignments.map((item) => item.id), ["1", "2"]);
  assert.deepEqual(snap.image_ids, ["img1"]);
  assert.equal(kv.store.has("image:img1"), true);

  // A full push on a legacy snapshot also starts at revision 1.
  const kv2 = createKV();
  kv2.store.set("snapshot", JSON.stringify({ schema: 1, class_name: "旧", assignments: [], image_ids: [] }));
  const full = await callPush(kv2, fullPayload([assignment("1", "A")]));
  assert.equal(full.status, 200);
  assert.equal(full.body.revision, 1);
});

test("full push after incremental replaces the snapshot and continues revision numbering", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [assignment("1", "A", { attachments: [attachment("img1", "a.png")] })],
    { img1: image("img1") },
  ));
  await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("2", "B")],
    order: ["1", "2"],
  }));

  const full = await callPush(kv, fullPayload(
    [assignment("3", "C", { attachments: [attachment("img3", "c.png")] })],
    { img3: image("img3") },
  ));
  assert.equal(full.status, 200);
  assert.equal(full.body.mode, "full");
  assert.equal(full.body.revision, 3);
  assert.equal(full.body.assignments, 1);
  assert.equal(full.body.images, 1);

  const snap = storedSnapshot(kv);
  assert.equal(snap.revision, 3);
  assert.deepEqual(snap.assignments.map((item) => item.id), ["3"]);
  assert.deepEqual(snap.image_ids, ["img3"]);
  assert.equal(kv.store.has("image:img1"), false);
  assert.equal(kv.store.has("image:img2"), false);
  assert.equal(kv.store.has("image:img3"), true);
});

test("incremental validates payloads before touching KV", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload([assignment("1", "A")]));
  const snapshotBefore = kv.store.get("snapshot");
  const putsBefore = kv.log.puts.length;

  const cases = [
    [{ mode: "incremental", base_revision: 1, upserts: [], deletes: [], order: [], extra: true, images: { "bad id!": image("x") } }, 400, "invalid_image_id"],
    [incrementalPayload(1, { images: { img1: { content_type: "image/gif", data: "AA==" } } }), 400, "invalid_image_type"],
    [incrementalPayload(1, { images: { img1: { content_type: "image/jpeg", data: "@@@" } } }), 413, "invalid_image"],
    [incrementalPayload(1, { images: { img1: { content_type: "image/jpeg", data: "A".repeat(Math.ceil((3 * 1024 * 1024 * 4) / 3) + 16) } } }), 413, "image_too_large"],
    [incrementalPayload(1, { upserts: [{ title: "", content: "" }] }), 400, "invalid_assignment"],
    [incrementalPayload(1, { upserts: ["not-an-object"] }), 400, "invalid_assignment"],
    [incrementalPayload(1, { deletes: ["../escape"] }), 400, "invalid_payload"],
    [incrementalPayload(1, { upserts: {}, deletes: {}, order: {} }), 400, "invalid_payload"],
  ];

  for (const [payload, status, code] of cases) {
    const res = await callPush(kv, payload);
    assert.equal(res.status, status, JSON.stringify(res.body));
    assert.equal(res.body.error, code, JSON.stringify(res.body));
  }

  const malformed = [
    [incrementalPayload(1, { upserts: "bad" }), "invalid_payload"],
    [incrementalPayload(1, { deletes: "bad" }), "invalid_payload"],
    [incrementalPayload(1, { order: "bad" }), "invalid_payload"],
    [{ ...incrementalPayload(1), base_revision: "1" }, "invalid_payload"],
    [{ ...incrementalPayload(1), base_revision: -1 }, "invalid_payload"],
    [{ ...incrementalPayload(1), mode: "bogus" }, "invalid_payload"],
  ];
  for (const [payload, code] of malformed) {
    const res = await callPush(kv, payload);
    assert.equal(res.status, 400, JSON.stringify(res.body));
    assert.equal(res.body.error, code, JSON.stringify(res.body));
  }

  // 61 images exceeds the per-request image cap.
  const many = {};
  for (let index = 0; index < 61; index += 1) many[`img${index}`] = image(`img${index}`);
  const tooMany = await callPush(kv, incrementalPayload(1, { images: many }));
  assert.equal(tooMany.status, 413);
  assert.equal(tooMany.body.error, "too_many_images");

  assert.equal(kv.store.get("snapshot"), snapshotBefore);
  assert.equal(kv.log.puts.length, putsBefore);
});

test("incremental enforces the 300-assignment total limit after merging", async () => {
  const kv = createKV();
  const seeded = [];
  for (let index = 1; index <= 300; index += 1) seeded.push(assignment(String(index), `作业${index}`));
  const full = await callPush(kv, fullPayload(seeded));
  assert.equal(full.status, 200);
  assert.equal(full.body.assignments, 300);
  assert.equal(full.body.revision, 1);

  const fullOrder = seeded.map((item) => item.id);
  const overflow = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("301", "超限作业")],
    order: [...fullOrder, "301"],
  }));
  assert.equal(overflow.status, 413);
  assert.equal(overflow.body.error, "too_many_assignments");
  assert.equal(storedSnapshot(kv).revision, 1);
  assert.equal(storedSnapshot(kv).assignments.length, 300);

  const replace = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("1", "作业1（改）")],
    order: fullOrder,
  }));
  assert.equal(replace.status, 200);
  assert.equal(replace.body.revision, 2);
  assert.equal(replace.body.assignments, 300);
  const snap = storedSnapshot(kv);
  assert.equal(snap.revision, 2);
  assert.equal(snap.assignments.length, 300);
  assert.equal(snap.assignments[0].title, "作业1（改）");
});

test("cleanup walks paginated KV image lists", async () => {
  const kv = createKV({ pageSize: 2 });
  const images = {};
  const assignments = [];
  for (let index = 1; index <= 5; index += 1) {
    images[`img${index}`] = image(`img${index}`);
    assignments.push(assignment(String(index), `作业${index}`, { attachments: [attachment(`img${index}`, `${index}.png`)] }));
  }
  await callPush(kv, fullPayload(assignments, images));
  assert.equal(kv.store.has("image:img5"), true);

  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: assignments.map((item) => assignment(item.id, `${item.title}（无图）`)),
    order: assignments.map((item) => item.id),
  }));
  assert.equal(inc.status, 200);
  assert.equal(inc.body.images, 0);
  for (const key of [...kv.store.keys()]) {
    assert.equal(key.startsWith("image:"), false, `leftover image key: ${key}`);
  }
  assert.deepEqual(storedSnapshot(kv).image_ids, []);
});

test("full push preserves the original auth, error codes and messages", async () => {
  const kv = createKV();
  const noKv = await callPush(kv, fullPayload([]), { env: { KV: null } });
  assert.equal(noKv.status, 500);
  assert.equal(noKv.body.error, "storage_not_configured");
  assert.equal(noKv.body.message, "服务端未绑定 KV 存储。");

  const noPushToken = await callPush(kv, fullPayload([]), { pushToken: "" });
  assert.equal(noPushToken.status, 500);
  assert.equal(noPushToken.body.error, "push_not_configured");
  assert.equal(noPushToken.body.message, "服务端未配置 PUSH_TOKEN。");

  const unauthorized = await callPush(kv, fullPayload([]), { token: "wrong-token-123456" });
  assert.equal(unauthorized.status, 401);
  assert.equal(unauthorized.body.error, "unauthorized");
  assert.equal(unauthorized.body.message, "推送令牌无效。");

  const invalidJson = await callPush(kv, "{not json", { token: PUSH_TOKEN });
  assert.equal(invalidJson.status, 400);
  assert.equal(invalidJson.body.error, "invalid_json");
  assert.equal(invalidJson.body.message, "请求体不是合法 JSON。");

  const arrayPayload = await callPush(kv, [1, 2, 3]);
  assert.equal(arrayPayload.status, 400);
  assert.equal(arrayPayload.body.error, "invalid_payload");
  assert.equal(arrayPayload.body.message, "快照格式不正确。");

  const missingAssignments = await callPush(kv, { mode: "full", images: {} });
  assert.equal(missingAssignments.status, 400);
  assert.equal(missingAssignments.body.error, "invalid_payload");
  assert.equal(missingAssignments.body.message, "快照缺少 assignments 数组。");

  const missingLegacyAssignments = await callPush(kv, { images: {} });
  assert.equal(missingLegacyAssignments.status, 400);
  assert.equal(missingLegacyAssignments.body.message, "快照缺少 assignments 数组。");

  const tooManyAssignments = await callPush(kv, fullPayload(
    Array.from({ length: 301 }, (_, index) => assignment(String(index + 1), `作业${index + 1}`)),
  ));
  assert.equal(tooManyAssignments.status, 413);
  assert.equal(tooManyAssignments.body.error, "too_many_assignments");

  const tooManyImages = {};
  for (let index = 0; index < 61; index += 1) tooManyImages[`img${index}`] = image(`img${index}`);
  const imageCap = await callPush(kv, fullPayload([], tooManyImages));
  assert.equal(imageCap.status, 413);
  assert.equal(imageCap.body.error, "too_many_images");

  const badImageType = await callPush(kv, fullPayload([], { img1: { content_type: "image/gif", data: "AA==" } }));
  assert.equal(badImageType.status, 400);
  assert.equal(badImageType.body.error, "invalid_image_type");
  assert.equal(badImageType.body.message, "仅支持 JPEG / PNG / WebP 图片。");

  const badAssignment = await callPush(kv, fullPayload([{ id: "1", title: "" }]));
  assert.equal(badAssignment.status, 400);
  assert.equal(badAssignment.body.error, "invalid_assignment");
  assert.equal(badAssignment.body.message, "存在缺少标题的作业。");

  const hugeRequest = fakeRequest({
    headers: {
      Authorization: `Bearer ${PUSH_TOKEN}`,
      "Content-Type": "application/json",
      "content-length": String(25 * 1024 * 1024 + 1),
    },
    body: {},
  });
  const tooLarge = await callPush(kv, null, { request: hugeRequest });
  assert.equal(tooLarge.status, 413);
  assert.equal(tooLarge.body.error, "payload_too_large");
  assert.equal(tooLarge.body.message, "快照过大（上限 25 MB），请压缩图片后重试。");

  assert.equal(kv.store.has("snapshot"), false);
});

test("method guards and DELETE cleanup remain unchanged", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [assignment("1", "A", { attachments: [attachment("img1", "a.png")] })],
    { img1: image("img1") },
  ));

  const env = { KV: kv, PUSH_TOKEN, CLASS_TOKEN };
  const getResponse = await onRequest({
    request: new Request(PUSH_URL, { method: "GET" }),
    env,
  });
  assert.equal(getResponse.status, 405);
  assert.equal(getResponse.headers.get("allow"), "POST, DELETE");
  assert.equal((await getResponse.json()).error, "method_not_allowed");

  const deleteResponse = await onRequestDelete({
    request: new Request(PUSH_URL, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${PUSH_TOKEN}` },
    }),
    env,
  });
  assert.equal(deleteResponse.status, 200);
  assert.deepEqual(await deleteResponse.json(), { ok: true, cleared: true });
  assert.equal(kv.store.has("snapshot"), false);
  assert.equal(kv.store.has("image:img1"), false);

  const deleteUnauthorized = await onRequestDelete({
    request: new Request(PUSH_URL, { method: "DELETE" }),
    env,
  });
  assert.equal(deleteUnauthorized.status, 401);
});

test("incremental re-checks the snapshot revision before writing", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload([assignment("1", "A")]));
  const originalGet = kv.get.bind(kv);
  let snapshotReads = 0;
  kv.get = async (key) => {
    if (key === "snapshot") {
      snapshotReads += 1;
      if (snapshotReads === 2) {
        const bumped = JSON.parse(await originalGet(key));
        bumped.revision = 2;
        return JSON.stringify(bumped);
      }
    }
    return originalGet(key);
  };
  const putsBefore = kv.log.puts.length;
  const inc = await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("2", "B")],
    order: ["1", "2"],
    images: { imgNew: image("new") },
  }));
  assert.equal(inc.status, 409);
  assert.equal(inc.body.error, "revision_conflict");
  assert.equal(inc.body.revision, 2);
  assert.equal(kv.log.puts.length, putsBefore);
  assert.equal(kv.store.has("image:imgNew"), false);
  assert.equal(storedSnapshot(kv).revision, 1);
});

test("H5 snapshot API ignores revision/image_ids added by incremental pushes", async () => {
  const kv = createKV();
  await callPush(kv, fullPayload(
    [assignment("1", "物理", { attachments: [attachment("img1", "图.png")] })],
    { img1: image("img1") },
  ));
  await callPush(kv, incrementalPayload(1, {
    upserts: [assignment("2", "英语")],
    order: ["2", "1"],
  }));

  const response = await getParentSnapshot({
    request: new Request(`https://example.test/api/parent/${encodeURIComponent(CLASS_TOKEN)}`, {
      headers: { Accept: "application/json" },
    }),
    env: { CLASS_TOKEN, KV: kv },
    params: { token: CLASS_TOKEN },
  });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.schema, 1);
  assert.equal(body.class_name, "高二（3）班");
  assert.deepEqual(body.assignments.map((item) => item.id), ["2", "1"]);
  assert.equal(body.assignments[1].attachments[0].is_image, true);
  assert.equal(
    body.assignments[1].attachments[0].image_url,
    `/api/parent/${encodeURIComponent(CLASS_TOKEN)}/image/img1`,
  );
  assert.equal("revision" in body, false);
  assert.equal("image_ids" in body, false);
});

# 三方共阅 · 作业查看页（Cloudflare Pages）

一个班、免备案、零服务器运维的作业查看页：把学校电脑上的**未截止作业**快照，通过 HTTPS 推送到 Cloudflare，家长、学生、老师在微信里打开固定链接随时查看。

- 公网地址：<https://homework.fire-tnt.cn/>（根路径自动跳转到本班令牌链接）
- **设置入口（v1.4.0 起；当前 v1.6.0）**：班级作业板 → **设置 → 三方共阅**（无需另装脚本/计划任务；v1.3.0 曾用名“家长页”，配置与令牌自动沿用；**v1.6.0 随本版本发布更新并部署 H5 新视觉与 landing 展示页，未改同步协议、未写 KV**）
- **家长看到的 H5 品牌**：只显示 **班级作业板**（`<title>` 与页头品牌），不出现“家长查看 / 家长端 / 家长页 / 三方共阅”字样（禁词=0）；页脚有 **Made by BD1BWG** + wordmark logo（链接 <https://fire-tnt.cn>）与“只读 / 仅显示未截止作业 / 不展示学生个人信息”
- **v1.6.0 H5 视觉**：深绿纯色 hero（无渐变/光晕/“今日作业”小标）+ 中性浅灰绿画布 `#F1F4F1` + 白卡 `#FFFFFF` + 品牌绿 `#1B4D3F`；卡片无彩色左边框/整卡学科底色/入场动画；`N 项待完成` + `同步于 HH:MM` 来自真实快照（同步时间只在 hero 一处）；空态/错误/缓存态保留；桌面 2 列、手机 1 列；只读、无输入/表单。
- 旧版/备选同步方式：`scripts/sync_parent.py` + Windows 批处理（`windows/`，仅全量推送；已由内置同步取代，建议卸载旧计划任务）
- Cloudflare Pages 项目：`class-homework-parent`
- 存储：Cloudflare KV（`CLASS_HOMEWORK_PARENT_KV`）
- 服务端与前端：全部在本目录（`functions/`、`public/`、`scripts/`），以 GPL-3.0-or-later 开源；不含任何密钥或真实令牌。

![手机端预览](docs/parent-preview-mobile.jpg)

> 预览图为本地验收用示例班级（v1.6.0 新视觉）；**生产环境由学校电脑真实同步，只显示未截止作业**。v1.4.0 发布验收的 E2E 使用合成测试数据并已原样恢复原快照（sha256 校验一致），**未清空生产快照**。**v1.5.1 未修改、未部署本目录**；**v1.6.0 随本版本发布仅更新并部署 H5 静态资源（`public/parent.html|css|js`）与 `functions/index.js` landing 展示页**（`push.js` 同步协议、KV 结构未改；不写 KV、不清空快照）。部署前后只读核对（`cf-readonly.py` + `cf-h5-render-verify.py`）与部署/回滚记录见 `dist/交付说明.md` / `dist/发布说明-v1.6.0.md` 及本文件“部署与运维 → v1.6.0 部署与回滚”。

## 命名与品牌口径（v1.4.0 起；v1.6.0 仅更新 H5 展示）

| 位置 | 用词 | 说明 |
| --- | --- | --- |
| 软件设置页标签/标题 | **三方共阅** | 家长 · 学生 · 老师共用；4 字；替换了 v1.3.0 的“家长页” |
| 软件设置页地址/说明 | 三方共阅地址、启用三方共阅同步、每小时全量同步 | 仅设置/状态/错误提示里出现 |
| 家长端 H5（本目录 `public/`） | **班级作业板** | 只保留品牌与功能文案；**不出现**“家长查看 / 家长端 / 家长页 / 三方共阅” |
| 上传页页脚 | Made by BD1BWG + wordmark logo | 链接 <https://fire-tnt.cn>；与 H5 页脚一致 |
| 旧版独立脚本/计划任务 | **作业查看页** | 用户可见旧“家长页”文案改为中性“作业查看页”；需要指设置入口时写“设置 → 三方共阅”；文件名保持兼容 |
| 旧计划任务名 | `班级作业板-作业查看页同步` | `卸载同步任务.bat` 会同时清理历史任务名“班级作业板-家长页同步” |

> 说明：`parent_*` 设置键、`/api/parent/<token>`、`parent-sync` 相关接口、`sync_parent.py`、`.bat` 文件名等内部标识保持不变，避免升级破坏兼容；改名只影响用户可见文案。

## 为什么是 Cloudflare Pages

| 需求 | 实现 |
| --- | --- |
| 学校电脑 20:30 自动关机后家长仍能看 | 作业查看页和快照在 Cloudflare，24 小时可访问；关机前同步一次即可 |
| 免备案 | Cloudflare 全球网络，不需要 ICP；域名只需实名 |
| 成本尽量低 | Pages / Functions / KV 免费额度对一个班足够，只花域名钱 |
| 不暴露学校电脑 / 家里 NAS | 学校电脑只做出站 HTTPS 推送；NAS 只做私有备份 |
| 一个固定链接、家长用微信打开 | `https://homework.fire-tnt.cn/`，移动端 H5，无需安装 App |
| 只读、家长只看不改 | 只读接口；无上传/编辑入口；不展示学生个人信息 |
| **已截止作业不出现** | 同步时不上传；旧快照由云端 API 过滤；H5 本地再过滤一次 |
| **增量同步省流量** | v1.4.0 起作业变更只传差异；每小时全量校准（可关闭）；409 冲突自动回退全量 |

### 架构

```
学校电脑（班级作业板，SQLite 为源数据）
  │  v1.4.0 设置→三方共阅：
  │    启动/手动“立即同步”→ 全量；作业变更后约 1.5 秒防抖 → 增量；
  │    约每 60 秒检查；每小时全量校准一次（可关闭）
  │  旧版/备选：sync_parent.py 每 2 分钟/手动（仅全量）
  │  HTTPS POST /api/push  （Bearer PUSH_TOKEN，User-Agent 必须自定义）
  ▼
Cloudflare Pages + Pages Functions + KV
  ├─ GET /p/<CLASS_TOKEN>      作业查看页 H5（品牌：班级作业板）
  ├─ GET /api/parent/<token>   仅未截止作业 JSON（过滤旧快照/已过期）
  ├─ GET /api/parent/<token>/image/<id>  压缩后的作业图片
  ├─ POST /api/push            全量/增量写入快照与图片（PUSH_TOKEN）
  └─ DELETE /api/push          清空云端快照（PUSH_TOKEN）
  ▲
家里 NAS（可选）
  └─ 定时拉取快照 JSON 做私有备份（不暴露公网）
```

**数据边界：**
- 云端仅有：班级名称、**未截止**作业的标题/正文/科目/层级/截止时间/锁定状态、压缩后的图片、同步时间、快照 revision；
- 已截止作业不进入快照（若旧快照里已有，云端 API 和 H5 都会过滤）；
- 不上传：学生姓名、家长手机号、成绩、账号、原始附件、设置、日志、推送令牌；
- 原始 SQLite、原图、完整附件、历史作业留在学校电脑和 NAS。

## 页面功能

- **v1.6.0 视觉**：深绿纯色 hero（品牌行“班级作业板”+ 刷新 ghost、班名、日期、`N 项待完成`、`同步于 HH:MM`；无“今日作业”小标/绿点/胶囊/渐变光晕）；中性 `--paper` 画布、白卡（1px 线 + 轻阴影）、品牌绿；无彩色左边框、整卡学科底色、入场动画；
- 仅显示未截止作业，按截止时间从近到远；无截止日期作业保留；
- 到期时间普通文字（“今天 21:00 截止”“明天 07:50 截止”“12月30日 07:50 截止”；今天/明天琥珀、已截止红）；**不再每行重复“已截止”标签**；
- 截止时刻到达后，页面本地计时器会立即移除该作业（不依赖下一次网络同步）；
- 标题、正文（保留换行）、9 学科类别色标签（按底色自动压暗到 ≥4.5:1）、A/B 层标签、锁定图标；
- 内联图片：白卡内缩略图（单图 4:3、双图 2 列、3+ 图 3 列 + “+N”）；点击打开大图，支持左右切换、键盘 Esc/←/→、手机左右滑动；
- 非图片附件只显示“另有 N 个文件（仅在校内查看）”，不提供下载；
- 自动刷新（60 秒）、手动刷新、回到前台自动刷新；同步时间只在 hero 一处（`同步于 HH:MM`；缓存“上次缓存 …”；失败“连接失败”；404“尚未同步”；失效“链接已失效”）；
- 断网/服务不可用时显示上次缓存并提示；链接失效显示明确提示；无待完成作业时显示空状态“暂无待完成作业 / 已截止的作业不会显示；有新作业时会自动更新。”并带“重新加载”；
- 页脚：`只读`、`仅显示未截止作业`、`不展示学生个人信息`（独立 span + gap，不用 `·`）；**Made by BD1BWG** + wordmark logo（链接 <https://fire-tnt.cn>，`target=_blank rel=noopener`，CSP/本地资源自洽）；
- 表头 `noindex`、`no-referrer`、CSP、`X-Frame-Options: DENY`；静态资源和 API 均带安全头；`functions/index.js` landing 兜底页（未配置 `CLASS_TOKEN` 或 `ROOT_REDIRECT=0` 时显示）已同步 v1.6.0 配色与只读提示/字标。

## 使用流程

### 1. 新版（推荐）：在软件里配置

1. 安装/升级到 **班级作业板 v1.4.0+**（当前 **v1.6.0**；v1.3.0 的“家长页”配置会自动沿用）；
2. 打开 **设置 → 三方共阅**；
3. 确认三方共阅地址（默认 `https://homework.fire-tnt.cn`）；
4. 粘贴管理员提供的 **推送令牌 `PUSH_TOKEN`**（只写不回显；仅保存在本机 `data/settings.json`，不会上传到 H5/日志/仓库）；
5. 点击 **保存并同步**：启用自动同步并立即推送一次**全量**；状态区会显示“全量”与本次请求字节数；
6. 之后软件在作业新增/修改/删除/锁定后约 1.5 秒防抖做**增量推送**；约每 60 秒检查一次；失败会在下一轮自动重试；
7. **每小时全量同步**（默认开启，可在同一页关闭）：即使增量正常，也每小时补一次完整快照校准；关闭后仅增量，而启动/手动“立即同步”/修改地址或令牌仍为全量；
8. 状态区会显示最近一次成功/失败、**全量/增量**、作业与图片数、请求字节（约 KB）、跳过原因等；403/401/409 等错误会脱敏后提示；
9. 手机/微信测试：点“打开三方共阅”或分享 `https://homework.fire-tnt.cn/`；建议把根链接发到家长群置顶；
10. 无需再安装旧的每 2 分钟计划任务；如果旧版同步任务仍在运行，请先按“旧版计划任务与脚本”卸载，避免重复推送。

> 旧版 v1.2.0 或需要独立同步时，可使用下方备选流程（仅全量推送，仍兼容新服务端）。

### 2. 旧版/备选：独立同步脚本

从管理员单独保存的“作业查看页同步配置包”（含推送令牌，不随公开仓库/发布包分发；本机位于 `.tmp-cf-tools/school-sync-kit/`）中，或从 `cloudflare-parent/scripts` 与 `cloudflare-parent/windows` 复制以下文件到**班级作业板程序目录**（与 `app.pyc`、`runtime`、`data` 同级）：

- `sync_parent.py`
- `同步家长页.bat`（文件名保持兼容；提示文案已改为“作业查看页”）
- `配置家长页同步.bat`（同上）
- `家长页后台同步.bat`（同上）
- `安装每2分钟同步任务.bat`（旧版/备选；新装建议直接用内置同步）
- `卸载同步任务.bat`
- `parent-sync.json`（含作业查看页地址和推送令牌；也可放进 `data\`，脚本优先读 `data\parent-sync.json`，否则读程序目录下的）

双击 `同步家长页.bat` 首次同步；双击 `安装每2分钟同步任务.bat` 安装计划任务；日志在 `data\logs\parent-sync.log`。独立脚本每次都是**全量**推送，服务端会正常递增 revision；不会启用增量。

### 3. 分享给家长

- 直接分享：**https://homework.fire-tnt.cn/**（自动跳到本班令牌链接）；
- 或分享令牌链接：`https://homework.fire-tnt.cn/p/<CLASS_TOKEN>`；
- 建议在家长微信群置顶该链接；页面只读，不展示学生个人信息；**不要把推送令牌发给家长**；
- 家长打开后看到的品牌是“班级作业板”；页脚有 Made by BD1BWG + logo。

## 增量同步协议（v1.4.0 起；v1.5.1 未改动）

同步协议在原有“全量快照推送”基础上增加 **revision 增量**，向后兼容旧客户端（只发全量）与旧快照（无 revision 视为 0）。

### 快照与 revision

- 云端 `snapshot` 增加整数字段 `revision`（从 1 开始；旧快照没有该字段时按 0 处理）。
- 每次成功写入（全量或增量）都令 `revision = 当前 revision + 1`。
- 服务端响应都带 `ok: true`、`mode`（`"full"` / `"incremental"`）、`revision`、`class_name`、`assignments`（数量）、`images`（数量）、`generated_at`、`synced_at`。
- 仍保留原有校验/限制：请求体 ≤ 25 MB，最多 300 项作业、60 张图、单张 ≤ 3 MB（仅 JPEG/PNG/WebP）、每项最多 30 个附件；`User-Agent` 必须自定义（默认 Python-urllib 会被 Cloudflare 1010 拦截，客户端应使用 `ClassHomeworkBoard-ParentSync/...`）。

### 全量推送（保持兼容）

```http
POST /api/push
Authorization: Bearer <PUSH_TOKEN>
Content-Type: application/json

{
  "schema": 1,
  "class_name": "高二（3）班",
  "generated_at": "2026-12-28T12:00:00+08:00",
  "assignments": [ ... ],
  "images": { "<image_id>": { "content_type": "image/jpeg", "data": "<base64>" } }
}
```

`mode` 省略、`null` 或 `"full"` 时即全量：整体替换快照、清理未被引用的 `image:*`、并 `revision = 旧 revision + 1`。旧客户端无需任何改动。

### 增量推送

```http
POST /api/push
Authorization: Bearer <PUSH_TOKEN>
Content-Type: application/json

{
  "schema": 1,
  "mode": "incremental",
  "base_revision": 7,
  "class_name": "高二（3）班",
  "generated_at": "2026-12-28T12:05:00+08:00",
  "upserts": [ { "id": "a1", "title": "……", "attachments": [ ... ] } ],
  "deletes": [ "a9" ],
  "order": [ "a1", "a2", "a3" ],
  "images": { "<upsert 涉及作业的 image_id（新增图 + 这些作业已引用的既有图）>": { "content_type": "image/jpeg", "data": "<base64>" } }
}
```

- `upserts`：新增或**规范 JSON 发生变化**（含 `updated_at`）的作业；`deletes`：消失的作业 ID；`order`：当前全部**未截止**作业 ID 顺序；
- `images`：upserts 涉及作业的图片（新增图片 + 这些作业已引用的既有图片）；未变化作业的图片不重发；`upserts` 里 `is_image` 的附件可引用已有 `image_id`（云端已有）或本次新图；
- 服务端合并规则：在现有顺序上原地替换 upsert、删除 deletes、追加新 upsert，再按 `order` 排序；合并后重新计算 `image_ids` 并清理未引用图片；
- 若 `class_name` 变化但作业无变化，客户端仍可发增量（`upserts/deletes` 为空）；
- 成功响应：`{ "ok": true, "mode": "incremental", "revision": 8, "class_name": "...", "assignments": N, "images": M, "generated_at": "...", "synced_at": "..." }`。

### 冲突、回退与旧服务端兼容

| 情况 | 服务端响应 | 客户端处理 |
| --- | --- | --- |
| `base_revision` 与云端当前 revision 不一致 | `409 {"error":"revision_conflict","message":"快照版本冲突，请基于最新版本重试。","revision":<当前>}` | 立即回退一次**全量**推送（拿到新 revision 后恢复增量） |
| 云端尚无快照（首次/被清空/旧快照不可用） | `409 {"error":"snapshot_missing","message":"云端还没有可用快照，请先执行全量推送。"}` | 回退一次全量推送 |
| 旧服务端不认识增量或字段不合法 | `400` / `404` / `405` | 回退一次全量推送（旧服务端可正常接收全量） |
| 2xx 但 `ok:false`、响应缺少/非法 `revision`、或服务端以 `mode:"full"` 应答 | `200`（协议不兼容） | 回退一次全量；若服务端已按全量处理则按全量记录（只回退一次，不循环） |
| 401/403 鉴权失败、413 超限、5xx、网络错误/超时、响应非法 JSON | 对应状态码或 — | **不回退**；记录失败（`last.mode` 为尝试模式、`bytes` 为本次请求体），下一轮以同一模式重试；若回退全量也失败，baseline revision 置空、下轮直接全量 |
| 请求体/图片/作业超限 | `413` | 同步端组装时已按 25 MB 先裁剪图片；仍失败则状态提示检查图片数量/大小 |

- 旧客户端只发全量 → 新服务端正常处理并递增 revision，无需升级即可继续工作；
- 旧快照没有 `revision` → 视为 0，新客户端第一次全量后得到 revision=1；
- 旧服务端（全量响应无 revision）：客户端把 baseline revision 存为 `None`；无变化时照常跳过，有变化时直接全量（不会先发一次必失败的增量），每小时全量仍生效；
- 并发保护是 **best-effort**：单班通常只有一台学校电脑推送；若写入期间被其他推送抢先，服务端会在提交前再次比对 revision 并返回 409，客户端回退全量即可；
- 客户端仅在内存保存 `base_revision`（含 assignments 规范 JSON、class_name、order、上次全量时间）；**不持久化 baseline，软件重启后首次同步固定走全量**；`parent_sync_last` 只用于 UI。409 响应里的最新 revision 不直接采用，回退全量重建 baseline。
- 客户端回退触发条件：增量请求收到 400/404/405/409、2xx 但 `ok:false`、缺少/非法 `revision`、或服务端以 `mode:"full"` 应答（只回退一次，不循环）；401/403/413/5xx/网络错误/超时/非法 JSON 不回退，记录失败并下一轮重试同一模式。旧服务端全量响应无 revision 时 baseline revision 存为 `None`，有变化时直接全量（不发必失败的增量）。

### 本机调度策略（v1.4.0 起；v1.5.1 未改动）

| 触发 | 推送方式 |
| --- | --- |
| 启动后首次同步 | 全量 |
| 设置/令牌/地址变化后“保存并同步” | 全量 |
| 手动“立即同步” | 全量（`force`） |
| 作业新增/修改/删除/锁定/班级名变化（约 1.5 秒防抖） | 增量（无 baseline 或增量失败时回退全量） |
| 约每 60 秒检查 | 有变化按上一条；无变化跳过 |
| 每小时全量校准（设置 `parent_sync_hourly_full`，默认开；周期 3600s） | 到周期即全量（即使内容未变）；关闭后不再周期性全量，仅启动/手动/配置变化/回退时全量；重新开启后若距上次全量已超 3600s，下一轮（≤60s）全量 |
| 内容未变化且未到全量周期 | 跳过（状态显示 skipped，不产生请求） |

`/api/parent-sync/status` 返回 `{enabled, url, token_configured, in_progress, parent_sync_hourly_full, last}`；`last` 为 `{at, ok, message, assignments, images, skipped, mode, bytes}`：`mode` 成功为 `full`/`incremental`、跳过为 `skipped`、失败为尝试模式（未发起请求的失败为 `""`）；`bytes` 为本次 HTTP 请求体精确字节数（UTF-8 紧凑 JSON；跳过为 0）。旧 v1.3.x 记录（无 mode/bytes）读取时自动归一化。设置页直接显示“全量/增量”和约 X KB。

## 全量数据量估算

> 以下为**估算 + 本版本实测**，用于评估 Cloudflare 25 MB 请求体上限与日常流量；实际值随作业文字长度、图片数量/尺寸与压缩后大小**近似线性变化**。
> 估算口径：全量请求体 = 元数据 JSON（每项未截止作业约 **424 B**，5 项约 **2.2 KB**）+ 图片压缩后的 Base64（`(JPEG字节+2)//3×4`，另加每张约 96 B 的 map 开销）；不含 HTTP 头、TLS、服务端响应与 KV 写入。编码为紧凑 UTF-8 JSON（`ensure_ascii=False, separators=(",", ":")`）。
> 基准 **A = 5 项未截止 + 1 张 1280px 压缩照片**；图片由同步端自动压缩到 1280px JPEG（quality 78），压缩后通常约 **0.15–0.5 MB/张**（简单/低细节图约 0.2 MB，细节/噪声多的照片约 0.5 MB）。
>
> **本版本实测（backend 脚本 `tests/measure_parent_sync_payload.py`，2026-12-28）**：图片 `photo` 压缩后 205,254 B（约 0.205 MB，base64 273,672 字符）；`noise` 压缩后 536,997 B（约 0.537 MB，base64 715,996 字符）；5 项示例作业（典型中文标题/正文）。复算：`.venv/bin/python tests/measure_parent_sync_payload.py`。

| 场景（按 A 的作业项与图片同比例放大） | 图片数 | 估算全量请求体 | 本版本实测（bytes） | 说明 |
| --- | --- | --- | --- | --- |
| 无图（仅文字，5 项） | 0 | **≈ 2 KB** | **2,219 B ≈ 2.2 KB** | 10/15/25 项实测 4,327 / 6,446 / 10,694 B（≈4.2/6.3/10.4 KB） |
| A：1 张图（简单/低细节图，压缩后约 0.2 MB） | 1 | **≈ 0.2–0.4 MB** | **275,987 B ≈ 0.28 MB**（状态消息“约 270 KB”） | 273,672 B base64 + 元数据 |
| A：1 张图（噪声照片，压缩后约 0.5 MB） | 1 | **≈ 0.66–0.7 MB** | **718,311 B ≈ 0.72 MB** | 715,996 B base64 + 元数据 |
| 2× A（10 项 + 2 图） | 2 | **≈ 0.4–1.34 MB** | **0.55–1.44 MB**（photo 551,864 B / noise 1,436,512 B） | 线性增长 |
| 3× A（15 项 + 3 图） | 3 | **≈ 0.6–2.03 MB** | **0.83–2.15 MB**（photo 827,752 B / noise 2,154,724 B） | 线性增长 |
| 5× A（25 项 + 5 图） | 5 | **≈ 1.0–3.44 MB** | **1.38–3.59 MB**（photo 1,379,538 B / noise 3,591,158 B） | 线性增长 |
| 上限 | ≤ 60 张 / 单张 3 MB | **25 MB（硬上限）** | — | 60 张 0.5 MB 图约 40 MB base64 会触发同步端按顺序裁剪图片；60 张 0.2 MB 图约 16.4 MB + 元数据可容纳；仍超限会被服务端 413 拒绝 |

**增量单条实测**（5 项 active；只发送变化作业及 `order`；未变化作业与未涉及的图片不重发；**若变化的是带图作业，其图片会随 upsert 一并重发**）：

| 增量场景 | 请求体字节 | 说明 |
| --- | --- | --- |
| 改一条文字作业的标题（无图，其余作业也无图） | **626 B ≈ 0.6 KB** | 1 条 upsert + order 5；正文越长越大（正文 150/300/800 字约 0.91/1.30/2.58 KB；通常约 **0.6–2 KB**） |
| 新增 1 项无图作业 | **598 B ≈ 0.6 KB** | 1 条 upsert + order |
| 仅班级名称变化（`class_name`） | **194 B** | 无 upserts/deletes |
| 改一条无图作业，但其他作业带图 | **608 B** | `images:{}`，不重发未变作业的图片 |
| 改一条带图作业（photo，JPEG 0.205 MB） | **274,379 B ≈ 0.27 MB**（服务层 `last.bytes` 274,382；消息“约 268 KB”） | 该作业的图片 base64 随 upsert 重发 |
| 改一条带图作业（noise，JPEG 0.537 MB） | **716,703 B ≈ 0.72 MB**（“约 700 KB”） | 同上；多图作业按图片数线性增加 |

**计算公式**（backend 脚本拟合，实测偏差 <0.2%）：

```text
full_bytes ≈ 100 + 423.8 × 作业数 + Σ((JPEG字节 + 2) // 3 × 4 + 96)
N 倍基准 ≈ 100 + 423.8 × (5N) + N × (图片 base64 + 96)
```

示例：5 项 + 1 张 0.2 MB 压缩图 ≈ 100 + 5×423.8 + 273,672 + 96 ≈ 275,987 B（实测一致）；5 项 + 1 张 0.5 MB 压缩图 ≈ 718,311 B。

> 结论：日常小改动（改标题、改截止时间、加一条文字作业）通常只有 **0.6–2 KB**；带图改动约 **0.2–0.7 MB**（重发该作业图片）；完整全量 A 约 **0.28–0.72 MB**，2/3/5 倍约 **0.55–1.44 / 0.83–2.15 / 1.38–3.59 MB**；远低于 25 MB 上限。**图片数量与压缩后大小是主要变量，文字影响很小**；估算随图片数量/大小近似线性变化。

## 旧版计划任务与脚本（升级清理）

v1.3.0 起软件已内置同步；v1.4.0 进一步支持增量 + 每小时全量。旧版独立同步脚本仍可工作（仅全量），但不再需要，建议迁移后清理：

1. 打开 **设置 → 三方共阅**，确认地址与推送令牌已保存并能“保存并同步”成功；
2. 在旧程序目录运行 `卸载同步任务.bat`（会尝试删除 `班级作业板-作业查看页同步` 与历史名称 `班级作业板-家长页同步`；若任务计划程序中仍有残留，可手动删除）；
3. 删除旧的 `sync_parent.py`、`windows\*.bat`；确认 `data\settings.json` 已保存令牌后，删除 `data\parent-sync.json` 与程序目录的 `parent-sync.json`（避免多留明文令牌）；
4. 若旧版“家庭/学校电脑每 2 分钟任务”曾配置在别的目录，也在任务计划程序中一并清理。

保留旧脚本不会影响内置同步，但会造成重复推送与多一份明文令牌风险。`cloudflare-parent/windows/*.bat` 文件名保持不变以兼容旧快捷方式，用户可见文案已改为“作业查看页”。

## 安全与隐私

- **推送令牌 `PUSH_TOKEN`**：仅学校电脑和 Cloudflare 持有；新版保存在本机 `data/settings.json`，旧版脚本保存在 `data/parent-sync.json` / 程序目录 `parent-sync.json`。API、界面、日志、状态、错误消息、公开仓库和发布包都不会包含它；不要发到家长群或提交 Git。泄露后立即在 Cloudflare Pages 中更换 Secret，并在软件“设置 → 三方共阅”重新保存令牌（或更新旧脚本配置）。
- **班级令牌 `CLASS_TOKEN`**：家长链接中的访问凭证；根路径 `/` 会 302 到 `/p/<CLASS_TOKEN>`。一个班共用一条链接，任何拿到链接的人都能查看未截止作业。
  - 若希望根路径不自动暴露令牌：把 Pages 环境变量 `ROOT_REDIRECT` 设为 `0`，只分享 `/p/<CLASS_TOKEN>`；
  - 换学期/链接外泄时：修改 `CLASS_TOKEN` Secret，旧链接立即失效，重新分享新链接。
- **云端只存未截止作业的只读快照**，不含学生/家长个人信息；图片请避免包含姓名、学号、人脸等敏感信息；
- H5 带 `noindex`、`Referrer-Policy: no-referrer`、CSP、`X-Frame-Options: DENY`；API 不返回原始附件/设置/日志/令牌；
- 学校电脑只发起出站 HTTPS，不开放入站端口；NAS 不暴露公网；
- 推送接口限制：请求体 ≤ 25 MB，图片单张 ≤ 3 MB（同步端会压缩），最多 60 张图/300 项作业；
- 推送接口会拒绝默认 Python-urllib User-Agent（Cloudflare 1010），客户端必须带自定义 `User-Agent`（集成版/脚本已带 `ClassHomeworkBoard-ParentSync/...`）；
- **开源脱敏**：本目录及公开仓库/发布包不含 `cloudflare-parent/.dev.vars`、`.wrangler/`、`node_modules/`、`parent-sync.json`、任何真实 `CLASS_TOKEN`/`PUSH_TOKEN`、Cloudflare API Token、OAuth 配置或账号邮箱；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识（KV 命名空间 ID 不是密钥/凭证，可随公开源码保留；自托管者可换成自己的）。
- 自托管时请使用自己的 `CLASS_TOKEN`、`PUSH_TOKEN`、KV 与域名；不要复用本项目的生产 Secret。

## 成本与额度

- Cloudflare Pages / Pages Functions / KV：一个班用量远低于免费额度；只需要域名费用（`fire-tnt.cn` 已有子域名记录，无新增费用）；
- KV 免费额度参考：约 1 GB 存储、10 万次读/天、1000 次写/天；H5 每 60 秒自动刷新，一个班通常每天几千到几万次读；
- KV 写额度：每次内容变化写 1 次快照 + 当次上传的新图片；v1.4.0 增量后，小改动只写快照和新图，不再重复写未变化的图片；每小时全量仍会重写快照与全部图片（若图片很多且频繁修改，可关闭每小时全量，或迁移图片到 R2 / 对象存储）；
- 无服务器、无备案、无固定月费；若 Cloudflare 线路在个别地区不稳定，可按原方案迁移到香港轻量 VPS（页面与快照 JSON 可直接复用）。

## 本地开发与测试

```bash
cd cloudflare-parent
npm install                 # 或使用全局 wrangler 4
# 本地开发（使用 .dev.vars 中的 CLASS_TOKEN / PUSH_TOKEN / ROOT_REDIRECT；.dev.vars 不入库）
npm run dev                 # http://127.0.0.1:8788
```

本地推送（全量）：

```bash
# 在仓库根目录；假设班级作业板数据在 .tmp-parent-data
PUSH_TOKEN=...
python cloudflare-parent/scripts/sync_parent.py \
  --app-root "$PWD" --data-dir "$PWD/.tmp-parent-data" \
  --url http://127.0.0.1:8788 --token "$PUSH_TOKEN" --force
```

增量协议本地验证（无需真实令牌；Node 直接调用 push.js 的 `onRequestPost`）：

```bash
# 见 cloudflare-parent/tests/push_incremental.test.mjs（Node ESM，mock KV）
node cloudflare-parent/tests/push_incremental.test.mjs
# 或经 pytest 包装
python -m pytest cloudflare-parent/tests/ -q   # 本机发布环境用 .tmp-build/venv/bin/python
```

测试覆盖：全量兼容、全量→增量 upsert/delete/order/class_name/图片、revision 冲突 409、无快照 409、旧快照（无 revision）当作 0、未引用图片清理、超限/非法输入、H5 品牌与页脚、旧 `sync_parent.py` 全量兼容。

当前结果（v1.6.0）：`pytest cloudflare-parent/tests -q` **14 passed**（其中 `test_push_incremental.py` 1 项为包装，内部运行 Node 增量协议 17 项；其余 13 项为 H5/上传/landing 新视觉与品牌测试 6 项 + `test_sync_parent.py` 7 项）；直接运行 `node cloudflare-parent/tests/push_incremental.test.mjs` **17 passed**；两者均通过（包装项与直接运行有重叠，不是 31 项独立用例）。

接口速查：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 302 到 `/p/<CLASS_TOKEN>`（`ROOT_REDIRECT=0` 时显示配置说明页） |
| GET | `/p/<token>` | 作业查看页 H5（需 `CLASS_TOKEN` 匹配；品牌“班级作业板”） |
| GET | `/api/health` | 健康检查（不暴露令牌） |
| GET | `/api/parent/<token>` | 仅未截止作业；`401` 链接无效、`404` 尚未同步 |
| GET | `/api/parent/<token>/image/<id>` | 压缩图片；无缓存时 `404` |
| POST | `/api/push` | 学校端推送全量/增量快照（需 `Bearer PUSH_TOKEN` + 自定义 User-Agent） |
| DELETE | `/api/push` | 清空云端快照与图片（需 `Bearer PUSH_TOKEN`） |

## 部署与运维

### 当前部署信息

- Pages 项目：`class-homework-parent`
- KV 命名空间：`CLASS_HOMEWORK_PARENT_KV`（绑定名 `KV`）
- 自定义域名：`homework.fire-tnt.cn`（Active，HTTPS 已签发）
- Pages 默认域名：`https://class-homework-parent-4fr.pages.dev`
- Secrets：`CLASS_TOKEN`、`PUSH_TOKEN`、`ROOT_REDIRECT`（保存在 Cloudflare Pages；公开仓库/文档不含真实值；部署与验证不打印、不改写密钥）
- 服务端/客户端源码：本目录全部开源（GPL-3.0-or-later）；发布源码包包含 `cloudflare-parent/` 及其测试，但排除 `.dev.vars`、`.wrangler`、`node_modules`、令牌配置与本地工具
- 预览图为示例班级；生产环境由学校电脑真实同步（仅显示未截止作业），首次同步后显示真实作业。v1.4.0 发布 E2E 使用合成测试数据并已原样恢复原快照（sha256 校验一致），未清空生产快照；v1.5.1 本轮未改动/未部署，2026-12-30 19:33 北京时间只读确认生产快照已由真实客户端同步更新（生产快照 revision=72、1 项未截止（due 2027-01-04）、无图片、sha256 `2ff90586…`（505 B）；H5/API 正常、无禁用词；本流程未写入；旧备份 sha `3429bda8…` 留档）
- **v1.6.0 部署（2027-01-02 13:37 北京时间，随本版本发布部署）**：当前生产 deployment **`bdd53b08-273d-4dc1-b67e-430d4e1294dd`**（`https://bdd53b08.class-homework-parent-4fr.pages.dev`，别名 `https://homework.fire-tnt.cn`）；部署前为 `7fcb3174-dcbe-447a-a691-f5dc00656292`（2026-12-28）；部署文件 `public/parent.html|css|js` + `functions/index.js`；确认说明 `Lead approved deploy at 2027-01-02 13:31 Asia/Shanghai`；**不写 KV、不清空快照**（部署前后 KV 同一快照：`revision=89`、1 项未截止（due 2027-01-04）、无图片、`synced_at=2026-12-31T11:49:54.696Z`、sha256 `f45a92d7…`（505 B））。部署后 `CF_READONLY_OK` + `CF_H5_RENDER_OK`（`/` 302→200、新 CSS/JS/HTML 标记生效、无旧标记、禁词=0、品牌/字标、API 与 KV 一致、无令牌泄露；真实数据 390/1280 渲染 1 卡、`同步于 2026年12月31日 19:49`、白卡/深绿 hero/`#F1F4F1` 画布）。首次尝试 `8741fd30-…` 因校验脚本对“旧快照日期+时间”同步文案正则过严而自动回滚（回滚后别名回到 `7fcb3174-…`；未写 KV），修复校验脚本后重试成功。回滚目标 `7fcb3174-…`（本次成功部署未触发）；记录见 `.tmp-build/cf-deployment-v160.json`、`.tmp-build/cf-rollback-v160.json`（首次回滚演练）、`.tmp-build/cf-deployment-v160-attempt1-rollback.json`、`dist/交付说明.md`

### 重新部署

```bash
cd cloudflare-parent
# 方式 A：使用现有 OAuth 登录（本地凭据目录由部署者自备，不打印/不入库）
#   本机部署证据：wrangler 在 .tmp-cf-tools/node_modules/.bin/wrangler，
#   XDG_CONFIG_HOME/HOME 指向 .tmp-cf-tools 下的私有配置目录。
# 方式 B：CLOUDFLARE_API_TOKEN=... npx wrangler pages deploy --project-name class-homework-parent
npx wrangler pages deploy --project-name class-homework-parent
```

如修改了 `wrangler.toml` 的 KV 绑定或 Secrets：

```bash
npx wrangler pages secret bulk .dev.vars --project-name class-homework-parent
npx wrangler pages deploy --project-name class-homework-parent
```

> v1.4.0 部署时只需部署 `public/` 静态文件与 `functions/`（含新 `push.js` 增量协议）；KV 结构与旧快照兼容，无需迁移数据。**v1.5.1 未改动 `public/` 与 `functions/`，无需重新部署**；如需重新部署，沿用上述命令即可。

### v1.6.0 部署与回滚（H5 新视觉）

- **部署内容**：`public/parent.html`、`public/parent.css`、`public/parent.js`（H5 新视觉/文案/状态行）与 `functions/index.js`（landing 兜底页新配色/只读提示/字标）；`functions/p/[token].js`、`functions/api/**`、`_shared.js`、`push.js`、`_headers`、`bd1bwg-wordmark.svg`、`icon.png` 未改，协议不变。`wrangler pages deploy` 会同时上传静态资源与 Functions bundle；**不写 KV、不清空快照**。
- **部署前**：记录当前生产 deployment（2027-01-02 部署前为 `7fcb3174-dcbe-447a-a691-f5dc00656292`，2026-12-28 创建）与只读快照；本地静态检查（新 token/旧标记/禁词=0/landing）；命令：`.tmp-build/venv/bin/python .tmp-build/tools/cf-deploy-h5.py --dry-run`。
- **部署**：需负责人明确批准后执行 `.tmp-build/venv/bin/python .tmp-build/tools/cf-deploy-h5.py --confirm "<批准说明>"`；脚本部署并记录新 deployment ID、changed files、wrangler 输出到 `.tmp-build/cf-deployment-v160.json`。
- **本次执行记录（2027-01-02）**：
  - 13:32 首次：新 deployment `8741fd30-c452-4989-8e82-ca9cd068f915`；`cf-readonly.py` 通过，但 `cf-h5-render-verify.py` 因真实生产快照为 2026-12-31、H5 正确显示 `同步于 2026年12月31日 19:49` 而校验正则只接受当天 `同步于 HH:MM`，判定失败 → **自动回滚**到 `7fcb3174-…`（回滚后实测别名回旧、线上 `/parent.css` 恢复旧标记；未写 KV）。
  - 13:37 重试（修复 `cf-h5-render-verify.py` 同步文案格式与 `cf_common.current_production_deployment()` 按自定义域别名识别生产）：新 deployment **`bdd53b08-273d-4dc1-b67e-430d4e1294dd`**（别名 `https://homework.fire-tnt.cn`）；`cf-readonly.py` → `CF_READONLY_OK`、`cf-h5-render-verify.py` → `CF_H5_RENDER_OK`；`verify_ok=true`、`rolled_back=false`。
- **部署后只读验证**：`cf-readonly.py`（只读 KV 快照 + `/` 302 + `/p/<token>` 200 + `/parent.css|parent.js` 新标记/无旧标记 + 禁词=0 + 品牌/字标/健康检查/API 与 KV 一致/无令牌泄露）与 `cf-h5-render-verify.py`（Playwright 真实生产数据 390/1280：新视觉 computed 样式、真实未截止卡数/标题/学科/截止/同步文字、footer facts、只读无表单、无横向溢出、2 列/1 列、无控制台错误、无令牌入 DOM/存储）。部署后任一验证失败，`cf-deploy-h5.py` 会自动调用回滚。**本次结果**：`CF_READONLY_OK`（`/` 302→200；`/parent.css` 新标记 7/7、旧标记 0；`/parent.js`、HTML 新标记全过；禁词=0；健康检查 ok；API 与 KV 一致、无令牌泄露）与 `CF_H5_RENDER_OK`（390/1280 均 200、1 卡 active=1、`同步于 2026年12月31日 19:49`、body `rgb(241,244,241)`/hero `rgb(22,63,53)`/card `rgb(255,255,255)`、无横向溢出、无 card::before、无 footerSync、无可见“·”、无令牌入 DOM/存储、wordmark 加载）。
- **回滚**：`.tmp-build/venv/bin/python .tmp-build/tools/cf-rollback-h5.py --before`（使用 Pages 官方 rollback API 回到部署前记录的 deployment；默认目标即 `7fcb3174-…`）。也可在 Cloudflare Dashboard → Workers & Pages → `class-homework-parent` → Deployments → 选择旧 deployment → “Rollback to this deployment”。回滚后脚本会确认 `/parent.css` 恢复旧标记（`--card: #fffdf8`、`radial-gradient` 等）。**本次回滚演练**：首次部署 `8741fd30-…` 校验失败后由 `cf-deploy-h5.py` 自动回滚到 `7fcb3174-…`（`api_success=true`；随后实测别名回旧、线上旧 CSS、`root` 正常；完整记录 `.tmp-build/cf-rollback-v160.json`）；重试成功部署 `bdd53b08-…` 后未再回滚。
- **记录**：部署前后只读快照、真实部署 ID、回滚目标与验证结果写入 `dist/交付说明.md` 与 `dist/发布说明-v1.6.0.md`；KV 保持真实客户端同步，不要求旧 sha 不变（本次部署前后 sha 均为 `f45a92d7…`，未写 KV）。相关本地记录：`.tmp-build/cf-deployment-v160.json`（成功）、`.tmp-build/cf-deployment-v160-attempt1-rollback.json`（首次+回滚）、`.tmp-build/cf-rollback-v160.json`、`.tmp-build/cf-readonly-v160.json`、`.tmp-build/cf-h5-render-v160.json`、`.tmp-build/cf-deployments-before-v160.json`、`.tmp-build/cf-readonly-before-v160.json`。


### 自托管（用自己的 Cloudflare 账号 / 域名）

1. 复制本目录到自己的仓库（保留 `functions/`、`public/`、`wrangler.toml`）；
2. 在 Cloudflare 创建 Pages 项目并绑定一个 KV 命名空间，把 `wrangler.toml` 的 `name` 与 `id` 改成自己的（或通过 Dashboard 绑定变量 `KV`）；
3. 设置 Secrets：`PUSH_TOKEN`（≥8 字符、建议高强度随机）、`CLASS_TOKEN`（建议随机、不要用可猜字符串）、可选 `ROOT_REDIRECT=0`；
4. 部署：`npx wrangler pages deploy --project-name <你的项目名>`；
5. 在软件“设置 → 三方共阅”填入自己的 HTTPS 根地址与 `PUSH_TOKEN`，保存并同步；
6. 分享 `https://<你的域名>/` 给家长；如需停止自动暴露链接，设 `ROOT_REDIRECT=0` 后只分享 `/p/<CLASS_TOKEN>`；
7. 定期备份 KV 或保留学校电脑上的原始数据；不把 `.dev.vars`、`parent-sync.json` 提交到任何仓库。

### 自定义域名 DNS

`homework.fire-tnt.cn` 已在 Pages 自定义域名与 `fire-tnt.cn` DNS 中配置：

| 类型 | 名称 | 目标 | 代理状态 |
| --- | --- | --- | --- |
| CNAME | `homework` | `class-homework-parent-4fr.pages.dev` | 已代理（橙云） |

已通过 `curl -I https://homework.fire-tnt.cn/` 验证：根路径 302 到班级令牌链接，证书由 Google Trust Services 签发、有效期至 2027-02-25。

### 清空云端快照

```bash
curl -X DELETE -H "Authorization: Bearer <PUSH_TOKEN>" -H "User-Agent: ClassHomeworkBoard-ParentSync/1.0" \
  https://homework.fire-tnt.cn/api/push
```

清空后作业查看页显示“老师还没有同步作业”；下次同步会自动恢复。KV 传播最长约 60 秒。注意：清空后 revision 也归零，客户端下一次增量会收到 `snapshot_missing` 并自动回退全量（或下一次启动/手动同步直接全量）。

### 备份到 NAS（可选）

在 NAS 上定时 GET 快照 JSON（需要班级令牌）保存；图片按 `image_url` 逐个下载；NAS 只需出站访问，无需暴露公网。

## 目录结构

```
cloudflare-parent/
├── public/                    静态页面（HTML/CSS/JS、图标、安全头、wordmark）
│   ├── parent.html            作业查看页（品牌：班级作业板；页脚 Made by BD1BWG）
│   ├── parent.css
│   ├── parent.js
│   ├── bd1bwg-wordmark.svg    页脚与上传页共用的 BD1BWG wordmark
│   ├── _headers
│   ├── icon.png
│   └── robots.txt
├── functions/                 Cloudflare Pages Functions
│   ├── _shared.js
│   ├── index.js               GET / 跳转/配置说明（v1.6.0 landing 新配色）
│   ├── p/[token].js           GET /p/<token> 返回页面
│   └── api/
│       ├── health.js
│       ├── push.js            POST/DELETE /api/push（全量 + revision 增量）
│       └── parent/[token].js
│           └── image/[id].js
├── scripts/sync_parent.py     独立同步工具（旧版/备选；全量推送）
├── windows/*.bat              Windows 手动/后台/计划任务/配置/卸载脚本（文件名兼容旧版）
├── tests/                     push.js 增量测试、H5 品牌/新视觉测试、sync_parent 单测
├── docs/                      预览图（parent-preview-mobile/desktop.jpg）
├── wrangler.toml
├── package.json
└── README.md
```

## 已知限制

1. **不是实时推送**：页面每 60 秒自动刷新（或手动刷新）；学校端约每 60 秒检查/变更后防抖推送；家长不会收到微信通知。自动发进个人微信群仍受微信平台限制，建议固定链接 + 置顶；后续学校若开通企业微信家校/公众号，可把每日摘要接入官方通知。
2. **学校电脑关机期间不能修改**：20:30 后家长看到的是最后一次同步；老师次日开机才更新；已截止作业按本地时间自动隐藏。
3. **只显示未截止作业**：已截止作业留在老师本地与“历史”时间轴，不上传、不展示（H5 无历史时间轴）；无截止日期作业保留。
4. **图片只显示、不提供原图下载**；非图片附件只显示数量；
5. **一个班一条共享链接**；没有家长账号/逐人权限；根路径规则下拿到链接即可查看；
6. **Cloudflare 中国大陆访问**：部分网络/时段可能较慢；上线前请用真实家长手机在微信内测试；不稳时按原方案切到香港轻量 VPS；
7. **KV 最终一致性**：写入后全球节点通常在数秒内可见（最长约 60 秒），与 60 秒刷新配合足够；因此“刚同步完立刻打开 H5”偶发看到旧快照属正常，稍等或刷新即可；
8. **增量依赖 revision**：若云端快照被清空、被旧脚本全量覆盖、或两台电脑同时推送，增量会收到 409 并自动回退全量；重启软件后首次也是全量，因此不会长期偏离；
9. **每小时全量**：默认开启；若图片多且修改频繁，可关闭以节省 KV 写入与流量，代价是只靠增量与冲突回退保证最终一致；
10. **独立同步脚本仅全量**：旧 `sync_parent.py` 不发送增量；仍可使用，但每次会重写全部图片并失败重试后仍走全量；
11. **请求体 25 MB 上限**：全量含大量图片时同步端会先按顺序舍弃部分图片（附件仍保留名称）；建议单次未截止作业图片控制在约 15 MB 以内，避免图片被裁剪；
12. **独立同步脚本依赖 Python 运行时**：使用班级作业板自带的 `runtime`，不额外安装 Python；Pillow 已在运行时中；新版软件内置同步不再依赖外部脚本。

## 故障排查

> 任何排查都不要把 `PUSH_TOKEN` / `CLASS_TOKEN` 原文贴到聊天、issue 或日志里；只描述现象与脱敏后的错误码。

| 现象 | 排查 |
| --- | --- |
| 作业查看页“老师还没有同步作业” | 学校端尚未成功推送；在“设置 → 三方共阅”查看状态/错误并点“立即同步”（全量）；旧版可运行 `同步家长页.bat` 看输出 |
| 作业查看页“链接无效/已更新” | `CLASS_TOKEN` 已变更或链接抄错；使用根链接或最新 `/p/<token>` |
| 推送 401 | `PUSH_TOKEN` 不一致；在“设置 → 三方共阅”重新保存令牌（旧版核对 `parent-sync.json` 与 Pages Secret） |
| 推送 403 / error code 1010 | 请求 User-Agent 被 Cloudflare 拦截；集成版/脚本已带自定义 UA，自研客户端请设置 `User-Agent` |
| 状态出现“增量同步未成功（…），回退全量同步” | 常见于云端快照被清空/旧快照、另一台设备推送或旧服务端；回退全量成功后自动恢复增量，无需处理；频繁出现请检查是否有旧计划任务在同时推送 |
| 推送 409 `revision_conflict` | 正常保护：客户端会自动回退全量一次；若持续冲突，卸载旧计划任务、只保留一台学校电脑推送 |
| 推送 409 `snapshot_missing` | 云端被清空（DELETE 或 KV 清空）；客户端会自动回退全量；也可手动“立即同步” |
| 推送失败 HTTP 413 | 图片太多/太大；同步端会自动压缩并裁剪；检查推送请求体不超过 25 MB、图片 ≤ 60 张 |
| 图片不显示 | 打开图片 URL 看状态；重新全量同步；检查非图片附件不会出现在图片区 |
| 计划任务没运行（旧版） | 在“任务计划程序”查看“班级作业板-作业查看页同步”（或历史名称“班级作业板-家长页同步”）历史；确认当前用户已登录；手动运行后台 bat；建议改用内置同步并卸载旧任务 |
| 自定义域名打不开 | 检查 CNAME 是否指向 `class-homework-parent-4fr.pages.dev`（橙云）；等待证书签发；查看 Pages 自定义域名状态 |
| 已截止作业仍出现 | 确认已部署最新 Cloudflare Pages；页面刷新；旧快照会由 API + 页面双重过滤；检查作业截止时间是否按本地时区已过 |
| H5 看到旧品牌/旧页脚/旧米色 | 确认部署的是 v1.6.0 的 `public/`（`parent.css` 应含 `--paper: #F1F4F1`/`--topbar-bg: #163F35`、无 `radial-gradient`/`.card::before`；`parent.html` 含 `footer-facts`、`sync-text`、`Made by` + wordmark）；浏览器强制刷新/清缓存（CSS/JS 带 `?v=` 版本参数且 `_headers` 缓存策略未变）；必要时重新部署或按“v1.6.0 部署与回滚”回滚 |

## 许可证

与主项目一致：GPL-3.0-or-later，Copyright (C) 2026 BD1BWG。Cloudflare 服务端（Pages Functions）、作业查看页 H5、独立同步客户端全部开源，可自托管。

# 家长只读作业页（Cloudflare Pages）

一个班、免备案、零服务器运维的家长端：把学校电脑上的**未截止作业**快照，通过 HTTPS 推送到 Cloudflare，家长在微信里打开固定链接随时查看。

- 公网地址：<https://homework.fire-tnt.cn/>（根路径自动跳转到本班令牌链接）
- **新版配置入口（v1.3.0+）**：班级作业板 → 设置 → 家长页（推荐，无需另装脚本/计划任务）
- 旧版/备选同步方式：`scripts/sync_parent.py` + Windows 批处理（`windows/`）
- Cloudflare Pages 项目：`class-homework-parent`
- 存储：Cloudflare KV（`CLASS_HOMEWORK_PARENT_KV`）
- 服务端与前端：全部在本目录（`functions/`、`public/`、`scripts/`），以 GPL-3.0-or-later 开源；不含任何密钥或真实令牌。

![手机端预览](docs/parent-preview-mobile.jpg)

> 预览图为本地验收用示例班级；**生产环境当前为空状态**，首次同步后显示真实作业。

## 为什么是 Cloudflare Pages

| 需求 | 实现 |
| --- | --- |
| 学校电脑 20:30 自动关机后家长仍能看 | 家长页和快照在 Cloudflare，24 小时可访问；关机前同步一次即可 |
| 免备案 | Cloudflare 全球网络，不需要 ICP；域名只需实名 |
| 成本尽量低 | Pages / Functions / KV 免费额度对一个班足够，只花域名钱 |
| 不暴露学校电脑 / 家里 NAS | 学校电脑只做出站 HTTPS 推送；NAS 只做私有备份 |
| 一个固定链接、家长用微信打开 | `https://homework.fire-tnt.cn/`，移动端 H5，无需安装 App |
| 家长只看不改 | 只读接口；无上传/编辑入口；不展示学生个人信息 |
| **已截止作业不出现** | 同步时不上传；旧快照由云端 API 过滤；家长页本地再过滤一次 |

### 架构

```
学校电脑（班级作业板，SQLite 为源数据）
  │  v1.3.0 设置→家长页：变更后防抖推送 + 约每 60 秒检查
  │  旧版/备选：sync_parent.py 每 2 分钟/手动
  │  HTTPS POST /api/push  （Bearer PUSH_TOKEN，User-Agent 必须自定义）
  ▼
Cloudflare Pages + Pages Functions + KV
  ├─ GET /p/<CLASS_TOKEN>      家长只读 H5
  ├─ GET /api/parent/<token>   仅未截止作业 JSON（过滤旧快照/已过期）
  ├─ GET /api/parent/<token>/image/<id>  压缩后的作业图片
  ├─ POST /api/push            学校端写入快照与图片（PUSH_TOKEN）
  └─ DELETE /api/push          清空云端快照（PUSH_TOKEN）
  ▲
家里 NAS（可选）
  └─ 定时拉取快照 JSON 做私有备份（不暴露公网）
```

**数据边界：**
- 云端仅有：班级名称、**未截止**作业的标题/正文/科目/层级/截止时间/锁定状态、压缩后的图片、同步时间；
- 已截止作业不进入快照（若旧快照里已有，云端 API 和家长页都会过滤）；
- 不上传：学生姓名、家长手机号、成绩、账号、原始附件、设置、日志、推送令牌；
- 原始 SQLite、原图、完整附件、历史作业留在学校电脑和 NAS。

## 页面功能

- 班级名、当天日期、“待完成”数量、最后同步时间；
- 仅显示未截止作业，按截止时间从近到远；无截止日期作业保留；
- 截止标签：“今天 21:00 截止”“明天 07:50 截止”“12月30日 07:50 截止”；
- 截止时刻到达后，页面本地计时器会立即移除该作业（不依赖下一次网络同步）；
- 标题、正文（保留换行）、科目颜色、A/B 层标签、锁定标签；
- 内联图片：单图 230px 卡片预览，多图网格；点击打开大图，支持左右切换、键盘 Esc/←/→、手机左右滑动；
- 非图片附件只显示“另有 N 个文件（仅在校内查看）”，不提供下载；
- 自动刷新（60 秒）、手动刷新、回到前台自动刷新；
- 断网/服务不可用时显示上次缓存并提示；链接失效显示明确提示；无待完成作业时显示空状态；
- 表头 `noindex`、`no-referrer`、CSP、`X-Frame-Options: DENY`；静态资源和 API 均带安全头。

## 使用流程

### 1. 新版（推荐）：在软件里配置

1. 安装/升级到 **班级作业板 v1.3.0+**；
2. 打开 **设置 → 家长页**；
3. 确认家长页地址（默认 `https://homework.fire-tnt.cn`）；
4. 粘贴管理员提供的 **推送令牌 `PUSH_TOKEN`**（只写不回显；仅保存在本机 `data/settings.json`，不会上传到家长页/日志/仓库）；
5. 点击 **保存并同步**：启用自动同步并立即推送一次；看到“已同步：作业 N 项，图片 M 张”即成功；
6. 之后软件在作业新增/修改/删除/锁定后约 1.5 秒防抖推送，并约每 60 秒检查一次；失败会在下一轮自动重试；
7. 手机/微信测试：点“打开家长页”或扫描/分享 `https://homework.fire-tnt.cn/`；建议把根链接发到家长群置顶；
8. 无需再安装旧的每 2 分钟计划任务；如果旧版同步任务仍在运行，建议在旧程序目录运行 `卸载同步任务.bat` 避免重复推送。

> 旧版 v1.2.0 或需要独立同步时，可使用下方备选流程。

### 2. 旧版/备选：独立同步脚本

从管理员单独保存的“家长页同步配置包”（含推送令牌，不随公开仓库/发布包分发；本机位于 `.tmp-cf-tools/school-sync-kit/`）中，或从 `cloudflare-parent/scripts` 与 `cloudflare-parent/windows` 复制以下文件到**班级作业板程序目录**（与 `app.pyc`、`runtime`、`data` 同级）：

- `sync_parent.py`
- `同步家长页.bat`
- `配置家长页同步.bat`
- `家长页后台同步.bat`
- `安装每2分钟同步任务.bat`
- `卸载同步任务.bat`
- `parent-sync.json`（含家长页地址和推送令牌；也可放进 `data\`，脚本优先读 `data\parent-sync.json`，否则读程序目录下的）

双击 `同步家长页.bat` 首次同步；双击 `安装每2分钟同步任务.bat` 安装计划任务；日志在 `data\logs\parent-sync.log`。

### 3. 分享给家长

- 直接分享：**https://homework.fire-tnt.cn/**（自动跳到本班令牌链接）；
- 或分享令牌链接：`https://homework.fire-tnt.cn/p/<CLASS_TOKEN>`；
- 建议在家长微信群置顶该链接；页面只读，不展示学生个人信息；**不要把推送令牌发给家长**。

## 安全与隐私

- **推送令牌 `PUSH_TOKEN`**：仅学校电脑和 Cloudflare 持有；新版保存在本机 `data/settings.json`，旧版脚本保存在 `data/parent-sync.json` / 程序目录 `parent-sync.json`。API、界面、日志、状态、错误消息、公开仓库和发布包都不会包含它；不要发到家长群或提交 Git。泄露后立即在 Cloudflare Pages 中更换 Secret，并在软件“设置 → 家长页”重新保存令牌（或更新旧脚本配置）。
- **班级令牌 `CLASS_TOKEN`**：家长链接中的访问凭证；根路径 `/` 会 302 到 `/p/<CLASS_TOKEN>`。一个班共用一条链接，任何拿到链接的人都能查看未截止作业。
  - 若希望根路径不自动暴露令牌：把 Pages 环境变量 `ROOT_REDIRECT` 设为 `0`，只分享 `/p/<CLASS_TOKEN>`；
  - 换学期/链接外泄时：修改 `CLASS_TOKEN` Secret，旧链接立即失效，重新分享新链接。
- **云端只存未截止作业的只读快照**，不含学生/家长个人信息；图片请避免包含姓名、学号、人脸等敏感信息；
- 家长页带 `noindex`、`Referrer-Policy: no-referrer`、CSP、`X-Frame-Options: DENY`；API 不返回原始附件/设置/日志/令牌；
- 学校电脑只发起出站 HTTPS，不开放入站端口；NAS 不暴露公网；
- 推送接口限制：请求体 ≤ 25 MB，图片单张 ≤ 3 MB（同步端会压缩），最多 60 张图/300 项作业；
- 推送接口会拒绝默认 Python-urllib User-Agent（Cloudflare 1010），客户端必须带自定义 `User-Agent`（集成版/脚本已带 `ClassHomeworkBoard-ParentSync/1.0`）。

## 成本与额度

- Cloudflare Pages / Pages Functions / KV：一个班用量远低于免费额度；只需要域名费用（`fire-tnt.cn` 已有子域名记录，无新增费用）；
- KV 免费额度参考：约 1 GB 存储、10 万次读/天、1000 次写/天；家长页 60 秒自动刷新，一个班通常每天几千到几万次读；
- KV 写额度：每次内容变化写 1 次快照 + 当次上传的图片；一个班正常使用在额度内；若图片很多且频繁修改，可迁移图片到 R2（需额外 R2 权限）或对象存储；
- 无服务器、无备案、无固定月费；若 Cloudflare 线路在个别地区不稳定，可按原方案迁移到香港轻量 VPS（页面与快照 JSON 可直接复用）。

## 本地开发与测试

```bash
cd cloudflare-parent
npm install                 # 或使用全局 wrangler 4
# 本地开发（使用 .dev.vars 中的 CLASS_TOKEN / PUSH_TOKEN / ROOT_REDIRECT）
npm run dev                 # http://127.0.0.1:8788
```

本地推送：

```bash
# 在仓库根目录；假设班级作业板数据在 .tmp-parent-data
PUSH_TOKEN=...
.venv/bin/python cloudflare-parent/scripts/sync_parent.py \
  --app-root "$PWD" --data-dir "$PWD/.tmp-parent-data" \
  --url http://127.0.0.1:8788 --token "$PUSH_TOKEN" --force
```

单元测试（独立同步工具）：

```bash
.venv/bin/python -m pytest cloudflare-parent/tests/test_sync_parent.py -q
```

接口速查：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 302 到 `/p/<CLASS_TOKEN>`（`ROOT_REDIRECT=0` 时显示配置页） |
| GET | `/p/<token>` | 家长 H5 页面（需 `CLASS_TOKEN` 匹配） |
| GET | `/api/health` | 健康检查（不暴露令牌） |
| GET | `/api/parent/<token>` | 仅未截止作业；`401` 链接无效、`404` 尚未同步 |
| GET | `/api/parent/<token>/image/<id>` | 压缩图片；无缓存时 `404` |
| POST | `/api/push` | 学校端推送快照（需 `Bearer PUSH_TOKEN` + 自定义 User-Agent） |
| DELETE | `/api/push` | 清空云端快照与图片（需 `Bearer PUSH_TOKEN`） |

## 部署与运维

### 当前部署信息

- Pages 项目：`class-homework-parent`
- KV 命名空间：`CLASS_HOMEWORK_PARENT_KV`（绑定名 `KV`）
- 自定义域名：`homework.fire-tnt.cn`（Active，HTTPS 已签发）
- Pages 默认域名：`https://class-homework-parent-4fr.pages.dev`
- Secrets：`CLASS_TOKEN`、`PUSH_TOKEN`、`ROOT_REDIRECT`（保存在 Cloudflare Pages；公开仓库/文档不含真实值）
- 服务端/客户端源码：本目录全部开源（GPL-3.0-or-later）；发布源码包包含 `cloudflare-parent/`，但排除 `.dev.vars`、`.wrangler`、`node_modules`、令牌配置与本地工具
- 验收用示例快照已清空；首次同步后显示真实作业

### 重新部署

```bash
cd cloudflare-parent
export CLOUDFLARE_API_TOKEN=...      # 或使用 wrangler login
npx wrangler pages deploy --project-name class-homework-parent
```

如修改了 `wrangler.toml` 的 KV 绑定或 Secrets：

```bash
npx wrangler pages secret bulk .dev.vars --project-name class-homework-parent
npx wrangler pages deploy --project-name class-homework-parent
```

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

清空后家长页显示“老师还没有同步作业”；下次同步会自动恢复。KV 传播最长约 60 秒。

### 备份到 NAS（可选）

在 NAS 上定时 GET 快照 JSON（需要班级令牌）保存；图片按 `image_url` 逐个下载；NAS 只需出站访问，无需暴露公网。

## 目录结构

```
cloudflare-parent/
├── public/                    静态家长页（HTML/CSS/JS、图标、安全头）
│   ├── parent.html
│   ├── parent.css
│   ├── parent.js
│   ├── _headers
│   ├── icon.png
│   └── robots.txt
├── functions/                 Cloudflare Pages Functions
│   ├── _shared.js
│   ├── index.js               GET / 跳转
│   ├── p/[token].js           GET /p/<token> 返回页面
│   └── api/
│       ├── health.js
│       ├── push.js            POST/DELETE /api/push
│       └── parent/[token].js
│           └── image/[id].js
├── scripts/sync_parent.py     独立同步工具（旧版/备选）
├── windows/*.bat              Windows 手动/后台/计划任务/配置脚本
├── tests/test_sync_parent.py  独立同步工具单元测试
├── docs/                      预览图
├── wrangler.toml
├── package.json
└── README.md
```

## 已知限制

1. **不是实时推送**：页面每 60 秒自动刷新（或手动刷新）；学校端约每 60 秒检查/变更后防抖推送；家长不会收到微信通知。自动发进个人微信群仍受微信平台限制，建议固定链接 + 置顶；后续学校若开通企业微信家校/公众号，可把每日摘要接入官方通知。
2. **学校电脑关机期间不能修改**：20:30 后家长看到的是最后一次同步；老师次日开机才更新；已截止作业按本地时间自动隐藏。
3. **只显示未截止作业**：已截止作业留在老师本地，不上传、不展示（无历史时间轴）；无截止日期作业保留。
4. **图片只显示、不提供原图下载**；非图片附件只显示数量；
5. **一个班一条共享链接**；没有家长账号/逐人权限；根路径规则下拿到链接即可查看；
6. **Cloudflare 中国大陆访问**：部分网络/时段可能较慢；上线前请用真实家长手机在微信内测试；不稳时按原方案切到香港轻量 VPS；
7. **KV 最终一致性**：写入后全球节点通常在数秒内可见（最长约 60 秒），与 60 秒刷新配合足够；
8. **独立同步脚本依赖 Python 运行时**：使用班级作业板自带的 `runtime`，不额外安装 Python；Pillow 已在运行时中；新版软件内置同步不再依赖外部脚本。

## 故障排查

| 现象 | 排查 |
| --- | --- |
| 家长页“老师还没有同步作业” | 学校端尚未成功推送；在“设置 → 家长页”查看状态/错误并点“立即同步”；旧版可运行 `同步家长页.bat` 看输出 |
| 家长页“链接无效/已更新” | `CLASS_TOKEN` 已变更或链接抄错；使用根链接或最新 `/p/<token>` |
| 推送 401 | `PUSH_TOKEN` 不一致；在“设置 → 家长页”重新保存令牌（旧版核对 `parent-sync.json` 与 Pages Secret） |
| 推送 403 / error code 1010 | 请求 User-Agent 被 Cloudflare 拦截；集成版/脚本已带自定义 UA，自研客户端请设置 `User-Agent` |
| 推送失败 HTTP 413 | 图片太多/太大；同步端会自动压缩；检查推送请求体不超过 25 MB |
| 图片不显示 | 打开图片 URL 看状态；重新同步；检查非图片附件不会出现在图片区 |
| 计划任务没运行（旧版） | 在“任务计划程序”查看“班级作业板-家长页同步”历史；确认当前用户已登录；手动运行后台 bat |
| 自定义域名打不开 | 检查 CNAME 是否指向 `class-homework-parent-4fr.pages.dev`（橙云）；等待证书签发；查看 Pages 自定义域名状态 |
| 已截止作业仍出现 | 确认已部署最新 Cloudflare Pages；页面刷新；旧快照会由 API + 页面双重过滤 |

## 许可证

与主项目一致：GPL-3.0-or-later，Copyright (C) 2026 BD1BWG。Cloudflare 服务端（Pages Functions）、家长页 H5、独立同步客户端全部开源，可自托管。

# 家长只读作业页（Cloudflare Pages）

一个班、免备案、零服务器运维的家长端：把学校电脑上的作业快照，通过 HTTPS 推送到 Cloudflare，家长在微信里打开固定链接随时查看。

- 公网地址：<https://homework.fire-tnt.cn/>（根路径自动跳转到本班令牌链接）
- Cloudflare Pages 项目：`class-homework-parent`
- 存储：Cloudflare KV（`CLASS_HOMEWORK_PARENT_KV`）
- 前端：静态 H5（`public/`）
- 后端：Pages Functions（`functions/`）
- 学校端同步：`scripts/sync_parent.py` + Windows 批处理（`windows/`）

![手机端预览](docs/parent-preview-mobile.jpg)

## 为什么是 Cloudflare Pages

| 需求 | 实现 |
| --- | --- |
| 学校电脑 20:30 自动关机后家长仍能看 | 家长页和快照在 Cloudflare，24 小时可访问；关机前同步一次即可 |
| 免备案 | Cloudflare 全球网络，不需要 ICP；域名只需实名 |
| 成本尽量低 | Pages / Functions / KV 免费额度对一个班足够，只花域名钱 |
| 不暴露学校电脑 / 家里 NAS | 学校电脑只做出站 HTTPS 推送；NAS 只做私有备份 |
| 一个固定链接、家长用微信打开 | `https://homework.fire-tnt.cn/`，移动端 H5，无需安装 App |
| 家长只看不改 | 只读接口；无上传/编辑入口；不展示学生个人信息 |

### 架构

```
学校电脑（班级作业板，SQLite 为源数据）
  │  变更后 / 每 2 分钟 / 每晚 20:20（关机前）
  │  HTTPS POST /api/push  （Bearer PUSH_TOKEN）
  ▼
Cloudflare Pages + Pages Functions + KV
  ├─ GET /p/<CLASS_TOKEN>      家长只读 H5
  ├─ GET /api/parent/<token>   作业快照（JSON）
  ├─ GET /api/parent/<token>/image/<id>  压缩后的作业图片
  ├─ POST /api/push            学校端写入快照与图片（PUSH_TOKEN）
  └─ DELETE /api/push          清空云端快照（PUSH_TOKEN）
  ▲
家里 NAS（可选）
  └─ 定时拉取快照 JSON 做私有备份（不暴露公网）
```

**数据边界：**
- 云端仅有：班级名称、作业标题/正文/科目/层级/截止时间/锁定状态、压缩后的图片、同步时间；
- 不上传：学生姓名、家长手机号、成绩、账号、原始附件、设置、日志；
- 原始 SQLite、原图、完整附件留在学校电脑和 NAS。

## 页面功能

- 班级名、当天日期、“待完成 / 已截止”统计、最后同步时间；
- 待完成按截止时间从近到远；已截止按最近截止在前；
- 截止标签：“今天 21:00 截止”“明天 07:50 截止”“已截止 · 12月26日 07:50”；
- 标题、正文（保留换行）、科目颜色、A/B 层标签、锁定标签；
- 内联图片：单图 230px 卡片预览，多图网格；点击打开大图，支持左右切换、键盘 Esc/←/→、手机左右滑动；
- 非图片附件只显示“另有 N 个文件（仅在校内查看）”，不提供下载；
- 自动刷新（60 秒）、手动刷新、回到前台自动刷新；
- 断网/服务不可用时显示上次缓存并提示；链接失效显示明确提示；
- 表头 `noindex`、`no-referrer`、CSP、`X-Frame-Options: DENY`；静态资源和 API 均带安全头。

## 使用流程

### 1. 学校电脑首次配置

在管理员提供的“家长页同步配置包”（本机 `dist/家长页同步/`，公开仓库不含令牌）中，或从 `cloudflare-parent/scripts` 与 `cloudflare-parent/windows` 复制以下文件，复制到**班级作业板程序目录**（与 `app.pyc`、`runtime`、`data` 同级的目录）：

- `sync_parent.py`
- `同步家长页.bat`
- `配置家长页同步.bat`
- `家长页后台同步.bat`
- `安装每2分钟同步任务.bat`
- `卸载同步任务.bat`
- `parent-sync.json`（已包含家长页地址和本班推送令牌；也可放进 `data\` 目录，脚本会优先读取 `data\parent-sync.json`，否则读取程序目录下的 `parent-sync.json`）

双击 `配置家长页同步.bat`（或直接运行下一步），在提示中输入/确认推送令牌，脚本会保存配置并立即同步一次。后台同步日志写入 `data\logs\parent-sync.log`。

也可以手动运行：

```bat
runtime\python.exe sync_parent.py --app-root "%~dp0" --data-dir "%~dp0data" --force
```

看到“已同步到家长页：作业 N 项，图片 M 张”即成功。

### 2. 安装自动同步（每 2 分钟）

双击 `安装每2分钟同步任务.bat`，会创建计划任务“班级作业板-家长页同步”，每 2 分钟运行一次 `家长页后台同步.bat`（`pythonw` 无窗口）。

- 脚本只在内容变化时上传；内容相同且 4 小时内已同步则跳过；
- 每晚 20:20 之后的运行仍会保持最新；学校电脑 20:30 关机后，Cloudflare 上保留最后一次快照；
- 首次安装后建议手动运行一次 `同步家长页.bat` 确认成功，再等 2 分钟看任务是否正常；后台日志：`data\logs\parent-sync.log`；
- 卸载：双击 `卸载同步任务.bat`。

> 如果学校电脑在 20:30 后仍要改作业：第一次先不处理，第二天开机后同步；后续可在云上加速教师远程入口（需单独设计强认证）。

### 3. 分享给家长

- 直接分享：**https://homework.fire-tnt.cn/**（会自动跳到本班令牌链接）
- 或分享令牌链接：`https://homework.fire-tnt.cn/p/<CLASS_TOKEN>`
- 建议在家长微信群置顶该链接，并说明“作业会自动更新，无需每天重新点开新链接”；
- 页面只读，不展示学生个人信息；不要公开转发到无关群。

### 4. 修改班级名 / 同步内容

- 班级名取班级作业板设置中的“班级名称”；修改后下一次同步自动更新；
- 作业、截止时间、图片在班级作业板中修改后，最多约 2 分钟同步到家长页；
- 非图片附件（PDF/Word/压缩包等）不会上传，家长页只提示数量。

## 安全与隐私

- **推送令牌 `PUSH_TOKEN`**：仅学校电脑和 Cloudflare 持有；不要发到家长群、不要提交到 Git；泄露后立即在 Cloudflare Pages 中改 Secret，并更新 `data\parent-sync.json`；
- **班级令牌 `CLASS_TOKEN`**：家长链接中的访问凭证；根路径 `/` 会 302 到 `/p/<CLASS_TOKEN>`。一个班共用一条链接，任何拿到链接的人都能查看作业；
  - 若希望根路径不自动暴露令牌：把 Pages 环境变量 `ROOT_REDIRECT` 设为 `0`，只分享 `/p/<CLASS_TOKEN>`；
  - 换学期/链接外泄时：修改 `CLASS_TOKEN` Secret，旧链接立即失效，重新分享新链接；
- **云端只存只读快照**，不含学生/家长个人信息；图片请避免包含姓名、学号、人脸等敏感信息（作业拍照尽量只拍题目/作答区域）；
- 家长页带 `noindex`、`Referrer-Policy: no-referrer`、CSP、`X-Frame-Options: DENY`；API 不返回原始附件/设置/日志；
- 学校电脑只发起出站 HTTPS，不开放入站端口；NAS 不暴露公网；
- 推送接口限制：请求体 ≤ 25 MB，图片单张 ≤ 3 MB（同步脚本会压缩到合理大小），最多 60 张图/300 项作业。

## 成本与额度

- Cloudflare Pages / Pages Functions / KV：一个班用量远低于免费额度；
- 只需要域名费用（`fire-tnt.cn` 已有子域名记录，无新增费用）；
- KV 免费额度参考：约 1 GB 存储、10 万次读/天、1000 次写/天；家长页 60 秒自动刷新，一个班通常每天几千到几万次读；
- 注意 KV 免费写额度（约 1000 次/天）：每次内容变化会写 1 次快照 + 当次上传的图片；一个班正常使用（每天几次修改、图片数十张）在额度内。若图片很多且频繁修改，可把图片迁到 R2（需额外 R2 权限）或对象存储；当前一个班用 KV 足够。
- 无服务器、无备案、无固定月费；若 Cloudflare 线路在个别地区不稳定，再按之前的方案迁移到香港轻量 VPS（页面与快照 JSON 可直接复用）。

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

单元测试（同步工具）：

```bash
.venv/bin/python -m pytest cloudflare-parent/tests/test_sync_parent.py -q
```

接口速查：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 302 到 `/p/<CLASS_TOKEN>`（`ROOT_REDIRECT=0` 时显示配置页） |
| GET | `/p/<token>` | 家长 H5 页面（需 `CLASS_TOKEN` 匹配） |
| GET | `/api/health` | 健康检查（不暴露令牌） |
| GET | `/api/parent/<token>` | 只读快照；`401` 链接无效、`404` 尚未同步 |
| GET | `/api/parent/<token>/image/<id>` | 压缩图片；无缓存时 `404` |
| POST | `/api/push` | 学校端推送快照（需 `Bearer PUSH_TOKEN`） |
| DELETE | `/api/push` | 清空云端快照与图片（需 `Bearer PUSH_TOKEN`） |

## 部署与运维

### 当前部署信息

- Pages 项目：`class-homework-parent`
- KV 命名空间：`CLASS_HOMEWORK_PARENT_KV`（绑定名 `KV`）
- 自定义域名：`homework.fire-tnt.cn`（状态：Active，HTTPS 已签发）
- Pages 默认域名：`https://class-homework-parent-4fr.pages.dev`
- Secrets：`CLASS_TOKEN`、`PUSH_TOKEN`、`ROOT_REDIRECT`（均保存在 Cloudflare Pages，不在仓库中）
- 验收用示例快照已清空；学校端首次同步后显示真实作业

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

`homework.fire-tnt.cn` 已添加到 Pages 项目的自定义域名，并在 `fire-tnt.cn` 的 DNS 中添加：

| 类型 | 名称 | 目标 | 代理状态 |
| --- | --- | --- | --- |
| CNAME | `homework` | `class-homework-parent-4fr.pages.dev` | 已代理（橙云） |

已通过 `curl -I https://homework.fire-tnt.cn/` 验证：根路径 302 到班级令牌链接，证书由 Google Trust Services 签发、有效期至 2027-02-25。

### 清空云端快照

```bash
curl -X DELETE -H "Authorization: Bearer <PUSH_TOKEN>" https://homework.fire-tnt.cn/api/push
```

清空后家长页显示“老师还没有同步作业”；下次学校端同步会自动恢复。

### 备份到 NAS（可选）

在 NAS 上定时 GET 快照 JSON（需要携带班级令牌）保存即可，例如：

```bash
curl -fsS "https://homework.fire-tnt.cn/api/parent/<CLASS_TOKEN>" -o snapshot.json
```

图片按 `image_url` 逐个下载；NAS 只需出站访问，无需暴露公网。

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
├── scripts/sync_parent.py     学校端快照生成与推送
├── windows/*.bat              Windows 手动/后台/计划任务/配置脚本
├── tests/test_sync_parent.py  同步工具单元测试
├── docs/                      预览图
├── wrangler.toml
├── package.json
└── README.md
```

## 已知限制

1. **不是实时推送**：页面每 60 秒自动刷新（或手动刷新）；学校端每 2 分钟同步；家长不会收到微信通知。自动发进个人微信群仍受微信平台限制，建议固定链接 + 置顶；后续学校若开通企业微信家校/公众号，可把每日摘要接入官方通知。
2. **学校电脑关机期间不能修改**：20:30 后家长看到的是最后一次同步；老师次日开机才更新。
3. **图片只显示、不提供原图下载**；非图片附件只显示数量；
4. **一个班一条共享链接**；没有家长账号/逐人权限；根路径规则下拿到链接即可查看；
5. **Cloudflare 中国大陆访问**：部分网络/时段可能较慢；上线前请用真实家长手机在微信内测试；不稳时按原方案切到香港轻量 VPS；
6. **KV 最终一致性**：写入后全球节点通常在数秒内可见（最长约 60 秒），与 60 秒刷新配合足够；
7. **同步脚本依赖 Python 运行时**：使用班级作业板自带的 `runtime`，不额外安装 Python；Pillow 已在运行时中。

## 故障排查

| 现象 | 排查 |
| --- | --- |
| 家长页“老师还没有同步作业” | 学校端尚未成功推送；在程序目录运行 `同步家长页.bat` 看输出；检查 URL/PUSH_TOKEN |
| 家长页“链接无效/已更新” | `CLASS_TOKEN` 已变更或链接抄错；使用根链接或最新 `/p/<token>` |
| 推送 401 | `PUSH_TOKEN` 不一致；核对 `data\parent-sync.json` 与 Pages Secret |
| 推送失败 HTTP 413 | 图片太多/太大；脚本会自动压缩；检查推送请求体不超过 25 MB |
| 图片不显示 | 打开图片 URL 看状态；重新同步；检查非图片附件不会出现在图片区 |
| 计划任务没运行 | 在“任务计划程序”查看“班级作业板-家长页同步”历史；确认当前用户已登录；手动运行后台 bat |
| 自定义域名打不开 | 检查 CNAME 是否指向 `class-homework-parent-4fr.pages.dev`（橙云）；等待证书签发；查看 Pages 自定义域名状态 |

## 许可证

与主项目一致：GPL-3.0-or-later，Copyright (C) 2026 BD1BWG。

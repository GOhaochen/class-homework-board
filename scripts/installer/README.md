# 安装包构建说明（v1.4.0）

`full.nsi` / `update.nsi` 是 Windows 安装包与更新包的 NSIS 源码（当前版本 **1.4.0**，发布日期 2026-12-29）；`portable-update.bat` / `portable-update-readme.txt` 是便携版升级脚本与说明。它们默认从项目根目录读取 `.tmp-build/release-payload`（无源码运行目录）并输出到 `dist/`。

> **脱敏红线**：`cloudflare-parent/` 的服务端源码只进源码包，不进无源码 payload / 安装包 / 便携包；`cloudflare-parent/.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`（含作业查看页同步配置包/令牌卡/OAuth 配置）、`dist/家长页同步*`、`parent-sync.json`、任何真实 `PUSH_TOKEN` / `CLASS_TOKEN` / Cloudflare API Token 都绝不能出现在 payload、安装包、Release 资产、文档、截图或日志里。详见“敏感信息与脱敏红线”。

> **1.4.0 构建要点**：启动器版本升 1.4.0；payload 新增 `homework_board/almanac.pyc`、`homework_board/static/img/bd1bwg-wordmark.svg`、`cloudflare-parent/public/bd1bwg-wordmark.svg`（后者只进源码包/H5）；文档新增 `docs/tutorials/three-party-view/三方共阅配置图片教程.*`、`docs/screenshots/desktop-height-*.png`、`settings-three-party.png`、`settings-export-path.png`、`desktop-almanac.png`、`upload-footer.png`、`parent-empty.jpg` 等，旧 `docs/tutorials/parent-settings/` 与 `parent-settings.png` 移除；`finalize-release.sh` 会先把 v1.3.0 的 `SHA256SUMS.txt` 另存为 `SHA256SUMS-v1.3.0.txt` 再生成 v1.4.0 清单。

## DPI / 兼容性声明（重要）

两个脚本在 `RequestExecutionLevel` 之后都设置了：

```nsis
ManifestDPIAware true
ManifestDPIAwareness PerMonitorV2
ManifestSupportedOS Win10
```

生成的安装器/卸载器 manifest 会包含：

- `<dpiAware>true</dpiAware>`
- `<dpiAwareness>PerMonitorV2</dpiAwareness>`（Windows 10 1703+ 原生按 Per-Monitor V2 渲染，300% 缩放下安装向导文字不再被 DWM 位图拉伸）
- `<supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>`（Windows 10 / 11 共用 GUID）

要求 **NSIS 3.11 或更新版本**；`ManifestDPIAwareness` 未列在 NSIS 自带 CHM 索引里，但已在 **NSIS 3.11-1**、**NSIS 3.13-1** 与官方 **NSIS 3.13** 上实测可编译并正确写入 manifest。更老的 NSIS 可能报 `Invalid command: ManifestDPIAwareness`。

> NSIS 的 `ManifestDPIAware` 只接受 `true`/`false`，`ManifestDPIAwareness` 只接受单个值（写成 `PerMonitorV2, PerMonitor` 会报错）；因此回退到旧系统时使用 `dpiAware=true`（System DPI aware），Windows 10/11 上使用 PerMonitorV2。安装向导在 300% 下仍建议真机目视检查一遍（NSIS 文档提示组件页树控件位图/插件可能不随 DPI 缩放）。
>
> 启动器 `班级作业板.exe` 的 PerMonitorV2 manifest 在 `scripts/launcher/app.manifest`，由 `scripts/launcher/build_windows.sh` 构建；启动器 manifest 不影响子进程 `pythonw.exe`，主界面清晰度由 `app.py` / bridge 的 DPI 处理决定。

构建时校验安装器 manifest 与版本资源：

```bash
.venv/bin/python - <<'PY'
import glob, pefile, re
for p in sorted(glob.glob('dist/*.exe')):
    pe = pefile.PE(p, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
    for e in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if e.struct.Id == 24:
            for e2 in e.directory.entries:
                for e3 in e2.directory.entries:
                    x = pe.get_data(e3.data.struct.OffsetToData, e3.data.struct.Size).decode()
                    print(p, 'dpiAware=', re.findall(r'<dpiAware[^>]*>([^<]+)', x),
                          'dpiAwareness=', re.findall(r'<dpiAwareness[^>]*>([^<]+)', x),
                          'supportedOS=', len(re.findall('supportedOS', x)))
PY
```

## 构建工具链（1.3.0 / 1.4.0 实测记录）

1.3.0/1.4.0 在本机（Linux + Wine 10）实际使用的工具链，均放在 `.tmp-build/tools/`（已 gitignore，不提交）：

| 工具 | 版本 / 来源 | 位置（本机） | 状态 |
| --- | --- | --- | --- |
| NSIS | 官方 **3.13** zip（`nsis-3.13.zip`，SourceForge） | `.tmp-build/tools/nsis-3.13/nsis-3.13/makensis.exe` | Wine 下可编译 `full.nsi` / `update.nsi`；manifest、版本资源、payload 均正确 |
| NSIS（备用） | Debian `nsis` **3.11-1** + `nsis-common` | `.tmp-build/tools/deb-extract/usr/bin/makensis` | 原生可编译；需把解包的 `nsis-common/usr/share/nsis` 绑到 `/usr/share/nsis`（`makensis` 把路径编译死在二进制里，`NSISDIR` 不生效） |
| windres | `binutils-mingw-w64-x86-64` **2.44**（`apt-get download` + `dpkg-deb -x`，无需 root） | `.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres` | 原生可运行；对同一 `app.rc` 生成的 `.syso` 与仓库已提交版本 SHA256 完全一致 |
| Go | 官方 **1.23.6** linux-amd64 | `.tmp-build/tools/go1.23.6/bin/go` | 重建启动器；1.4.0 重建后版本资源为 1.4.0，manifest 含 PerMonitorV2 |
| Wine | 10.0（Debian 包） | `/usr/bin/wine` | 用于编译安装器、安装/更新/便携/便携升级冒烟、`--no-window` 启动校验与增量 mock |
| Playwright + Chromium | `.venv` + `.browsers` | `PLAYWRIGHT_BROWSERS_PATH=$PWD/.browsers` | 浏览器冒烟、截图重拍、快速上手/教程 PDF 与长图、H5 截图 |

**本机构建辅助脚本（`.tmp-build/tools/`，不提交）**：

| 脚本 | 作用 |
| --- | --- |
| `build-payload.sh` | 用 Wine 中运行时的 Windows Python 3.12 重新编译 `app.pyc` 与 `homework_board/*.pyc`（含 `almanac.pyc`、`parent_sync.pyc`），装配 `.tmp-build/release-payload`，校验无 `.py`/无 `data`/无敏感路径 |
| `nsis-compile.sh full|update` | 用官方 NSIS 3.13 + Wine 编译 `full.nsi` / `update.nsi`，输出 `dist/` |
| `make-release.sh` | 生成便携 zip、便携升级包、源码 zip（tag 导出）、git bundle 与 GitHub ASCII 副本 |
| `finalize-release.sh` | 生成/校验 `SHA256SUMS.txt`、`SHA256SUMS-GitHub.txt`、ASCII 文档副本，并保留旧版校验和 |
| `verify-release.py` | 发布验收：PE manifest/版本、启动器/payload/安装器/便携/源码包/bundle/ASCII/SHA/文档/H5 品牌/截图/旧任务清理等，输出 `VERIFY_RELEASE_OK` |
| `secret-scan.py` | 从 `.dev.vars`、`.tmp-cf-tools` 等私有文件收集真实敏感值，扫描 payload、dist、源码包、镜像文本/截图/PDF，只输出文件名，输出 `SECRET_SCAN_OK` |
| `wine-smoke-inner.sh` | 在 userns 中做 Wine 冒烟：v1.3.0→v1.4.0 更新（保留 data/令牌）、全新装/卸载、便携、便携升级、新 API/设置/过期过滤/增量 mock；输出 `WINE_SMOKE: PASS=N FAIL=0` |
| `build_tutorial.py` | 由 `docs/tutorials/three-party-view/三方共阅配置图片教程.md` 生成 HTML（`--pdf` 再生成 PDF/长图） |
| `capture_screenshots.py` | 用真实服务 + Chromium 重拍 `docs/screenshots/`（含桌面四档高度、设置→三方共阅、今日天时、导出路径、历史、上传页页脚、H5 品牌/空状态）与教程分步图 |
| `measure-data-volume.py` | 用生产 `build_snapshot` + 增量 diff 实测全量/增量请求体字节（→ `.tmp-build/data-volume.json`） |

**Wine + 中文工作区路径的两个环境注意点（DSH 沙箱）**：

- `wineserver` 需要 `/run/user/1000/wine`，但沙箱把 `/run/user/1000` 设为只读。解决：用 `unshare -r -m` 新建 user+mount namespace，在其中 `mount -t tmpfs tmpfs /run/user/1000`，再设置 `XDG_RUNTIME_DIR=/run/user/1000`；`XAUTHORITY` 可复制到工作区一份。`unshare -r -m` 本身可用，无需 root。
- 工作区路径含中文（`文档`），`makensis.exe` 与默认 `Z:` 路径会乱码导致 `File` 找不到。解决：在同一个 userns 里 `mount --bind "$ROOT" /run/user/1000/chb`，用 ASCII 路径 `Z:\run\user\1000\chb\...` 传入 `-DPAYLOAD` / `-DOUTDIR` / `-DICON` / `-DSTOP_SCRIPT` 与脚本路径。
- 本机辅助脚本 `with-wine.sh` 封装 userns + tmpfs + bind mount，并保留当前目录映射；`nsis-compile.sh` 调用官方 3.13 编译 `full|update`。官方 3.13 编译命令等价于：

```bash
WROOT='Z:\run\user\1000\chb'   # 指向 bind-mount 后的项目根
"$TOOLS/with-wine.sh" wine "$WROOT/.tmp-build/tools/nsis-3.13/nsis-3.13/makensis.exe" -V2 \
  -DPAYLOAD="$WROOT\\.tmp-build\\release-payload" \
  -DOUTDIR="$WROOT\\dist" \
  -DICON="$WROOT\\assets\\app.ico" \
  -DSTOP_SCRIPT="$WROOT\\scripts\\stop_running_app.ps1" \
  "$WROOT\\scripts\\installer\\full.nsi"
```

**`File /r` 通配符兼容性（1.3.0 修正，1.4.0 沿用）**：`full.nsi` / `update.nsi` 原来写 `File /r "${PAYLOAD}/*.*"`；在 Wine 的官方 `makensis.exe` 下会报 `File: ".../payload/*.*" -> no files found`，而原生 Linux `makensis` 可接受反斜杠。1.3.0 改为 `File /r "${PAYLOAD}\*.*"` 后，**官方 3.13（Wine）与原生 3.11 均可编译**；在真实 Windows 上也是标准写法。

> 备注：Linux 下用 Wine 运行 `makensis.exe` 时，脚本需 UTF-8 BOM（当前 `full.nsi` / `update.nsi` 已带 BOM）；不要设置 `SetCompressorDictSize 64`（Wine 下会报 `deflateInit() failed [-2]`），`SetCompressor /SOLID lzma` 即可。

> **BOM 易失提醒**：部分补丁/编辑器工具会悄悄移除文件开头的 UTF-8 BOM，官方 `makensis.exe` 会报 `Bad text encoding: ...full.nsi:5`。修改 `.nsi` 后请确认文件前 3 字节为 `EF BB BF`（例如 `head -c 3 scripts/installer/full.nsi | od -An -tx1`），再编译。

## 安装路径自动补全（仅 `full.nsi`）

完整安装包的目录页（`MUI_PAGE_DIRECTORY`）通过 `MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave` → `NormalizeInstallDir` 自动补全软件文件夹：

- 若所选路径末尾不是 `\ClassHomeworkBoard` 或 `\班级作业板`，追加 `\ClassHomeworkBoard`：`C:\Program Files` → `C:\Program Files\ClassHomeworkBoard`；`C:\Program Files\`、`C:/Program Files/` 同样处理。
- 已包含 `\ClassHomeworkBoard` / `\班级作业板`（ASCII 不区分大小写）不重复追加。
- 盘符/根目录/UNC 边界：`C:`、`C:\`、`D:`、`D:\` → `C:\ClassHomeworkBoard` / `D:\ClassHomeworkBoard`；`\\server\share\` → `\\server\share\ClassHomeworkBoard`。
- 说明：NSIS 在进入目录页回调前会去掉 `$INSTDIR` 中的 `/`（如 `C:/Program Files` 可能先变成 `C:Program Files`）；`NormalizeInstallDir` 会把盘符后缺少的 `\` 补回，但包含多段 `/` 的手输路径无法完全还原。推荐用目录页“浏览”按钮选择。
- 路径中只有部分匹配（如 `C:\ClassHomeworkBoard2`、`C:\MyClassHomeworkBoard`）会按规则追加。
- 若用户没有改目录页中的初始值（默认目录或注册表里的旧安装目录），`DirectoryLeave` 保留原值不动，避免升级时把旧 `data\` 挪到新路径。
- 更新包 `update.nsi` 不涉及目录页，始终使用注册表里的现有安装目录。
- 注意：安装器当前是 `RequestExecutionLevel user`（默认装到 `%LOCALAPPDATA%\Programs\ClassHomeworkBoard`，无需管理员权限）。安装到 `C:\Program Files` 等受保护目录需要以管理员身份运行安装包；页面文案已提示。

测试：提取 `full.nsi` 中的 `DirectoryLeave` / `NormalizeInstallDir` 编译成 NSIS 测试程序，在 Wine 下跑 27 个用例（Program Files、尾斜杠、正斜杠、盘符、根目录、UNC、已含后缀、大小写、中文目录、旧安装目录保持不变等）全部通过（1.3.0 记录；1.4.0 未改该逻辑）。

## 构建步骤（v1.4.0 发布流程）

1. **先确认代码冻结**：`pytest` 全量通过、`scripts/browser_smoke.py` 输出 `BROWSER_SMOKE_OK`；负责人已提交并打 tag `v1.4.0`（发布 agent 不自行 commit/push/tag；源码 tag/提交哈希写入交付说明与源码 zip 注释）。
2. **重建启动器**：更新 `scripts/launcher/app.rc`（1.4.0）与 `app.manifest`（1.4.0.0），运行 `GO_BIN=.tmp-build/tools/go1.23.6/bin/go WINDRES=.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres scripts/launcher/build_windows.sh`，确认 `班级作业板.exe` 与 `rsrc_windows_amd64.syso` 均为 1.4.0、含 `PerMonitorV2` 与 `version="1.4.0.0"`。
3. **重拍截图与更新文档**：`capture_screenshots.py` 重拍 `docs/screenshots/` 与教程分步图；`build_tutorial.py --pdf` 生成教程 HTML/PDF/长图；重新生成 `docs/班级作业板-教师快速上手.pdf`（8 页）；确认 `README/CHANGELOG/docs/cloudflare-parent/README` 版本与口径一致。
4. **重新编译 `.pyc`**（必须用当前源码，不复用旧 payload / 旧 dist）：用 Windows 运行时 `runtime/python.exe -m compileall -b --invalidation-mode unchecked-hash`（Wine 下或真实 Windows；不要用 Linux Python 3.13 编译）。`app.py` → `app.pyc`；`homework_board/*.py` → `homework_board/*.pyc`（**必须包含 `almanac.pyc`、`parent_sync.pyc`**）。编译时排除 `__pycache__`、`tests` 等。`build-payload.sh` 已封装此步骤。
5. **准备 `.tmp-build/release-payload/`**（清单见文末“1.4.0 无源码 payload 清单”）：只从当前源码/资源复制；**不复制 `data/`、`.py`、`tests/`、`.git/`、`cloudflare-parent/`、`.tmp-cf-tools/`、`.dev.vars`、`parent-sync.json`、`dist/`**。
6. **编译安装器**（官方 NSIS 3.13 + Wine，`nsis-compile.sh full` / `nsis-compile.sh update`），输出到 `dist/`：
   - `班级作业板-Setup-v1.4.0-win64.exe`
   - `班级作业板-更新包-v1.4.0-win64.exe`
7. **打包无源码便携 zip / 便携升级包 / 源码 zip / bundle / ASCII 副本**：`make-release.sh`（需 tag `v1.4.0` 已存在）；随后 `finalize-release.sh` 生成 `SHA256SUMS.txt` 与 `SHA256SUMS-GitHub.txt`（先把 v1.3.0 的清单归档为 `SHA256SUMS-v1.3.0.txt`）。
8. **发布文档**：`dist/发布说明-v1.4.0.md`、`dist/交付说明.md`（更新为 v1.4.0）；ASCII 副本 `RELEASE-NOTES-v1.4.0-zh.md`、`Delivery-Guide-zh.md`（与中文文件字节一致）。
9. **Cloudflare 生产部署与 E2E**（见下节）：部署新 H5 与增量 `push.js`；只读验证品牌“班级作业板”、无禁用词、页脚 logo、仅未截止、根跳转；**生产 KV 若已有真实班级快照必须保留、不得清空**：写 E2E 前先用 `wrangler kv key get snapshot --remote` 备份原 KV 字节并记录 sha256，仅用合成测试数据做全量→增量→409 冲突回退→图片清理验证，结束后按备份字节级恢复并校验 sha256、清理残留合成 image key（详见下节安全流程）。
10. **校验**（见“发布前校验清单”）：`verify-release.py`（`VERIFY_RELEASE_OK`）、`secret-scan.py`（`SECRET_SCAN_OK`）、`wine-smoke-inner.sh`（`WINE_SMOKE`）、PE manifest/版本资源、payload 无 `.py`/无 `data`/无密钥、源码包敏感文件检查、`browser_smoke.py`、截图/教程/PDF 检查。

两个安装脚本都不会复制、修改或删除 `data`；更新包还会尝试先关闭正在运行的旧程序，并清理旧版源码以启用 `app.pyc`。安装/卸载会自动保留 `data`；v1.3.0 及以后升级时 `data/settings.json` 中的三方共阅（原“家长页”）配置与令牌随之保留。

便携升级包 = `portable-update.bat`（包内重命名为 `升级到1.4.0.bat`）+ `portable-update-readme.txt`（重命名为 `升级说明.txt`）+ `payload`（程序文件，不含 data）。

### 升级与兼容（保留 v1.3.0 说明）

- **v1.3.0 → v1.4.0**：数据库结构不变（`user_version = 3`）；作业、附件、设置、历史、全部保留；`data/settings.json` 里的“家长页”地址/令牌/开关自动沿用到“三方共阅”；新增 `note_height_tier`（默认 `xlarge`）、`export_dir`（默认空）、`parent_sync_hourly_full`（默认 `true`）自动补默认。旧版独立同步任务需卸载（`卸载同步任务.bat` 会清理 `班级作业板-作业查看页同步` 与历史 `班级作业板-家长页同步`）。
- **旧版“家长页”配置迁移（1.3.0 起）**：若升级前的程序目录或 `data` 目录存在旧版独立同步脚本的 `parent-sync.json`，启动时只导入其中的 URL 与令牌（不自动启用同步，不写回旧文件）；用户仍需在“设置 → 三方共阅”打开开关或点“保存并同步”。该文件不进入 payload、安装包或源码包；升级后建议移出程序目录并在确认设置已保存后删除，避免多留一份明文令牌。旧版“每 2 分钟同步任务”建议用 `卸载同步任务.bat` 卸载，避免与内置同步重复。
- **Cloudflare 兼容**：v1.4.0 服务端同时接受旧客户端全量推送与新客户端增量；旧服务端（无 revision）对增量返回 400/404/405，新客户端自动回退全量。旧 `sync_parent.py` 仍仅全量、可继续用，但建议迁移到内置同步。

## 敏感信息与脱敏红线（发布前必查）

以下内容**绝不能**进入 payload、安装包、便携包、便携升级包、源码 zip/bundle、`dist/` 文档、截图、日志或 GitHub Release：

- `cloudflare-parent/.dev.vars`（含真实 `CLASS_TOKEN` / `PUSH_TOKEN` / `ROOT_REDIRECT`）
- `.tmp-cf-tools/`（含 `school-sync-kit/`、`parent-sync.json`、部署脚本、Cloudflare API Token、OAuth、账号邮箱、令牌卡等本地部署配置）
- `dist/家长页同步/`、`dist/家长页同步配置包.zip` 等历史配置包（已移到 `.tmp-cf-tools/school-sync-kit/`）
- 任何 `parent-sync.json`、`data/settings.json`、`data/`、`data/logs/`
- Cloudflare 账号邮箱、OAuth 配置、API Token、真实令牌、Pages 项目内部敏感配置（公开文档只写流程，不写这些；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识，KV 命名空间 ID 不是密钥/凭证，可随公开源码保留）
- 真实 `PUSH_TOKEN` / `CLASS_TOKEN` 值（包括在截图、教程、命令历史、文档示例里）
- 真实班级令牌链接 `/p/<CLASS_TOKEN>`（H5 截图/预览必须使用示例或本地 mock 数据，不得出现生产令牌链接）

发布前扫描：直接运行 `.tmp-build/tools/secret-scan.py`（从 `.dev.vars`、`.tmp-cf-tools` 私有配置收集值，扫描 payload、dist 文本/安装器/zip、源码 zip、文档/截图/教程 PDF，**只输出文件名与计数，不打印值**）；应输出 `SECRET_SCAN_OK`。若命中的是旧 v1.3.0 资产或本地测试目录，先确认是否需要保留；任何真实密钥命中都必须先移出公开产物再继续。

## 发布前校验清单（v1.4.0）

1. **启动器**：`班级作业板.exe` 版本资源 `1.4.0`、无 1.3.0 残留；manifest `PerMonitorV2` + Win10 supportedOS + `version="1.4.0.0"`；`rsrc_windows_amd64.syso` 为本次重建；`app.rc`/`app.manifest` 为 1.4.0。
2. **安装器 / 更新包**：PE manifest 含 `PerMonitorV2` + Win10 supportedOS；文件版本 `1.4.0`（无 1.3.0/1.2.0 残留）；`7z l` 可见 payload 与 `stop_running_app.ps1`，不含 `.py`/`data`/敏感文件；欢迎文案含 1.4.0 新功能。
3. **payload**：
   ```bash
   find .tmp-build/release-payload -name '*.py' -not -path '*/runtime/*'   # 应为空
   find .tmp-build/release-payload -name '*.py' -path '*/runtime/*' | wc -l # 应为 0
   ls .tmp-build/release-payload/homework_board/ | grep -E 'parent_sync.pyc|almanac.pyc'
   ls .tmp-build/release-payload/homework_board/static/img/bd1bwg-wordmark.svg
   ls .tmp-build/release-payload/docs/tutorials/three-party-view/
   find .tmp-build/release-payload -maxdepth 4 \( -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent' \)  # 应为空
   ```
4. **Wine 冒烟**（隔离前缀，不动 `~/.wine`；`wine-smoke-inner.sh`）：
   - v1.3.0 安装（`Setup-v130.exe`）→ 造旧作业/设置/旧 `parent-sync.json` → 运行 `Update-v140.exe`：保留 `data`、保留/导入旧配置且不自动启用、更新到 1.4.0、出现 `almanac.pyc`、`parent_sync.pyc`；检查 `parent_sync_hourly_full`、`note_height_tier=xlarge`、`export_dir=""`；`/api/almanac` 返回 2026-12-28 北京参考值；`POST /api/export/image` 保存到指定目录并返回路径、重名加 `-2`；`POST /api/export/open`（可 mock/跳过）；已截止作业不在同步快照、`active` 过滤；增量 mock 全量→增量→409 回退；
   - 全新安装 `Setup-v140.exe` → 检查、运行 `--no-window`、卸载保留 `data`；
   - 便携包解压启动；`PortableUpgrade-v140.zip` 把 v1.3.0 便携目录升级到 1.4.0 并保留 `data`；
   - 输出 `WINE_SMOKE: PASS=N FAIL=0`。
5. **浏览器冒烟**：`PLAYWRIGHT_BROWSERS_PATH="$PWD/.browsers" .venv/bin/python scripts/browser_smoke.py` 输出 `BROWSER_SMOKE_OK`（覆盖 v1.4.0 四档高度/满宽两栏/两列均衡/YYYY/MM/DD/今日天时/导出路径/过期过滤/设置→三方共阅/历史/上传页页脚；具体断言以最终脚本为准）。
6. **源码包**：含 `cloudflare-parent/`（`functions/`、`public/` 含 `bd1bwg-wordmark.svg`、`scripts/sync_parent.py`、`windows/`、`README.md`、`tests/` 含 `push_incremental.test.mjs`、`test_parent_branding.py`）、`homework_board/almanac.py`、`docs/tutorials/three-party-view/`、新截图；**不含** `docs/tutorials/parent-settings/`、`.dev.vars`、`.wrangler`、`node_modules`、`.tmp-*`、`dist/`、`data/`、`runtime/`、`.git/`、`.venv`、`.browsers`；`cloudflare-parent/README.md` 不含真实令牌；`git bundle verify` 通过且含 tag `v1.4.0`。
7. **脱敏扫描**：`secret-scan.py` 输出 `SECRET_SCAN_OK`（payload、dist 文本、源码 zip、安装器/便携包解包内容、截图/教程 PDF 真实 token 精确扫描 0 命中）；检查截图/PDF 中无真实令牌、无生产班级链接；`dist/家长页同步*` 不存在。
8. **Cloudflare 生产**：部署后 `https://homework.fire-tnt.cn/` HTTPS 正常；`/p/<CLASS_TOKEN>` H5 品牌/标题为“班级作业板”，不出现“家长查看/家长端/家长页/三方共阅”，页脚含 Made by BD1BWG + wordmark；仅显示未截止；空状态正常；用私密 `PUSH_TOKEN` 与合成测试数据做全量→增量→409 冲突回退→图片清理验证；**生产已存在真实快照时，必须按下方安全流程备份、恢复原快照并校验 sha256，不得清空**。
9. **校验和**：`dist/SHA256SUMS.txt` 覆盖 dist 内全部 1.4.0 中文产物；`SHA256SUMS-GitHub.txt` 覆盖 ASCII 副本；`sha256sum -c` 全部 OK；GitHub ASCII 副本与中文原件字节一致；旧 v1.3.0 资产保留对照。
10. **文档一致性**：`docs/`、`dist/发布说明-v1.4.0.md`、`dist/交付说明.md`、`README.md`、`CHANGELOG.md`、`cloudflare-parent/README.md` 的版本/日期/功能/隐私/开源/数据量估算表述一致；快速上手 PDF 由最新 `docs/quick-start.html` 重新生成（8 页）；教程 PDF/长图由 `build_tutorial.py --pdf` 生成；`verify-release.py` 输出 `VERIFY_RELEASE_OK`。

## Cloudflare 部署与生产 E2E（v1.4.0）

- 使用现有 OAuth 配置（`.tmp-cf-tools/config`，**不打印、不重写、不提交密钥**）；本机 wrangler 位于 `.tmp-cf-tools/node_modules/.bin/wrangler`，运行时设 `XDG_CONFIG_HOME=$PWD/.tmp-cf-tools/config HOME=$PWD/.tmp-cf-tools/home`。
- 部署目录：`cloudflare-parent/`（`public/` 静态 + `functions/` Pages Functions），项目 `class-homework-parent`；部署前记录旧 revision；部署后检查 H5 品牌、禁用词、页脚 logo、仅未截止、空状态。
- **安全前提（重要）**：生产环境可能已经有学校电脑真实同步的班级快照（旧版 schema、无 revision）。**真实快照必须保留、不得清空或覆盖**。若只是为了部署新 H5/push.js，部署本身不改 KV；只读验证 H5 即可。若要做写 E2E：
  1. **先备份并二次校验**：`wrangler kv key get snapshot --namespace-id <KV_ID> --remote > .tmp-cf-tools/prod-snapshot-backup-<date>.json`；记录字节数与 sha256，复制第二份并 `cmp`/`sha256sum` 一致；确认无尾换行/字节一致；同时记录 `kv key list --prefix image: --remote`（原快照通常无图片 key）。
  2. 只读验证 H5（真实快照）：标题/品牌“班级作业板”、无禁用词、页脚 Made by BD1BWG + wordmark、仅未截止、根 302 正常。
  3. **写 E2E 仅用合成数据**（示例标题如“E2E 测试作业”，不得混入真实班级/作业/学生信息；不打印令牌/真实内容）：
     - 旧快照（无 revision）按 `base_revision: 0` 发增量 → 应 200 `incremental`、revision 1，且原真实项/班级保留；
     - 全量合成（4 项未截止含 2 图 + 1 项已截止）→ 200 `full`、revision+1；H5/API 只显示未截止、页脚 logo、无禁用词；
     - 增量（改 1 项 + 删 1 项 + 新增 1 项、`class_name`、`order`、图片增删）→ 200 `incremental`；API 顺序/标题一致；KV `image:*` 清理（注意：图片响应带 `immutable` 缓存，删除后的 404 可能被边缘缓存延迟，清理以 KV `image:` key 列表为准）；
     - 旧 `base_revision` 发增量 → 409 `revision_conflict`（带当前 revision），快照不变；随后全量回退成功；
     - 零图片全量清理 → 图片 key 清空；无快照时发增量 → 409 `snapshot_missing`（本地/Wine mock 覆盖）；
     - 旧客户端全量（无 `mode`）→ 正常、revision 递增；旧快照无 revision 视为 0。
  4. **无论成功失败都恢复原始备份**：`wrangler kv key put snapshot --path <备份> --namespace-id <KV_ID> --remote`；随后校验 **KV 原始字节 sha256 = 备份 sha256**、API 语义与备份一致、无合成数据、`kv key list --prefix image: --remote` 为空（如有合成 key 需删除）、H5 恢复真实快照且无 E2E 残留、根 302 正常；**不要**执行 `DELETE /api/push`，不要清空真实快照。
  5. 注意 Cloudflare KV 最终一致性：写入后 API/图片端点/KV 读取可能延迟数十秒；等待/轮询并保留证据日志；**不要把“立即读旧值”误判为失败**。另：`wrangler kv key` 偶发 `fetch failed`/挂起，脚本应设超时与重试。
  6. 仅当确认生产**原本为空**（无真实快照）时，才可在 E2E 结束后用 `DELETE /api/push` 清理测试数据并确认 404 `not_synced`。
- 生产验证截图（H5 品牌/空状态）使用示例/本地 mock 数据，不得出现真实令牌链接或测试作业。

## 1.4.0 无源码 payload 清单

安装器和便携无源码 zip 使用同一套 payload（不含 `.py`、`tests/`、开发脚本、`cloudflare-parent/` 与 `data/`）：

```text
（payload 根目录 = 安装目录/便携“班级作业板/”）
├─ 班级作业板.exe                  # 1.4.0 启动器（PerMonitorV2 manifest、版本 1.4.0）
├─ app.pyc                         # 由 1.4.0 app.py 用 Windows Python 3.12 重新编译
├─ 启动班级作业板.bat / 普通窗口模式.bat / 创建桌面快捷方式.bat / 允许手机访问.bat
├─ homework_board/
│  ├─ *.pyc                        # autostart bridge config constants db exporter firewall
│  │                               # holidays network paths parent_sync qr server tray weather
│  │                               # winwindow almanac __init__（以当前源码为准）
│  ├─ holidays/                    # 运行期数据：2026.txt、2027.txt（+ README.md）
│  ├─ templates/*.html
│  └─ static/{css,js,img}/*        # 含 img/bd1bwg-wordmark.svg（上传页页脚）
├─ runtime/                        # Python 3.12.10 + 依赖；运行时 0 个 .py
├─ assets/                         # app.ico（11 帧）、app-icon.png；托盘图标复用 app.ico
├─ scripts/                        # allow_firewall.ps1、create_shortcut.ps1、stop_running_app.ps1
├─ docs/                           # 教师快速上手 PDF、教师使用说明、开发说明、quick-start、
│                                  # screenshots/（v1.4.0 重拍）、tutorials/three-party-view/（教程 PDF/长图/分步图）
├─ licenses/、LICENSE、THIRD_PARTY_NOTICES.md
├─ README.md、CHANGELOG.md         # 1.4.0 版本
└─ (可选) requirements.txt
```

不放进 payload 的内容：

- `cloudflare-parent/`（Cloudflare Pages 服务端 + 作业查看页 H5 + 同步客户端 + 增量/品牌测试 + 部署说明，仅进源码包/仓库，公开开源）；
- `.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`、`parent-sync.json`、`dist/`、`data/`、`tests/`、`scripts/installer/`、`scripts/launcher/`、`.git/`、`.venv/`、`.browsers/`、`.tmp-*`；
- 任何真实 `PUSH_TOKEN` / `CLASS_TOKEN`、账号邮箱、OAuth / API Token、含令牌的 `parent-sync.json` / 本地同步配置包；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识（KV 命名空间 ID 不是密钥/凭证）。

当前确认：`homework_board/almanac.pyc`（今日天时，纯标准库）与 `homework_board/parent_sync.pyc`（三方共阅增量同步服务）必须编译进 payload；`exporter.py`、`tray.py`、`winwindow.py`、`holidays/` 文本、`templates/` 与 `static/`（含 `bd1bwg-wordmark.svg`）全部进 payload；无新增第三方 Python 依赖（`almanac.py` 仅标准库；图片压缩继续用 Pillow；`urllib` 用于推送）。若后续新增第三方包，需同时安装进 `runtime/Lib/site-packages` 并更新 `licenses/` 与 `THIRD_PARTY_NOTICES.md`。

构建后确认：

```bash
PAYLOAD=.tmp-build/release-payload
find "$PAYLOAD" -name '*.py' -not -path '*/runtime/*'   # 应为空
find "$PAYLOAD/runtime" -name '*.py' | wc -l            # 应为 0（强无源码运行时）
ls "$PAYLOAD/homework_board/holidays"                    # 2026.txt 2027.txt README.md
ls "$PAYLOAD/homework_board/" | grep -E 'almanac.pyc|parent_sync.pyc'
ls "$PAYLOAD/docs/tutorials/three-party-view/"
find "$PAYLOAD" \( -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent' \)  # 应为空
```

# 安装包构建说明（v1.6.0）

`full.nsi` / `update.nsi` 是 Windows 安装包与更新包的 NSIS 源码（当前版本 **1.6.0**，发布日期 2027-01-02，UI 改版发布）；`portable-update.bat` / `portable-update-readme.txt` 是便携版升级脚本与说明。它们默认从项目根目录读取 `.tmp-build/release-payload`（无源码运行目录）并输出到 `dist/`。

> **脱敏红线**：`cloudflare-parent/` 的服务端源码只进源码包，不进无源码 payload / 安装包 / 便携包；`cloudflare-parent/.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`（含作业查看页同步配置包/令牌卡/OAuth 配置）、`dist/家长页同步*`、`parent-sync.json`、任何真实 `PUSH_TOKEN` / `CLASS_TOKEN` / Cloudflare API Token 都绝不能出现在 payload、安装包、Release 资产、文档、截图或日志里。详见“敏感信息与脱敏红线”。

> **1.6.0 构建要点（UI 改版）**：`full.nsi` / `update.nsi` 版本 **1.6.0**、欢迎文案改为 **1.6.0 界面改版**要点（深绿黑板 + 浅灰绿画布 + 白卡、去米色/渐变/网格/胶带/闪星/eyebrow、按钮主次与整行可点、更新日志内联、历史导出主按钮、H5/上传/导出统一；并保留 1.5.1 修复与启动器日志说明），保留旧 `app.py` 清理（`SetFileAttributes NORMAL` + `Delete` + `EnsureNoLegacyAppSource`）与开始菜单 `大屏模式.lnk` 替换；启动器仅 `launcherVersion` 升 **1.6.0**（逻辑与 v1.5.1 一致；Go 1.23.6 + windres 2.44 重建 `.syso`/exe）；payload 使用 1.6.0 重拍截图、`docs/UI设计规范.md`、更新后的 README/CHANGELOG/教师使用说明/快速上手 PDF/教程；`portable-update.bat` / `portable-update-readme.txt` 升 1.6.0 并保留旧 `app.py` 清理；`finalize-release.sh` 先把 v1.5.1 的 `SHA256SUMS.txt` 另存为 `SHA256SUMS-v1.5.1.txt` 再生成 1.6.0 清单。**Cloudflare H5 随本版本发布更新并部署**（仅 `public/parent.html|css|js` + `functions/index.js` landing 展示层；不写 KV、不清空快照；部署/回滚见下）。
>
> **1.5.1 构建要点（紧急修复，历史）**：启动器版本升 1.5.1（Go 1.23.6 + windres 2.44 重建 `.syso` 与 exe；**先枚举/唤起已有窗口，成功退出不 spawn，找不到才启动 `app.pyc`**；新增 `%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log`（>512KB 轮转 `.1`）；保留 `app.pyc` 优先与 `AllowSetForegroundWindow`）；`full.nsi` / `update.nsi` 版本 1.5.1、欢迎文案突出 5 项修复（窗口固定占满工作区/dock/二维码贴底、无闪烁、无天时提示、时间放大居中、启动器唤起与日志），**保留清理遗留 `app.py`**（`SetFileAttributes ... NORMAL` + `Delete`，复制后再执行 `EnsureNoLegacyAppSource`）与开始菜单 `大屏模式.lnk` 替换；`启动班级作业板.bat` 同目录有 `班级作业板.exe` 时优先调用 exe；payload 使用 1.5.1 重拍截图与更新后的 README/CHANGELOG/教师使用说明/快速上手 PDF/教程（含桌面卡无入场动画、时间居中、无提示）；`portable-update.bat` 1.5.1 并在复制前后清理 `app.py`（无法删除时明确报错）。`finalize-release.sh` 会先把 v1.5.0 的 `SHA256SUMS.txt` 另存为 `SHA256SUMS-v1.5.0.txt` 再生成 v1.5.1 清单。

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
.tmp-build/venv/bin/python - <<'PY'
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

## 构建工具链（1.3.0 / 1.4.0 / 1.5.0 / 1.5.1 / 1.6.0 实测记录）

1.3.0–1.6.0 在本机（Linux + Wine 10）实际使用的工具链，均放在 `.tmp-build/tools/`（已 gitignore，不提交）：

| 工具 | 版本 / 来源 | 位置（本机） | 状态 |
| --- | --- | --- | --- |
| NSIS | 官方 **3.13** zip（`nsis-3.13.zip`，SourceForge） | `.tmp-build/tools/nsis-3.13/nsis-3.13/makensis.exe` | Wine 下可编译 `full.nsi` / `update.nsi`；manifest、版本资源、payload 均正确 |
| NSIS（备用） | Debian `nsis` **3.11-1** + `nsis-common` | `.tmp-build/tools/deb-extract/usr/bin/makensis` | 原生可编译；需把解包的 `nsis-common/usr/share/nsis` 绑到 `/usr/share/nsis`（`makensis` 把路径编译死在二进制里，`NSISDIR` 不生效） |
| windres | `binutils-mingw-w64-x86-64` **2.44**（`apt-get download` + `dpkg-deb -x`，无需 root） | `.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres` | 原生可运行；对同一 `app.rc` 生成的 `.syso` 与仓库已提交版本 SHA256 完全一致 |
| Go | 官方 **1.23.6** linux-amd64 | `.tmp-build/tools/go1.23.6/bin/go` | 重建启动器；1.6.0 重建后版本资源为 1.6.0、含 `PerMonitorV2`、`AllowSetForegroundWindow` 与 Go 侧已有窗口枚举/唤起/`launcher.log`（逻辑同 v1.5.1） |
| Wine | 10.0（Debian 包） | `/usr/bin/wine` | 用于编译安装器、安装/更新/便携/便携升级冒烟、`--no-window` 启动校验与增量 mock |
| Playwright + Chromium | `.tmp-build/venv`（Python 3.14）+ `.browsers` | `PLAYWRIGHT_BROWSERS_PATH=$PWD/.browsers` | 浏览器冒烟、截图重拍、快速上手/教程 PDF 与长图、H5 截图；**系统升级到 Python 3.14 后原 `.venv`（指向 3.13）不可用**，release 工具统一用 `.tmp-build/venv/bin/python` |

**本机构建辅助脚本（`.tmp-build/tools/`，不提交；v1.4.0 版本备份在 `.tmp-build/tools-backup-v1.4.0/`，v1.5.0 版本备份在 `.tmp-build/tools-backup-v1.5.0/`，v1.5.1 版本备份在 `.tmp-build/tools-backup-v1.5.1/`）**：

| 脚本 | 作用 |
| --- | --- |
| `build-payload.sh` | 用 Wine 中运行时的 Windows Python 3.12 重新编译 `app.pyc` 与 `homework_board/*.pyc`（含 `almanac.pyc`、`parent_sync.pyc`、`winwindow.pyc`），装配 `.tmp-build/release-payload`，校验 1.6.0 启动器（Go 唤起/`launcher.log`/bat 优先 exe；无 1.5.1/1.5.0/1.4.0 残留）、无 `.py`/无 `data`/无敏感路径、必需文件（含 `大屏模式.bat`、`docs/UI设计规范.md` 与 1.6.0 新截图） |
| `nsis-compile.sh full|update` | 用官方 NSIS 3.13 + Wine 编译 `full.nsi` / `update.nsi`，输出 `dist/` |
| `make-release.sh` | 生成便携 zip、便携升级包、源码 zip（tag 导出）、git bundle 与 GitHub ASCII 副本 |
| `finalize-release.sh` | 生成/校验 `SHA256SUMS.txt`、`SHA256SUMS-GitHub.txt`、ASCII 文档副本，并保留旧版校验和（v1.5.1 → `SHA256SUMS-v1.5.1.txt`，v1.5.0 及更早沿用） |
| `verify-release.py` | 发布验收：PE manifest/版本（1.6.0）；**UI 源码门禁**（新 token、无旧米色/金/渐变/胶带/网格/闪星/eyebrow/入场动画、更新日志内联、历史导出主按钮、H5/上传/导出新视觉、测试）；启动器 Go 唤起/日志/bat 优先 exe；payload/安装器/便携/源码包/bundle/ASCII/SHA/文档；**H5 部署记录 + 只读/真实渲染验证**；新截图/旧资产保留等，输出 `VERIFY_RELEASE_OK` |
| `secret-scan.py` | 从 `.dev.vars`、`.tmp-cf-tools` 等私有文件收集真实敏感值，扫描 payload、dist、源码包、镜像文本/截图/PDF，只输出文件名，输出 `SECRET_SCAN_OK` |
| `wine-smoke-inner.sh` | 在 userns 中做 Wine 冒烟：**已有实例 + launcher 二次启动直接唤起（无第二个 pythonw）、模式切换（便签↔大屏）、`launcher.log` 与 >512KB 轮转、bat 走 exe、`--classic`/`--desktop` 转发、无 exe 回退**、v1.5.1→v1.6.0 更新/便携升级（保留 data/令牌、清理旧 `app.py`）、v1.4.0→v1.6.0 更新、全新装/卸载、便携、启动器优先 `app.pyc`、`/api/changelog`、1.6.0 更新日志内联/新文案源码检查、天气 `forecast`、导出 `all`/`history`、`classic_sidebar_hidden`、`YYYY/MM/DD` 文本域等；输出 `WINE_SMOKE: PASS=N FAIL=0` |
| `build_tutorial.py` | 由 `docs/tutorials/three-party-view/三方共阅配置图片教程.md` 生成 HTML（`--pdf` 再生成 PDF/长图；v1.6.0 新配色） |
| `capture_screenshots.py` + `ui_gates.py` | 用真实服务 + Chromium 重拍 `docs/screenshots/` 与教程分步图，并执行 v1.6.0 UI 门禁（字号/最小字号、无旧米色/渐变/eyebrow/闪星/胶带、白卡与深绿锚点、弹窗单层、键盘/hover、更新日志内联 ≤2 版+展开更早+技术折叠、620 tabs 不截断、H5/上传/导出新视觉、无横向溢出）；输出 `.tmp-build/capture-v160.json` 与 `CAPTURE_OK` |
| `render_quickstart.py` | 由 `docs/quick-start.html` 生成 `docs/班级作业板-教师快速上手.pdf`（8 页） |
| `cf-readonly.py` / `cf-h5-render-verify.py` | 生产只读快照 + H5/CSS/JS/API 验证；Playwright 真实生产数据 390/1280 渲染验证（不打印真实班名/标题/令牌） |
| `cf-deploy-h5.py` / `cf-rollback-h5.py` / `cf_common.py` | 记录部署前 deployment、经 `--confirm` 批准后部署 H5+functions（不写 KV）、自动只读验证/失败回滚；官方 Pages rollback API 回滚并验证旧 H5 |
| `fill-dist-v160.py` | 用草稿 + 实测日志/JSON 生成 `dist/发布说明-v1.6.0.md` 与 `dist/交付说明.md` |
| `measure-data-volume.py` | 用生产 `build_snapshot` + 增量 diff 实测全量/增量请求体字节（→ `.tmp-build/data-volume.json`；v1.5.0 起协议未改） |

**Wine + 中文工作区路径的两个环境注意点（DSH 沙箱）**：

- `wineserver` 需要 `/run/user/1000/wine`，但沙箱把 `/run/user/1000` 设为只读。解决：用 `unshare -r -m` 新建 user+mount namespace，在其中 `mount -t tmpfs tmpfs /run/user/1000`，再设置 `XDG_RUNTIME_DIR=/run/user/1000`；`XAUTHORITY` 可复制到工作区一份。`unshare -r -m` 本身可用，无需 root。
- 工作区路径含中文（`文档`），`makensis.exe` 与默认 `Z:` 路径会乱码导致 `File` 找不到。解决：在同一个 userns 里 `mount --bind "$ROOT" /run/user/1000/chb`，用 ASCII 路径 `Z:\run\user\1000\chb\...` 传入 `-DPAYLOAD` / `-DOUTDIR` / `-DICON` / `-DSTOP_SCRIPT` 与脚本路径。
- **禁用 `winemenubuilder`，避免污染宿主机应用菜单**（2027-01-02 实测问题）：Wine 的 `winemenubuilder` 会把测试安装创建的 Windows 开始菜单快捷方式导出为宿主 `~/.local/share/applications/wine/Programs/班级作业板/` 下的 `.desktop`，并在 GNOME 应用列表里生成 4 个重复的“班级作业板/大屏模式/教师快速上手/卸载 班级作业板”条目与图标。解决：所有 Wine/NSIS 调用（`with-wine.sh`、`build-payload.sh`、`nsis-compile.sh`、`run-wine-smoke-v160.sh`、`wine-smoke-inner.sh`）统一 `export WINEDLLOVERRIDES="winemenubuilder.exe=d"`（保留 `mscoree,mshtml=`）；冒烟脚本收尾**只清理** `~/.local/share/applications/wine/Programs/班级作业板` 及其 `.desktop` 的 `Icon=` 对应图标（`~/.local/share/icons/hicolor/*/apps/<icon>.*`），再运行 `update-desktop-database`/`gtk-update-icon-cache`（如可用），**不删除其他 Wine 应用**（CAROTMAS / Akko Hub / 天学网 等）；若曾中断，先 `pgrep -af 'wineserver|pythonw|makensis|wine64'` 确认无残留进程再重跑。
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

**`File /r` 通配符兼容性（1.3.0 修正，1.4.0/1.5.0/1.5.1 沿用）**：`full.nsi` / `update.nsi` 原来写 `File /r "${PAYLOAD}/*.*"`；在 Wine 的官方 `makensis.exe` 下会报 `File: ".../payload/*.*" -> no files found`，而原生 Linux `makensis` 可接受反斜杠。1.3.0 改为 `File /r "${PAYLOAD}\*.*"` 后，**官方 3.13（Wine）与原生 3.11 均可编译**；在真实 Windows 上也是标准写法。

> 备注：Linux 下用 Wine 运行 `makensis.exe` 时，脚本需 UTF-8 BOM（当前 `full.nsi` / `update.nsi` 已带 BOM）；不要设置 `SetCompressorDictSize 64`（Wine 下会报 `deflateInit() failed [-2]`），`SetCompressor /SOLID lzma` 即可。

> **BOM 易失提醒**：部分补丁/编辑器工具（包括某些 `apply_patch` 流程）会悄悄移除文件开头的 UTF-8 BOM，官方 `makensis.exe` 会报 `Bad text encoding: ...full.nsi:5`。修改 `.nsi` 后请确认文件前 3 字节为 `EF BB BF`（例如 `head -c 3 scripts/installer/full.nsi | od -An -tx1`），再编译。

## 旧 `app.py` 清理、启动器唤起与诊断日志（v1.5.0/v1.5.1 重点）

### v1.5.0：旧 app.py 遮蔽 + 前台权限 + 标题匹配（历史）

用户反馈：大屏模式中点击快捷方式/`班级作业板.exe` 没反应，只有直接点 `app.pyc` 才正常。根因与修复：

1. **旧 `app.py` 遮蔽**：旧版启动器/批处理优先运行 `app.py`；若安装/便携目录遗留旧 `app.py`（手动复制源码、旧包遗留、解压覆盖等），就会一直跑旧代码。
   - 启动器 `main.go`：存在 `app.pyc` 就优先运行，否则才回退 `app.py`。
   - `启动班级作业板.bat`、`homework_board/autostart.py::_app_entry`：同样 `app.pyc` 优先。
   - `full.nsi` / `update.nsi`：`RemoveProgramFiles` 中 `SetFileAttributes "$INSTDIR\app.py" NORMAL` + `Delete "$INSTDIR\app.py"`；`File /r` 之后再执行 `EnsureNoLegacyAppSource`（同样先清只读属性再删除）。
   - `portable-update.bat`：复制前 `attrib -r -h -s` + `del /f /q`；复制后再次删除；仍存在则 `goto :legacy_app_failed` 明确报错。
   - 自行解压覆盖旧目录（未运行升级脚本）的用户：文档已提示手动删除 `app.py`；即使不删，v1.5.0 启动器也会优先 `app.pyc`。
2. **前台权限**：启动器由用户点击启动，拉起 `pythonw.exe` 后立即退出；未授予前台权限时，第二次启动的 `SetForegroundWindow` 会被 Windows 前台锁拒绝。`main.go` 在 `cmd.Start()` 前调用 `user32!AllowSetForegroundWindow(ASFW_ANY)`（失败无害）。
3. **单实例唤起**：旧实现 `FindWindowW(None, "班级作业板")` 精确匹配，但页面标题为 `<班级名> · 班级作业板`，大屏窗口永远找不到。v1.5.0 改为 `winwindow.activate_app_window()`：`EnumWindows` 枚举 + 标题后缀匹配（`· 班级作业板` / `·班级作业板`，兼容空格与中间点）、进程名/窗口类评分、最小化/隐藏/最大化/全屏恢复、`AllowSetForegroundWindow`/`BringWindowToTop`/`AttachThreadInput`/置顶 Z 序回退；保留 `FindWindowW` 精确标题回退并在失前台时走完整激活；4 秒后仍找不到才回退浏览器。
4. **开始菜单快捷方式**：v1.5.0 改为 `大屏模式.lnk`（指向 `大屏模式.bat`，旧 `普通窗口模式.bat` 保留兼容）；安装/更新时删除旧 `普通窗口模式.lnk`。

### v1.5.1：Go 启动器直接唤起已有窗口 + 诊断日志 + bat 优先 exe

用户 v1.5.0 实机仍反馈“窗口模式时通过快捷方式仍然无法正常打开”。v1.5.1 根因判断与修复：

1. **前台权限在启动器而非子进程**：点击快捷方式时 `班级作业板.exe` 是前台进程；它拉起 `pythonw.exe` 后立即退出，子进程仍可能被 Windows 前台锁拒绝；已有窗口被遮挡/最小化或标题不完全匹配时用户看到“没打开”。
2. **Go 启动器先唤起**：`main.go` 在启动 Python 前用 `EnumWindows` 枚举顶层窗口，按标题（`班级作业板` 或以 `· 班级作业板`/`·班级作业板` 结尾，trim，兼容空格/中点/全角括号）+ 进程名（`pythonw.exe`/`python.exe`）+ WinForms 类评分匹配，空标题/改名窗口以 python(w)+WinForms 类低优先级兜底；找到后 `ShowWindow(SW_RESTORE/SW_SHOW)` → `AllowSetForegroundWindow(ASFW_ANY)` → `BringWindowToTop` → `SetForegroundWindow`，失败回退 `AttachThreadInput` + `SetWindowPos(HWND_TOPMOST→HWND_NOTOPMOST)` 提层；成功即退出 0、**不再 spawn**；找不到才按原逻辑启动 `app.pyc`（仍先授予前台权限、转发 `--classic` 等参数）。
3. **诊断日志**：`%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log`（写入失败静默；>512KB 轮转 `launcher.log.1`），记录时间、参数、cwd、候选/命中窗口 HWND/标题/进程/类、动作与结果、spawn 结果；app 侧 `_activate_existing_window()`/`winwindow.activate_window()` 保留并增强置前/成功判定，把激活/回退诊断行追加到同一日志。
4. **bat 优先 exe 与快捷方式**：`启动班级作业板.bat` 同目录有 `班级作业板.exe` 时 `start "" "%~dp0班级作业板.exe" %*`，否则回退 pythonw；`大屏模式.bat`/`普通窗口模式.bat` 仍向主 bat 传 `--classic`；`创建桌面快捷方式.bat`/`scripts/create_shortcut.ps1` 指向 `班级作业板.exe`；开始菜单“大屏模式.lnk”直接指向 `$INSTDIR\班级作业板.exe` 并带参数 `--classic`（少 cmd 一跳；`大屏模式.bat` 保留兼容）。
5. **按目标模式切换（补充）**：已有窗口时，无参数/同模式只唤起；显式 `--classic`/`--desktop` 且当前模式不同，启动器先 `PostMessage(WM_CLOSE)` 优雅关闭旧窗口（不强杀）、轮询最多 6s 等窗口与旧进程退出，再按目标模式重启（`app.pyc --classic`/`--desktop`，其余参数转发）；超时/PostMessage 失败降级为唤起旧窗口并记 `mode-switch timeout ... action="degrade-raise"`；对话框 `#32770`、无边框最大化/全屏、仅 caption/thick 之一、frameless 宽带无 toolwindow、几何读取失败等“不确定”只唤起不切换。日志：`mode-check`、`mode-switch skipped`/`action=close-and-restart`、`close-existing`、`closed`、`spawn/spawned reason="mode-switch"`、`result mode-switch-restarted` / `mode-switch-timeout-raised-existing`。

Wine 冒烟场景（见 `wine-smoke-inner.sh`）：

- 更新包/Setup/便携升级**前**放置旧 `app.py`（含只读测试），**后**断言 `app.py` 不存在、`app.pyc` 存在；
- 启动器/Wine 启动“旧 `app.py` + 新 `app.pyc`”与“仅 `app.pyc`”两种目录，确认运行 `app.pyc` 且参数/端口/数据目录正确传递；
- **已有实例 + launcher 二次启动**：Wine 中用 `winhelper.exe`（正常 caption+thickframe 窗口模拟大屏，可最小化/隐藏/被遮挡；`--frameless --toolwindow` 模拟便签）作为 `runtime\pythonw.exe`，再运行 `班级作业板.exe`/bat，断言 launcher 直接唤起或按模式切换并退出 0、**无第二个 pythonw/app 进程**、`launcher.log` 生成且含 `mode-check`/`mode-switch`/`close-existing`/`closed`/`result`；
- **bat 走 exe**：`启动班级作业板.bat` 在存在 exe 时调用 exe（日志/唤起路径）；`大屏模式.bat`/“大屏模式”快捷方式转发 `--classic`：已有大屏窗口只唤起，已有便签窗口则关闭旧窗口后重启大屏；`--desktop` 反向切换；无 exe 时主 bat 回退 pythonw；
- **模式切换与降级**：同模式/无参数只唤起不 spawn；便签+`--classic`→关闭旧窗口+spawn `--classic`；大屏+`--desktop`→关闭旧窗口+spawn `--desktop`；对话框/无边框最大化→只唤起；`--ignore-close` 超时→降级唤起不 spawn（`mode-switch timeout`）；
- 真实 Win32 前台锁/置前细节仍由 `tests/test_window_activation_center.py` 等 mock 单测覆盖（Wine 无法完全模拟 Windows 前台锁）。

## 安装路径自动补全（仅 `full.nsi`）

完整安装包的目录页（`MUI_PAGE_DIRECTORY`）通过 `MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave` → `NormalizeInstallDir` 自动补全软件文件夹：

- 若所选路径末尾不是 `\ClassHomeworkBoard` 或 `\班级作业板`，追加 `\ClassHomeworkBoard`：`C:\Program Files` → `C:\Program Files\ClassHomeworkBoard`；`C:\Program Files\`、`C:/Program Files/` 同样处理。
- 已包含 `\ClassHomeworkBoard` / `\班级作业板`（ASCII 不区分大小写）不重复追加。
- 盘符/根目录/UNC 边界：`C:`、`C:\`、`D:`、`D:\` → `C:\ClassHomeworkBoard` / `D:\ClassHomeworkBoard`；`\\server\share\` → `\\server\share\ClassHomeworkBoard`。
- 说明：NSIS 在进入目录页回调前会去掉 `$INSTDIR` 中的 `/`（如 `C:/Program Files` 可能先变成 `C:Program Files`）；`NormalizeInstallDir` 会把盘符后缺少的 `\` 补回，但包含多段 `/` 的手输路径无法完全还原。推荐用目录页“浏览”按钮选择。
- 路径中只有部分匹配（如 `C:\ClassHomeworkBoard2`、`C:\MyClassHomeworkBoard`）会按规则追加。
- 若用户没有改目录页中的初始值（默认目录或注册表里的旧安装目录），`DirectoryLeave` 保留原值不动，避免升级时把旧 `data\` 挪到新路径。
- 更新包 `update.nsi` 不涉及目录页，始终使用注册表里的现有安装目录。
- 注意：安装器当前是 `RequestExecutionLevel user`；安装到 `C:\Program Files` 等目录需用户以管理员身份启动安装包（安装器不会自动提权）。

## 自动化构建与发布步骤（v1.6.0）

0. **代码冻结**：`pytest` 全量通过、Cloudflare/Node 测试通过、`scripts/browser_smoke.py` 输出 `BROWSER_SMOKE_OK`、UI 门禁（`capture_screenshots.py`）通过；负责人提交并打 tag `v1.6.0`（发布 agent 不自行 commit/push/tag）。
1. **更新版本/文档**：`homework_board/constants.py`（`VERSION=1.6.0`）、`scripts/launcher/app.rc`（1.6.0 / 1.6.0.0）、`app.manifest`（1.6.0.0）、`main.go`（仅 `launcherVersion=1.6.0`，逻辑同 v1.5.1）、`full.nsi`/`update.nsi`（APP_VERSION/VIProductVersion/1.6.0 欢迎文案/快捷方式）、`portable-update.bat`/`portable-update-readme.txt`、README/CHANGELOG/教师使用说明/开发说明/quick-start/教程/`docs/UI设计规范.md`/cloudflare-parent/README/launcher README；更新 `.tmp-build/tools/`（v1.5.1 版在 `tools-backup-v1.5.1/`）。
2. **重建启动器**：`GO_BIN=.tmp-build/tools/go1.23.6/bin/go WINDRES=.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres scripts/launcher/build_windows.sh`；确认 `班级作业板.exe` 与 `rsrc_windows_amd64.syso` 均为 1.6.0、含 `PerMonitorV2`、`version="1.6.0.0"`、`AllowSetForegroundWindow`、Go 侧窗口枚举/日志字符串与 `app.pyc`；无 1.5.1/1.5.0/1.4.0 残留；`main.go` 逻辑与 v1.5.1 一致。
3. **重拍截图/导出图/教程图与 PDF**（代码冻结后）：`PLAYWRIGHT_BROWSERS_PATH="$PWD/.browsers" .tmp-build/venv/bin/python .tmp-build/tools/capture_screenshots.py`（全套截图 + 教程分步图 + 导出图 + UI 门禁 → `.tmp-build/capture-v160.json`，应 `CAPTURE_OK`）；`build_tutorial.py --pdf` 生成教程 HTML/PDF/长图；`render_quickstart.py` 重建 `docs/班级作业板-教师快速上手.pdf`（8 页）；确认 README/CHANGELOG/docs/cloudflare-parent/README 版本与口径一致。
4. **重新编译 `.pyc`**（必须用当前源码，不复用旧 payload / 旧 dist）：`build-payload.sh` 用 Windows 运行时 Python 3.12（Wine）编译 `app.pyc` → `homework_board/*.pyc`（含 `almanac.pyc`、`parent_sync.pyc`、`winwindow.pyc`、`exporter.pyc`），装配 `.tmp-build/release-payload` 并校验 1.6.0 启动器、无 `.py`/无 `data`/无敏感路径、必需文件（`docs/UI设计规范.md`、新截图/PDF 等）。
5. **准备 `.tmp-build/release-payload/`**（清单见文末“1.6.0 无源码 payload 清单”）：只从当前源码/资源复制；**不复制 `data/`、`.py`、`tests/`、`.git/`、`cloudflare-parent/`、`.tmp-cf-tools/`、`.dev.vars`、`parent-sync.json`、`dist/`**。
6. **编译安装器**（官方 NSIS 3.13 + Wine，`nsis-compile.sh full` / `nsis-compile.sh update`），输出到 `dist/`：
   - `班级作业板-Setup-v1.6.0-win64.exe`
   - `班级作业板-更新包-v1.6.0-win64.exe`
7. **打包无源码便携 zip / 便携升级包 / 源码 zip / bundle / ASCII 副本**：`make-release.sh`（需 tag `v1.6.0` 已存在）；随后 `finalize-release.sh` 生成 `SHA256SUMS.txt` 与 `SHA256SUMS-GitHub.txt`（先把 v1.5.1 的清单归档为 `SHA256SUMS-v1.5.1.txt`）。
8. **发布文档**：草稿 `.tmp-build/drafts/v160-{release-notes,delivery-guide}.md` → `fill-dist-v160.py` 生成 `dist/发布说明-v1.6.0.md`、`dist/交付说明.md`（ASCII 副本 `RELEASE-NOTES-v1.6.0-zh.md`、`Delivery-Guide-zh.md`，字节一致）；v1.5.1/v1.5.0 的发布说明与交付说明保留。
9. **Cloudflare H5 部署（需负责人明确批准；不写 KV、不清空快照）**：
   - 只读预检：`.tmp-build/venv/bin/python .tmp-build/tools/cf-deploy-h5.py --dry-run`（记录当前生产 deployment，1.6.0 部署前为 `7fcb3174-dcbe-447a-a691-f5dc00656292`；本地静态检查新 token/旧标记/禁词=0/landing）；生产快照只读（`wrangler kv key get`）。
   - 部署：负责人批准后 `cf-deploy-h5.py --confirm "<批准说明>"`；部署 `public/parent.html|css|js` 与 `functions/index.js`（landing 展示层）；**不执行任何 `wrangler kv` 写入/删除、不运行写 E2E、不 `DELETE /api/push`**；脚本记录新 deployment ID 到 `.tmp-build/cf-deployment-v160.json`。
   - 部署后只读验证：`cf-readonly.py`（`CF_READONLY_OK`：`/` 302→`/p/<token>` 200、新 CSS/HTML/JS 标记生效、旧标记=0、禁词=0、品牌/字标、API 与 KV 一致、无令牌泄露）+ `cf-h5-render-verify.py`（`CF_H5_RENDER_OK`：真实生产数据 390/1280 渲染，新色/白卡/真实未截止卡数与标题/同步文字/footer facts/只读/无溢出/无令牌入 DOM）；任一失败自动回滚。
   - 回滚：`cf-rollback-h5.py --before`（目标 `7fcb3174-…`；Pages 官方 rollback API）或 Dashboard 回滚；记录写入交付说明。
10. **校验**：`verify-release.py`（`VERIFY_RELEASE_OK`）、`secret-scan.py`（`SECRET_SCAN_OK`）、`wine-smoke-inner.sh`（`WINE_SMOKE: PASS=N FAIL=0`）、`capture-v160.json`（`CAPTURE_OK`）、PE manifest/版本资源、payload 无 `.py`/无 `data`/无密钥、源码包敏感文件检查、`browser_smoke.py`、截图/教程/PDF 检查、`sha256sum -c`。

两个安装脚本都不会复制、修改或删除 `data`；更新包还会尝试先关闭正在运行的旧程序，并清理旧版源码（含 `app.py`）以启用 `app.pyc`。安装/卸载会自动保留 `data`；v1.3.0 及以后升级时 `data/settings.json` 中的三方共阅（原“家长页”）配置与令牌随之保留。

便携升级包 = `portable-update.bat`（包内重命名为 `升级到1.6.0.bat`）+ `portable-update-readme.txt`（重命名为 `升级说明.txt`）+ `payload`（程序文件，不含 data）。

### 升级与兼容

- **v1.5.1 → v1.6.0**：数据库结构不变（`user_version = 3`）；作业、附件、设置、历史、三方共阅地址/令牌/开关、`export_dir`、`parent_sync_hourly_full`、`classic_sidebar_hidden` 全部保留；`note_height_tier` 保留读写兼容但不再生效；旧 `app.py` 被清理；启动器逻辑同 v1.5.1（仅版本号 1.6.0）；**Cloudflare H5 已随 v1.6.0 更新部署**（仅静态资源与 landing 展示层，不写 KV/不清空快照），无需重新配置。
- **v1.5.0 → v1.6.0**：同上；数据库结构不变、令牌与导出路径保留；`note_height_tier` 保留但不再生效。
- **v1.5.0 → v1.5.1（历史）**：数据库结构不变（`user_version = 3`）；作业、附件、设置、历史、三方共阅地址/令牌/开关、`export_dir`、`parent_sync_hourly_full`、`classic_sidebar_hidden` 全部保留；`note_height_tier` 保留但不再生效；旧 `app.py` 被清理；开始菜单快捷方式“普通窗口模式”更新为“大屏模式”；启动器更新为 1.5.1（Go 内唤起已有窗口 + `launcher.log`）。
- **v1.4.0 → v1.5.1**：数据库结构不变（`user_version = 3`）；作业、附件、设置、历史全部保留；`data/settings.json` 中三方共阅地址/令牌/开关、`export_dir`、`parent_sync_hourly_full` 保留；新增 `classic_sidebar_hidden`（默认 `false`）自动补默认；`note_height_tier` 保留但不再生效；旧 `app.py` 被清理；开始菜单快捷方式“普通窗口模式”更新为“大屏模式”。
- **v1.3.0 / v1.2.0 / v1.1.0 / v1.0.0 → v1.5.1**：数据库仍自动迁移/补齐到 `user_version = 3`；作业、附件、设置、历史全部保留；“家长页”配置自动沿用到“三方共阅”；旧 `parent-sync.json` 只导入 URL 与令牌、不自动启用。旧版独立同步任务需卸载（`卸载同步任务.bat` 会清理 `班级作业板-作业查看页同步` 与历史 `班级作业板-家长页同步`）。
- **旧版“家长页”配置迁移（1.3.0 起）**：若升级前的程序目录或 `data` 目录存在旧版独立同步脚本的 `parent-sync.json`，启动时只导入其中的 URL 与令牌（不自动启用同步，不写回旧文件）；用户仍需在“设置 → 三方共阅”打开开关或点“保存并同步”。该文件不进入 payload、安装包或源码包；升级后建议移出程序目录并在确认设置已保存后删除，避免多留一份明文令牌。
- **Cloudflare 兼容**：v1.6.0 仅更新 H5 静态资源（`public/parent.html|css|js`）与 `functions/index.js` landing 展示页；`push.js` 增量协议、KV 结构与 v1.4.0 完全兼容，不写 KV/不清空快照；旧 `sync_parent.py` 仍仅全量、可继续用，但建议迁移到内置同步。

## 敏感信息与脱敏红线（发布前必查）

以下内容**绝不能**进入 payload、安装包、便携包、便携升级包、源码 zip/bundle、`dist/` 文档、截图、日志或 GitHub Release：

- `cloudflare-parent/.dev.vars`（含真实 `CLASS_TOKEN` / `PUSH_TOKEN` / `ROOT_REDIRECT`）
- `.tmp-cf-tools/`（含 `school-sync-kit/`、`parent-sync.json`、部署脚本、Cloudflare API Token、OAuth、账号邮箱、令牌卡等本地部署配置）
- `dist/家长页同步/`、`dist/家长页同步配置包.zip` 等历史配置包（已移到 `.tmp-cf-tools/school-sync-kit/`）
- 任何 `parent-sync.json`、`data/settings.json`、`data/`、`data/logs/`
- Cloudflare 账号邮箱、OAuth 配置、API Token、真实令牌、Pages 项目内部敏感配置（公开文档只写流程，不写这些；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识，KV 命名空间 ID 不是密钥/凭证，可随公开源码保留）
- 真实 `PUSH_TOKEN` / `CLASS_TOKEN` 值（包括在截图、教程、命令历史、文档示例里）
- 真实班级令牌链接 `/p/<CLASS_TOKEN>`（H5 截图/预览必须使用示例或本地 mock 数据，不得出现生产令牌链接）

发布前扫描：直接运行 `.tmp-build/tools/secret-scan.py`（从 `.dev.vars`、`.tmp-cf-tools` 私有配置收集值，扫描 payload、dist 文本/安装器/zip、源码 zip、文档/截图/教程 PDF，**只输出文件名与计数，不打印值**）；应输出 `SECRET_SCAN_OK`。若命中的是旧 v1.3.0/v1.4.0 资产或本地测试目录，先确认是否需要保留；任何真实密钥命中都必须先移出公开产物再继续。

## 发布前校验清单（v1.6.0）

1. **启动器**：`班级作业板.exe` 版本资源 `1.6.0`、manifest `PerMonitorV2` + Win10 supportedOS + `version="1.6.0.0"`、含 `AllowSetForegroundWindow`、Go 侧窗口枚举/唤起、模式切换（`mode-check`/`mode-switch`/`close-existing`/`--desktop`）与 `launcher.log` 字符串；`rsrc_windows_amd64.syso` 为本次重建；`app.rc`/`app.manifest` 为 1.6.0；无 1.5.1/1.5.0/1.4.0 残留版本资源；`main.go` 仅 `launcherVersion` 变化。
2. **安装器 / 更新包**：PE manifest 含 `PerMonitorV2` + Win10 supportedOS；文件版本 `1.6.0`（无旧版残留）；`7z l` 可见 payload 与 `stop_running_app.ps1`，不含 `.py`/`data`/敏感文件；含 `大屏模式.bat`；欢迎文案含 1.6.0 UI 改版、更新日志内联、历史导出与启动器日志；`full.nsi`/`update.nsi` 前 3 字节为 `EF BB BF`。
3. **payload**：
   ```bash
   find .tmp-build/release-payload -name '*.py' -not -path '*/runtime/*'          # 应为空
   find .tmp-build/release-payload -name '*.py' -path '*/runtime/*' | wc -l       # 应为 0
   ls .tmp-build/release-payload/homework_board/ | grep -E 'parent_sync.pyc|almanac.pyc|winwindow.pyc|exporter.pyc'
   ls .tmp-build/release-payload/大屏模式.bat .tmp-build/release-payload/普通窗口模式.bat
   ls .tmp-build/release-payload/docs/UI设计规范.md
   ls .tmp-build/release-payload/docs/screenshots/ | grep -E 'classic-1280|classic-1920|desktop-plain|desktop-edit|settings-about-changelog-more'
   ls .tmp-build/release-payload/docs/tutorials/three-party-view/
   find .tmp-build/release-payload -maxdepth 4 \( -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent' \)  # 应为空
   ```
4. **UI 门禁**（`capture_screenshots.py` + `ui_gates.py` → `.tmp-build/capture-v160.json`）：`CAPTURE_OK`、`failed=0`；覆盖无旧米色/金/渐变/光晕/网格/胶带/闪星/eyebrow/入场动画、白卡 + 深绿锚点、字号 ≤6 档且最小 ≥12px、弹窗单层（更新日志内联/设置→QR）、历史导出主按钮+关闭 ghost、卡片 Tab/Enter/`:focus-visible`/hover、620 设置 tabs 不截断、更新日志默认 ≤2 版+展开更早+技术折叠且默认可见文本无开发术语、H5/上传/导出新视觉、无横向溢出。
5. **Wine 冒烟**（隔离前缀，不动 `~/.wine`；`wine-smoke-inner.sh` 在 `xvfb-run -a` 下）：
   - v1.5.1 安装 → 配置 → v1.6.0 更新：data/令牌保留；版本 1.6.0；旧 `app.py` 清理；`classic_sidebar_hidden` 默认/保存；`/api/changelog`；1.6.0 更新日志内联与新视觉文案源码；天气 `forecast`；导出 `all`/`history` 新调色板；`/api/almanac`；`/desktop`、`/upload`、`/license`；
   - **已有实例 + launcher 二次启动**：常驻实例在运行 → 再次运行 `班级作业板.exe` → 直接唤起/提交激活并退出 0、无第二个 pythonw/app 进程；`%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log` 生成且含窗口匹配/动作/结果；`大屏模式.bat` 的 `--classic` 参数转发；
   - **bat 优先 exe**：`启动班级作业板.bat` 在存在 exe 时走 exe（launcher.log 可证），否则回退 pythonw；
   - 全新 v1.6.0 Setup 安装（预置旧 `app.py` → 断言被清理）+ 卸载保留 data；
   - 便携 v1.6.0 zip + `--no-window`；便携升级 v1.5.1→v1.6.0（预置旧 `app.py` → 清理；data/令牌保留）；便携升级 v1.5.0/更早→v1.6.0（data 保留）；
   - 启动器/Wine 启动“旧 `app.py` + 新 `app.pyc`”与“仅 `app.pyc`”两种目录，确认运行 `app.pyc` 且参数正确传递；
   - 安装后开始菜单含 `大屏模式.lnk`、无 `普通窗口模式.lnk`（Wine 路径检查）。
6. **导出/天气/API/启动器回归**：`tests/test_export_image.py`（22 项，v1.6 新配色/单计数/无“附件 0”/历史无逐行已截止）、`test_weather.py`、`test_changelog_api.py`、`test_api.py`、`test_parent_sync.py`、`test_window_activation_center.py` 与全量 `pytest`（720+）；Cloudflare 目录测试 14 项 + Node 增量协议 17 项。
7. **脱敏扫描**：`secret-scan.py` → `SECRET_SCAN_OK`（含 PDF/截图/源码/安装器/便携包/源码包/旧版资产分离检查）。
8. **`verify-release.py`**：`VERIFY_RELEASE_OK`（UI 源码门禁/PE/启动器/payload/安装器/便携/源码包/bundle/ASCII/SHA/文档/H5 部署与只读+渲染验证/新截图/旧资产保留）。
9. **Cloudflare**：部署记录（`.tmp-build/cf-deployment-v160.json`：before `7fcb3174…`、after 新 ID、`verify_ok:true`、`rolled_back:false`、无 KV 写入）+ `cf-readonly.py`（`CF_READONLY_OK`）+ `cf-h5-render-verify.py`（`CF_H5_RENDER_OK`）；交付说明记录部署 ID、只读快照、回滚命令与结果；不写 KV、不清空快照。
10. **SHA256**：`SHA256SUMS.txt` / `SHA256SUMS-GitHub.txt` 与 ASCII 副本逐项一致；旧版 `SHA256SUMS-v1.2.0/1.3.0/1.4.0/1.5.0/1.5.1.txt` 保留。

## 1.6.0 无源码 payload 清单

安装器和便携无源码 zip 使用同一套 payload（不含 `.py`、`tests/`、开发脚本、`cloudflare-parent/` 与 `data/`）：

```text
（payload 根目录 = 安装目录/便携“班级作业板/”）
├─ 班级作业板.exe                  # 1.6.0 启动器（PerMonitorV2 manifest、版本 1.6.0、先唤起已有窗口+launcher.log、app.pyc 优先；逻辑同 v1.5.1）
├─ app.pyc                         # 由 1.6.0 app.py 用 Windows Python 3.12 重新编译
├─ 启动班级作业板.bat（有 exe 优先调用 exe）/ 大屏模式.bat / 普通窗口模式.bat（兼容别名）
├─ 创建桌面快捷方式.bat / 允许手机访问.bat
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
│                                  # UI设计规范.md、screenshots/（v1.6.0 重拍）、tutorials/three-party-view/（教程 PDF/长图/分步图）
├─ licenses/、LICENSE、THIRD_PARTY_NOTICES.md
├─ README.md、CHANGELOG.md         # 1.6.0 版本（保持 1.5.1/1.5.0 历史）
└─ (可选) requirements.txt
```

不放进 payload 的内容：

- `cloudflare-parent/`（Cloudflare Pages 服务端 + 作业查看页 H5 + 同步客户端 + 增量/品牌测试 + 部署说明，仅进源码包/仓库，公开开源）；
- `.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`、`parent-sync.json`、`dist/`、`data/`、`tests/`、`scripts/installer/`、`scripts/launcher/`、`.git/`、`.venv/`、`.browsers/`、`.tmp-*`；
- 任何真实 `PUSH_TOKEN` / `CLASS_TOKEN`、账号邮箱、OAuth / API Token、含令牌的 `parent-sync.json` / 本地同步配置包；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识（KV 命名空间 ID 不是密钥/凭证）。

当前确认：`homework_board/almanac.pyc`（今日天时，纯标准库）、`homework_board/parent_sync.pyc`（三方共阅增量同步服务）、`homework_board/winwindow.pyc`（窗口枚举/置前/居中）必须编译进 payload；`exporter.py`、`tray.py`、`holidays/` 文本、`templates/` 与 `static/`（含 `bd1bwg-wordmark.svg`）全部进 payload；无新增第三方 Python 依赖（图片压缩继续用 Pillow；`urllib` 用于推送；`almanac.py` 仅标准库）。若后续新增第三方包，需同时安装进 `runtime/Lib/site-packages` 并更新 `licenses/` 与 `THIRD_PARTY_NOTICES.md`。

构建后确认：

```bash
PAYLOAD=.tmp-build/release-payload
find "$PAYLOAD" -name '*.py' -not -path '*/runtime/*'   # 应为空
find "$PAYLOAD/runtime" -name '*.py' | wc -l            # 应为 0（强无源码运行时）
ls "$PAYLOAD/homework_board/holidays"                    # 2026.txt 2027.txt README.md
ls "$PAYLOAD/homework_board/" | grep -E 'almanac.pyc|parent_sync.pyc|winwindow.pyc'
ls "$PAYLOAD/大屏模式.bat" "$PAYLOAD/普通窗口模式.bat"
ls "$PAYLOAD/docs/screenshots/" | grep -E 'classic-1280|classic-1920|desktop-plain|desktop-edit|settings-about-changelog|export-history'
ls "$PAYLOAD/docs/tutorials/three-party-view/"
find "$PAYLOAD" \( -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent' \)  # 应为空
```

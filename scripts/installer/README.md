# 安装包构建说明（v1.3.0）

`full.nsi` / `update.nsi` 是 Windows 安装包与更新包的 NSIS 源码（当前版本 **1.3.0**，发布日期 2026-12-27）；`portable-update.bat` / `portable-update-readme.txt` 是便携版升级脚本与说明。它们默认从项目根目录读取 `.tmp-build/release-payload`（无源码运行目录）并输出到 `dist/`。

> **脱敏红线**：`cloudflare-parent/` 的服务端源码只进源码包，不进无源码 payload / 安装包 / 便携包；`cloudflare-parent/.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`（含家长页同步配置包）、`dist/家长页同步*`、`parent-sync.json`、OAuth 配置、任何真实 `PUSH_TOKEN` / `CLASS_TOKEN` / Cloudflare API Token 都绝不能出现在 payload、安装包、Release 资产、文档、截图或日志里。详见“敏感信息与脱敏红线”。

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

## 构建工具链（1.3.0 实测记录）

1.3.0 在本机（Linux + Wine 10）实际使用的工具链，均放在 `.tmp-build/tools/`（已 gitignore，不提交）：

| 工具 | 版本 / 来源 | 位置（本机） | 状态 |
| --- | --- | --- | --- |
| NSIS | 官方 **3.13** zip（`nsis-3.13.zip`，SourceForge） | `.tmp-build/tools/nsis-3.13/nsis-3.13/makensis.exe` | Wine 下可编译 `full.nsi` / `update.nsi`；manifest、版本资源、payload 均正确 |
| NSIS（备用） | Debian `nsis` **3.11-1** + `nsis-common` | `.tmp-build/tools/deb-extract/usr/bin/makensis` | 原生可编译；需把解包的 `nsis-common/usr/share/nsis` 绑到 `/usr/share/nsis`（`makensis` 把路径编译死在二进制里，`NSISDIR` 不生效） |
| windres | `binutils-mingw-w64-x86-64` **2.44**（`apt-get download` + `dpkg-deb -x`，无需 root） | `.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres` | 原生可运行；对同一 `app.rc` 生成的 `.syso` 与仓库已提交版本 SHA256 完全一致 |
| Go | 官方 **1.23.6** linux-amd64 | `.tmp-build/tools/go1.23.6/bin/go` | 重建启动器与仓库已提交 v1.2.0 exe SHA256 完全一致；1.3.0 重建后版本资源为 1.3.0 |
| Wine | 10.0（Debian 包） | `/usr/bin/wine` | 用于编译安装器、安装/更新冒烟、`--no-window` 启动校验 |

**Wine + 中文工作区路径的两个环境注意点（DSH 沙箱）**：

- `wineserver` 需要 `/run/user/1000/wine`，但沙箱把 `/run/user/1000` 设为只读。解决：用 `unshare -r -m` 新建 user+mount namespace，在其中 `mount -t tmpfs tmpfs /run/user/1000`，再设置 `XDG_RUNTIME_DIR=/run/user/1000`；`XAUTHORITY` 可复制到工作区一份。`unshare -r -m` 本身可用，无需 root。
- 工作区路径含中文（`文档`），`makensis.exe` 与默认 `Z:` 路径会乱码导致 `File` 找不到。解决：在同一个 userns 里 `mount --bind "$ROOT" /run/user/1000/chb`，用 ASCII 路径 `Z:\run\user\1000\chb\...` 传入 `-DPAYLOAD` / `-DOUTDIR` / `-DICON` / `-DSTOP_SCRIPT` 与脚本路径。
- 本机辅助脚本（不提交）：`.tmp-build/tools/with-wine.sh`（封装 userns + tmpfs + bind mount，并保留当前目录映射）与 `.tmp-build/tools/nsis-compile.sh`（调用官方 3.13 编译 `full|update`）。官方 3.13 编译命令等价于：

```bash
WROOT='Z:\run\user\1000\chb'   # 指向 bind-mount 后的项目根
"$TOOLS/with-wine.sh" wine "$WROOT/.tmp-build/tools/nsis-3.13/nsis-3.13/makensis.exe" -V2 \
  -DPAYLOAD="$WROOT\\.tmp-build\\release-payload" \
  -DOUTDIR="$WROOT\\dist" \
  -DICON="$WROOT\\assets\\app.ico" \
  -DSTOP_SCRIPT="$WROOT\\scripts\\stop_running_app.ps1" \
  "$WROOT\\scripts\\installer\\full.nsi"
```

**`File /r` 通配符兼容性（1.3.0 修正）**：`full.nsi` / `update.nsi` 原来写 `File /r "${PAYLOAD}/*.*"`；在 Wine 的官方 `makensis.exe` 下会报 `File: ".../payload/*.*" -> no files found`，而原生 Linux `makensis` 可接受反斜杠。1.3.0 改为 `File /r "${PAYLOAD}\*.*"` 后，**官方 3.13（Wine）与原生 3.11 均可编译**；在真实 Windows 上也是标准写法。

> 备注：Linux 下用 Wine 运行 `makensis.exe` 时，脚本需 UTF-8 BOM（当前 `full.nsi` / `update.nsi` 已带 BOM）；不要设置 `SetCompressorDictSize 64`（Wine 下会报 `deflateInit() failed [-2]`），`SetCompressor /SOLID lzma` 即可。

> **BOM 易失提醒**：部分补丁/编辑器工具会悄悄移除文件开头的 UTF-8 BOM，官方 `makensis.exe` 会报 `Bad text encoding: ...full.nsi:5`。修改 `.nsi` 后请确认文件前 3 字节为 `EF BB BF`（例如 `head -c 3 scripts/installer/full.nsi | od -An -tx1`），再编译。

## 安装路径自动补全（仅 `full.nsi`）

完整安装包的目录页（`MUI_PAGE_DIRECTORY`）通过 `MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave` → `NormalizeInstallDir` 自动补全软件文件夹：

- 若所选路径末尾不是 `\ClassHomeworkBoard` 或 `\班级作业板`，追加 `\ClassHomeworkBoard`：`C:\Program Files` → `C:\Program Files\ClassHomeworkBoard`；`C:\Program Files\`、`C:/Program Files/` 同样处理。
- 已包含 `\ClassHomeworkBoard` / `\班级作业板`（ASCII 不区分大小写）不重复追加。
- 盘符/根目录/UNC 边界：`C:`、`C:\`、`D:`、`D:\` → `C:\ClassHomeworkBoard` / `D:\ClassHomeworkBoard`；`\\server\share\` → `\\server\share\ClassHomeworkBoard`。
- 说明：NSIS 在进入目录页回调前会去掉 `$INSTDIR` 中的 `/`（如 `C:/Program Files` 可能先变成 `C:Program Files`）；`NormalizeInstallDir` 会把盘符后缺少的 `\` 补回，但包含多段 `/` 的手输路径无法完全还原。推荐用“浏览”按钮或反斜杠输入。
- 路径中只有部分匹配（如 `C:\ClassHomeworkBoard2`、`C:\MyClassHomeworkBoard`）会按规则追加。
- 若用户没有改目录页中的初始值（默认目录或注册表里的旧安装目录），`DirectoryLeave` 保留原值不动，避免升级时把旧 `data\` 挪到新路径。
- 更新包 `update.nsi` 不涉及目录页，始终使用注册表里的现有安装目录。
- 注意：安装器当前是 `RequestExecutionLevel user`（默认装到 `%LOCALAPPDATA%\Programs\ClassHomeworkBoard`，无需管理员权限）。安装到 `C:\Program Files` 等受保护目录需要以管理员身份运行安装包；页面文案已提示。

测试：提取 `full.nsi` 中的 `DirectoryLeave` / `NormalizeInstallDir` 编译成 NSIS 测试程序，在 Wine 下跑 27 个用例（Program Files、尾斜杠、正斜杠、盘符、根目录、UNC、已含后缀、大小写、中文目录、旧安装目录保持不变等）全部通过。

## 构建步骤（v1.3.0 发布流程）

1. **先确认代码就绪**：`pytest` 全量通过、`scripts/browser_smoke.py` 输出 `BROWSER_SMOKE_OK`；负责人已提交并打 tag `v1.3.0`（我不提交 git；源码 tag/提交哈希写入交付说明与源码 zip 注释）。
2. **重建启动器**：`GO_BIN=.tmp-build/tools/go1.23.6/bin/go WINDRES=.tmp-build/tools/deb-extract/usr/bin/x86_64-w64-mingw32-windres scripts/launcher/build_windows.sh`，确认 `班级作业板.exe` 与 `rsrc_windows_amd64.syso` 均为 1.3.0 且含 `PerMonitorV2`。
3. **重新编译 `.pyc`**（必须用当前源码，不复用旧 payload / 旧 dist）：用 Windows 运行时 `runtime/python.exe -m compileall -b --invalidation-mode unchecked-hash`（Wine 下或真实 Windows；不要用 Linux Python 3.13 编译）。`app.py` → `app.pyc`；`homework_board/*.py` → `homework_board/*.pyc`（**必须包含新的 `parent_sync.pyc`**）。编译时排除 `__pycache__`、`tests` 等。
4. **准备 `.tmp-build/release-payload/班级作业板/`**（清单见文末“1.3.0 无源码 payload 清单”）：只从当前源码/资源复制；**不复制 `data/`、`.py`、`tests/`、`.git/`、`cloudflare-parent/`、`.tmp-cf-tools/`、`.dev.vars`、`parent-sync.json`、`dist/`**。
5. **编译安装器**（官方 NSIS 3.13 + Wine，见上文命令）：依次 `full.nsi`、`update.nsi`，输出到 `dist/`：
   - `班级作业板-Setup-v1.3.0-win64.exe`
   - `班级作业板-更新包-v1.3.0-win64.exe`
6. **打包无源码便携 zip**：`班级作业板/` → `dist/班级作业板-v1.3.0-win64-无源码.zip`（根目录为 `班级作业板/`，不含 `data/`）。
7. **打包便携升级包**：`dist/班级作业板-便携升级包-v1.3.0-win64/` 内含 `payload/`（= 无源码 payload 副本）、`升级到1.3.0.bat`（由 `portable-update.bat` 重命名）、`升级说明.txt`（由 `portable-update-readme.txt` 重命名）；压缩为 `dist/班级作业板-便携升级包-v1.3.0-win64.zip`。
8. **源码 zip / git bundle**：从 v1.3.0 提交导出（包含 `cloudflare-parent/`，排除 `cloudflare-parent/.dev.vars`、`.wrangler`、`node_modules`、`.tmp-*`、`dist/`、`data/`、`runtime/`、`.venv`、`.browsers`、`.tmp-wine-check` 等本地/运行期目录）；zip 注释写入提交哈希；bundle 含 tag `v1.3.0`。源码包中 `cloudflare-parent/README.md` 必须存在且无密钥。
9. **生成发布文档与校验和**：`dist/发布说明-v1.3.0.md`、`dist/交付说明.md`（更新为 v1.3.0）、`dist/SHA256SUMS.txt`；GitHub ASCII 资产副本与 `SHA256SUMS-GitHub.txt`、`Delivery-Guide-zh.md`、`RELEASE-NOTES-v1.3.0-zh.md`（与中文文件字节一致）。
10. **校验**（见“发布前校验清单”）：PE manifest/版本资源、payload 无 `.py`/无 `data`/无密钥、Wine 静默安装/更新/便携启动 `--no-window` `/healthz`、源码包敏感文件检查、全量 key/token 扫描、`browser_smoke.py`。

两个安装脚本都不会复制、修改或删除 `data`；更新包还会尝试先关闭正在运行的旧程序，并清理旧版源码以启用 `app.pyc`。安装/卸载会自动保留 `data`；v1.3.0 及以后升级时 `data/settings.json` 中的家长页配置与令牌随之保留（从 v1.2.0 升级时 data 中还没有内置家长页配置，旧 `parent-sync.json` 另按导入规则处理）。

便携升级包 = `portable-update.bat`（包内重命名为 `升级到1.3.0.bat`）+ `portable-update-readme.txt`（重命名为 `升级说明.txt`）+ `payload`（程序文件，不含 data）。

**旧版家长页配置迁移（1.3.0）**：若升级前的程序目录或 `data` 目录存在旧版独立同步脚本的 `parent-sync.json`，v1.3.0 启动时只导入其中的 URL 与令牌（不自动启用同步，不写回旧文件）；用户仍需在“设置 → 家长页”打开开关或点“保存并同步”。该文件不进入 payload、安装包或源码包；升级后建议移出程序目录并在确认设置已保存后删除，避免多留一份明文令牌。旧版“每 2 分钟同步任务”建议用 `卸载同步任务.bat` 卸载，避免与内置同步重复。

## 敏感信息与脱敏红线（发布前必查）

以下内容**绝不能**进入 payload、安装包、便携包、便携升级包、源码 zip/bundle、`dist/` 文档、截图、日志或 GitHub Release：

- `cloudflare-parent/.dev.vars`（含真实 `CLASS_TOKEN` / `PUSH_TOKEN` / `ROOT_REDIRECT`）
- `.tmp-cf-tools/`（含 `school-sync-kit/`、`parent-sync.json`、部署脚本、Cloudflare API Token、OAuth、账号邮箱等本地部署配置）
- `dist/家长页同步/`、`dist/家长页同步配置包.zip`（已移到 `.tmp-cf-tools/school-sync-kit/`）
- 任何 `parent-sync.json`、`data/settings.json`、`data/`、`data/logs/`
- Cloudflare 账号邮箱、OAuth 配置、API Token、真实令牌、Pages 项目内部敏感配置（公开文档只写流程，不写这些；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识，KV 命名空间 ID 不是密钥/凭证，可随公开源码保留）
- 真实 `PUSH_TOKEN` / `CLASS_TOKEN` 值（包括在截图、命令历史、文档示例里）

发布前扫描（示例；从本地敏感文件读取值做精确比对，**只输出命中文件与行号，不打印值**）：

```bash
# 1) 源码 zip / payload / dist 里不得出现的文件名/目录
unzip -l dist/class-homework-board-v1.3.0-src.zip | grep -E '\.dev\.vars|\.wrangler|node_modules|\.tmp-|parent-sync\.json|dist/|(^|/)data/|(^|/)runtime/|\.venv|\.browsers'
find .tmp-build/release-payload -maxdepth 3 \( -name '*.dev.vars' -o -name 'parent-sync.json' -o -name '*.tmp-*' -o -name 'data' -o -name 'cloudflare-parent' \) -print

# 2) 用 .dev.vars 与本地同步配置里的真实值做精确扫描（不 echo 值）
.venv/bin/python - <<'PY'
from pathlib import Path
import zipfile
secrets = set()
dev_vars = Path('cloudflare-parent/.dev.vars')
if dev_vars.is_file():
    for line in dev_vars.read_text(encoding='utf-8', errors='ignore').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            value = line.split('=', 1)[1].strip().strip('"').strip("'")
            if len(value) >= 8:
                secrets.add(value)
# 可再加入 .tmp-cf-tools 下配置里的 PUSH_TOKEN 值（同样只入集合，不打印）
hits = []
def scan_bytes(name, data):
    for s in secrets:
        if s.encode() in data:
            hits.append(name)
            break
for p in Path('.tmp-build/release-payload').rglob('*'):
    if p.is_file():
        scan_bytes(str(p), p.read_bytes())
for p in Path('dist').rglob('*'):
    if p.is_file() and p.suffix in {'.md', '.txt', '.json', '.html', '.js', '.py', '.bat', '.nsi'}:
        scan_bytes(str(p), p.read_bytes())
with zipfile.ZipFile('dist/class-homework-board-v1.3.0-src.zip') as zf:
    for info in zf.infolist():
        if not info.is_dir():
            scan_bytes('src.zip:' + info.filename, zf.read(info))
print('secret hits:', hits)
PY
```

> 若命中的是 v1.2.0 旧资产或本地测试目录，先确认是否需要保留；任何真实密钥命中都必须先移出公开产物再继续。`dist/` 旧版本资产（v1.2.0）在整理前保留用于对照，但不得把旧资产内容混入 v1.3.0 包。

## 发布前校验清单（v1.3.0）

1. **启动器**：`班级作业板.exe` 版本资源 `1.3.0`、manifest `PerMonitorV2` + Win10 supportedOS + `version="1.3.0.0"`；`rsrc_windows_amd64.syso` 为本次重建。
2. **安装器 / 更新包**：PE manifest 含 `PerMonitorV2` + Win10 supportedOS；文件版本 `1.3.0`；`7z l` 可见 payload 与 `stop_running_app.ps1`，不含 `.py`/`data`/敏感文件。
3. **payload**：
   ```bash
   find .tmp-build/release-payload -name '*.py' -not -path '*/runtime/*'   # 应为空
   find .tmp-build/release-payload -name '*.py' -path '*/runtime/*' | wc -l # 应为 0
   ls .tmp-build/release-payload/班级作业板/homework_board/ | grep parent_sync.pyc
   find .tmp-build/release-payload -maxdepth 4 -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent'  # 应为空
   ```
4. **Wine 冒烟**（使用隔离前缀，不动 `~/.wine`）：静默安装 Setup → 检查程序目录与卸载项；运行 `pythonw.exe app.pyc --no-window --port ... --data-dir ...` 检查 `/healthz` 与 `/api/board`（版本 1.3.0、含家长页设置字段）；更新包保留 `data`（含 `data/settings.json` 与 `parent-sync` 相关字段）；便携包解压启动；卸载保留 `data`。
5. **浏览器冒烟**：`.venv/bin/python scripts/browser_smoke.py` 输出 `BROWSER_SMOKE_OK`（覆盖设置 → 家长页：令牌只写不回显、保存并同步/立即同步/复制链接/打开家长页等；具体断言以 1.3.0 脚本为准）。
6. **源码包**：含 `cloudflare-parent/`（`functions/`、`public/`、`scripts/sync_parent.py`、`windows/`、`README.md`、`tests/`）；不含 `.dev.vars`、`.wrangler`、`node_modules`、`.tmp-*`、`dist/`、`data/`、`runtime/`、`.git/`、`.venv`、`.browsers`；`cloudflare-parent/README.md` 不含真实令牌；`git bundle verify` 通过且含 tag `v1.3.0`。
7. **脱敏扫描**：按上节脚本对 payload、dist 文本、源码 zip、安装器/便携包解包内容做真实 token 精确扫描（0 命中）；检查截图/PDF 中无真实令牌、无 `CLASS_TOKEN` 链接；`dist/家长页同步*` 不存在。
8. **校验和**：`dist/SHA256SUMS.txt` 覆盖 dist 内全部 1.3.0 产物（含 GitHub ASCII 副本）；`sha256sum -c` 全部 OK；GitHub ASCII 副本与中文原件字节一致。
9. **文档一致性**：`docs/`、`dist/发布说明-v1.3.0.md`、`dist/交付说明.md`、`README.md`、`CHANGELOG.md` 的版本/日期/功能/隐私/开源表述一致；快速上手 PDF 由最新 `docs/quick-start.html` 重新生成。

## 1.3.0 无源码 payload 清单

安装器和便携无源码 zip 使用同一套 payload（以 `班级作业板/` 为根，不含 `.py`、`tests/`、开发脚本、`cloudflare-parent/` 与 `data/`）：

```text
班级作业板/
├─ 班级作业板.exe                  # 1.3.0 启动器（含 PerMonitorV2 manifest、版本 1.3.0）
├─ app.pyc                         # 由 1.3.0 app.py 用 Windows Python 3.12 重新编译
├─ 启动班级作业板.bat / 普通窗口模式.bat / 创建桌面快捷方式.bat / 允许手机访问.bat
├─ homework_board/
│  ├─ *.pyc                        # 必须含 autostart bridge config constants db exporter
│  │                               # firewall holidays network paths parent_sync qr server tray
│  │                               # weather winwindow __init__（以当前源码为准）
│  ├─ holidays/                    # 运行期数据：2026.txt、2027.txt（+ README.md）
│  ├─ templates/*.html
│  └─ static/{css,js,img}/*
├─ runtime/                        # Python 3.12.10 + 依赖；无源码 zip 运行时 0 个 .py
├─ assets/                         # app.ico（11 帧）、app-icon.png；托盘图标复用 app.ico
├─ scripts/                        # allow_firewall.ps1、create_shortcut.ps1、stop_running_app.ps1
├─ docs/                           # 教师快速上手 PDF、教师使用说明、开发说明、quick-start、screenshots 等（1.3.0 更新）
├─ licenses/、LICENSE、THIRD_PARTY_NOTICES.md
├─ README.md、CHANGELOG.md         # 1.3.0 版本
└─ (可选) requirements.txt
```

不放进 payload 的内容：

- `cloudflare-parent/`（Cloudflare Pages 服务端 + 家长页 H5 + 同步客户端 + 部署说明，仅进源码包/仓库，公开开源）；
- `.dev.vars`、`.wrangler/`、`node_modules/`、`.tmp-cf-tools/`、`parent-sync.json`、`dist/`、`data/`、`tests/`、`scripts/installer/`、`scripts/launcher/`、`.git/`、`.venv/`、`.browsers/`、`.tmp-*`；
- 任何真实 `PUSH_TOKEN` / `CLASS_TOKEN`、账号邮箱、OAuth / API Token、含令牌的 `parent-sync.json` / 本地同步配置包；`wrangler.toml` 仅保留项目名与非敏感 KV 绑定标识（KV 命名空间 ID 不是密钥/凭证）。

当前确认：`parent_sync.py`（1.3.0 新增的家长页同步服务：快照构建、HTTP 推送、自动/手动同步、状态与脱敏）必须编译进 `homework_board/parent_sync.pyc`；`exporter.py`、`tray.py`、`winwindow.py`、`holidays/` 文本、`templates/` 与 `static/` 全部进 payload；无新增第三方 Python 依赖（使用标准库 `urllib` + Pillow 进行图片压缩）。若后续新增第三方包，需同时安装进 `runtime/Lib/site-packages` 并更新 `licenses/` 与 `THIRD_PARTY_NOTICES.md`。

构建后确认：

```bash
PAYLOAD=.tmp-build/release-payload
find "$PAYLOAD" -name '*.py' -not -path '*/runtime/*'   # 应为空
find "$PAYLOAD/runtime" -name '*.py' | wc -l            # 应为 0（强无源码运行时）
ls "$PAYLOAD/homework_board/holidays"                    # 2026.txt 2027.txt README.md
ls "$PAYLOAD/homework_board/parent_sync.pyc"             # 1.3.0 新增
find "$PAYLOAD" -name 'data' -o -name '*.dev.vars' -o -name 'parent-sync.json' -o -name 'cloudflare-parent'  # 应为空
```

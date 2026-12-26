# 安装包构建说明

`full.nsi` / `update.nsi` 是 Windows 安装包与更新包的 NSIS 源码（当前版本 **1.2.0**）；`portable-update.bat` / `portable-update-readme.txt` 是便携版升级脚本与说明。它们默认从项目根目录读取 `.tmp-build/release-payload`（无源码运行目录）并输出到 `dist/`。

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

要求 **NSIS 3.11 或更新版本**；`ManifestDPIAwareness` 未列在 NSIS 自带 CHM 索引里，但已在 **NSIS 3.11-1** 和 **NSIS 3.13-1** 上实测可编译并正确写入 manifest。更老的 NSIS 可能报 `Invalid command: ManifestDPIAwareness`。

> NSIS 的 `ManifestDPIAware` 只接受 `true`/`false`，`ManifestDPIAwareness` 只接受单个值（写成 `PerMonitorV2, PerMonitor` 会报错）；因此回退到旧系统时使用 `dpiAware=true`（System DPI aware），Windows 10/11 上使用 PerMonitorV2。安装向导在 300% 下仍建议真机目视检查一遍（NSIS 文档提示组件页树控件位图/插件可能不随 DPI 缩放）。
>
> 启动器 `班级作业板.exe` 的 PerMonitorV2 manifest 在 `scripts/launcher/app.manifest`，由 `scripts/launcher/build_windows.sh` 构建；启动器 manifest 不影响子进程 `pythonw.exe`，主界面清晰度由 `app.py` / bridge 的 DPI 处理决定。

构建时校验安装器 manifest：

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

## 构建步骤（Linux + NSIS，或 Windows）

1. 准备不含 `.py` 的发布目录 `.tmp-build/release-payload`（详细清单见文末“1.2.0 无源码 payload 清单”）。可用 Windows 运行时 `python -m compileall -b --invalidation-mode unchecked-hash` 后删除 `.py`。
2. 准备 **NSIS 3.11+**（推荐官方 3.13 zip 里的 `makensis.exe`，在 Windows 或 Wine 下运行；本仓库的 `.nsi` 带 UTF-8 BOM）。也验证过 Debian `nsis` 3.13-1 的原生 `makensis`，但它把 `/usr/share/nsis` 编译死在二进制里，`NSISDIR` 环境变量不生效：要么系统级安装 `nsis`/`nsis-common`，要么在 user namespace 中把解包的 `nsis-common/usr/share/nsis` 绑定到 `/usr/share/nsis` 后再运行。
3. 运行（Linux 原生 `makensis` 示例；官方 Windows 版请把路径换成 Windows 形式）：

```bash
makensis \
  -DPAYLOAD="$PWD/.tmp-build/release-payload" \
  -DOUTDIR="$PWD/dist" \
  -DICON="$PWD/assets/app.ico" \
  -DSTOP_SCRIPT="$PWD/scripts/stop_running_app.ps1" \
  scripts/installer/full.nsi
```

更新包同理替换为 `update.nsi`。若使用官方 NSIS zip / Windows 版 `makensis.exe`，在 Wine 或 Windows 下直接运行即可（`NSISDIR` 可省略，路径用 Windows 形式）：

```bash
wine /path/to/nsis-3.13/makensis.exe \
  -DPAYLOAD="Z:\\path\\to\\release-payload" \
  -DOUTDIR="Z:\\path\\to\\dist" \
  -DICON="Z:\\path\\to\\assets\\app.ico" \
  -DSTOP_SCRIPT="Z:\\path\\to\\scripts\\stop_running_app.ps1" \
  scripts/installer/full.nsi
```

备注：Linux 下用 Wine 运行 `makensis.exe` 时，脚本需 UTF-8 BOM（当前 `full.nsi` / `update.nsi` 已带 BOM）；不要设置 `SetCompressorDictSize 64`（Wine 下会报 `deflateInit() failed [-2]`），`SetCompressor /SOLID lzma` 即可。

两个安装脚本都不会复制、修改或删除 `data`；更新包还会尝试先关闭正在运行的旧程序，并清理旧版源码以启用 `app.pyc`。安装/卸载会自动保留 `data`。

便携升级包 = `portable-update.bat` + `portable-update-readme.txt`（重命名为 升级说明.txt）+ `payload`（程序文件，不含 data）。

## 发布前重建检查（DPI 变更后必做）

1. 先运行 `scripts/launcher/build_windows.sh`（或至少确认 `班级作业板.exe` 与 `rsrc_windows_amd64.syso` 已更新、含 `PerMonitorV2`），并把新的 `班级作业板.exe`、`assets/app.ico` 放进发布用 payload。
2. 用当前 `app.py`、`homework_board/bridge.py` 等源码重新生成 `.pyc`（`python -m compileall -b --invalidation-mode unchecked-hash`），不要复用旧 payload/`dist` 中的旧字节码。
3. 重新构建 `Setup`、更新包、便携无源码 zip、便携升级包；`scripts/installer/full.nsi` / `update.nsi` 本轮的 DPI manifest 改动只影响安装器/卸载器自身，不会把启动器 manifest 传进 `pythonw.exe`（`pythonw.exe` 由 `app.py` 设置 PerMonitorV2）。
4. 用上面的 pefile 片段确认 `dist/*.exe` 的 manifest 含 `PerMonitorV2` + Win10/11 `supportedOS`；在真实 Windows 10 22H2 + 300% 的机器上目视检查安装向导、便签窗口、普通窗口和切换宽度重启后的显示。

WebView2：运行时由系统 Evergreen WebView2 Runtime 提供（应用内已有检测与浏览器降级），`runtime/Lib/site-packages/webview` 已带 pywebview 6.2.1 的 WebView2 SDK；安装包默认不捆绑 WebView2。若离线大屏缺 WebView2 或版本过旧，可另附 Evergreen 离线安装器/引导器；这不是 300% 模糊的首要原因，主界面清晰度取决于 `pythonw.exe` 进程是否处于 PerMonitorV2 以及 WebView2 的实际 DPR。

## 1.2.0 无源码 payload 清单

安装器和便携无源码 zip 使用同一套 payload（以 `班级作业板/` 为根，不含 `.py`、`tests/`、开发脚本与 `data/`）：

```text
班级作业板/
├─ 班级作业板.exe                  # 1.2.0 启动器（含 PerMonitorV2 manifest）
├─ app.pyc                         # 由 1.2.0 app.py 编译
├─ 启动班级作业板.bat / 普通窗口模式.bat / 创建桌面快捷方式.bat / 允许手机访问.bat
├─ homework_board/
│  ├─ *.pyc                        # 必须含 autostart bridge config constants db exporter
│  │                               # firewall holidays network paths qr server tray weather
│  │                               # winwindow __init__（以当前源码为准）
│  ├─ holidays/                    # 运行期数据：2026.txt、2027.txt（+ README.md）
│  ├─ templates/*.html
│  └─ static/{css,js,img}/*
├─ runtime/                        # Python 3.12.10 + 依赖；无源码 zip 运行时 345 个 .pyc、0 个 .py
├─ assets/                         # app.ico（11 帧）、app-icon.png；托盘图标复用 app.ico
├─ scripts/                        # allow_firewall.ps1、create_shortcut.ps1、stop_running_app.ps1
├─ docs/                           # 教师快速上手 PDF、教师使用说明、开发说明、quick-start、screenshots/guide 图等
├─ licenses/、LICENSE、THIRD_PARTY_NOTICES.md
├─ README.md、CHANGELOG.md
└─ (可选) requirements.txt
```

当前确认：`exporter.py`（Pillow 导出图片）、`tray.py`（ctypes `Shell_NotifyIconW` 托盘，无新第三方依赖）、`winwindow.py`（Win32 窗口辅助）、`holidays/2026.txt`、`holidays/2027.txt`、`holidays/README.md` 都必须进 payload；托盘图标复用 `assets/app.ico`。若后续给托盘/导出新增第三方包，需同时安装进 `runtime/Lib/site-packages` 并更新 `licenses/` 与 `THIRD_PARTY_NOTICES.md`。构建后确认：

```bash
find "$PAYLOAD" -name '*.py' -not -path '*/runtime/*'   # 应为空
find "$PAYLOAD/runtime" -name '*.py' | wc -l            # 应为 0（强无源码运行时）
ls "$PAYLOAD/homework_board/holidays"                    # 2026.txt 2027.txt README.md
```

# Windows 启动器（`班级作业板.exe`）

启动器是一个很小的 Go 程序，只负责拉起 `runtime\pythonw.exe app.pyc`（源码树里回退到 `app.py`）并转发参数。

## DPI 与兼容性声明

`app.manifest` 通过 `app.rc` 中的 `1 24 "app.manifest"` 嵌入 exe，内容：

- `dpiAware`: `true/pm`（Windows 8.1 及更早的 Per-Monitor V1 回退）
- `dpiAwareness`: `PerMonitorV2, PerMonitor`（Windows 10 1703+；避免 200%/300% 缩放下 Windows 对启动器做 DWM 位图拉伸）
- `supportedOS`: Windows 10 / 11 的 GUID `{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}`
- Common Controls v6、`longPathAware`
- 版本资源为 `1.4.0`（`app.rc`；随每次发版同步修改）

> 启动器的 manifest 只影响启动器自身（错误消息框、文件属性/兼容性判断）。启动器通过 `CreateProcess` 拉起独立的 `pythonw.exe`，**子进程的 DPI 感知不会被继承**；桌面便签/WebView2 的清晰度由 `pythonw.exe` 进程的 DPI 感知与 `app.py`/`pywebview` 的窗口缩放决定。详见仓库根目录下的交付说明或 bug-hunter 的 DPI 修复。

## 构建

```bash
# 1) 需要 Go >= 1.23；如果改了 app.rc / app.manifest / assets/app.ico，还需要 MinGW windres
#    Debian/Ubuntu 示例：
#    apt-get download binutils-mingw-w64-x86-64 && dpkg-deb -x binutils-mingw-w64-x86-64_*.deb /tmp/mingw
#    export WINDRES=/tmp/mingw/usr/bin/x86_64-w64-mingw32-windres
#    本机 1.4.0 构建使用 Go 1.23.6（go1.23.6.linux-amd64.tar.gz）与 binutils-mingw-w64-x86-64 2.44
#    的 x86_64-w64-mingw32-windres。

# 2) 一条命令重建 .syso + exe（脚本会校验 exe 内是否有 PerMonitorV2）
GO_BIN=/path/to/go WINDRES=/path/to/x86_64-w64-mingw32-windres \
  scripts/launcher/build_windows.sh
```

等价的手工命令：

```bash
x86_64-w64-mingw32-windres --codepage=65001 -O coff -F pe-x86-64 \
  -i scripts/launcher/app.rc -o scripts/launcher/rsrc_windows_amd64.syso
cd scripts/launcher
GO111MODULE=off GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build \
  -trimpath -ldflags '-H=windowsgui -s -w' -o ../../班级作业板.exe .
```

`scripts/build_launcher.sh` 现在直接委托给 `scripts/launcher/build_windows.sh`：找到 windres 时自动重生成 `.syso`，否则沿用已提交的 `.syso`，然后构建并用 `grep` 校验 `PerMonitorV2` manifest。

> 1.3.0 重建校验：用 Go 1.23.6 + windres 2.44 对 v1.2.0 的 `app.rc`/`app.manifest` 重建，生成的 `rsrc_windows_amd64.syso` 与 `班级作业板.exe` 均与仓库已提交版本 SHA256 完全一致。
>
> **1.4.0 重建记录（2026-12-29）**：`app.rc` 的 `FILEVERSION/PRODUCTVERSION` 升为 `1,4,0,0`、`FileVersion`/`ProductVersion` 升为 `1.4.0`；用 Go 1.23.6 + windres 2.44 重新生成 `rsrc_windows_amd64.syso` 与 `班级作业板.exe`（启动器逻辑未改）。文件属性/ProductVersion 为 `1.4.0`，manifest 仍含 `PerMonitorV2` + Win10/11 supportedOS，`version="1.4.0.0"`。实际 SHA256 记录在 `dist/交付说明.md`。若只改版本号，务必重新运行 `build_windows.sh` 同时更新 `.syso` 与 exe；仅替换 exe 会导致文件属性版本与 manifest 不一致。
>
> `app.manifest` 的 `assemblyIdentity version` 由 `app.rc` 的 `VERSIONINFO` 之外独立维护；本次保持与 exe 版本一致（1.4.0.0）。

## 验证 manifest

```bash
.venv/bin/python - <<'PY'
import pefile
pe = pefile.PE('班级作业板.exe')
for e in pe.DIRECTORY_ENTRY_RESOURCE.entries:
    if e.struct.Id == 24:  # RT_MANIFEST
        for e2 in e.directory.entries:
            for e3 in e2.directory.entries:
                print(pe.get_data(e3.data.struct.OffsetToData, e3.data.struct.Size).decode())
PY
```

应看到 `PerMonitorV2`、`dpiAware`、Win10/11 `supportedOS` 以及版本/图标资源。

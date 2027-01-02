# Windows 启动器（`班级作业板.exe`）

启动器是一个很小的 Go 程序（`main.go`，源码仅 Windows 构建），负责：

1. **先直接唤起已经运行的班级作业板窗口**（v1.5.1 新增，修复“大屏模式/窗口模式时点快捷方式仍打不开”）；
2. **带显式 `--classic`/`--desktop` 参数且已有窗口处于另一显示模式时，优雅关闭旧窗口并按目标模式重启**（便签运行中点“大屏模式”快捷方式/`大屏模式.bat` 会真正切到大屏；同模式或无显式参数只唤起）；
3. 找不到已有窗口时，拉起 `runtime\pythonw.exe app.pyc`（没有 `app.pyc` 的源码树回退到 `app.py`）并转发全部参数；
4. 把每一次启动/枚举/唤起/模式切换/启动子进程的结果写入 `%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log`，便于用户反馈后定位真机问题。

## 为什么在启动器里唤起已有窗口（v1.5.1 根因）

v1.5.0 的做法是：启动器先调 `AllowSetForegroundWindow(ASFW_ANY)`，随即 `cmd.Start()` 拉起 `pythonw.exe app.pyc` 然后自己退出，由新的 Python 进程检测单实例互斥体后去置前旧窗口。用户实机仍反馈“窗口模式时通过快捷方式仍然无法正常打开”，原因是：

- 用户点击快捷方式/`班级作业板.exe` 时，Windows 的前台权限属于**被点击的启动器进程**；启动器立刻退出后，子进程 `pythonw.exe` 再去 `SetForegroundWindow` 旧窗口，仍可能被前台锁拒绝，或只把最小化窗口恢复却被其他窗口挡住，用户看起来就是“没反应”。
- 如果旧窗口被最小化、隐藏或遮挡，子进程的置前失败时，v1.5.0 的 `activate_window` 还会把“仅恢复最小化”当成成功而停止处理，不再继续轮询或回退浏览器，进一步表现为静默无反应。

v1.5.1 因此把“查找并唤起已有窗口”提前到**启动器本身**（它仍持有前台权限）：

1. `EnumWindows` 枚举所有顶层窗口；用 `GetWindowText*`/`GetClassNameW` 读取标题与类名，用 `GetWindowThreadProcessId` + `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `QueryFullProcessImageNameW` 查询进程路径。
2. 按下列规则匹配并评分（与 `homework_board/winwindow.py` 的候选排序一致，但对启动器场景更严格）：
   - **标题**必须是 `班级作业板`，或以 `· 班级作业板` / `·班级作业板` 结尾（去掉首尾空格；兼容班级名中的空格、全角括号、多个中间点，以及 `・`/`•` 等常见中点写法）；浏览器后缀（如 `- Microsoft Edge`）、`班级作业板2`、`我的班级作业板` 等不算匹配。
   - **进程**必须是 `pythonw.exe` 或 `python.exe`；同时优先 WinForms 类 `WindowsForms10*`。已知的非 Python 进程（`msedge.exe`、`explorer.exe`、记事本、安装程序、启动器自己的 `#32770` 对话框等）即使标题完全一致也一律排除；启动器自身 PID 与自身 exe 路径永不作为候选。
   - **标题为空或被改**时，仅当“同一运行时目录的 `pythonw.exe`/`python.exe` + WinForms 类”才作为低优先级兜底（score 70/75），避免误认其他 Python GUI 程序；若运行时路径不可用，则要求 python + WinForms 且标题为空或仍含应用名。
   - 可见窗口加 5 分；同分时按 EnumWindows 的 Z 序（越靠前越优先）。
3. 找到最佳候选后，按顺序执行：
   - `ShowWindow`：最小化（`IsIconic`）用 `SW_RESTORE`，否则用 `SW_SHOW`（保留最大化/全屏状态，同时显示隐藏窗口）；
   - `AllowSetForegroundWindow(ASFW_ANY)` → `BringWindowToTop` → `SetForegroundWindow`；
   - 若仍未取得前台：`AttachThreadInput` 附加前台/目标线程后 `BringWindowToTop` + `SetForegroundWindow` + `SetFocus`，再断开；
   - 若仍失败：`SetWindowPos(HWND_TOPMOST → HWND_NOTOPMOST)` 短暂提层（不会改变窗口永久置顶；若窗口本身已置顶则只 `BringWindowToTop`），即使前台锁拒绝也能把被遮挡的窗口提到最上层。
   - 成功条件：观测到前台、成功提层（`raised`），或“原本隐藏 → 现在可见”。**仅恢复最小化但既没前台也没提层不算成功**（与 app 侧 `activate_window` 的收紧一致）。成功则在日志写入 `event=result activated-existing exit=0 spawn=no` 后**直接退出 0，不再启动子进程**。
4. 只有在**没有找到**已有窗口（或找到但完全无法唤醒）时才继续启动新实例：`AllowSetForegroundWindow(ASFW_ANY)` 后 `cmd.Start()` 启动 `pythonw.exe app.pyc`，工作目录设为启动器所在目录，转发全部参数，并记录子进程 PID。错误（缺少 runtime / app）仍弹出原来的中文错误框。

入口优先级（v1.5.0 起保持不变）：**只要同目录存在 `app.pyc` 就优先运行它**；只有当 `app.pyc` 不存在时才回退到 `app.py`。这样即使安装目录里遗留了旧版 `app.py`，也不会遮蔽当前编译的 `app.pyc`。


## 显式模式参数与大屏/便签切换（`--classic` / `--desktop`，v1.5.1）

用户反馈“窗口模式时通过快捷方式仍然无法正常打开”还有一个常见原因：**便签模式正在运行，用户点“大屏模式”快捷方式/`大屏模式.bat`（带 `--classic`）时，旧实现只唤起便签窗口、不会切到大屏模式**。v1.5.1 在启动器内补上显式模式切换：

1. **解析显式模式参数**（只认精确参数，与 `app.py` 的 argparse 一致）：
   - `--classic` → 期望大屏模式；`--desktop` → 期望便签模式；两者同时出现时 `--classic` 优先（与 `app.py` 一致）。
   - 没有显式模式参数（普通桌面快捷方式/无参数启动）→ **只唤起已有窗口，不切换模式**。
2. **判断已有窗口当前模式**（纯 Win32 样式/几何，不依赖 app 侧标记，因此兼容仍在运行的 v1.5.0 旧实例）：
   - `GWL_STYLE` 同时含 `WS_CAPTION` 与 `WS_THICKFRAME`，且 `GWL_EXSTYLE` 不含 `WS_EX_TOOLWINDOW` → **大屏**（有标题栏、可缩放；有标题栏的最大化窗口也判为大屏）。
   - 无 `WS_CAPTION`/`WS_THICKFRAME`（无边框）+ 未最大化，且 `WS_EX_TOOLWINDOW`（便签隐藏任务栏按钮）或宽度 ≤ 显示器宽度一半（便签 480/620/800 宽）→ **便签**。
   - 其它一律 **unknown**：`#32770` 模态对话框、无边框最大化（大屏全屏 `FormBorderStyle=None + Maximized`）、只有 caption/thickframe 之一、带标题栏的 toolwindow、无 TOOLWINDOW 的宽无边框窗口、几何读取失败等。**unknown / 对话框只唤起，绝不关闭旧窗口（不误杀）**。`event=mode-check` 的 `detail` 记录 `style/exstyle/caption/thickframe/toolwindow/appwindow/zoomed/width/height/monitorWidth/reason`，便于真机诊断。
3. **执行**：
   - 无显式模式 / 已是目标模式 / unknown / 对话框 / 缺少可启动的 python 或 app（`spawn-target-missing`）→ 按“唤起已有窗口”流程处理，不关旧窗口、不 spawn。
   - 当前模式 ≠ 目标模式 → `PostMessage(hwnd, WM_CLOSE)` 优雅关闭（不用 TerminateProcess、不用 SendMessage 阻塞），每约 100ms 轮询，等待**窗口消失且旧进程退出**，最多 6 秒；成功（`event=closed ... windowGone=true processGone=true`）后 `AllowSetForegroundWindow` + 以原始参数启动 `pythonw app.pyc`（`--classic`/`--desktop` 与其它参数原样转发，cwd=根目录，`app.pyc` 优先）。
   - **超时不强杀**：记录 `event=mode-switch timeout ... action="degrade-raise"`，退化为唤起旧窗口并记 `event=result mode-switch-timeout-raised-existing exit=0 spawn=no`；仅当唤起也失败时才 spawn 兜底（`reason="mode-switch-timeout"`）。`PostMessage` 失败同样降级唤起（`reason="mode-switch-post-failed"`）。
   - 切换成功时日志顺序：`mode-check` → `mode-switch action=close-and-restart` → `close-existing` → `closed` → `spawn reason="mode-switch"` → `spawned ... reason="mode-switch"` → `result mode-switch-restarted exit=0 spawn=yes`；`closed` 必定早于 `spawn`，旧进程退出后才启动新实例，**不会同时存在两个 pythonw**。
   - 说明：便签→大屏/大屏→便签本质是关闭旧实例再按目标模式重启（类似软件内“显示方式”切换）；关闭走正常 `WM_CLOSE` 退出流程（保存窗口尺寸、停止托盘/WebView2、退出进程），不强杀、不丢数据。

## 启动脚本与快捷方式（v1.5.1）

- `启动班级作业板.bat`：同目录存在 `班级作业板.exe` 时优先 `start "" "%~dp0班级作业板.exe" %*`，让 Go 启动器统一处理已有窗口唤起/前台/单实例与参数转发；只有不存在 exe 的旧压缩包/源码树才回退到 `start "" pythonw app.pyc %*`。
- `大屏模式.bat`、`普通窗口模式.bat`：保持调用主 bat 并传入 `--classic`；没有窗口时启动器把 `--classic` 转发给 `app.pyc`；已有大屏窗口时只唤起（不重开）；**已有便签窗口时启动器会优雅关闭便签并按 `--classic` 重启大屏**；大屏全屏（无边框最大化）/对话框/unknown 时只唤起不切换。
- 安装器/快捷方式建议：`大屏模式.lnk` 直接指向 `$INSTDIR\班级作业板.exe` 并带参数 `--classic`（少 cmd 一跳，避免 bat 编码/闪窗）；`大屏模式.bat` 继续保留兼容旧快捷方式/双击使用。桌面快捷方式（无参数）不强制模式，只唤起已有窗口或按已保存的显示方式启动；要强制切大屏请用 `大屏模式.lnk`/`大屏模式.bat` 或软件内“显示方式”按钮。
- `创建桌面快捷方式.bat` → `scripts/create_shortcut.ps1`：目标优先指向 `班级作业板.exe`（不存在时才回退 `启动班级作业板.bat`），工作目录为软件根目录，图标为 `assets\app.ico`。开始菜单/桌面快捷方式应由安装器或该脚本指向 exe；旧版指向 bat 的快捷方式在 v1.5.1 也会经 bat 优先转到 exe。
- 修改 `启动班级作业板.bat` 后注意：仓库里的 bat 为 UTF-8（首行 `chcp 65001`），Windows 10/11 cmd 可正常识别中文路径；Wine 的 `cmd.exe` 不会按 UTF-8 解码 bat（实测 `板` 的 `0xBF` 会变成 `?`），Wine 测试时需把 bat 副本转成 GBK 后再跑（详见下文 Wine 验证）。

## 诊断日志：`%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log`

- 路径：`os.UserCacheDir()/ClassHomeworkBoard/launcher.log`，即真实 Windows 的 `%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log`（通常为 `C:\Users\<用户名>\AppData\Local\ClassHomeworkBoard\launcher.log`）。启动器与 app 侧共用该文件；写日志失败会被静默忽略，绝不影响启动。
- 轮转：超过 **512 KiB** 时轮转为 `launcher.log.1`（覆盖旧的 `.1`），随后新建 `launcher.log`；启动器与 app 侧都遵循同一策略。
- 格式：每行 `YYYY-MM-DD HH:MM:SS.mmm` + 事件键值；app 侧追加行带 `app[<pid>]:` 前缀。
- 启动器记录内容：
  - `event=start version=1.5.1 pid=... exe=... cwd=... args=[...]`
  - `event=args explicitMode="classic"`（无显式参数时为 `""`）
  - `event=paths root=... python=... app=...`
  - `event=enum total=... relevant=... selected=0x...`
  - `event=candidate hwnd=0x... pid=... proc="...\runtime\pythonw.exe" class="WindowsForms10..." title="..." visible=... iconic=... score=95 selected=true`（所有标题含应用名、Python/WinForms 或相关窗口，最多 40 条；用于判断标题/进程/类是否符合预期）
  - `event=window-found ...` / `event=window-not-found; starting new instance`
  - `event=mode-check hwnd=0x... requested="classic" current="desktop" detail="style=0x... exstyle=0x... caption=false thickframe=false toolwindow=true appwindow=false zoomed=false width=... height=... monitorWidth=... reason=frameless-toolwindow"`（仅在有显式 `--classic`/`--desktop` 时）
  - `event=mode-switch skipped hwnd=0x... requested="classic" reason="already-in-requested-mode|current-mode-unknown|dialog-window|spawn-target-missing" ...`
  - `event=mode-switch hwnd=0x... action=close-and-restart current="desktop" requested="classic" detail="..."`
  - `event=close-existing hwnd=0x... result=true current=... requested=...`
  - `event=closed hwnd=0x... pid=... elapsedMs=... windowGone=true processGone=true current=... requested=...`
  - `event=mode-switch timeout elapsedMs=600x windowGone=false processGone=false action="degrade-raise" current=... requested=...`
  - `event=activate hwnd=0x... wasForeground=... minimized=... wasVisible=... show=5|9 allow=... bringToTop=... setForeground=... foreground=... forceAttempted=... forceResult=... attached=[...] raised=... raiseMethod=... restored=... stillMinimized=... nowVisible=... revealed=... success=... reason="..."`
  - `event=result activated-existing exit=0 spawn=no hwnd=0x...` / `event=result mode-switch-restarted exit=0 spawn=yes pid=... requested=... args=[...]` / `event=result mode-switch-timeout-raised-existing exit=0 spawn=no hwnd=0x...` / `event=result mode-switch-fallback-restarted exit=0 spawn=yes ...` / `event=result spawn-failed exit=0 spawn=no reason=...`
  - `event=spawn exe=... args=... dir=... allowForeground=... reason="no-existing-window|existing-not-activated|mode-switch|mode-switch-timeout|mode-switch-post-failed"` / `event=spawned pid=... app=... args=... exit=0 reason=...` / `event=spawn-failed err=... reason=...`
- app 侧（`app.py` + `homework_board/winwindow.py`）追加：
  - `app[pid]: first-instance: acquired mutex; version=... argv=... cwd=...`
  - `app[pid]: second-instance: mutex already held; attempting to raise the existing window`
  - `app[pid]: activate: EnumWindows path activated an existing window` / `...found no window or could not raise it; trying FindWindowW fallback (details in data/logs/app.log)`
  - `app[pid]: activate: FindWindowW fallback raised hwnd=0x... foreground=...`
  - `app[pid]: activate: all activation paths failed (EnumWindows + FindWindowW)`
  - `app[pid]: second-instance: existing window activated on first attempt` / `...activated during poll` / `...previous instance exited during poll; acquired mutex` / `...not activated within 4.0s`
  - `app[pid]: second-instance: activation failed; opening browser fallback http://127.0.0.1:<port>/`
  - 另：`homework_board.winwindow.activate_window` 的 `激活已有窗口：hwnd=...，最小化=...，恢复=...，仍最小化=...，原可见=...，现可见=...，置顶=...，前台=...，允许前台=...，提层=...，成功=...` 写入 app 自己的 `data/logs/app.log`（v1.5.0 该日志的格式占位符比参数多一个，logging emit 抛 `TypeError` 导致激活日志实际没写出；v1.5.1 已修复并补充恢复/可见状态）。

**用户反馈时只需发送 `launcher.log`（必要时加 `data\logs\app.log` 末尾）。** 排障速查：

| 日志现象 | 含义与处理 |
| --- | --- |
| `event=window-found` + `event=result activated-existing exit=0 spawn=no` | 启动器已找到并唤起/提层已有窗口，未开新实例；若仍看不到，看 `activate` 行的 `foreground/raised/revealed/reason` 以及 `candidate` 里窗口的 `title/class/proc` 是否与预期一致（例如页面标题被改成不含“班级作业板”且进程不是运行时 pythonw） |
| `event=window-not-found; starting new instance` | 启动器没找到匹配窗口，已启动 `app.pyc`；若此时应用实际在运行，把日志中的 `candidate` 行发给维护者确认为何未匹配（浏览器/Explorer/其他 Python 窗口会被有意排除） |
| `event=result existing-window-not-activated; falling-back-to-spawn` | 找到了窗口但既没前台也没提层/显示；启动器兜底启动新实例，由 app 侧 `_wait_for_single_instance` 继续尝试并在 4 秒后浏览器回退；app 侧诊断行会写在同一日志 |
| `event=spawn ...` / `event=spawned pid=...` | 启动器已把参数与工作目录转发给 `runtime\pythonw.exe app.pyc`；可核对 `args` 是否包含 `--classic` 等 |
| `event=mode-switch ... current="desktop" requested="classic"` → `event=closed ...` → `event=spawn ... reason="mode-switch"` | 便签运行中点大屏快捷方式/bat，已关闭便签并按 `--classic` 重启大屏；`closed` 早于 `spawn`，无第二个 pythonw |
| `event=mode-switch skipped ... reason="already-in-requested-mode"` | 当前已是目标模式（如大屏运行中点大屏），只唤起不重开 |
| `event=mode-switch skipped ... reason="current-mode-unknown"` / `detail` 含 `borderless-maximized` | 大屏全屏（无边框最大化）等无法安全判定模式：只唤起、不关闭不切换；退出全屏/最大化后再点，或软件内切换 |
| `event=mode-switch skipped ... reason="dialog-window"` | 命中的是 `#32770` 对话框（如消息框/文件框）：只唤起对话框，不关闭 |
| `event=mode-switch skipped ... reason="spawn-target-missing"` | 旧实例在运行但 `runtime\pythonw.exe`/`app.pyc` 缺失：保留旧窗口不关闭；重新完整解压 |
| `event=mode-switch timeout ... action="degrade-raise"` → `event=result mode-switch-timeout-raised-existing ... spawn=no` | 旧窗口 6 秒内未响应 `WM_CLOSE`/未退出：**不强杀**，退化为唤起旧窗口；未 spawn |
| `event=error missing-python` / `missing-app` | 运行环境或 `app.pyc`/`app.py` 缺失，按弹窗提示重新完整解压 |
| 日志里的 `candidate` 全是浏览器/Explorer/其他程序 | 它们会被有意排除（`score=0`）；若真正的应用窗口也在其中但分数为 0，请把该行发给维护者 |

## DPI 与兼容性声明

`app.manifest` 通过 `app.rc` 中的 `1 24 "app.manifest"` 嵌入 exe，内容：

- `dpiAware`: `true/pm`（Windows 8.1 及更早的 Per-Monitor V1 回退）
- `dpiAwareness`: `PerMonitorV2, PerMonitor`（Windows 10 1703+；避免 200%/300% 缩放下 Windows 对启动器做 DWM 位图拉伸）
- `supportedOS`: Windows 10 / 11 的 GUID `{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}`
- Common Controls v6、`longPathAware`
- 版本资源为 `1.6.0`（`app.rc`；`app.manifest` identity 为 `1.6.0.0`；随每次发版同步修改）

> 启动器的 manifest 只影响启动器自身（错误消息框、文件属性/兼容性判断）。启动器通过 `CreateProcess` 拉起独立的 `pythonw.exe`，**子进程的 DPI 感知不会被继承**；桌面便签/WebView2 的清晰度由 `pythonw.exe` 进程的 DPI 感知与 `app.py`/`pywebview` 的窗口缩放决定。详见仓库根目录下的交付说明或 bug-hunter 的 DPI 修复。

## 构建

```bash
# 1) 需要 Go >= 1.23；如果改了 app.rc / app.manifest / assets/app.ico，还需要 MinGW windres
#    Debian/Ubuntu 示例：
#    apt-get download binutils-mingw-w64-x86-64 && dpkg-deb -x binutils-mingw-w64-x86-64_*.deb /tmp/mingw
#    export WINDRES=/tmp/mingw/usr/bin/x86_64-w64-mingw32-windres
#    1.6.0 构建沿用 1.5.1 的工具链：Go 1.23.6（go1.23.6.linux-amd64.tar.gz）与
#    binutils-mingw-w64-x86-64 2.44 的 x86_64-w64-mingw32-windres。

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

`scripts/build_launcher.sh` 直接委托给 `scripts/launcher/build_windows.sh`：找到 windres 时自动重生成 `.syso`，否则沿用已提交的 `.syso`，然后构建并用 `grep` 校验 `PerMonitorV2` manifest。

> 1.3.0 重建校验：用 Go 1.23.6 + windres 2.44 对 v1.2.0 的 `app.rc`/`app.manifest` 重建，生成的 `rsrc_windows_amd64.syso` 与 `班级作业板.exe` 均与仓库已提交版本 SHA256 完全一致。
>
> **1.4.0 重建记录（2026-12-29）**：`app.rc` 的 `FILEVERSION/PRODUCTVERSION` 升为 `1,4,0,0`、`FileVersion`/`ProductVersion` 升为 `1.4.0`；用 Go 1.23.6 + windres 2.44 重新生成 `rsrc_windows_amd64.syso` 与 `班级作业板.exe`（启动器逻辑未改）。实际 SHA256 记录在 `dist/交付说明.md`。若只改版本号，务必重新运行 `build_windows.sh` 同时更新 `.syso` 与 exe；仅替换 exe 会导致文件属性版本与 manifest 不一致。
>
> **1.5.0 重建记录（2026-12-30）**：`app.rc` 的 `FILEVERSION/PRODUCTVERSION` 升为 `1,5,0,0`、`FileVersion`/`ProductVersion` 升为 `1.5.0`；`app.manifest` 的 `assemblyIdentity version` 升为 `1.5.0.0`；用 Go 1.23.6 + windres 2.44 重建 `rsrc_windows_amd64.syso` 与 `班级作业板.exe`。**行为变更**：`main.go` 改为 `app.pyc` 优先于 `app.py`，并在 `cmd.Start()` 前调用 `user32!AllowSetForegroundWindow(ASFW_ANY)`。根目录 `启动班级作业板.bat` 与 `homework_board/autostart.py::_app_entry` 同步改为 `app.pyc` 优先；新增 `大屏模式.bat`（`普通窗口模式.bat` 保留为兼容别名，均转发 `--classic`）。
>
> **1.5.1 重建记录（2026-12-30，紧急修复）**：`app.rc` 升为 `1,5,1,0` / `1.5.1`，`app.manifest` identity 升为 `1.5.1.0`；`main.go` 重写为“启动器内 `EnumWindows` 查找并唤起已有窗口 + 显式 `--classic`/`--desktop` 模式切换（`WM_CLOSE` 优雅关闭旧窗口后按目标模式重启，超时不强杀）+ `launcher.log` 诊断日志 + 保持 `app.pyc` 优先/参数转发/`AllowSetForegroundWindow`”；`启动班级作业板.bat` 改为优先 `班级作业板.exe`；`homework_board/winwindow.py` 收紧激活成功判定并修复激活日志格式；`app.py` 追加同文件诊断行。根 `班级作业板.exe` 由发布流程用 Go 1.23.6 + windres 2.44 重新生成 `.syso` 后重建，实际 SHA256 记录在 `dist/交付说明.md`。若只改版本号，务必重新运行 `build_windows.sh` 同时更新 `.syso` 与 exe；仅替换 exe 会导致文件属性版本与 manifest 不一致。
>
> 安装/升级/便携升级对旧 `app.py` 的清理由 `scripts/installer/` 负责（见其 README）；Wine 冒烟覆盖“同时存在旧 `app.py` 与新 `app.pyc`”以及“只有 `app.pyc`”两种启动场景。
>
> **1.6.0 重建记录（2027-01-02，UI 改版发布）**：`app.rc` 升为 `1,6,0,0` / `1.6.0`，`app.manifest` identity 升为 `1.6.0.0`；`main.go` **仅把 `launcherVersion` 从 `1.5.1` 改为 `1.6.0`**（`launcher.log` 的 `event=start version=1.6.0` 与版本资源一致），启动器逻辑与 v1.5.1 **完全一致**（`EnumWindows` 唤起、`--classic`/`--desktop` 模式切换、`launcher.log` 诊断/轮转、`app.pyc` 优先、`AllowSetForegroundWindow`）；`启动班级作业板.bat` 未改。根 `班级作业板.exe` 与 `rsrc_windows_amd64.syso` 由发布流程用 Go 1.23.6 + windres 2.44 重建，实际 SHA256 记录在 `dist/交付说明.md`。本次 UI 改版不涉及启动器行为变化。


## 测试与 Wine 原生窗口实测（v1.5.1）

真实 Windows 的前台锁/焦点行为无法在 Linux 上直接复现；v1.5.1 使用 **Wine 12.0-rc3 + Xvfb 虚拟显示 + 原生 Win32 顶层窗口** 做了尽量接近真机的端到端验证（所有 Wine/窗口测试都在 `xvfb-run -a` 下运行，不占用用户桌面），并保留纯逻辑单测：

1. **Go 单元测试（`scripts/launcher/main_test.go`，Windows 构建，Wine 下运行）**
   - 标题匹配（精确、`· ` 后缀、无空格、全角括号、首尾空格、多中点、`・`；拒绝浏览器后缀/`班级作业板2`/`我的班级作业板` 等）。
   - 评分矩阵（pythonw/python、浏览器、Explorer、WinForms 安装器、`#32770` 对话框、同运行时标题被改/为空、运行时缺失、受限进程、自身 PID/exe 等 20 余种组合）。
   - 真实窗口行为：`raiseWindowToTop` 的 topmost 往返（提层后不残留永久置顶）、已置顶窗口不被切换、隐藏窗口显示、最小化恢复、最大化保持。
   - **模式切换**：`requestedModeFromArgs`（`--classic`/`--desktop`/无参数/两者优先级）、`#32770` 判定、`classifyWindowModeValues` 纯逻辑全组合（classic/desktop/unknown：边框、最大化、toolwindow、半屏宽、无几何等）、真实窗口分类、`WM_CLOSE` 关闭并等待、6s 超时判定、同进程 `#32770` 对话框检测、`processIsAlive`（`GetExitCodeProcess`）。
   - 运行方式（本机验证记录：**15 个 Go test 全部 PASS**，Xvfb 下运行）：
     ```bash
     cd scripts/launcher
     GO111MODULE=off GOOS=windows GOARCH=amd64 CGO_ENABLED=0 \
       ../../.tmp-build/tools/go1.23.6/bin/go test -c -o ../../.tmp-build/v151-launcher/launcher_test.exe .
     WINEPREFIX=... ./.tmp-build/tools/with-wine.sh wine .../launcher_test.exe -test.v
     ```
2. **启动器端到端 Wine 原生窗口矩阵（`.tmp-build/v151-launcher/run_matrix.sh`，**50 个场景 / 444 项断言全部 PASS**，在 `xvfb-run` 虚拟显示下运行；发布验证用本机脚本，位于被 git 忽略的 `.tmp-build/`）**
   - 用 Go 写的最小原生窗口 helper（可复制为 `runtime\pythonw.exe`、`python.exe`、`tools\msedge.exe`、`explorer.exe`、`setup.exe`、`cover.exe` 等不同进程名）+ `winprobe.exe` 读取窗口状态/前台/Z 序/中心点是否被遮挡；helper 支持 `--frameless --toolwindow` 模拟便签样式、`--ignore-close` 模拟不响应 `WM_CLOSE`、`--with-dialog` 模拟同进程 `#32770` 对话框。
   - **测试务必在 Xvfb 下跑**（`xvfb-run -a -s '-screen 0 1920x1080x24'`），不要用桌面 `DISPLAY=:1` 直接起 Wine GUI，避免在用户桌面弹窗；`WINEPREFIX` 使用独立的 `.tmp-build/v151-launcher/prefix`（或发布专用前缀），日志在该前缀的 `drive_c/users/<user>/AppData/Local/ClassHomeworkBoard/launcher.log`。
   - 覆盖：
     - 标题/进程匹配 A1–A10：精确 `班级作业板`、`高一（3）班 · 班级作业板`、无空格后缀、首尾空格、多中点、`·班级作业板`、`・`；标题被改/为空时同运行时 pythonw+WinForms 兜底；`python.exe` 进程；均直接唤起且不 spawn。
     - 排除 B1–B10：Edge 精确标题/带 `- Microsoft Edge`、Explorer 文件夹、WinForms 安装器、异目录 pythonw 无关/类似标题/空标题、运行时 pythonw 非 WinForms、`#32770` 对话框、记事本样式标题；均不误匹配并正常 spawn。
     - 状态 C1–C7：最小化 → `show=9` 恢复并前台；隐藏 → `show=5` 显示；最大化保持 `zoomed=1`；被其他窗口完全遮挡 → 前台/提层到最上（Wine 实测 `SetForegroundWindow` 被拒后 `AttachThreadInput` 强制前台成功，`forceAttempted=true forceResult=true`）；目标本身已置顶 → 保持置顶；隐藏/可见重复窗口优先可见；标题匹配优先于空标题兜底。
     - 启动 D1–D4：无窗口时 spawn `app.pyc` 并原样转发 `--classic --port 5233 --data-dir "Z:\tmp\chb data"`、工作目录=根目录；`app.pyc` 缺失回退 `app.py`；两者都存在时优先 `app.pyc`；已有大屏样式窗口 + `--classic`（同模式）只唤起不 spawn。
     - bat E1–E6：`启动班级作业板.bat` 无窗口 → spawn `app.pyc`；`大屏模式.bat`/`普通窗口模式.bat` → spawn `app.pyc --classic`；已有大屏样式最小化窗口时点 `大屏模式.bat` 直接唤起、不产生第二个 pythonw；已有隐藏大屏样式窗口时点主 bat 唤起；exe 不存在时主 bat 回退 pythonw 并转发 `--classic`。
     - 日志 F1–F2：预置 >512KB 的 `launcher.log` 被轮转为 `launcher.log.1`，新日志 `<512KB` 且含当次 `event=start`/`event=spawned`；日志目录缺失会自动创建，多次运行追加写入。
     - **显式模式切换 G1–G11**：
       - G1 便签样式（无边框+TOOLWINDOW，620 宽）+ `--classic --port 5234 --data-dir ...` → `mode-check current=desktop` → `mode-switch action=close-and-restart` → `close-existing result=true` → `closed ... windowGone=true processGone=true` → `spawn ... reason="mode-switch"`（`app.pyc --classic` + 其它参数、cwd=根目录）→ `result mode-switch-restarted exit=0 spawn=yes`；`closed` 行号早于 `spawn`；旧窗口已消失（probe `valid=0`）、helper 计数正好 2（旧+新）、spawn 1 次、无同时两个 pythonw。
       - G2 大屏样式（有标题栏/可缩放，最小化）+ `--classic` → `mode-check current=classic` → `mode-switch skipped reason="already-in-requested-mode"` → 恢复并唤起；`valid=1`、无 close、无 spawn。
       - G3 大屏样式 + `--desktop` → 关闭旧窗口并 spawn `app.pyc --desktop`（不转发 `--classic`），日志 `current="classic" requested="desktop"`。
       - G4 便签样式（最小化）+ 无显式参数 → 只恢复/唤起便签；日志不出现 `mode-check`/`mode-switch`，无 close、无 spawn。
       - G5 命中窗口本身是 `#32770` 对话框 + `--desktop` → `mode-switch skipped reason="dialog-window"`，只唤起，不关闭、不 spawn。
       - G6 无边框最大化（大屏全屏 / unknown）+ `--classic` → `mode-check current=unknown reason=borderless-maximized` → `mode-switch skipped reason="current-mode-unknown"`，只唤起；窗口保持 `zoomed=1`、不关闭、不 spawn。
       - G7 便签窗口忽略 `WM_CLOSE`（`--ignore-close`）+ `--classic` → 等待约 6 秒超时 → `event=mode-switch timeout ... action="degrade-raise"` → `result mode-switch-timeout-raised-existing exit=0 spawn=no`；旧窗口仍存活并置前（`valid=1`、`visible=1`、`on_top_at_center=1`），无 spawn（不强杀）。
       - G8 最小化便签样式 + `--classic` → 同样能 `WM_CLOSE` 关闭最小化便签并 spawn `--classic`。
       - G9 模式切换时 `app.pyc` 缺失 → 回退 spawn `app.py --classic`。
       - G10 运行时/`app.pyc` 缺失（`spawn-target-missing`）→ 不关闭旧窗口、不 spawn，仅唤起旧窗口并记日志。
       - G11 大屏主窗口 + 同进程 `#32770` 对话框 + `--desktop` → 检测到同进程对话框，`mode-switch skipped reason="dialog-window" ... dialogHwnd=0x...`，只唤起主窗口，不关闭、不 spawn。
   - 复跑命令（Xvfb，不占用桌面）：
     ```bash
     xvfb-run -a -s '-screen 0 1920x1080x24' bash -c \
       'export XAUTH="$XAUTHORITY"; \
        export WINEPREFIX=/run/user/1000/chb/.tmp-build/v151-launcher/prefix; \
        ./.tmp-build/tools/with-wine.sh bash /run/user/1000/chb/.tmp-build/v151-launcher/run_matrix.sh'
     # 末尾应输出：MATRIX RESULT: PASS=444 FAIL=0
     ```
   - **Wine 注意事项**：**GUI/窗口测试必须用 `xvfb-run -a`（虚拟显示），不要用桌面 `DISPLAY=:1`**，否则 Wine 窗口会弹到用户桌面；`cmd.exe` 不按 UTF-8 解析 bat（即使 `chcp 65001`；实测“板”的 `0xBF` 变成 `?`），矩阵脚本把仓库 bat 转成 GBK 副本后再跑，仓库 bat 本体保持 UTF-8；Wine 的焦点在短命启动器退出后偶尔会异步回退（窗口仍 `visible=1 on_top_at_center=1`），矩阵对前台状态先短暂稳定再探测；Wine 下未验证 WebView2 渲染（本测试不依赖 WebView2，只验证原生窗口枚举/唤起/单实例/参数/日志/模式切换）。
3. **app 侧 `homework_board.winwindow` 真窗口实测（`.tmp-build/v151-launcher/run_app_side.sh`，30 项全部 PASS，Xvfb 下运行）**
   - 用发布包自带 `runtime\python.exe`（Windows Python 3.12.10）在 Wine 中调用 `find_app_window` / `activate_app_window` / `activate_window`，对象是原生 Win32 窗口（进程名 `pythonw.exe`、类 `WindowsForms10.*`）。
   - 覆盖：精确/全角括号后缀标题查找（`score=105`，同 exe 100+可见 5）、最小化恢复、隐藏显示、最大化保持、被遮挡提层、浏览器/Explorer/记事本不误匹配、标题被改时同运行时+WinForms 兜底、`激活已有窗口` 日志格式正确输出（`成功=True`）。同样用 `xvfb-run -a` 运行。
   - app 侧 `_wait_for_single_instance` 保留 4 秒轮询与浏览器回退；`activate_window` 不再把“仅恢复最小化但未置前/提层”判为成功。
4. **pytest**：`tests/test_window_activation_center.py` 新增 v1.5.1 用例（更严格激活判定、隐藏→可见、格式化激活日志、诊断日志写入/轮转/缺 `LOCALAPPDATA` 静默、`_wait_for_single_instance` 诊断、`FindWindowW` 回退日志等）；本机全量 pytest：**713 passed**（v1.5.0 基线 701 + 本任务新增 12 个用例；最终以发布说明为准）。
5. **Wine 冒烟可用的轻量窗口 helper**：`.tmp-build/v151-launcher/winwindow_helper.py`（Xvfb 下 14 项模式助手验证全部 PASS：便签样式 + `--classic` → `mode-switch` → `closed` → `spawn --classic`；大屏样式 + `--classic` → `already-in-requested-mode` 只唤起不 spawn）用运行时 `runtime\python.exe` + ctypes 创建真实顶层窗口（进程名即 `python.exe`、类 `WindowsForms10.*`、标题可含 `高一(3)班 · 班级作业板`）；默认是带标题栏/可缩放的大屏样式，`--frameless --toolwindow` 模拟便签样式，`--ignore-close` 模拟不响应 `WM_CLOSE`，`--state minimized` 可验证恢复；同样必须在 `xvfb-run -a` 下运行。已有大屏窗口 + 再点 `班级作业板.exe`/`大屏模式.bat` 验证 `event=result activated-existing exit=0 spawn=no` 与不产生第二个 `pythonw.exe`；无窗口验证 `event=spawn ... app.pyc --classic`；便签样式 + `大屏模式.bat` 验证 `mode-switch` → `closed` → `spawn --classic`。

## 真机仍需确认的剩余风险

- **真实 Windows 10/11 前台锁**：Wine 已验证窗口枚举、`ShowWindow`、`AttachThreadInput` 回退、topmost 往返与 Z 序/可见性；但真实 Windows 的前台锁策略、DWM/多显示器/300% 缩放、安全软件拦截等仍需在教室电脑上按 README 手动验证清单确认一次“已有大屏/便签窗口时重复点快捷方式/`班级作业板.exe`/`大屏模式.bat`”。
- 若应用窗口的标题既不含 `班级作业板`、所在进程又不是 `pythonw.exe`/`python.exe`，或运行时不在启动器同目录的 `runtime\`/`.venv\Scripts\` 下，启动器可能无法识别；`launcher.log` 的 `candidate` 行会记录实际标题/进程/类，便于用户反馈后补充规则。
- 显式模式切换只在能明确判定当前模式时执行；以下情况**只唤起不切换**：无显式 `--classic`/`--desktop` 参数（普通桌面快捷方式）、已有 `#32770` 对话框、大屏全屏（无边框最大化，判为 unknown）、部分边框/宽无边框窗口、缺少 runtime/app（`spawn-target-missing`）。便签运行中点普通桌面快捷方式（无参数）仍只唤起便签，要切大屏请用 `大屏模式.lnk`/`大屏模式.bat` 或软件内按钮。
- 模式切换依赖旧实例响应 `WM_CLOSE` 并在 6 秒内让窗口消失且进程退出（正常关闭流程会保存窗口尺寸、停止托盘与 WebView2）；未在真实 Windows 上实测 WebView2 关闭耗时。超时只降级唤起、不强杀，因此不会丢数据，但极端情况下不会完成切换。
- 模式切换成功后旧实例退出到新实例窗口出现之间有约 1–3 秒重启间隔（WebView2 初始化），期间没有窗口；这是关闭后重启的预期行为。
- 若用户点击快捷方式时旧窗口被**另一个置顶窗口**（`WS_EX_TOPMOST`）遮挡：前台成功时不会强制把本窗口临时置顶；被普通窗口遮挡时 `SetForegroundWindow` 会提到其上方（失败则 topmost 往返提层）。极端置顶遮挡场景未在真机验证。
- Wine 下 bat 需转码测试、WebView2 未在 Wine 中验证；真实 Windows 上 bat 的 UTF-8 + `chcp 65001`、快捷方式（桌面/开始菜单）与安装器清理旧 `app.py` 的行为由发布包 Wine 冒烟与真机检查覆盖。

## 验证 manifest

```bash
.tmp-build/venv/bin/python - <<'PY'
import pefile
pe = pefile.PE('班级作业板.exe')
for e in pe.DIRECTORY_ENTRY_RESOURCE.entries:
    if e.struct.Id == 24:  # RT_MANIFEST
        for e2 in e.directory.entries:
            for e3 in e2.directory.entries:
                print(pe.get_data(e3.data.struct.OffsetToData, e3.data.struct.Size).decode())
PY
```

应看到 `PerMonitorV2`、`dpiAware`、Win10/11 `supportedOS` 以及版本/图标资源（v1.6.0）。

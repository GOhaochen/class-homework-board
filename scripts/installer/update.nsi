Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"

!define APP_NAME "班级作业板"
!define APP_VERSION "1.5.1"
!define APP_PUBLISHER "BD1BWG"
!define APP_ID "ClassHomeworkBoard"

!ifndef PAYLOAD
  !define PAYLOAD ".tmp-build/release-payload"
!endif
!ifndef OUTDIR
  !define OUTDIR "dist"
!endif
!ifndef ICON
  !define ICON "assets/app.ico"
!endif
!ifndef STOP_SCRIPT
  !define STOP_SCRIPT "scripts/stop_running_app.ps1"
!endif

!macro StopRunningApp
  InitPluginsDir
  File /oname=$PLUGINSDIR\stop_running_app.ps1 "${STOP_SCRIPT}"
  DetailPrint "正在检查并关闭正在运行的 ${APP_NAME}…"
  nsExec::ExecToStack '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\stop_running_app.ps1" -Root "$INSTDIR"'
  Pop $0
  Pop $1
  Sleep 1000
!macroend

!macro RemoveProgramFiles
  ; Program-only folders; data/ is never in this list.
  RMDir /r "$INSTDIR\homework_board"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\scripts"
  RMDir /r "$INSTDIR\assets"
  RMDir /r "$INSTDIR\licenses"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\tests"
  RMDir /r "$INSTDIR\__pycache__"
  ; A legacy app.py (for example copied from a source checkout or left by an
  ; older package) must never shadow app.pyc; the launcher prefers
  ; app.pyc, and updates remove app.py as well.
  SetFileAttributes "$INSTDIR\app.py" NORMAL
  Delete "$INSTDIR\app.py"
  Delete "$INSTDIR\app.pyc"
  Delete "$INSTDIR\班级作业板.exe"
  Delete "$INSTDIR\启动班级作业板.bat"
  Delete "$INSTDIR\大屏模式.bat"
  Delete "$INSTDIR\普通窗口模式.bat"
  Delete "$INSTDIR\创建桌面快捷方式.bat"
  Delete "$INSTDIR\允许手机访问.bat"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\CHANGELOG.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\THIRD_PARTY_NOTICES.md"
  Delete "$INSTDIR\requirements.txt"
  Delete "$INSTDIR\requirements-dev.txt"
  Delete "$INSTDIR\pytest.ini"
  Delete "$INSTDIR\.gitignore"
  ; Do NOT touch $INSTDIR\data or any user file/folder.
!macroend

!macro EnsureNoLegacyAppSource
  ; Post-copy sweep: even if an older file was read-only or a payload ever
  ; ships one, app.py must not remain next to app.pyc (as of v1.5.0).
  SetFileAttributes "$INSTDIR\app.py" NORMAL
  Delete "$INSTDIR\app.py"
!macroend

!macro RegisterApplication
  WriteRegStr HKCU "Software\${APP_ID}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\${APP_ID}" "Version" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "DisplayIcon" "$INSTDIR\assets\app.ico"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}" "NoRepair" 1
!macroend

!macro CreateShortcuts
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\班级作业板.exe" "" "$INSTDIR\assets\app.ico" 0 SW_SHOWNORMAL "" "教室白板作业看板"
  ; v1.5.0 renamed the old “普通窗口” to 大屏模式; drop the stale shortcut.
  ; v1.5.1: 大屏模式.lnk points directly at the launcher exe with --classic
  ; (the Go launcher switches mode/raises the existing window; 大屏模式.bat stays as a compat entry).
  Delete "$SMPROGRAMS\${APP_NAME}\普通窗口模式.lnk"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\大屏模式.lnk" "$INSTDIR\班级作业板.exe" "--classic" "$INSTDIR\assets\app.ico" 0 SW_SHOWNORMAL "" "以大屏模式启动（完整管理界面）"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\教师快速上手.lnk" "$INSTDIR\docs\班级作业板-教师快速上手.pdf"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"
!macroend

!macro RepairAutostart
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}"
  StrCmp $0 "" +2
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}" '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\app.pyc"'
!macroend

!macro RemoveShortcuts
  Delete "$DESKTOP\${APP_NAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME}"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}"
  DeleteRegKey HKCU "Software\${APP_ID}"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_ID}"
!macroend

!macro UninstallSections
  Section "Uninstall"
    SetShellVarContext current
    !insertmacro StopRunningApp
    !insertmacro RemoveShortcuts
    !insertmacro RemoveProgramFiles
    Delete "$INSTDIR\Uninstall.exe"
    ; RMDir without /r only removes an empty folder, so data\ survives.
    RMDir "$INSTDIR"
    IfFileExists "$INSTDIR\data\*.*" 0 done
      IfSilent done
      MessageBox MB_OK|MB_ICONINFORMATION "已卸载程序。$\r$\n$\r$\n数据文件夹已保留：$\r$\n$INSTDIR\data"
  done:
  SectionEnd
!macroend

Name "${APP_NAME} 更新包 ${APP_VERSION}"
OutFile "${OUTDIR}/班级作业板-更新包-v${APP_VERSION}-win64.exe"
InstallDir ""
InstallDirRegKey HKCU "Software\${APP_ID}" "InstallDir"
RequestExecutionLevel user
BrandingText "${APP_NAME} 更新包 ${APP_VERSION}"
ShowInstDetails show
ShowUninstDetails show
SetCompressor /SOLID lzma

; High-DPI: at 200%/300% scaling the updater must not be bitmap-stretched by
; DWM. ManifestDPIAwareness is supported by NSIS 3.11+ (tested with 3.11-1 and
; 3.13-1) even though it is not listed in the CHM index. Resulting manifest:
;   <dpiAware>true</dpiAware>
;   <dpiAwareness>PerMonitorV2</dpiAwareness>
;   <supportedOS Win10/11 GUID>
ManifestDPIAware true
ManifestDPIAwareness PerMonitorV2
ManifestSupportedOS Win10

VIProductVersion "1.5.1.0"
VIAddVersionKey /LANG=2052 "ProductName" "${APP_NAME} 更新包"
VIAddVersionKey /LANG=2052 "FileDescription" "${APP_NAME} 更新包"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (C) 2026 ${APP_PUBLISHER} · GPL-3.0-or-later"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "欢迎更新 ${APP_NAME} 到 ${APP_VERSION}"
!define MUI_WELCOMEPAGE_TEXT "本更新包只替换程序文件，不会修改、覆盖或删除 data 数据文件夹。$\r$\n$\r$\n安装前请退出正在运行的班级作业板；更新程序会尝试自动关闭它。$\r$\n$\r$\n已有作业、附件、设置、倒计日与天气缓存都会保留；v1.3.0 的“家长页”配置与推送令牌原样保留，升级后在“设置 → 三方共阅”继续使用。若旧目录有独立同步脚本的 parent-sync.json，仍只在启动时导入地址与令牌（不会自动启用）。$\r$\n$\r$\n本次更新会清理旧版遗留的 app.py，并让启动器优先运行 app.pyc；若曾把源码文件复制到安装目录，升级后无需手动删除。$\r$\n$\r$\n1.5.1 修复：便签窗口固定占满工作区高度，底部工具条与二维码始终贴窗口底部（空状态/作业少时也一样），内容超出在便签内滚动；添加、编辑或删除作业后不再闪烁；移除“点击卡片查看今日天时”提示，时间放大并居中；大屏模式/窗口模式快捷方式优先唤起已有窗口并写入启动诊断日志（%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log）；点大屏模式快捷方式时若当前是便签模式会自动切换到大屏（同模式/无参数只唤起）；旧版“普通窗口”快捷方式会被“大屏模式”替换。$\r$\n$\r$\n从 v1.5.0 或更早版本升级：作业、附件、设置、三方共阅配置、令牌与导出路径全部保留，数据库结构不变。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\班级作业板.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 ${APP_NAME}"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetShellVarContext current
  StrCmp $INSTDIR "" 0 have_dir
  ReadRegStr $0 HKCU "Software\${APP_ID}" "InstallDir"
  StrCmp $0 "" try_default
  StrCpy $INSTDIR $0
  Goto have_dir
try_default:
  IfFileExists "$LOCALAPPDATA\Programs\${APP_ID}\app.pyc" 0 try_source
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APP_ID}"
  Goto have_dir
try_source:
  IfFileExists "$LOCALAPPDATA\Programs\${APP_ID}\app.py" 0 no_install
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APP_ID}"
  Goto have_dir
no_install:
  IfSilent silent_abort
  MessageBox MB_OK|MB_ICONSTOP "未检测到已安装的 ${APP_NAME}。$\r$\n$\r$\n如果您使用的是便携版（压缩包解压即用），请改用“班级作业板-便携升级包”，或使用完整安装包。"
  Abort
silent_abort:
  Abort
have_dir:
FunctionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

Section "更新程序文件" SecUpdate
  SectionIn RO
  SetOutPath "$INSTDIR"
  !insertmacro StopRunningApp
  !insertmacro RemoveProgramFiles
  ; Backslash before the wildcard works with both native POSIX NSIS and the
  ; official Windows makensis.exe (under Wine); a forward slash fails there.
  File /r "${PAYLOAD}\*.*"
  !insertmacro EnsureNoLegacyAppSource
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  !insertmacro RegisterApplication
  !insertmacro CreateShortcuts
  !insertmacro RepairAutostart
  IfFileExists "$DESKTOP\${APP_NAME}.lnk" 0 skipDesktopRefresh
    CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\班级作业板.exe" "" "$INSTDIR\assets\app.ico" 0 SW_SHOWNORMAL "" "教室白板作业看板"
  skipDesktopRefresh:
SectionEnd

!insertmacro UninstallSections

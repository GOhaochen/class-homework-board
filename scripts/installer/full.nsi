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
  ; app.pyc, and installers/portable upgrades remove app.py as well.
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

Name "${APP_NAME} ${APP_VERSION}"
OutFile "${OUTDIR}/班级作业板-Setup-v${APP_VERSION}-win64.exe"
InstallDir ""
InstallDirRegKey HKCU "Software\${APP_ID}" "InstallDir"
RequestExecutionLevel user
BrandingText "${APP_NAME} ${APP_VERSION}"
ShowInstDetails show
ShowUninstDetails show
SetCompressor /SOLID lzma

; High-DPI: at 200%/300% scaling the installer must not be bitmap-stretched by
; DWM. ManifestDPIAwareness is supported by NSIS 3.11+ (tested with 3.11-1 and
; 3.13-1) even though it is not listed in the CHM index. Resulting manifest:
;   <dpiAware>true</dpiAware>
;   <dpiAwareness>PerMonitorV2</dpiAwareness>
;   <supportedOS Win10/11 GUID>
ManifestDPIAware true
ManifestDPIAwareness PerMonitorV2
ManifestSupportedOS Win10

VIProductVersion "1.5.1.0"
VIAddVersionKey /LANG=2052 "ProductName" "${APP_NAME}"
VIAddVersionKey /LANG=2052 "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (C) 2026 ${APP_PUBLISHER} · GPL-3.0-or-later"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "欢迎安装 ${APP_NAME} ${APP_VERSION}"
!define MUI_WELCOMEPAGE_TEXT "面向教室电子白板的作业发布与查看工具。$\r$\n$\r$\n本安装包不包含应用 Python 源码；所有作业、附件和设置都保存在数据文件夹 data 中。$\r$\n$\r$\n更新或重新安装不会删除已有的 data 文件夹，并会清理旧版遗留的 app.py。$\r$\n$\r$\n1.5.1 修复：便签窗口固定占满工作区高度，底部工具条与二维码始终贴窗口底部（空状态/作业少时也一样），内容超出在便签内滚动；添加、编辑或删除作业后不再闪烁；移除“点击卡片查看今日天时”提示，时间放大并居中；大屏模式/窗口模式快捷方式优先唤起已有窗口并写入启动诊断日志（%LOCALAPPDATA%\ClassHomeworkBoard\launcher.log）；点大屏模式快捷方式时若当前是便签模式会自动切换到大屏，同模式/无参数只唤起；切换/唤起过程均写入 launcher.log。三方共阅默认关闭，不启用时软件仍完全本地运行。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
; Directory page: explain and auto-complete the application folder name.
; The leave callback is implemented by DirectoryLeave/NormalizeInstallDir below.
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择安装位置。若路径末尾不是 \ClassHomeworkBoard 或 \班级作业板，安装程序会自动补全 \ClassHomeworkBoard（例如 C:\Program Files → C:\Program Files\ClassHomeworkBoard）；已包含则不重复追加。默认目录无需管理员权限；安装到 C:\Program Files 等目录需以管理员身份运行。"
!define MUI_DIRECTORYPAGE_TEXT_DESTINATION "安装到软件文件夹（自动补全 \ClassHomeworkBoard）："
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\班级作业板.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 ${APP_NAME}"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Var InitialInstallDir

Function .onInit
  SetShellVarContext current
  StrCmp $INSTDIR "" 0 +2
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APP_ID}"
  ; Remember the default/existing directory: if the user leaves it unchanged,
  ; DirectoryLeave keeps it (so an old install at a custom path is not moved
  ; and its data\ folder is not orphaned).
  StrCpy $InitialInstallDir $INSTDIR
FunctionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

; Called by MUI_PAGE_DIRECTORY when the user leaves the directory page.
Function DirectoryLeave
  StrCmp $INSTDIR $InitialInstallDir 0 normalize
  Return
normalize:
  Call NormalizeInstallDir
FunctionEnd

; Normalize a directory chosen on MUI_PAGE_DIRECTORY:
;   - work on a regular variable ($R6): NSIS's special $INSTDIR setter strips
;     trailing backslashes and forward slashes when the value is assigned;
;   - forward slashes become backslashes (if any survive);
;   - "C:Program Files" (what remains when NSIS strips "C:/Program Files")
;     is repaired to "C:\Program Files";
;   - trailing backslashes are removed;
;   - if the result is already <...>\ClassHomeworkBoard or <...>\班级作业板,
;     it is kept as-is (case-insensitive for the ASCII name);
;   - otherwise \ClassHomeworkBoard is appended, e.g.
;       C:\Program Files                    -> C:\Program Files\ClassHomeworkBoard
;       D:                                  -> D:\ClassHomeworkBoard
;       C:\ (stored as C:)                  -> C:\ClassHomeworkBoard
;       \\server\share\                     -> \\server\share\ClassHomeworkBoard
;   - an empty result (e.g. bare "\") falls back to the per-user default.
; Uses only $R0-$R6 and does not touch data\.
Function NormalizeInstallDir
  StrCpy $R6 $INSTDIR

  ; 0) Repair a drive-relative path left over after NSIS strips forward
  ;    slashes: "C:Program Files" -> "C:\Program Files". Leave "C:" (drive
  ;    root) alone; step 5 turns it into "C:\ClassHomeworkBoard".
  StrLen $R0 $R6
  IntCmp $R0 2 drive_repair_done
  StrCpy $R3 $R6 1 1
  StrCmp $R3 ":" 0 drive_repair_done
  StrCpy $R3 $R6 1 2
  StrCmp $R3 "\" 0 repair_drive_slash
  Goto drive_repair_done
  repair_drive_slash:
    StrCpy $R1 $R6 2
    StrCpy $R2 $R6 "" 2
    StrCpy $R6 "$R1\$R2"
  drive_repair_done:

  ; 1) Convert forward slashes to backslashes.
  StrLen $R0 $R6
  StrCpy $R1 ""
  StrCpy $R2 0
  loop_slash:
    IntCmp $R2 $R0 done_slash
    StrCpy $R3 $R6 1 $R2
    StrCmp $R3 "/" 0 +2
      StrCpy $R3 "\"
    StrCpy $R1 "$R1$R3"
    IntOp $R2 $R2 + 1
    Goto loop_slash
  done_slash:
  StrCpy $R6 $R1

  ; 2) Strip trailing backslashes. "C:\" becomes "C:" here; step 5 appends
  ;    "\ClassHomeworkBoard" so the drive root still works.
  strip_trailing:
    StrLen $R0 $R6
    StrCmp $R0 "0" stripped_trailing
    IntOp $R2 $R0 - 1
    StrCpy $R3 $R6 1 $R2
    StrCmp $R3 "\" 0 stripped_trailing
    StrCpy $R6 $R6 -1
    Goto strip_trailing
  stripped_trailing:

  ; 3) Empty -> default per-user location.
  StrCmp $R6 "" use_default

  ; 4) Already ends with \ClassHomeworkBoard (case-insensitive)?
  StrLen $R4 "\${APP_ID}"
  IntOp $R5 0 - $R4
  StrCpy $R3 $R6 "" $R5
  StrCmp $R3 "\${APP_ID}" done

  ;    Already ends with \班级作业板?
  StrLen $R4 "\班级作业板"
  IntOp $R5 0 - $R4
  StrCpy $R3 $R6 "" $R5
  StrCmp $R3 "\班级作业板" done

  ; 5) Append the application folder.
  StrCpy $R6 "$R6\${APP_ID}"
  Goto done

  use_default:
    StrCpy $R6 "$LOCALAPPDATA\Programs\${APP_ID}"

  done:
    StrCpy $INSTDIR $R6
FunctionEnd

Section "主程序（必需）" SecMain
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

Section /o "桌面快捷方式" SecDesktop
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\班级作业板.exe" "" "$INSTDIR\assets\app.ico" 0 SW_SHOWNORMAL "" "教室白板作业看板"
SectionEnd

Section /o "开机自动启动 ${APP_NAME}" SecAutostart
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_ID}" '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\app.pyc"'
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} "安装班级作业板主程序、运行环境和教师文档。不会覆盖或删除 data 数据文件夹。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "在桌面创建“班级作业板”快捷方式。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecAutostart} "登录 Windows 后自动启动班级作业板。以后可在软件“设置”中关闭。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

!insertmacro UninstallSections

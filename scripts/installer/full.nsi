Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"

!define APP_NAME "班级作业板"
!define APP_VERSION "1.1.0"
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
  Delete "$INSTDIR\app.py"
  Delete "$INSTDIR\app.pyc"
  Delete "$INSTDIR\班级作业板.exe"
  Delete "$INSTDIR\启动班级作业板.bat"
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
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\普通窗口模式.lnk" "$INSTDIR\普通窗口模式.bat" "" "$INSTDIR\assets\app.ico" 0 SW_SHOWNORMAL "" "以普通窗口模式启动"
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

VIProductVersion "1.1.0.0"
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
!define MUI_WELCOMEPAGE_TEXT "面向教室电子白板的作业发布与查看工具。$\r$\n$\r$\n本安装包不包含应用 Python 源码；所有作业、附件和设置都保存在数据文件夹 data 中。$\r$\n$\r$\n更新或重新安装不会删除已有的 data 文件夹。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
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
  StrCmp $INSTDIR "" 0 +2
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APP_ID}"
FunctionEnd

Function un.onInit
  SetShellVarContext current
FunctionEnd

Section "主程序（必需）" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  !insertmacro StopRunningApp
  !insertmacro RemoveProgramFiles
  File /r "${PAYLOAD}/*.*"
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

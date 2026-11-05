Unicode true
Target amd64-unicode
!include "MUI2.nsh"
!include "x64.nsh"

!ifndef PAYLOAD
  !error "Pass /DPAYLOAD=..."
!endif
!ifndef INSTALLER
  !error "Pass /DINSTALLER=..."
!endif
!ifndef APP_VERSION
  !error "Pass /DAPP_VERSION=..."
!endif
!ifndef FILE_VERSION
  !error "Pass /DFILE_VERSION=..."
!endif
!ifndef APP_NAME
  !define APP_NAME "CIF晶体结构建模软件"
!endif

Name "${APP_NAME} ${APP_VERSION}"
OutFile "${INSTALLER}"
InstallDir "$LOCALAPPDATA\Programs\CifBuilder"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "${FILE_VERSION}"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "FileDescription" "${APP_NAME} ${APP_VERSION} offline Windows x64 setup"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "LegalCopyright" "CIF Builder contributors; bundled dependencies retain their licenses"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "安装 ${APP_NAME} ${APP_VERSION}。$\r$\n$\r$\n适用于 Windows 10 / 11（64 位）。$\r$\n内置 Python 和运行依赖，安装后可离线使用，无需另行安装 Python。$\r$\n$\r$\n支持文本输入、关键词向导和 CIF / 报告输出。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\CIFBuilder.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 ${APP_NAME}"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "需要 Windows 10 / 11 的 64 位系统。"
    Abort
  ${EndIf}
  SetShellVarContext current
FunctionEnd

Section "CIF Builder" SEC_MAIN
  ; Clean recognized private payloads during upgrades so files excluded from a
  ; newer package do not survive from an older installation. User data lives
  ; in Documents / LOCALAPPDATA outside these two private directories.
  IfFileExists "$INSTDIR\BUILD_MANIFEST.json" 0 fresh_install
  IfFileExists "$INSTDIR\runtime\python313.dll" 0 clean_payload
  ; Request exclusive write access without writing any bytes. A loaded DLL may
  ; permit exclusive read access while still preventing replacement/deletion.
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\runtime\python313.dll", i 0x40000000, i 0, p 0, i 3, i 0, p 0) p.r0'
  StrCmp $0 -1 app_running
  System::Call 'kernel32::CloseHandle(p r0)'
  Goto clean_payload
  app_running:
    MessageBox MB_OK|MB_ICONEXCLAMATION "请先退出 ${APP_NAME} 及其查看窗口，再运行安装程序。" /SD IDOK
    Abort
  clean_payload:
    ClearErrors
    RMDir /r "$INSTDIR\app"
    RMDir /r "$INSTDIR\runtime"
    IfErrors cleanup_failed fresh_install
  cleanup_failed:
    MessageBox MB_OK|MB_ICONSTOP "旧版本文件正在使用或无法清理。请退出程序后重试，或安装到新文件夹。" /SD IDOK
    Abort
  fresh_install:
  ; beta.6 stored all hashes in JSON and SHA256SUMS; beta.7 uses one
  ; compressed index. Remove old bookkeeping on recognized upgrades too.
  Delete "$INSTDIR\BUILD_FILES.json.gz"
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}/*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}"
  CreateShortCut "$DESKTOP\${APP_NAME} ${APP_VERSION}.lnk" "$INSTDIR\CIFBuilder.exe"
  CreateShortCut "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}\${APP_NAME}.lnk" "$INSTDIR\CIFBuilder.exe"
  CreateShortCut "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}\安装自检.lnk" "$INSTDIR\CIFBuilder.exe" "--self-test"
  CreateShortCut "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}\使用说明.lnk" "$INSTDIR\使用说明.txt"
  CreateShortCut "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}\卸载.lnk" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "DisplayName" "${APP_NAME} ${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "DisplayIcon" "$INSTDIR\CIFBuilder.exe"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder" "NoRepair" 1
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\${APP_NAME} ${APP_VERSION}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME} ${APP_VERSION}"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CifBuilder"
  ; Generated structures and imported databases live outside the install tree.
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\runtime"
  Delete "$INSTDIR\CIFBuilder.exe"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\版本说明.md"
  Delete "$INSTDIR\软著准备说明.md"
  Delete "$INSTDIR\BUILD_MANIFEST.json"
  Delete "$INSTDIR\BUILD_FILES.json.gz"
  Delete "$INSTDIR\SHA256SUMS"
  Delete "$INSTDIR\THIRD_PARTY_NOTICES.txt"
  Delete "$INSTDIR\SIZE_OPTIMIZATION.json"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd

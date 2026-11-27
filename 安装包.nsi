; ══════════════════════════════════════════════════════════════════════
;  社群 AI 助手 · NSIS 安装包脚本
;  ══════════════════════════════════════════════════════════════════════
;
;  ⛔⛔⛔ **为什么必须用 NSIS 安装包，而不是裸 exe**（2026-11-24 实测数据）
;
;  实测 GitHub issue 计数（PyInstaller 打包物的误报统计）：
;      PyInstaller:  AV 88  / 病毒 107 / Defender 58
;      Nuitka:       AV 24  / 病毒  43 / Defender  0
;  → PyInstaller 打包物**几乎必然**被 Defender 拦一下
;
;  现实后果：商家下载一个陌生 exe，SmartScreen 弹红字 → **直接卸载**
;  → 所以第一版必须用 NSIS：
;      ① 有安装向导（像正经软件）
;      ② 有"发布者"信息位
;      ③ 有卸载入口（能装就能卸，信任感直接翻倍）
;      ④ 可选：自动加 Defender 排除项（需用户确认，别偷偷做）
;
;  ⛔ **绝不做的事**：静默添加 Defender 排除项、伪造签名、静默改防火墙
;     → 这些是恶意软件常见行为，做了就等于把自己变成病毒
;
;  用法：
;      makensis 安装包.nsi        （需先装 NSIS：https://nsis.sourceforge.io）
;
;  ──────────────────────────────────────────────────────────────────────
;  变量（构建时传入）：
;      /DVERSION=1.0.0
;      /DPUBLISHER=你的名字
;      /DICON=平台.ico            （可选）
; ──────────────────────────────────────────────────────────────────────

!ifndef VERSION
  !define VERSION "1.0.0"
!endif
!ifndef PUBLISHER
  !define PUBLISHER "社群 AI 助手"
!endif

!define APPNAME     "社群 AI 助手"
!define APPNAME_EN  "SocialGroupAI"
!define COMPANY     "社群 AI 助手"
!define EXEFILE     "社群AI助手.exe"

Name "${APPNAME}"
OutFile "..\..\..\Desktop\社群AI助手_${VERSION}_安装包.exe"
InstallDir "$PROGRAMFILES64\${APPNAME_EN}"
InstallDirRegKey HKLM "Software\${APPNAME_EN}" "InstallDir"
RequestExecutionLevel admin
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName"     "${APPNAME}"
VIAddVersionKey "CompanyName"     "${COMPANY}"
VIAddVersionKey "FileDescription" "社群内容 AI 生产与合规预检工具"
VIAddVersionKey "FileVersion"     "${VERSION}"
VIAddVersionKey "ProductVersion"  "${VERSION}"
VIAddVersionKey "LegalCopyright"  "© ${COMPANY}"

!include "MUI2.nsh"
!include "FileFunc.nsh"

!define MUI_ABORTWARNING
!define MUI_ICON "platform.ico"
!define MUI_UNICON "platform.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXEFILE}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Var StartMenuFolder

Section "安装核心程序" SecCore
  SectionIn RO
  SetOutPath "$INSTDIR"

  ; ⛔⛔⛔ **onedir 模式：整个文件夹一起装**（2026-11-24 实测）
  ;    打包已从 onefile 改成 onedir（onefile 冷启动 2 秒起，
  ;    每次解压到 %TEMP% + 杀软实时扫描 → 体感很慢）
  ;    onedir 免解压 → 启动快
  ;    代价：产物是"一个文件夹"而不是"一个 exe" → 安装包要 CopyFiles /R
  File /r "..\_打包\社群AI助手\*"

  ; ⛔ 数据目录（知识库 / 生成产物 / 设置）—— 放 APPDATA，
  ;    卸载时**保留**（商家的小图库和知识库不该被卸载掉）
  SetOutPath "$APPDATA\${APPNAME_EN}"
  CreateDirectory "$APPDATA\${APPNAME_EN}"
  CreateDirectory "$APPDATA\${APPNAME_EN}\knowledge"
  CreateDirectory "$APPDATA\${APPNAME_EN}\generated"

  WriteRegStr HKLM "Software\${APPNAME_EN}" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "Software\${APPNAME_EN}" "Version" "${VERSION}"

  ; ── 快捷方式 ──
  CreateDirectory "$SMPROGRAMS\${APPNAME}"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk" "$INSTDIR\社群AI助手\${EXEFILE}"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\卸载.lnk" "$INSTDIR\uninstall.exe"
  CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\社群AI助手\${EXEFILE}"

  ; ── 卸载器 ──
  WriteUninstaller "$INSTDIR\uninstall.exe"

  DetailPrint "本地服务只监听 127.0.0.1，不开放任何端口。"
SectionEnd

Section "开始菜单目录" SecStartMenu
  !insertmacro MUI_STARTMENU
SectionEnd

Section "卸载"
  ; ⛔ onedir：整个文件夹一起删
  RMDir /r "$INSTDIR\社群AI助手"
  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR"
  Delete "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk"
  Delete "$SMPROGRAMS\${APPNAME}\卸载.lnk"
  RMDir "$SMPROGRAMS\${APPNAME}"
  Delete "$DESKTOP\${APPNAME}.lnk"
  DeleteRegKey HKLM "Software\${APPNAME_EN}"
  ; ⚠️ 知识库和生成产物**故意保留**在 $APPDATA
  ;    （商家的商品图、沉淀的经验不该随卸载消失）
  DetailPrint "已保留您的商品图片与知识库（%APPDATA%\${APPNAME_EN}）。"
SectionEnd

LangString DESC_SecCore ${LANG_SIMPCHINESE} \
  "安装社群 AI 助手主体程序。$\r$\n$\r$\n$\r$\n注意：程序仅在本机运行（127.0.0.1），不联网、不上传任何数据。$\r$\n您的商品图片与知识库保存在用户目录，卸载时保留。"
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
!insertmacro MUI_DESCRIPTION_TEXT ${SecCore} $(DESC_SecCore)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

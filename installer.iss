; HG 一键安装脚本（Inno Setup 6）
; 版本号由 build_installer.py 通过 /dMyAppVersion 注入，唯一来源是 HG/version.py。
; 本文件由构建脚本自动补 UTF-8 BOM。

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "dist\HG"
#endif
#define MyAppName "HG"
#define MyAppExe "HG.exe"
#define MyAppPublisher "2199816672"
#define MyAppURL "https://github.com/2199816672/HG"

[Setup]
AppId={{C1E6A9D2-7F4B-4E0A-9C3D-6B2F5A8E1D74}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}.0
VersionInfoDescription={#MyAppName} 安装程序

PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\HG
DefaultGroupName=HG
DisableDirPage=auto
DisableProgramGroupPage=yes
AllowNoIcons=yes

SetupIconFile=HG\resources\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
WizardStyle=modern
ShowLanguageDialog=no

Compression=lzma2/max
SolidCompression=yes
OutputDir=dist\installer
OutputBaseFilename=HG-Setup-v{#MyAppVersion}

CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "chinesesimplified"; MessagesFile: "packaging\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "HG_Backups\*,*.log,*.part,使用说明.txt.bak"

[Icons]
Name: "{group}\HG"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\卸载 HG"; Filename: "{uninstallexe}"
Name: "{autodesktop}\HG"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "立即启动 HG"; Flags: nowait postinstall skipifsilent

[Code]
function RestartAfterUpgrade(): Boolean;
begin
  Result := CompareText(ExpandConstant('{param:RESTARTAPP|0}'), '1') = 0;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ErrorCode: Integer;
begin
  if (CurStep = ssDone) and RestartAfterUpgrade() then
    Exec(ExpandConstant('{app}\{#MyAppExe}'), '',
         ExpandConstant('{app}'), SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

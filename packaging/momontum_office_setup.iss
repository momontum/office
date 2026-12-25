; P299: momontum/office Windows 10 x64 Inno Setup 安装包脚本 (v3.5.0)
#define MyAppName "Momontum Ops Workbench"
#define MyAppVersion "5.8.0"
#define MyAppPublisher "momontum/office"
#define MyAppExeName "MomontumOpsWorkbench.exe"

[Setup]
AppId={{8F4E2D90-6C3B-4B7A-9F1E-202603500100}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\MomontumOpsWorkbench
DefaultGroupName={#MyAppName}
OutputDir=..\dist\installer
OutputBaseFilename=MomontumOpsWorkbench-Setup-v{#MyAppVersion}-win64
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"
Name: "autostart"; Description: "Start minimized to system tray on Windows logon"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\WINDOWS_OPS_MANUAL.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\scripts\manage_windows_service.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\docs\CAMERA_INTEGRATION.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MomontumOpsWorkbench"; ValueData: """{app}\{#MyAppExeName}"" --start-minimized --host 127.0.0.1 --port 8765"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent

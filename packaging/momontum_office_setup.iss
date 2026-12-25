; P419: per-user Windows x64 installer. Runtime data is never packaged or deleted.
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
MinVersion=10.0
WizardStyle=modern
AppMutex=Local\MomontumOpsWorkbench-Application-v1
SetupMutex=Local\MomontumOpsWorkbench-Setup-v1
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
AllowNetworkDrive=no
AllowUNCPath=no
AllowRootDirectory=no
InfoBeforeFile=INSTALL_NOTICE.txt
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\WINDOWS_OPS_MANUAL.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\scripts\manage_windows_service.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\docs\CAMERA_INTEGRATION.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Local backup and recovery"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--recovery"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunName = 'MomontumOpsWorkbench';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F4E2D90-6C3B-4B7A-9F1E-202603500100}_is1';

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  TargetDir, PreviousDir: String;
begin
  Result := '';
  TargetDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if CheckForMutexes('Local\MomontumOpsWorkbench-Application-v1') then
    Result := 'Close all Office processes (including the system tray and recovery tool) first.'
  else if FileExists(AddBackslash(TargetDir) + 'portable.flag') then
    Result := 'This is a portable Office folder. Select a separate installation directory.'
  else if CompareText(TargetDir, RemoveBackslashUnlessRoot(ExpandConstant('{localappdata}\MomontumOpsWorkbench'))) = 0 then
    Result := 'Select a program directory, not the Office data directory.'
  else if RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', PreviousDir) then
  begin
    if (PreviousDir <> '') and (CompareText(TargetDir, RemoveBackslashUnlessRoot(PreviousDir)) <> 0) then
      Result := 'An installed copy already exists. Upgrade in its original folder or uninstall it first.';
  end;
end;

function OwnsRunValue(Command: String): Boolean;
var
  Prefix: String;
begin
  Prefix := '"' + ExpandConstant('{app}\{#MyAppExeName}') + '"';
  Command := Trim(Command);
  Result := CompareText(Copy(Command, 1, Length(Prefix)), Prefix) = 0;
  if Result and (Length(Command) > Length(Prefix)) then
    Result := Command[Length(Prefix) + 1] = ' ';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { Do not remove portable/alternate installations' autostart entry. }
    if RegQueryStringValue(HKCU, RunKey, RunName, Command) and OwnsRunValue(Command) then
      RegDeleteValue(HKCU, RunKey, RunName);
  end;
end;

; Per-user installer. No administrator rights. build.py passes the values.
#ifndef Rehearsal
  #define AppName "System Factory"
  #define Id "{{6B0B7D0C-6E5B-4C39-9C6D-2F0D7A2E51B4}"
#else
  #define AppName "System Factory Rehearsal"
  #define Id "{{D7A1D1B5-0A43-4C58-8E2F-5B7C7B1F6E90}"
#endif

[Setup]
AppId={#Id}
AppName={#AppName}
AppVersion={#Version}
AppVerName={#AppName} {#Version}
AppPublisher=Whitesun123
AppPublisherURL=https://github.com/Whitesun123/system-factory
AppUpdatesURL=https://github.com/Whitesun123/system-factory/releases
VersionInfoVersion={#FileVersion}
DefaultDirName={autopf}\{#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#Out}
OutputBaseFilename={#Name}
SetupIconFile={#Source}\icon.ico
UninstallDisplayIcon={app}\System Factory.exe
UninstallDisplayName={#AppName}
LicenseFile={#Source}\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; every window of an installed copy holds this name while it is open (Program.cs), so its files are not replaced under it
#ifndef Rehearsal
AppMutex=SystemFactoryProgram
#endif
CloseApplications=no
#ifdef Sign
SignTool=sf
SignedUninstaller=yes
#endif

[InstallDelete]
; the program folder holds nothing of the person's; files of the version before must not stay among the new ones
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
; only the two folders of the program. The data folder is somewhere else and is never touched
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\runtime"

#ifndef Rehearsal
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\System Factory.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\System Factory.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\System Factory.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
#endif

[Messages]
ConfirmUninstall=Remove %1? Your data folder and the API keys in Windows Credential Manager are kept.

[Code]
function HoldsSomethingElse(Folder: String): Boolean;
var Found: TFindRec;
begin
  Result := False;
  if FileExists(Folder + '\System Factory.exe') or not FindFirst(Folder + '\*', Found) then exit;
  try
    repeat
      if (Found.Name <> '.') and (Found.Name <> '..') then Result := True;
    until Result or not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

{ An update empties "app" and "runtime" in the program folder: never in a folder of somebody else. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if HoldsSomethingElse(ExpandConstant('{app}')) then
    Result := 'This folder already holds other files. Go back and choose an empty or a new folder.';
end;

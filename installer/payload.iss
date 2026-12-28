#ifndef PayloadDir
  #define PayloadDir "..\build\payload"
#endif
#ifndef OutputPath
  #define OutputPath "..\build\installer-output"
#endif

; Separate, signed extract-only managed update payload. No uninstaller,
; shortcuts, registry changes, startup, config, USB drivers or live data.
[Setup]
AppId={{3AA8C7EA-D227-4573-A325-6D1172E2C82C}
AppName=DualSky managed update payload
AppVersion=1.4.4-alpha.2
AppPublisher=Memeverze
DefaultDirName={tmp}\DualSkyUpdatePayload
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Uninstallable=no
CreateUninstallRegKey=no
UsePreviousAppDir=no
UsePreviousTasks=no
DisableProgramGroupPage=yes
DisableReadyPage=yes
CloseApplications=no
RestartApplications=no
OutputDir={#OutputPath}
OutputBaseFilename=DualSky-1.4.4-Alpha.2-Update-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  { Only a fresh extraction location is allowed. }
  if DirExists(WizardDirValue) then
    Result := 'Update payload destination must be a new directory. Use the DualSky offline update helper.';
end;

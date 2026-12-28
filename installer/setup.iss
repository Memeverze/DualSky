#ifndef StageDir
  #define StageDir "..\build\installer-stage"
#endif
#ifndef OutputPath
  #define OutputPath "..\build\installer-output"
#endif

[Setup]
AppId={{20B5E6E8-1214-44CB-9E0B-1DEF0C0DFB42}
AppName=DualSky
AppVersion=1.4.4-alpha.4
AppPublisher=Memeverze
AppPublisherURL=https://github.com/Memeverze/DualSky
AppSupportURL=https://github.com/Memeverze/DualSky/issues
DefaultDirName={localappdata}\Programs\DualSky
DefaultGroupName=DualSky
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableWelcomePage=yes
UsePreviousAppDir=yes
AllowNoIcons=yes
CloseApplications=no
RestartApplications=no
OutputDir={#OutputPath}
OutputBaseFilename=DualSky-1.4.4-Alpha.4-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#StageDir}\web\icons\dualsky.ico
UninstallDisplayIcon={app}\web\icons\dualsky.ico
InfoBeforeFile={#StageDir}\INSTALL.txt
SetupLogging=yes

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
Name: activateprototype; Description: "Switch an existing stock-decoder configuration to DualSky1090 (backs up config first)"

[Files]
Source: "{#StageDir}\*.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\*.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\*.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\*.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\INSTALL.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\package-manifest.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#StageDir}\aircraft_registry.csv"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#StageDir}\web\*"; DestDir: "{app}\web"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\installer\*.py"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "{#StageDir}\tests\*"; DestDir: "{app}\tests"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\decoder\dump1090-dualsky.exe"; DestDir: "{app}\decoder"; Flags: ignoreversion
Source: "{#StageDir}\decoder\*.dll"; DestDir: "{app}\decoder"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#StageDir}\decoder\README.md"; DestDir: "{app}\decoder"; Flags: ignoreversion

[Icons]
Name: "{group}\DualSky"; Filename: "{app}\Start-DualSky.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\web\icons\dualsky.ico"
Name: "{group}\Uninstall DualSky"; Filename: "{uninstallexe}"
Name: "{autodesktop}\DualSky"; Filename: "{app}\Start-DualSky.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\web\icons\dualsky.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\Start-DualSky.cmd"; Description: "Launch DualSky"; WorkingDir: "{app}"; Flags: postinstall shellexec skipifsilent; Check: CanLaunch

[Code]
var
  MigrationOK: Boolean;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
begin
  Result := '';
  { Do not stop or kill either receiver or manager. Require a clean stop. }
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "try { $p = Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $_.Name -match ''^(python|pythonw|py)\.exe$'' -and $_.CommandLine -match ''(dualsky|service_host)\.py'' }; if ($p) { exit 20 } } catch { exit 21 }; exit 0"',
    '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then
    Result := 'Could not check for a running DualSky process. Stop DualSky and retry.'
  else if ExitCode = 20 then
    Result := 'DualSky is still running. Stop the console or Windows service, wait for the decoders to stop, then retry.'
  else if ExitCode <> 0 then
    Result := 'Could not verify that DualSky has stopped. No files were updated. Check Windows WMI and retry.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ExitCode: Integer;
begin
  if CurStep = ssPostInstall then begin
    MigrationOK := True;
    if WizardIsTaskSelected('activateprototype') then begin
      if not Exec(ExpandConstant('{app}\python\python.exe'),
        '"' + ExpandConstant('{app}\installer\upgrade_config.py') + '" "' + ExpandConstant('{app}\config.json') + '"',
        ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ExitCode) then
        MigrationOK := False
      else if ExitCode <> 0 then
        MigrationOK := False;
      if not MigrationOK then
        SuppressibleMsgBox('DualSky was installed but its existing configuration could not be migrated. It was not replaced. Inspect config.json before launching.', mbError, MB_OK, IDOK);
    end;
  end;
end;

function InitializeUninstall(): Boolean;
var
  ExitCode: Integer;
begin
  Result := True;
  { Do not orphan an automatic-start service registration. }
  if Exec(ExpandConstant('{sys}\sc.exe'), 'query DualSky', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0) then begin
    SuppressibleMsgBox('Remove the optional DualSky Windows service using Remove-DualSkyService.ps1 before uninstalling. Your data is retained.', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;

function CanLaunch(): Boolean;
begin
  Result := MigrationOK;
end;

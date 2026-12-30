; Inno Setup 6. Aufruf über build.py, das vorher den Ordner build\app füllt.
#ifndef Version
  #error Bitte mit python installer/build.py bauen
#endif

[Setup]
AppId={{7C0A6E0B-52E1-4C0B-9B0B-3E5D3C1B7A61}
AppName=myRaceEngineer
AppVersion={#Version}
AppPublisher=Heiko Thiery
AppPublisherURL=https://github.com/hthiery/myRaceEngineer
AppCopyright=© 2026 Heiko Thiery
VersionInfoVersion={#Numeric}
; Nur für diesen Benutzer: braucht keine Administratorrechte
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\myRaceEngineer
DisableDirPage=auto
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE.md
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=build\app\myRaceEngineer.ico
UninstallDisplayIcon={app}\myRaceEngineer.ico
UninstallDisplayName=myRaceEngineer
OutputDir=dist
OutputBaseFilename=myRaceEngineer-Setup-{#Version}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Das Beenden übernimmt quit.py: Die App hat kein Fenster, das Windows schließen könnte
CloseApplications=no

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
de.Autostart=Mit Windows starten
en.Autostart=Start with Windows
de.Licenses=Lizenzen
en.Licenses=Licences
de.StillRunning=myRaceEngineer läuft noch und ließ sich nicht beenden. Bitte über das Symbol neben der Uhr beenden und noch einmal versuchen.
en.StillRunning=myRaceEngineer is still running and could not be closed. Please quit it from the icon next to the clock and try again.
de.DataStays=Deine Einstellungen und Aufzeichnungen bleiben erhalten. Sie liegen hier:
en.DataStays=Your settings and recordings are kept. You will find them here:

[Tasks]
Name: "desktop"; Description: "{cm:CreateDesktopIcon}"
Name: "autostart"; Description: "{cm:Autostart}"; Flags: unchecked

[InstallDelete]
; Reste einer älteren Version, etwa nicht mehr benutzte Pakete. Eigene Daten liegen nicht im Programmordner
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\Lizenzen"

[Files]
Source: "build\app\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\myRaceEngineer"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m myraceengineer app"; WorkingDir: "{app}"; IconFilename: "{app}\myRaceEngineer.ico"
Name: "{autodesktop}\myRaceEngineer"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m myraceengineer app"; WorkingDir: "{app}"; IconFilename: "{app}\myRaceEngineer.ico"; Tasks: desktop
Name: "{userstartup}\myRaceEngineer"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m myraceengineer app"; WorkingDir: "{app}"; IconFilename: "{app}\myRaceEngineer.ico"; Tasks: autostart

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m myraceengineer app"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,myRaceEngineer}"; Flags: nowait postinstall skipifsilent
; Update aus der App heraus (update_install.py): danach läuft sie wieder; die offene Seite verbindet sich von selbst
Filename: "{app}\python\pythonw.exe"; Parameters: "-m myraceengineer app --no-browser --port {param:update|8765}"; WorkingDir: "{app}"; Flags: nowait; Check: Updating

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"

[Code]
var
  Installed: Boolean;

function Updating(): Boolean;
begin
  Result := StrToIntDef(ExpandConstant('{param:update|0}'), 0) > 0;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    Installed := True;
end;

// Ein gescheitertes Update soll die App nicht beendet zurücklassen; läuft sie noch, endet der zweite Start von selbst
procedure DeinitializeSetup();
var
  Code: Integer;
begin
  if Updating() and not Installed then
    try
      Exec(ExpandConstant('{app}\python\pythonw.exe'), ExpandConstant('-m myraceengineer app --no-browser --port {param:update|8765}'), ExpandConstant('{app}'), SW_HIDE, ewNoWait, Code);
    except
      // {app} steht noch nicht fest: Dann hat das Setup auch nichts beendet
    end;
end;

function QuitApp(): Boolean;
var
  Code: Integer;
begin
  Result := True;
  if FileExists(ExpandConstant('{app}\quit.py')) and FileExists(ExpandConstant('{app}\python\pythonw.exe')) then
    if Exec(ExpandConstant('{app}\python\pythonw.exe'), '"' + ExpandConstant('{app}\quit.py') + '"', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code) then
      Result := Code = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if QuitApp() then
    Result := ''
  else
    Result := CustomMessage('StillRunning');
end;

function InitializeUninstall(): Boolean;
begin
  Result := QuitApp();
  if not Result then
    SuppressibleMsgBox(CustomMessage('StillRunning'), mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(ExpandConstant('{localappdata}\myRaceEngineer')) then
    SuppressibleMsgBox(CustomMessage('DataStays') + #13#10 + ExpandConstant('{localappdata}\myRaceEngineer'), mbInformation, MB_OK, IDOK);
end;

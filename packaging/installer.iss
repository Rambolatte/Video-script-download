; Installer (Inno Setup). Aufruf: ISCC /DAppVersion=1.0.0 packaging\installer.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Video Script Download"

[Setup]
AppId={{6E0D5F0B-3C0F-4B52-9C1E-7B7F2B1E5A42}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
; Pro Benutzer installiert: braucht keine Admin-Rechte, und yt-dlp darf sich selbst aktualisieren.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=VideoScriptDownload-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\VideoScriptDownload.exe

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; Reste einer älteren Version entfernen.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\tools"

[Files]
Source: "..\dist\VideoScriptDownload\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\VideoScriptDownload.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\VideoScriptDownload.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoScriptDownload.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Nach einem Update aus der App heraus die neue Version gleich wieder öffnen.
Filename: "{app}\VideoScriptDownload.exe"; Flags: nowait; Check: IsUpdate

[UninstallDelete]
Type: filesandordirs; Name: "{app}\tools"

[Code]
{ Die App startet den Installer mit /UPDATE=1 und beendet sich dann. }
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function InitializeSetup: Boolean;
var
  I: Integer;
begin
  if IsUpdate then
    for I := 1 to 60 do
    begin
      if not CheckForMutexes('VideoScriptDownloadRunning') then
        Break;
      Sleep(500);
    end;
  Result := True;
end;

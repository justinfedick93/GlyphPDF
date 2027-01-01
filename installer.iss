; Inno Setup script for Glyph. Builds dist\Glyph_Setup.exe from dist\Glyph.exe.
; Installs into Program Files for everyone on the computer, so it needs administrator
; approval. Glyph runs this same installer silently (with /RELAUNCH=1) to update itself.

#define AppVersion GetEnv("GLYPH_VERSION")
#if AppVersion == ""
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{B6B0E7B2-6F0C-4E7B-9C1B-7A1D4C3E5F21}
AppName=Glyph
AppVersion={#AppVersion}
AppPublisher=ATLAS Projects
DefaultDirName={autopf}\Glyph
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=dist
OutputBaseFilename=Glyph_Setup
SetupIconFile=glyph.ico
UninstallDisplayIcon={app}\Glyph.exe
UninstallDisplayName=Glyph
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
SetupMutex=GlyphSetupRunning
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Files]
Source: "dist\Glyph.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Glyph"; Filename: "{app}\Glyph.exe"
Name: "{autodesktop}\Glyph"; Filename: "{app}\Glyph.exe"; Tasks: desktopicon

[Registry]
; "Open with Glyph" on PDFs. The default PDF program is not changed.
Root: HKA; Subkey: "Software\Classes\Applications\Glyph.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Glyph.exe"" ""%1"""; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph"; ValueType: string; ValueName: ""; ValueData: "Open with Glyph"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Glyph.exe"" ""%1"""

[Run]
Filename: "{app}\Glyph.exe"; Description: "Start Glyph"; Flags: nowait postinstall skipifsilent runasoriginaluser
; after an update: start Glyph again as the normal user, not as administrator
Filename: "{app}\Glyph.exe"; Flags: nowait runasoriginaluser; Check: WantRelaunch

[Code]
function WantRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

{ Any Glyph window still open is asked to close, as if its X were clicked, so it
  saves first. Windows can hold Glyph.exe for a few seconds after that, so wait
  until it can be written (20 seconds at most). CloseApplications=force is the
  last resort for a copy that never answers. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Exe: String;
  Tries: Integer;
  Code: Integer;
  Stream: TFileStream;
  Released: Boolean;
begin
  Result := '';
  Exe := ExpandConstant('{app}\Glyph.exe');
  Released := not FileExists(Exe);
  if not Released then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM Glyph.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Tries := 0;
  while (not Released) and (Tries < 40) do
  begin
    try
      Stream := TFileStream.Create(Exe, fmOpenReadWrite);
      Stream.Free;
      Released := True;
    except
      Sleep(500);
      Tries := Tries + 1;
    end;
  end;
end;

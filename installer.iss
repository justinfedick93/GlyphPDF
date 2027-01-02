; Inno Setup script for GlyphPDF. Builds dist\GlyphPDF_Setup.exe from dist\GlyphPDF.exe.
; Installs into Program Files for everyone on the computer, so it needs administrator
; approval. GlyphPDF runs this same installer silently (with /RELAUNCH=1) to update itself.
;
; Until 1.8.8 the program was called Glyph. The AppId is unchanged, so an installed Glyph
; updates into GlyphPDF, and everything under the old name is removed.

#define AppVersion GetEnv("GLYPH_VERSION")
#if AppVersion == ""
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{B6B0E7B2-6F0C-4E7B-9C1B-7A1D4C3E5F21}
AppName=GlyphPDF
AppVersion={#AppVersion}
AppPublisher=Atlas Endeavour Projects
AppPublisherURL=https://atlasendeavour.ca
AppSupportURL=https://atlasendeavour.ca/docs/glyphpdf/
AppUpdatesURL=https://atlasendeavour.ca/releases/#glyphpdf
DefaultDirName={autopf}\GlyphPDF
UsePreviousAppDir=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
UsedUserAreasWarning=no
ChangesAssociations=yes
OutputDir=dist
OutputBaseFilename=GlyphPDF_Setup
SetupIconFile=glyph.ico
UninstallDisplayIcon={app}\GlyphPDF.exe
UninstallDisplayName=GlyphPDF
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
SetupMutex=GlyphSetupRunning
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[InstallDelete]
; the program under its old name
Type: files; Name: "{autopf}\Glyph\Glyph.exe"
Type: files; Name: "{autopf}\Glyph\unins000.exe"
Type: files; Name: "{autopf}\Glyph\unins000.dat"
Type: dirifempty; Name: "{autopf}\Glyph"
Type: files; Name: "{autoprograms}\Glyph.lnk"
Type: files; Name: "{autodesktop}\Glyph.lnk"
; copies that installed themselves for one user (1.8.4 and older)
Type: files; Name: "{localappdata}\Programs\Glyph\Glyph.exe"
Type: files; Name: "{localappdata}\Programs\Glyph\Glyph.previous.exe"
Type: dirifempty; Name: "{localappdata}\Programs\Glyph"
Type: files; Name: "{userprograms}\Glyph.lnk"
Type: files; Name: "{userdesktop}\Glyph.lnk"

[Files]
Source: "dist\GlyphPDF.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\GlyphPDF"; Filename: "{app}\GlyphPDF.exe"
Name: "{autodesktop}\GlyphPDF"; Filename: "{app}\GlyphPDF.exe"; Tasks: desktopicon

[Registry]
; entries under the old name
Root: HKA; Subkey: "Software\Classes\Applications\Glyph.exe"; Flags: deletekey
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph"; Flags: deletekey
Root: HKCU; Subkey: "Software\Classes\Applications\Glyph.exe"; Flags: deletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph"; Flags: deletekey

; right-click a PDF: "Open with GlyphPDF"
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\GlyphPDF"; ValueType: string; ValueName: ""; ValueData: "Open with GlyphPDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\GlyphPDF"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\GlyphPDF.exe"",0"
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\GlyphPDF\command"; ValueType: string; ValueName: ""; ValueData: """{app}\GlyphPDF.exe"" ""%1"""

; GlyphPDF in the "Open with" list, and offered in Settings > Default apps.
; The default PDF program is not changed.
Root: HKA; Subkey: "Software\Classes\GlyphPDF.pdf"; ValueType: string; ValueName: ""; ValueData: "PDF document"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\GlyphPDF.pdf\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\GlyphPDF.exe"",0"
Root: HKA; Subkey: "Software\Classes\GlyphPDF.pdf\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\GlyphPDF.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "GlyphPDF.pdf"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\GlyphPDF.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "GlyphPDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\GlyphPDF.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\GlyphPDF.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\GlyphPDF.exe"" ""%1"""
; the key under the name used up to 1.16.0
Root: HKA; Subkey: "Software\ATLAS Projects\GlyphPDF"; ValueType: none; Flags: deletekey
Root: HKA; Subkey: "Software\Atlas Endeavour Projects\GlyphPDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Atlas Endeavour Projects\GlyphPDF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "GlyphPDF"
Root: HKA; Subkey: "Software\Atlas Endeavour Projects\GlyphPDF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "PDF viewer, map markup and field mapping"
Root: HKA; Subkey: "Software\Atlas Endeavour Projects\GlyphPDF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "GlyphPDF.pdf"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "GlyphPDF"; ValueData: "Software\Atlas Endeavour Projects\GlyphPDF\Capabilities"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\GlyphPDF.exe"; Description: "Start GlyphPDF"; Flags: nowait postinstall skipifsilent runasoriginaluser
; after an update: start GlyphPDF again as the normal user, not as administrator
Filename: "{app}\GlyphPDF.exe"; Flags: nowait runasoriginaluser; Check: WantRelaunch

[Code]
function WantRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

{ Ask every open window of one program to close, as if its X were clicked, so it
  saves first. Windows can hold the file for a few seconds after that, so wait until
  it can be written (20 seconds at most). CloseApplications=force is the last resort
  for a copy that never answers. }
procedure CloseProgram(Path: String);
var
  Tries: Integer;
  Code: Integer;
  Stream: TFileStream;
  Released: Boolean;
begin
  Released := not FileExists(Path);
  if not Released then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM ' + ExtractFileName(Path), '', SW_HIDE, ewWaitUntilTerminated, Code);
  Tries := 0;
  while (not Released) and (Tries < 40) do
  begin
    try
      Stream := TFileStream.Create(Path, fmOpenReadWrite);
      Stream.Free;
      Released := True;
    except
      Sleep(500);
      Tries := Tries + 1;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  CloseProgram(ExpandConstant('{app}\GlyphPDF.exe'));
  CloseProgram(ExpandConstant('{autopf}\Glyph\Glyph.exe'));
  CloseProgram(ExpandConstant('{localappdata}\Programs\Glyph\Glyph.exe'));
end;

procedure CurStepChanged(Step: TSetupStep);
begin
  if Step = ssPostInstall then
    RegDeleteKeyIfEmpty(HKA, 'Software\ATLAS Projects');
end;

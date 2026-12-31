; Inno Setup script for Glyph. Builds dist\Glyph_Setup.exe from dist\Glyph.exe.
; Installs for the current user only (no administrator password) into the same
; folder Glyph's own updater uses, so installed copies can keep updating themselves.

#define AppVersion GetEnv("GLYPH_VERSION")
#if AppVersion == ""
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{B6B0E7B2-6F0C-4E7B-9C1B-7A1D4C3E5F21}
AppName=Glyph
AppVersion={#AppVersion}
AppPublisher=ATLAS Projects
DefaultDirName={localappdata}\Programs\Glyph
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=Glyph_Setup
SetupIconFile=glyph.ico
UninstallDisplayIcon={app}\Glyph.exe
UninstallDisplayName=Glyph
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Files]
Source: "dist\Glyph.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Glyph"; Filename: "{app}\Glyph.exe"
Name: "{userdesktop}\Glyph"; Filename: "{app}\Glyph.exe"; Tasks: desktopicon

[Registry]
; "Open with Glyph" on PDFs for this user. The default PDF program is not changed.
Root: HKCU; Subkey: "Software\Classes\Applications\Glyph.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Glyph.exe"" ""%1"""; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph"; ValueType: string; ValueName: ""; ValueData: "Open with Glyph"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Glyph\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Glyph.exe"" ""%1"""

[Run]
Filename: "{app}\Glyph.exe"; Description: "Start Glyph"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\Glyph.previous.exe"

param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$progId = 'AtlasEndeavour.GlyphPDF'
$classes = 'HKCU:\Software\Classes'
$exe = Join-Path $PSScriptRoot 'dist\GlyphPDF.exe'
$prog = Join-Path $classes $progId
$menu = Join-Path $classes 'SystemFileAssociations\.pdf\shell\GlyphPDF'
$openWith = Join-Path $classes '.pdf\OpenWithProgids'
$apps = Join-Path $classes 'Applications\GlyphPDF.exe'
function Remove-Key($path) { if (Test-Path $path) { Remove-Item -LiteralPath $path -Recurse -Force } }
if ($Uninstall) {
  Remove-Key $menu
  Remove-Key $prog
  Remove-Key $apps
  if (Test-Path $openWith) { Remove-ItemProperty -LiteralPath $openWith -Name $progId -ErrorAction SilentlyContinue }
  Write-Host 'GlyphPDF shell integration removed (current user).'
  exit 0
}
if (!(Test-Path $exe)) { throw "Build the EXE first: $exe" }
$exe = (Resolve-Path $exe).Path
$quoted = '"' + $exe + '"'
New-Item -Path $prog -Force | Out-Null
Set-Item -Path $prog -Value 'PDF Document (GlyphPDF)'
New-Item -Path "$prog\DefaultIcon" -Force | Out-Null
Set-Item -Path "$prog\DefaultIcon" -Value "$quoted,0"
New-Item -Path "$prog\shell\open\command" -Force | Out-Null
Set-Item -Path "$prog\shell\open\command" -Value "$quoted `"%1`""
New-Item -Path $menu -Force | Out-Null
Set-Item -Path $menu -Value 'Open with GlyphPDF'
New-ItemProperty -Path $menu -Name Icon -Value "$quoted,0" -PropertyType String -Force | Out-Null
New-Item -Path "$menu\command" -Force | Out-Null
Set-Item -Path "$menu\command" -Value "$quoted `"%1`""
New-Item -Path $openWith -Force | Out-Null
New-ItemProperty -Path $openWith -Name $progId -Value '' -PropertyType String -Force | Out-Null
New-Item -Path "$apps\shell\open\command" -Force | Out-Null
Set-Item -Path "$apps\shell\open\command" -Value "$quoted `"%1`""
Write-Host "Installed for current user: $exe"
Write-Host 'Right-click a PDF and choose Open with GlyphPDF (Windows 11: Show more options if needed).'
Write-Host 'This does NOT change your default PDF application.'

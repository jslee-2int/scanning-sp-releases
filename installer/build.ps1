# Build ScanningSP.exe (PyInstaller, onedir) and the installer (Inno Setup).
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1
# Output: installer\dist\ScanningSP-Setup-<version>.exe
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Root = Split-Path $Here -Parent
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Build = Join-Path $Here "build"

$Version = (Select-String -Path (Join-Path $Root "scanner\__init__.py") -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "== Scanning SP $Version"

$Iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
          "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) { throw "Inno Setup 6 (ISCC.exe) not found" }

# Windows version resource for the exe
New-Item -ItemType Directory -Force $Build | Out-Null
$v = ($Version.Split(".") + @("0", "0", "0"))[0..3] -join ", "
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($v), prodvers=($v)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'Bright Quantum'),
    StringStruct('FileDescription', 'Scanning SP - Camera & Stage'),
    StringStruct('FileVersion', '$Version'),
    StringStruct('ProductName', 'Scanning SP'),
    StringStruct('ProductVersion', '$Version'),
    StringStruct('OriginalFilename', 'ScanningSP.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | ForEach-Object { [IO.File]::WriteAllText((Join-Path $Build "version_info.txt"), $_) }  # no BOM

Write-Host "== PyInstaller"
& $Python -m PyInstaller (Join-Path $Here "scanning_sp.spec") --noconfirm --clean `
    --distpath (Join-Path $Build "dist") --workpath (Join-Path $Build "work")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "== Inno Setup"
& $Iscc "/DAppVersion=$Version" /Q (Join-Path $Here "scanning_sp.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }

Get-ChildItem (Join-Path $Here "dist\ScanningSP-Setup-$Version.exe") |
    ForEach-Object { Write-Host ("== {0}  ({1:N1} MB)" -f $_.FullName, ($_.Length / 1MB)) }

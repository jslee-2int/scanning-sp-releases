# Build and publish a release to the License Hub server (update feed + download page).
#   powershell -ExecutionPolicy Bypass -File installer\release.ps1 [-GitHub]
# Needs: clean git tree, release notes in installer\release_notes\<version>.md, and a License
# Hub API token (web admin > 설정 > API 토큰) in $env:LICENSE_HUB_TOKEN or ~\.license-hub-token.
# -GitHub also publishes to the old GitHub release repo — needed while installs of 1.4.0 or
# older (which still check GitHub for updates) should receive this version.
# Tags the source repo with v<ver>.
param([switch]$GitHub)

$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Root = Split-Path $Here -Parent
$Hub = "https://ls.2int.duckdns.org"
$Product = "ssp_program"
$ReleaseRepo = "jslee-2int/scanning-sp-releases"
$Git = "C:\Program Files\Git\cmd\git.exe"
$Gh = "C:\Program Files\GitHub CLI\gh.exe"
$Curl = "$env:SystemRoot\System32\curl.exe"

$Version = (Select-String -Path (Join-Path $Root "scanner\__init__.py") -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
$Tag = "v$Version"
$Notes = Join-Path $Here "release_notes\$Version.md"
if (-not (Test-Path $Notes)) { throw "release notes missing: $Notes" }
if (& $Git -C $Root status --porcelain --untracked-files=no) { throw "uncommitted changes in $Root — commit first" }

$Token = $env:LICENSE_HUB_TOKEN
$TokenFile = Join-Path $HOME ".license-hub-token"
if (-not $Token -and (Test-Path $TokenFile)) { $Token = (Get-Content $TokenFile -Raw).Trim() }
if (-not $Token) { throw "License Hub API token missing: set `$env:LICENSE_HUB_TOKEN or write it to $TokenFile" }

$published = Invoke-RestMethod "$Hub/api/v1/releases?product=$Product"
if ($published | Where-Object { $_.tag_name -eq $Tag }) { throw "$Tag already released on $Hub — bump __version__" }
if ($GitHub) {
    $ErrorActionPreference = "Continue"  # gh writes "release not found" to stderr
    & $Gh release view $Tag --repo $ReleaseRepo 2>&1 | Out-Null
    $exists = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if ($exists) { throw "$Tag already released on $ReleaseRepo" }
}

& (Join-Path $Here "build.ps1")

$Exe = Join-Path $Here "dist\ScanningSP-Setup-$Version.exe"
$hash = (Get-FileHash $Exe -Algorithm SHA256).Hash.ToLower()
Write-Host "== sha256 $hash"

Write-Host "== License Hub $Hub ($Product $Version)"
# curl.exe streams the file; the server re-hashes the upload and rejects a mismatch.
# notes=<file sends the file's UTF-8 bytes as the field value.
$resp = & $Curl --silent --show-error --fail-with-body `
    -H "Authorization: Bearer $Token" `
    -F "product=$Product" -F "version=$Version" -F "publish=1" -F "sha256=$hash" `
    -F "notes=<$Notes" -F "file=@$Exe" `
    "$Hub/api/v1/releases"
if ($LASTEXITCODE -ne 0) { throw "upload failed: $resp" }
$feed = Invoke-RestMethod "$Hub/api/v1/releases/latest?product=$Product"
if ($feed.tag_name -ne $Tag) { throw "update feed shows $($feed.tag_name), expected $Tag" }
Write-Host "== feed ok: $($feed.assets[0].browser_download_url)"

if ($GitHub) {
    $Sha = "$Exe.sha256"
    [IO.File]::WriteAllText($Sha, "$hash  $(Split-Path $Exe -Leaf)`n")
    Write-Host "== GitHub release $Tag on $ReleaseRepo (for installs of 1.4.0 and older)"
    & $Gh release create $Tag $Exe $Sha --repo $ReleaseRepo --title "Scanning SP $Version" --notes-file $Notes
    if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
}

& $Git -C $Root tag -a $Tag -m "Scanning SP $Version"
& $Git -C $Root push origin $Tag
Write-Host "== done: $Hub/p/$Product"

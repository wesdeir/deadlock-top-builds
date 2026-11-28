# Compiles the mod with the community Source 2 compiler (Reduced CSDK) and packs it into a VPK.
#
#   .\scripts\build.ps1 -SiteUrl https://<user>.github.io/<repo>/
#   .\scripts\build.ps1 -SiteUrl ... -Install          # also copy into the game's addons folder
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$SiteUrl,
  [string]$Csdk = "C:\Reduced_CSDK_13",
  [switch]$Install,
  [string]$Addons = "E:\SteamLibrary\steamapps\common\Deadlock\game\citadel\addons",
  [ValidateRange(2, 99)][int]$Slot = 20
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Name = "topbuilds"

if ($SiteUrl -notmatch '^https://[A-Za-z0-9.\-]+(/[A-Za-z0-9._\-]+)*/$') {
  throw "SiteUrl must be an https address ending in /"
}
if (-not (Test-Path $Csdk)) { throw "Compiler folder not found: $Csdk (see README, 'Building')" }
$compiler = Get-ChildItem -Path (Join-Path $Csdk "game") -Filter resourcecompiler.exe -Recurse -Depth 3 |
  Sort-Object { $_.FullName -notmatch '\\bin\\win64\\' } | Select-Object -First 1
if (-not $compiler) { throw "resourcecompiler.exe not found under $Csdk\game" }

python (Join-Path $Root "mod\make_layout.py")
if ($LASTEXITCODE -ne 0) { throw "could not prepare the layout" }

# fresh staging folders so removed files never end up in the package
$content = Join-Path $Csdk "content\citadel_addons\$Name"
$compiled = Join-Path $Csdk "game\citadel_addons\$Name"
foreach ($d in @($content, $compiled)) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
New-Item -ItemType Directory -Force -Path $content | Out-Null
Copy-Item (Join-Path $Root "mod\panorama") $content -Recurse

$script = Join-Path $content "panorama\scripts\topbuilds.js"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$layoutId = (Get-Content (Join-Path $Root "mod\layout_id.txt") -Raw).Trim()
$code = [System.IO.File]::ReadAllText($script, $utf8).Replace("__SITE_URL__", $SiteUrl).Replace("__LAYOUT_ID__", $layoutId)
[System.IO.File]::WriteAllText($script, $code, $utf8)

foreach ($file in Get-ChildItem (Join-Path $content "panorama") -Recurse -File) {
  & $compiler.FullName -i $file.FullName
  if ($LASTEXITCODE -ne 0) { throw "compile failed: $($file.Name)" }
}
foreach ($expected in @("panorama\layout\citadel_ui_build_selector.vxml_c", "panorama\scripts\topbuilds.vjs_c", "panorama\styles\topbuilds.vcss_c")) {
  if (-not (Test-Path (Join-Path $compiled $expected))) { throw "compiler produced no $expected under $compiled" }
}

$vpk = Join-Path $Root "dist\top_builds_dir.vpk"
python (Join-Path $PSScriptRoot "pack_vpk.py") $compiled $vpk
if ($LASTEXITCODE -ne 0) { throw "packing failed" }

if ($Install) {
  if (Get-Process -Name deadlock, project8 -ErrorAction SilentlyContinue) { throw "close Deadlock before installing" }
  $target = Join-Path $Addons ("pak{0:D2}_dir.vpk" -f $Slot)
  if (Test-Path $target) {
    $listing = python (Join-Path $PSScriptRoot "pack_vpk.py") --list $target
    if (-not ($listing -match "scripts/topbuilds\.vjs_c")) { throw "$target belongs to another mod: pick another -Slot" }
  }
  Copy-Item $vpk $target -Force
  Write-Host "installed as $target"
}

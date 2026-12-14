# Build everything for a Windows release: app folder (PyInstaller), zip, MSI and setup EXE
# (WiX v3), with .sha256 checksums, into artifacts\. Easiest: double-click build.cmd.
#   build.cmd                 full build
#   build.cmd -SkipMsi        app folder + zip only (no WiX needed)
#   build.cmd -Fresh          recreate the build venv first
#   build.cmd -NoValidate     skip MSI ICE validation
param([switch]$SkipMsi, [switch]$Fresh, [switch]$NoValidate)

. (Join-Path $PSScriptRoot "_build_common.ps1")
Set-Location $RepoRoot

$Version = Get-ProjectVersion
$ArtifactsDir = Join-Path $RepoRoot "artifacts"
$App = Join-Path $RepoRoot "dist\ade-insight"
$MsiScript = Join-Path $RepoRoot "build\installer\wix3\build_msi.ps1"
$Name = "ADE-Insight_v$Version"

Msg "ADE Insight $Version - Windows build"

# Releases are built from their tag (docs/release-workflow.md). Warn, don't stop: test builds
# from a branch are fine.
if (Get-Command git -ErrorAction SilentlyContinue) {
  $saved = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $dirty = git status --porcelain --untracked-files=no 2>$null
  $tag = git describe --tags --exact-match 2>$null
  $ErrorActionPreference = $saved
  if ($dirty) { Warn "Uncommitted changes: this build won't match any commit." }
  if ($tag -ne "v$Version") { Warn "Not on tag v${Version} - fine for a test build, not for a release." }
}

# Check WiX first so a missing install fails now, not after the 10-minute exe build.
if (-not $SkipMsi) {
  Msg "Checking WiX Toolset"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $MsiScript -CheckOnly
  if ($LASTEXITCODE -ne 0) { exit 1 }
}

$exeArgs = @()
if ($Fresh) { $exeArgs = @("-Fresh") }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "build_exe.ps1") @exeArgs
if ($LASTEXITCODE -ne 0) { exit 1 }

Msg "Checking the built CLI"
$saved = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$built = & (Join-Path $App "adeinsight.exe") version 2>&1
$ErrorActionPreference = $saved
if ($LASTEXITCODE -ne 0 -or ([string]$built).Trim() -ne $Version) {
  Die "adeinsight.exe version gave '$built' (expected $Version)."
}
Note "adeinsight.exe version -> $Version"

if (Test-Path $ArtifactsDir) { Remove-Item -Recurse -Force $ArtifactsDir }
New-Item -ItemType Directory -Force -Path $ArtifactsDir | Out-Null

Msg "Zipping the app folder"
$Zip = Join-Path $ArtifactsDir "${Name}_windows_x64.zip"
Compress-Archive -Path $App -DestinationPath $Zip

if (-not $SkipMsi) {
  $msiArgs = @("-Version", $Version, "-AppDir", $App, "-OutDir", (Join-Path $RepoRoot "dist-installer"))
  if ($NoValidate) { $msiArgs += "-NoValidate" }
  & powershell -NoProfile -ExecutionPolicy Bypass -File $MsiScript @msiArgs
  if ($LASTEXITCODE -ne 0) { exit 1 }
  Copy-Item (Join-Path $RepoRoot "dist-installer\ade_insight.msi") (Join-Path $ArtifactsDir "${Name}_setup.msi")
  Copy-Item (Join-Path $RepoRoot "dist-installer\ADEInsightSetup.exe") (Join-Path $ArtifactsDir "${Name}_setup.exe")
}

Msg "SHA256 checksums"
Get-ChildItem -Path $ArtifactsDir -File | ForEach-Object {
  $hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
  "$hash  $($_.Name)" | Out-File -Encoding ascii -FilePath "$($_.FullName).sha256"
}

Msg "Done: $ArtifactsDir"
Get-ChildItem -Path $ArtifactsDir -File | ForEach-Object {
  Note ("{0,-45} {1,8:N1} MB" -f $_.Name, ($_.Length / 1MB))
}
Write-Host "`nNext: install the setup EXE on a clean Windows machine and check it starts."

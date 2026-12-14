# Shared helpers for the Windows build scripts (dot-sourced; Windows PowerShell 5.1+).
# Keep this file ASCII: PowerShell 5.1 reads BOM-less scripts as ANSI.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest/Compress-Archive are slow with it

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

function Msg($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Note($m) { Write-Host "    $m" }
function Warn($m) { Write-Host "WARNING: $m" -ForegroundColor Yellow }
function Die($m) {
  Write-Host "`nERROR: $m" -ForegroundColor Red
  exit 1
}

# Run a native program and stop if it fails. Windows PowerShell does not stop on a non-zero
# exit code by itself, and with "Stop" it treats any stderr output (pip notices, PyInstaller
# INFO lines) as an error, so relax that just for the call and check the exit code instead.
function Invoke-Native([string]$Exe, [string[]]$Arguments, [string]$What) {
  $saved = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try { & $Exe @Arguments | Out-Host } finally { $ErrorActionPreference = $saved }
  if ($LASTEXITCODE -ne 0) { Die "$What failed (exit code $LASTEXITCODE). See the messages above." }
}

# Version from pyproject.toml, e.g. "0.4.1".
function Get-ProjectVersion {
  $text = Get-Content -Raw (Join-Path $RepoRoot "pyproject.toml")
  $m = [regex]::Match($text, '(?m)^version\s*=\s*"([^"]+)"')
  if (-not $m.Success) { Die "No version = ""..."" line found in pyproject.toml." }
  return $m.Groups[1].Value
}

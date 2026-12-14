# Build the app folder dist\ade-insight\ (ade-insight.exe GUI + adeinsight.exe CLI) with
# PyInstaller, in its own build venv (.venv-build). Run by build_windows.ps1; can be run alone.
param([switch]$Fresh)  # -Fresh: delete and recreate the build venv first

. (Join-Path $PSScriptRoot "_build_common.ps1")
Set-Location $RepoRoot

$VenvDir = Join-Path $RepoRoot ".venv-build"
$Py = Join-Path $VenvDir "Scripts\python.exe"
$Spec = Join-Path $RepoRoot "build\pyinstaller\adeinsight.spec"

# Python used for the build venv: 3.10+ and NOT conda/Anaconda. Conda keeps DLLs the
# interpreter needs (ffi-8.dll for ctypes, OpenSSL, sqlite) in Library\bin, which PyInstaller
# misses from a venv, so the built exe fails with "DLL load failed while importing _ctypes".
$PyCheck = "import os, sys; ok = sys.version_info >= (3, 10) and not os.path.isdir(" +
  "os.path.join(sys.base_prefix, 'conda-meta')); print(sys.executable) if ok else sys.exit(1)"

function Test-Python([string]$Exe, [string[]]$Pre) {
  $saved = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) { return $null }
    $out = & $Exe @Pre -c $PyCheck 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) { return ([string]($out | Select-Object -Last 1)).Trim() }
  } catch { } finally { $ErrorActionPreference = $saved }
  return $null
}

# Every Python the "py" launcher knows (newest first), then python/python3 on PATH. The
# Microsoft Store "python" alias is a stub that fails the check, so it is skipped too.
function Find-Python {
  $cands = @()
  if (Get-Command py -ErrorAction SilentlyContinue) {
    $saved = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $listing = & py -0p 2>$null
    $ErrorActionPreference = $saved
    foreach ($line in $listing) {
      $m = [regex]::Match([string]$line, '^\s*-\S+\s+(?:\*\s+)?(.+\.exe)\s*$')
      if ($m.Success) { $cands += $m.Groups[1].Value }
    }
  }
  $cands += @("python", "python3")
  foreach ($c in $cands) {
    $found = Test-Python $c @()
    if ($found) { return $found }
  }
  return $null
}

# A build venv made from conda (by an older version of this script) has to be remade.
if ((Test-Path $Py) -and -not (Test-Python $Py @())) {
  Msg "The build venv was made from a conda Python (or is broken): recreating it"
  $Fresh = $true
}

if ($Fresh -and (Test-Path $VenvDir)) {
  Msg "Removing the build venv"
  Remove-Item -Recurse -Force $VenvDir
}

if (-not (Test-Path $Py)) {
  Msg "Creating the build venv (.venv-build)"
  $base = Find-Python
  if (-not $base) {
    Die ("No suitable Python found: need Python 3.10+ from https://www.python.org/downloads/ " +
      "(Anaconda/conda Pythons can't be used to build). Install it, open a new terminal and " +
      "run this again.")
  }
  Note "Using $base"
  Invoke-Native $base @("-m", "venv", $VenvDir) "Creating the venv"
}

Msg "Installing ADE Insight and PyInstaller into the build venv"
Invoke-Native $Py @("-m", "pip", "install", "--upgrade", "pip") "Upgrading pip"
# .[gui] only: the dev extra (pytest, ruff, CoolProp) is not needed to build.
Invoke-Native $Py @("-m", "pip", "install", "--upgrade", ".[gui]", "pyinstaller") "Installing dependencies"

Msg "Running PyInstaller"
Invoke-Native $Py @(
  "-m", "PyInstaller", "--noconfirm", "--clean",
  "--workpath", (Join-Path $RepoRoot ".pyi_build"),
  "--distpath", (Join-Path $RepoRoot "dist"),
  $Spec
) "PyInstaller"

$App = Join-Path $RepoRoot "dist\ade-insight"
foreach ($built in @("ade-insight.exe", "adeinsight.exe")) {
  if (-not (Test-Path (Join-Path $App $built))) { Die "PyInstaller did not produce $built in $App" }
}
Note "App folder: $App"

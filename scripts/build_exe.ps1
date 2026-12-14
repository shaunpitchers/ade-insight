# Build the app folder dist\ade-insight\ (ade-insight.exe GUI + adeinsight.exe CLI) with
# PyInstaller, in its own build venv (.venv-build). Run by build_windows.ps1; can be run alone.
param([switch]$Fresh)  # -Fresh: delete and recreate the build venv first

. (Join-Path $PSScriptRoot "_build_common.ps1")
Set-Location $RepoRoot

$VenvDir = Join-Path $RepoRoot ".venv-build"
$Py = Join-Path $VenvDir "Scripts\python.exe"
$Spec = Join-Path $RepoRoot "build\pyinstaller\adeinsight.spec"

# A real Python 3.10+: the "py" launcher first, then python/python3 on PATH. The Microsoft Store
# "python" alias is a stub that fails this check, so it is skipped.
function Find-Python {
  $saved = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    foreach ($cand in @("py -3", "python", "python3")) {
      $parts = $cand -split " "
      $exe = $parts[0]
      $pre = @($parts | Select-Object -Skip 1)
      if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
      $code = "import sys; print(sys.executable) if sys.version_info >= (3, 10) else sys.exit(1)"
      $out = & $exe @pre -c $code 2>$null
      if ($LASTEXITCODE -eq 0 -and $out) { return ([string]($out | Select-Object -Last 1)).Trim() }
    }
  } finally { $ErrorActionPreference = $saved }
  return $null
}

if ($Fresh -and (Test-Path $VenvDir)) {
  Msg "Removing the build venv"
  Remove-Item -Recurse -Force $VenvDir
}

if (-not (Test-Path $Py)) {
  Msg "Creating the build venv (.venv-build)"
  $base = Find-Python
  if (-not $base) {
    Die ("Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ " +
      "(tick 'Add python.exe to PATH'), open a new terminal and run this again.")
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
foreach ($exe in @("ade-insight.exe", "adeinsight.exe")) {
  if (-not (Test-Path (Join-Path $App $exe))) { Die "PyInstaller did not produce $exe in $App" }
}
Note "App folder: $App"

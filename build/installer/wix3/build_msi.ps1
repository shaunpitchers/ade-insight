# Build the MSI and the setup EXE (MSI + VC++ runtime) from the PyInstaller folder with
# WiX Toolset v3. Run by scripts\build_windows.ps1 after build_exe.ps1; can be run alone.
param(
  [string]$Version,                 # X.Y.Z; default: from pyproject.toml
  [string]$AppDir = "dist\ade-insight",
  [string]$OutDir = "dist-installer",
  [switch]$NoValidate,              # skip ICE validation (light -sval)
  [switch]$CheckOnly                # just check WiX is installed
)

. (Join-Path $PSScriptRoot "..\..\..\scripts\_build_common.ps1")
Set-Location $RepoRoot  # .wxs paths (icon, licence) are relative to the repo root

# WiX 3 tools: on PATH, else via the WIX variable its installer sets, else the default folder.
function Find-WixBin {
  $candle = Get-Command candle -ErrorAction SilentlyContinue
  if ($candle) { return (Split-Path $candle.Source) }
  if ($env:WIX -and (Test-Path (Join-Path $env:WIX "bin\candle.exe"))) {
    return (Join-Path $env:WIX "bin")
  }
  $found = Get-ChildItem -Path "${env:ProgramFiles(x86)}\WiX Toolset v3*\bin\candle.exe" `
    -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
  if ($found) { return $found.DirectoryName }
  return $null
}

$WixBin = Find-WixBin
if (-not $WixBin) {
  Die ("WiX Toolset v3 was not found. Install WiX v3.14 from " +
    "https://github.com/wixtoolset/wix3/releases (wix314.exe). It needs .NET Framework 3.5: " +
    "Windows Features > '.NET Framework 3.5'. Then open a new terminal and run this again. " +
    "(Or build without the installer: build.cmd -SkipMsi)")
}
if ($CheckOnly) {
  Note "WiX: $WixBin"
  exit 0
}
$heat = Join-Path $WixBin "heat.exe"
$candle = Join-Path $WixBin "candle.exe"
$light = Join-Path $WixBin "light.exe"

if (-not $Version) { $Version = Get-ProjectVersion }
$Version = ([regex]::Match($Version, '^\d+\.\d+\.\d+')).Value  # MSI versions are numeric
if (-not $Version) { Die "The version must start with X.Y.Z (numbers)." }

$Wix = Join-Path $RepoRoot "build\installer\wix3"
$AppDir = (Resolve-Path $AppDir -ErrorAction SilentlyContinue).Path
if (-not $AppDir -or -not (Test-Path (Join-Path $AppDir "ade-insight.exe"))) {
  Die "PyInstaller app folder not found (dist\ade-insight). Run scripts\build_exe.ps1 first."
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$Obj = Join-Path $OutDir "obj"
if (Test-Path $Obj) { Remove-Item -Recurse -Force $Obj }
New-Item -ItemType Directory -Force -Path $Obj | Out-Null
$MsiPath = Join-Path $OutDir "ade_insight.msi"
$SetupExe = Join-Path $OutDir "ADEInsightSetup.exe"
foreach ($old in @($MsiPath, $SetupExe)) { if (Test-Path $old) { Remove-Item -Force $old } }
$validate = @()
if ($NoValidate) { $validate = @("-sval") }

Msg "[1/4] Harvesting the app folder (WiX $WixBin)"
$Harvest = Join-Path $Obj "harvest.wxs"
Invoke-Native $heat @(
  "dir", $AppDir, "-nologo", "-cg", "ADEInsightFiles", "-dr", "INSTALLFOLDER",
  "-ag", "-sreg", "-srd", "-sfrag", "-var", "var.SourceDir", "-out", $Harvest
) "heat (harvest)"

Msg "[2/4] Building the MSI (version $Version)"
# -arch x64 makes every component 64-bit to match Program Files (64-bit); without it ICE80 fails.
foreach ($src in @((Join-Path $Wix "Product.wxs"), $Harvest)) {
  $wixobj = Join-Path $Obj ([IO.Path]::GetFileNameWithoutExtension($src) + ".wixobj")
  Invoke-Native $candle @(
    "-nologo", "-arch", "x64", "-dVersion=$Version", "-dSourceDir=$AppDir", "-out", $wixobj, $src
  ) "candle ($src)"
}
# ICE60 (versioned non-font files with no language: every DLL) is noise that hides real errors.
Invoke-Native $light (@(
  "-nologo", "-spdb", "-sice:ICE60", "-out", $MsiPath,
  (Join-Path $Obj "Product.wixobj"), (Join-Path $Obj "harvest.wixobj")
) + $validate) "light (MSI)"

Msg "[3/4] VC++ runtime for the setup EXE"
$VcRedist = Join-Path $Wix "vc_redist.x64.exe"
if (-not (Test-Path $VcRedist)) {
  $url = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
  Note "Downloading $url"
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $VcRedist
}

Msg "[4/4] Building the setup EXE"
$exts = @("-ext", "WixBalExtension", "-ext", "WixUtilExtension")
Invoke-Native $candle (@(
  "-nologo", "-arch", "x64", "-dVersion=$Version", "-dMsiPath=$MsiPath",
  "-out", (Join-Path $Obj "Bundle.wixobj"), (Join-Path $Wix "Bundle.wxs")
) + $exts) "candle (bundle)"
Invoke-Native $light (@(
  "-nologo", "-spdb", "-out", $SetupExe, (Join-Path $Obj "Bundle.wixobj")
) + $exts + $validate) "light (setup EXE)"

Note "MSI:       $MsiPath"
Note "Setup EXE: $SetupExe"

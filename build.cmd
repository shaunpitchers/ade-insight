@echo off
rem Build ADE Insight for Windows (app, zip, MSI, setup EXE) into the artifacts folder.
rem Double-click, or run from a prompt with options:  build.cmd -SkipMsi | -Fresh | -NoValidate
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build_windows.ps1" %*
set RC=%ERRORLEVEL%
echo.
if %RC% neq 0 (
  echo Build FAILED - read the ERROR above.
) else (
  echo Build finished - files are in the artifacts folder.
)
pause
exit /b %RC%

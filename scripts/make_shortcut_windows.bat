@echo off
setlocal EnableExtensions

rem Creates a desktop shortcut that starts the counsel app with one double-click.
set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%.." || exit /b 1
set "ROOT_DIR=%CD%"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$desktop = [Environment]::GetFolderPath('Desktop');" ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$s = $ws.CreateShortcut((Join-Path $desktop 'Counsel.lnk'));" ^
  "$s.TargetPath = Join-Path $env:ROOT_DIR 'scripts\run.bat';" ^
  "$s.WorkingDirectory = $env:ROOT_DIR;" ^
  "$s.IconLocation = 'shell32.dll,70';" ^
  "$s.Save()"

if errorlevel 1 (
  echo [ERROR] Could not create the shortcut.
) else (
  echo [OK] Desktop shortcut "Counsel" created. Double-click it to start.
)
pause

@echo off
setlocal EnableExtensions

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%.." || goto :error_root
set "ROOT_DIR=%CD%"
set "VENV_DIR=%ROOT_DIR%\.venv"
set "STAMP=%VENV_DIR%\requirements.installed"

if not exist "%ROOT_DIR%\app.py" goto :error_layout
if not exist "%ROOT_DIR%\templates\index.html" goto :error_layout
if not exist "%ROOT_DIR%\static\style.css" goto :error_layout

if exist "%VENV_DIR%\Scripts\python.exe" goto :venv_ready

where py >nul 2>nul
if not errorlevel 1 (
  set "PY_CMD=py -3"
  goto :make_venv
)
where python >nul 2>nul
if not errorlevel 1 (
  set "PY_CMD=python"
  goto :make_venv
)
echo [ERROR] Python not found. Run scripts\first_run_windows.bat first.
goto :error

:make_venv
echo [INFO] First run: creating virtual environment...
%PY_CMD% -m venv "%VENV_DIR%" || goto :error

:venv_ready
rem Install packages only when requirements.txt changed (fast start, works offline)
fc /b "%ROOT_DIR%\requirements.txt" "%STAMP%" >nul 2>nul
if errorlevel 1 (
  echo [INFO] Installing packages...
  "%VENV_DIR%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "%ROOT_DIR%\requirements.txt"
  if errorlevel 1 (
    rem Offline etc.: start anyway if the core packages are already there
    "%VENV_DIR%\Scripts\python.exe" -c "import flask, openpyxl" >nul 2>nul || goto :error
    echo [WARN] Package install failed - no internet? Starting with installed packages; will retry next time.
  ) else (
    copy /y "%ROOT_DIR%\requirements.txt" "%STAMP%" >nul
  )
)

echo [INFO] Starting... the browser will open automatically.
echo [INFO] Keep this window open while using the app. Close it to quit.
"%VENV_DIR%\Scripts\python.exe" "%ROOT_DIR%\app.py"
if errorlevel 1 goto :error
exit /b 0

:error_root
echo [ERROR] Cannot access project root from scripts folder.
goto :error

:error_layout
echo [ERROR] Project layout is invalid. Required files:
echo        %ROOT_DIR%\app.py
echo        %ROOT_DIR%\templates\index.html
echo        %ROOT_DIR%\static\style.css
goto :error

:error
echo.
echo [HINT] Press any key to close this window...
pause >nul
exit /b 1

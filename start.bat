@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

set "SETUP_ONLY=0"
if /i "%~1"=="--setup-only" set "SETUP_ONLY=1"

echo.
echo ========================================================================
echo   PulseEvents - Automatic Setup ^& Launch Script (Windows)
echo ========================================================================
echo.

:: ------------------------------------------------------------------------
:: Step 1/7: Check Python installation (install via winget if missing)
:: ------------------------------------------------------------------------
echo [Step 1/7] Checking Python 3.10+ installation...
set "PYTHON_CMD="
call :find_python

if not defined PYTHON_CMD (
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        echo [INFO] Python 3.10+ not found. Downloading Python 3.12 via winget...
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        call :find_python
    )
)

if not defined PYTHON_CMD (
    echo [ERROR] Python 3.10 or newer is required and could not be installed automatically.
    echo.
    echo   1. Download Python from: https://www.python.org/downloads/
    echo   2. During installation, CHECK "Add python.exe to PATH".
    echo   3. Close this window and double-click start.bat again.
    goto :fail
)

for /f "usebackq delims=" %%V in (`%PYTHON_CMD% --version 2^>^&1`) do set "PY_VER=%%V"
echo [OK] Found !PY_VER! (%PYTHON_CMD%)
echo.

:: ------------------------------------------------------------------------
:: Step 2/7: Create virtual environment (.venv)
:: ------------------------------------------------------------------------
echo [Step 2/7] Preparing isolated virtual environment (.venv)...
set "VENV_PY=%CD%\.venv\Scripts\python.exe"
if exist "%VENV_PY%" (
    echo [OK] Virtual environment already exists.
) else (
    echo [INFO] Creating .venv...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        goto :fail
    )
    echo [OK] Virtual environment created.
)
echo.

:: ------------------------------------------------------------------------
:: Step 3/7: Download & install dependencies
:: ------------------------------------------------------------------------
echo [Step 3/7] Downloading and installing required libraries (requirements.txt)...
"%VENV_PY%" -m pip install --upgrade pip --quiet >nul 2>&1
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Could not install packages from requirements.txt. Check your internet connection.
    goto :fail
)
echo [OK] All dependencies installed.
echo.

:: ------------------------------------------------------------------------
:: Step 4/7: Run Django database migrations (SQLite)
:: ------------------------------------------------------------------------
echo [Step 4/7] Configuring SQLite database (migrations)...
"%VENV_PY%" manage.py migrate --noinput
if errorlevel 1 (
    echo [ERROR] Database migration failed.
    goto :fail
)
echo [OK] Database schema ready.
echo.

:: ------------------------------------------------------------------------
:: Step 5/7: Seed default themes, accounts, and sample events (idempotent)
:: ------------------------------------------------------------------------
echo [Step 5/7] Setting up default themes, user accounts, and events...
"%VENV_PY%" manage.py bootstrap_app --skip-ml
if errorlevel 1 (
    echo [ERROR] Initial data setup failed.
    goto :fail
)
echo.

:: ------------------------------------------------------------------------
:: Step 6/7: Train / verify AI recommendation model
:: ------------------------------------------------------------------------
echo [Step 6/7] Preparing AI recommendation model...
"%VENV_PY%" manage.py bootstrap_app --only-ml
if errorlevel 1 (
    echo [ERROR] ML model setup failed.
    goto :fail
)
echo.

if "%SETUP_ONLY%"=="1" (
    echo [DONE] Setup complete. Run start.bat to launch PulseEvents.
    exit /b 0
)

:: ------------------------------------------------------------------------
:: Step 7/7: Pick free port, open browser, and start server
:: ------------------------------------------------------------------------
echo [Step 7/7] Starting PulseEvents web server...
set "PORT="
for %%P in (8000 8001 8002 8080) do if not defined PORT call :try_port %%P
if not defined PORT set "PORT=8000"

if not "%PORT%"=="8000" (
    echo [INFO] Port 8000 is already in use; using port %PORT% instead.
)

echo.
echo ========================================================================
echo   PulseEvents is starting at: http://127.0.0.1:%PORT%/
echo   Admin Dashboard :          http://127.0.0.1:%PORT%/manage/
echo   SQLite Viewer   :          http://127.0.0.1:%PORT%/db/
echo.
echo   Demo Account    : demo@pulseevents.com  / demo1234
echo   Admin Account   : admin@pulseevents.com / admin1234
echo.
echo   Keep this window open while using the app. Press Ctrl+C to stop.
echo ========================================================================
echo.

start "" /b cmd /c "timeout /t 2 /nobreak >nul & start "" "http://127.0.0.1:%PORT%/""
"%VENV_PY%" manage.py runserver 127.0.0.1:%PORT%
if errorlevel 1 goto :fail
exit /b 0

:find_python
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PYTHON_CMD=py -3"
    exit /b 0
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PYTHON_CMD=python"
    exit /b 0
)
for %%P in (
    "%LocalAppData%\Programs\Python\Python313\python.exe"
    "%LocalAppData%\Programs\Python\Python312\python.exe"
    "%LocalAppData%\Programs\Python\Python311\python.exe"
    "%LocalAppData%\Programs\Python\Python310\python.exe"
    "C:\Program Files\Python313\python.exe"
    "C:\Program Files\Python312\python.exe"
    "C:\Program Files\Python311\python.exe"
    "C:\Program Files\Python310\python.exe"
) do (
    if exist %%P (
        %%P -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set PYTHON_CMD=%%P
            exit /b 0
        )
    )
)
exit /b 0

:try_port
"%VENV_PY%" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1', %~1)); s.close()" >nul 2>&1
if not errorlevel 1 set "PORT=%~1"
exit /b 0

:fail
echo.
echo [FAILED] Setup stopped due to an error above.
if not "%SETUP_ONLY%"=="1" pause
exit /b 1

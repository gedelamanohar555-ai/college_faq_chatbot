@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"

echo ==============================================
echo  College FAQ Chatbot - One-Click Setup
echo ==============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH. Please install Python 3.9+ first.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating virtual environment (.venv)...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment (.venv) already exists.
)

if not exist ".env" (
    echo [2/4] Creating .env from .env.example...
    copy /Y ".env.example" ".env" >nul
) else (
    echo [2/4] .env file already exists.
)

echo [3/4] Installing dependencies from requirements-full.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements-full.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo [4/4] Running self-test and caching multilingual embeddings...
".venv\Scripts\python.exe" cli_test.py --batch
if errorlevel 1 (
    echo [ERROR] Self-test failed. Check the output above.
    pause
    exit /b 1
)

echo.
echo Setup complete!
echo - Double-click start_web.bat to launch the Student Chat ^& Staff Admin Portal.
echo - Add TELEGRAM_BOT_TOKEN in .env, then double-click start_bot.bat for Telegram.
echo.
pause

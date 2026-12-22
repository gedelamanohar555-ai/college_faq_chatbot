@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Please run setup.bat first.
    pause
    exit /b 1
)

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo [INFO] Created .env from .env.example.
)

findstr /C:"TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here" ".env" >nul
if not errorlevel 1 (
    echo [ACTION REQUIRED] Please set your real TELEGRAM_BOT_TOKEN in .env first.
    echo 1. Open Telegram and message @BotFather -> /newbot
    echo 2. Copy the token and paste it into TELEGRAM_BOT_TOKEN= in .env
    echo 3. Run start_bot.bat again.
    echo.
    notepad ".env"
    pause
    exit /b 1
)

echo Starting College FAQ Telegram Bot...
echo Close this window (or press Ctrl+C) to stop the bot.
echo.
".venv\Scripts\python.exe" bot.py
pause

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

echo Starting College FAQ Student Chat ^& Staff Admin Portal...
echo   Student Chat Demo : http://127.0.0.1:5050/
echo   Staff Admin Portal: http://127.0.0.1:5050/admin
echo.
echo Close this window (or press Ctrl+C) to stop the server.
echo.

start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:5050/"
".venv\Scripts\python.exe" admin_app.py
pause

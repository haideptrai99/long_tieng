@echo off
title Auto-ViDub Web Studio
cd /d "%~dp0"

powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo Dang khoi dong Auto-ViDub Web Studio tai http://127.0.0.1:8000 ...
echo Nhan Ctrl+C hoac chay stop_web.bat de dung server.
start "" /b cmd /c "ping -n 3 127.0.0.1 >nul && start http://127.0.0.1:8000"

"%~dp0.venv\Scripts\python.exe" "%~dp0main.py" web %*
if errorlevel 1 (
    echo.
    echo [LOI] Khong the khoi dong Web Studio.
    pause
)

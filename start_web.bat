@echo off
setlocal
if not defined PORT set "PORT=8001"
title Auto-ViDub Web Studio (ZeroTTS GPU - Port %PORT%)
cd /d "%~dp0"

powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"

echo Dang khoi dong Auto-ViDub Web Studio (ZeroTTS GPU) tai http://127.0.0.1:%PORT% ...
echo Nhan Ctrl+C hoac chay stop_web.bat de dung server.
start "" /b cmd /c "ping -n 3 127.0.0.1 >nul && start http://127.0.0.1:%PORT%"

"%~dp0.venv\Scripts\python.exe" "%~dp0main.py" web --port %PORT% %*
if errorlevel 1 (
    echo.
    echo [LOI] Khong the khoi dong Web Studio.
    pause
)
endlocal

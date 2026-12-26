@echo off
chcp 65001 >nul
title Auto-ViDub Web Studio
cd /d "%~dp0"

:: Neu da co server cu dang chiem cong 8000 thi tu dong tat truoc
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R ":8000 .*LISTENING"') do (
    echo Phat hien server cu (PID %%a) tren cong 8000, dang tat...
    taskkill /PID %%a /F /T >nul 2>&1
)

echo Dang khoi dong Auto-ViDub Web Studio tai http://127.0.0.1:8000 ...
echo (Nhan Ctrl+C hoac chay stop_web.bat de dung han server)
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" main.py web %*

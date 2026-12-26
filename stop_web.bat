@echo off
chcp 65001 >nul
set FOUND=0
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /R ":8000 .*LISTENING"') do (
    echo Dang dung Auto-ViDub Web Studio (PID %%a)...
    taskkill /PID %%a /F /T >nul 2>&1
    set FOUND=1
)
if "%FOUND%"=="0" (
    echo Khong co server nao dang chay tren cong 8000.
) else (
    echo Da dung han server thanh cong!
)
timeout /t 2 /nobreak >nul

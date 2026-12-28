@echo off
setlocal
if not defined PORT set "PORT=8001"
if not "%~1"=="" set "PORT=%~1"
cd /d "%~dp0"
powershell -NoProfile -Command "$conns = Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue; if ($conns) { $conns | ForEach-Object { Write-Host \"Dang dung server ZeroTTS GPU (PID $($_.OwningProcess), cong %PORT%)...\"; Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }; Write-Host \"Da dung server thanh cong!\" } else { Write-Host \"Khong co server nao dang chay tren cong %PORT%.\" }"
ping -n 2 127.0.0.1 >nul
endlocal

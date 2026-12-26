@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "$conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue; if ($conns) { $conns | ForEach-Object { Write-Host \"Dang dung server (PID $($_.OwningProcess))...\"; Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }; Write-Host \"Da dung server thanh cong!\" } else { Write-Host \"Khong co server nao dang chay tren cong 8000.\" }"
ping -n 2 127.0.0.1 >nul

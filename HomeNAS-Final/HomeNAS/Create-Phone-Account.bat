@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\create-phone-account.ps1"
echo.
echo Details saved in phone-account.txt
pause

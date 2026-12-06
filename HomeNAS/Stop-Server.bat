@echo off
taskkill /IM filebrowser.exe /F >/dev/null 2>&1
if errorlevel 1 (echo HomeNAS was not running.) else (echo HomeNAS stopped.)
timeout /t 2 >nul

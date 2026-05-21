@echo off
cd /d "%~dp0"
echo [%date% %time%] Bot stopped >> logs\scheduler.log
taskkill /F /IM python.exe /FI "WINDOWTITLE eq gap_detector*" >nul 2>&1
taskkill /F /FI "IMAGENAME eq python.exe" /FI "MEMUSAGE gt 10000" >nul 2>&1

echo [%date% %time%] Generating daily report... >> logs\scheduler.log
venv\Scripts\python.exe src\daily_report.py >> logs\scheduler.log 2>&1

@echo off
cd /d "%~dp0"
echo [%date% %time%] Bot started >> logs\scheduler.log
venv\Scripts\python src\gap_detector.py >> logs\bot_output.log 2>&1

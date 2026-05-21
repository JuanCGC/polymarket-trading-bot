@echo off
title Polymarket Bot
cd /d "%~dp0"

echo Starting dashboard...
start "Dashboard" cmd /k "venv\Scripts\python dashboard.py"

timeout /t 2 /nobreak >nul

echo Starting bot...
venv\Scripts\python src\gap_detector.py

@echo off
setlocal
title Xiaoxi - TonyPi stop
chcp 65001 >nul
cd /d "%~dp0"
python -B -X utf8 "%~dp0launch.py" stop
if errorlevel 1 (
  pause
) else (
  timeout /t 8 /nobreak >nul
)

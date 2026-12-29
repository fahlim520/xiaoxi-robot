@echo off
setlocal
title Xiaoxi - TonyPi status
chcp 65001 >nul
cd /d "%~dp0"
python -B -X utf8 "%~dp0launch.py" status
pause

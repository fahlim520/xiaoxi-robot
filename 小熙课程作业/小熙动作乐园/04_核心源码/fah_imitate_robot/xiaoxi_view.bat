@echo off
setlocal
title Xiaoxi - Robot Camera
chcp 65001 >nul
cd /d "%~dp0"
python -B -X utf8 "%~dp0viewer.py" --open-browser
if errorlevel 1 pause

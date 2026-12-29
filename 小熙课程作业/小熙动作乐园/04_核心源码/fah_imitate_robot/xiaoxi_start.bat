@echo off
setlocal
title Xiaoxi - TonyPi start
chcp 65001 >nul
cd /d "%~dp0"
python -B -X utf8 "%~dp0launch.py" start
if errorlevel 1 (
  pause
) else (
  call xiaoxi_view.bat
)

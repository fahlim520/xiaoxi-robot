@echo off
setlocal
cd /d "%~dp0"
call "%~dp0fah_start.bat" voice-test
exit /b %ERRORLEVEL%

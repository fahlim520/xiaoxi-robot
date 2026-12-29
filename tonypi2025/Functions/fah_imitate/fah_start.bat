@echo off
setlocal
title TonyPi Local Motion Control
REM Default: PC camera + TonyPi. Use robot-camera for the built-in camera.

REM ============================================================
REM ============================================================

if not defined ROBOT_USER set "ROBOT_USER=pi"
set "PORT=8090"
set "REMOTE_DIR=/home/pi/TonyPi/Functions/fah_imitate"
set "SCP_TARGET=/home/pi/TonyPi/Functions/"
REM ============================================================
REM ============================================================

if /i "%~1"=="voice-test" goto :voice_test
if /i "%~1"=="mock" goto :mock
if /i "%~1"=="stop" goto :stop
if not defined ROBOT_IP (
  echo Set ROBOT_IP to your TonyPi address first. See README.md.
  exit /b 1
)
if /i "%~1"=="local" goto :local
if /i "%~1"=="pc-camera" goto :local
if /i "%~1"=="robot-camera" goto :local
if /i "%~1"=="check" goto :check
if /i "%~1"=="push"  goto :push
if /i not "%~1"=="remote" goto :local

:remote
where ssh >nul 2>nul
if errorlevel 1 (
  echo.
  echo   Windows OpenSSH client was not found.
  echo   Enable OpenSSH Client in Windows Optional Features.
  echo.
  pause
  exit /b 1
)

call :setup_ssh

echo.
echo   Starting legacy remote service at %ROBOT_IP%:%PORT%.
echo   Keep the remote log window open.
echo.
start "TonyPi Remote Log" cmd /k ssh -t %SSH_OPTS% %ROBOT_USER%@%ROBOT_IP% "sudo systemctl stop tonypi.service joystick.service multi_control_client.service && cd %REMOTE_DIR% && bash fah_run.sh --port %PORT%"

echo   Opening the browser after 12 seconds.
timeout /t 12 /nobreak >nul
start "" "http://%ROBOT_IP%:%PORT%"
echo.
echo   Check the remote log if the page does not load.
echo   Use the local launcher for the games.
exit /b 0


:push
echo The games run on this PC. No files will be uploaded.
goto :local

:check
call :setup_ssh
echo   Running the legacy robot check. The robot may move.
ssh -t %SSH_OPTS% %ROBOT_USER%@%ROBOT_IP% "cd %REMOTE_DIR% && bash fah_run.sh --check"
pause
exit /b 0


:stop
call "%~dp0fah_stop.bat"
exit /b %ERRORLEVEL%

:voice_test
title Xiao Xi - PC Voice Test
python -B -X utf8 "%~dp0fah_main.py" --voice-test --port 8091 --open-browser
goto :local_exit

:local
set "CAMERA_OPTION=--pc-camera"
if /i "%~1"=="robot-camera" set "CAMERA_OPTION="
echo Starting local web controls for TonyPi at %ROBOT_IP%.
python -B -X utf8 "%~dp0fah_main.py" --robot "%ROBOT_IP%" --host 127.0.0.1 --port %PORT% %CAMERA_OPTION% --open-browser
goto :local_exit


:mock
echo Starting local simulation.
python -B -X utf8 "%~dp0fah_main.py" --mock --host 127.0.0.1 --port %PORT% --open-browser

:local_exit
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%


REM ------------------------------------------------------------
REM ------------------------------------------------------------
:setup_ssh
set "SSH_OPTS=-o StrictHostKeyChecking=yes -o NumberOfPasswordPrompts=1 -o ConnectTimeout=10"
goto :eof

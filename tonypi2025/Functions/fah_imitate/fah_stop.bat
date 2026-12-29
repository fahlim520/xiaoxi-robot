@echo off
setlocal
title Stop TonyPi Local Games
if /i "%~1"=="remote" goto :legacy
set "PORT=8090"
python -B -c "import urllib.request as u; r=u.Request('http://127.0.0.1:%PORT%/api/local/stop',data=b'',headers={'X-Fah-Local':'stop'}); print('Local game closed.' if u.build_opener(u.ProxyHandler({})).open(r,timeout=3).status==200 else 'Check the game window.')" 2>nul
if errorlevel 1 echo Local games are not running on port %PORT%.
exit /b 0

:legacy
if not defined ROBOT_IP (
  echo Set ROBOT_IP to your TonyPi address first. See README.md.
  exit /b 1
)
title Restore TonyPi Stock Control

if not defined ROBOT_USER set "ROBOT_USER=pi"


echo.
echo   Stopping the legacy web service and restoring stock TonyPi control.
echo.
ssh -t -o StrictHostKeyChecking=yes -o NumberOfPasswordPrompts=1 -o ConnectTimeout=10 ^
  %ROBOT_USER%@%ROBOT_IP% "pkill -f [f]ah_main[.]py; sleep 1; sudo systemctl start tonypi.service joystick.service multi_control_client.service && systemctl is-active --quiet tonypi.service"
if errorlevel 1 (
  echo   Could not restore stock control. See the connection or service error above.
  pause
  exit /b 1
)
echo.
echo   Stock TonyPi control has been restored.
pause

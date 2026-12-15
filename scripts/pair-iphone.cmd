@echo off
setlocal
rem The installer substitutes the verified computer settings. The launcher contains no pairing secret.
cd /d "%USERPROFILE%"
"%SystemRoot%\System32\wsl.exe" -d @DISTRO@ -u @USER@ -e /bin/bash "@ROOT@/scripts/pair-computer.sh" --no-open --address "@ORIGIN@"
if errorlevel 1 goto failed
if not exist "%LOCALAPPDATA%\MATT" mkdir "%LOCALAPPDATA%\MATT"
copy /y "@STATEPAGE@" "%LOCALAPPDATA%\MATT\pair-computer.html" >nul
if errorlevel 1 goto failed
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (
  start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%LOCALAPPDATA%\MATT\pair-computer.html"
) else (
  start "" "%LOCALAPPDATA%\MATT\pair-computer.html"
)
exit /b 0
:failed
echo Could not open the pairing QR. Check that WSL and M.A.T.T. are running.
pause
exit /b 1

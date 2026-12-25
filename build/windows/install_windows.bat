@echo off
setlocal
cd /d "%~dp0\..\.."

set "FROMBUILD="
if /i "%~1"=="--from-build" set "FROMBUILD=1"

if not exist "dist\MultiAIDebate.exe" goto :noexe

set "PY="
python -c "import sys" >nul 2>nul && set "PY=python"
if defined PY goto :pyok
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
:pyok
if not defined PY goto :nopython

set "ILOG=%~dp0install_log.txt"
%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 goto :cli

echo.
echo Opening the installer window...
%PY% "build\windows\installer_gui.py" --exe "dist\MultiAIDebate.exe" 2>> "%ILOG%"
set "RC=%ERRORLEVEL%"
if "%RC%"=="3" goto :cancelled
if not "%RC%"=="0" goto :failed
if not defined FROMBUILD goto :okpause
exit /b 0

:cli
echo.
echo [INFO] tkinter is not available, using the text mode installer.
%PY% "build\windows\installer_gui.py" --exe "dist\MultiAIDebate.exe" --cli 2>> "%ILOG%"
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" goto :okpause
goto :failed

:okpause
echo.
echo [DONE] Installer finished. Use the shortcut on Desktop or Start Menu to open the app.
if not defined FROMBUILD pause
exit /b 0

:cancelled
echo.
echo [CANCELLED] You closed the installer window. Nothing was installed.
echo   Run build\windows\install_windows.bat again whenever you want to install.
if not defined FROMBUILD pause
exit /b 3

:failed
echo.
echo [ERROR] Installation failed. Read the message shown in the installer window.
if exist "%ILOG%" echo Log file: %ILOG%
if not defined FROMBUILD pause
exit /b 1

:noexe
echo.
echo [ERROR] dist\MultiAIDebate.exe not found.
echo Please run build\windows\build_windows.bat first: it builds the exe.
if not defined FROMBUILD pause
exit /b 2

:nopython
echo.
echo [ERROR] Python 3.10+ not found. The installer runs on Python.
echo Install Python from python.org and tick "Add python.exe to PATH", then run again.
if not defined FROMBUILD pause
exit /b 2

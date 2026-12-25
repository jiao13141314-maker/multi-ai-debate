@echo off
setlocal
cd /d "%~dp0\..\.."
set "LOG=%~dp0build_log.txt"
echo ==== build start %DATE% %TIME% ==== > "%LOG%"

if not exist "app\server.py" goto :nofiles

set "PY="
python -c "import sys" >nul 2>nul && set "PY=python"
if defined PY goto :pyok
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
:pyok
if not defined PY goto :nopython
echo Using Python: %PY%
echo Using Python: %PY% >> "%LOG%"

echo.
echo [1/5] Installing dependencies (first run may take 1-3 minutes)...
%PY% -m pip install --upgrade pip >> "%LOG%" 2>&1
%PY% -m pip install -r requirements-win.txt >> "%LOG%" 2>&1
if errorlevel 1 goto :pipfail
echo [1/5] OK >> "%LOG%"

echo.
echo [2/5] Self-test backend...
%PY% desktop.py --selftest
if errorlevel 1 goto :fail
echo [2/5] OK >> "%LOG%"

echo.
echo [3/5] Building exe with PyInstaller (1-3 minutes)...
echo       Progress is saved to build\windows\build_log.txt, please wait...
%PY% -m PyInstaller build\windows\app.spec --noconfirm --clean >> "%LOG%" 2>&1
if errorlevel 1 goto :buildfail
if not exist "dist\MultiAIDebate.exe" goto :buildfail
echo [3/5] OK >> "%LOG%"

echo.
echo [4/5] Opening the installer window...
echo       A window will pop up: pick the install folder there and click the blue button.
call "build\windows\install_windows.bat" --from-build
if errorlevel 3 goto :cancelled
if errorlevel 1 goto :fail
echo [4/5] OK >> "%LOG%"

echo.
echo [5/5] DONE. Build and install finished.
echo   - Shortcuts were created on Desktop and in the Start Menu.
echo   - Double-click the Desktop shortcut to open the app.
echo   - The exe is also here: %CD%\dist\MultiAIDebate.exe
echo.
pause
exit /b 0

:nofiles
echo.
echo [ERROR] app\server.py not found.
echo Please extract the whole zip to a normal folder first, then run this file again.
echo.
pause
exit /b 1

:nopython
echo.
echo [ERROR] Python 3.10+ not found.
echo Install Python from python.org and tick "Add python.exe to PATH", then run again.
echo.
pause
exit /b 1

:pipfail
echo.
echo [ERROR] Installing Python packages failed. Nothing was installed.
echo Check the network connection, or run build_windows.bat again as administrator.
echo ----- last lines of build_log.txt -----
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -Tail 20 '%LOG%'"
echo ---------------------------------------
echo.
pause
exit /b 1

:buildfail
echo.
echo [ERROR] Building MultiAIDebate.exe FAILED. The exe was not created and nothing was installed.
echo ----- last lines of build_log.txt -----
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -Tail 30 '%LOG%'"
echo ---------------------------------------
echo Full log: %LOG%
echo Copy the lines above when asking for help, then run build_windows.bat again.
echo.
pause
exit /b 1

:cancelled
echo.
echo [CANCELLED] Installer window was closed, so nothing was installed.
echo   The exe is already built: %CD%\dist\MultiAIDebate.exe
echo   Run build\windows\install_windows.bat again whenever you want to install it.
echo.
pause
exit /b 0

:fail
echo.
echo [ERROR] A step failed. Nothing was installed.
echo ----- last lines of build_log.txt -----
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -Tail 20 '%LOG%'"
echo ---------------------------------------
echo Full log: %LOG%
echo.
pause
exit /b 1

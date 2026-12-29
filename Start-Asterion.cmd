@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto check
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto plain
py -3 -m venv .venv
if errorlevel 1 goto fail
goto check
:plain
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto needpython
python -m venv .venv
if errorlevel 1 goto fail
:check
"%PY%" -c "import asterion.app, uvicorn" >nul 2>&1
if not errorlevel 1 goto run
echo Installing Asterion Studio dependencies...
"%PY%" -m pip --disable-pip-version-check install -r requirements.txt
if errorlevel 1 goto fail
:run
"%PY%" -m asterion serve --open %*
if errorlevel 1 goto fail
exit /b 0
:needpython
echo Please install Python 3.11 or newer and try again.
:fail
echo Asterion Studio could not start. Check the message above.
pause
exit /b 1

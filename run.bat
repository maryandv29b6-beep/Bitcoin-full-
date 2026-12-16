@echo off
rem FlowLens for Windows: run.bat  (live)   or   run.bat --demo   (synthetic data)
rem The window stays open after an error or a stop, so the message can be read.
if not exist "%~dp0backend\requirements.txt" goto nobackend
cd /d "%~dp0backend"
if not exist .venv\Scripts\python.exe (
  echo [FlowLens] First run: creating the Python environment...
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist .venv\Scripts\python.exe goto nopython
call .venv\Scripts\activate.bat
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto oldpython
echo [FlowLens] Checking dependencies, the first run can take a few minutes...
python -m pip install -q -r requirements.txt
if errorlevel 1 goto nodeps
if exist ..\config\flowlens.config.json set FLOWLENS_CONFIG=..\config\flowlens.config.json
echo.
echo [FlowLens] Open http://127.0.0.1:8000 in a browser on THIS computer.
echo [FlowLens] Keep this window open while you use the site. Ctrl+C stops the server.
echo.
python -m flowlens serve %*
echo.
echo [FlowLens] The server has stopped. If there is an error above, see INSTALL.md, section 10.
pause
exit /b

:nobackend
echo.
echo [FlowLens] The "backend" folder was not found next to run.bat.
echo Unpack the whole archive first: right-click the FlowLens zip file, choose "Extract All",
echo then open the extracted FlowLens folder and run run.bat from there.
echo Starting run.bat directly from inside the zip does not work.
pause
exit /b 1

:nopython
echo.
echo [FlowLens] Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
echo then run run.bat again.
pause
exit /b 1

:oldpython
echo.
echo [FlowLens] Python 3.10 or newer is required. Install a newer Python from https://www.python.org/downloads/
echo then delete the folder backend\.venv and run run.bat again.
pause
exit /b 1

:nodeps
echo.
echo [FlowLens] Could not install the dependencies. Check the internet connection and run run.bat again.
pause
exit /b 1

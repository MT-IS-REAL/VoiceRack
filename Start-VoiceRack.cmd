@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto check
echo Setting up VoiceRack in .venv ...
py -3.13 -I -c "import sys,tkinter; assert sys.maxsize > 2**32" >nul 2>&1
if not errorlevel 1 (
    py -3.13 -I -m venv .venv
    if errorlevel 1 goto failed
    goto check
)
python -I -c "import sys,tkinter; assert sys.version_info[:2] == (3,13) and sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 goto missing
python -I -m venv .venv
if errorlevel 1 goto failed

:check
"%PY%" -I -c "import sys,tkinter; assert sys.version_info[:2] == (3,13) and sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 goto missing
"%PY%" -I -X utf8 -c "from importlib.metadata import version; from pathlib import Path; import numpy,pedalboard,sounddevice; assert all(version(k)==v for k,v in (line.split('==') for line in Path('requirements.txt').read_text('utf-8-sig').splitlines() if line.strip()))" >nul 2>&1
if not errorlevel 1 goto launch
echo Installing VoiceRack dependencies from PyPI ...
"%PY%" -I -X utf8 -m pip install --only-binary=:all: --index-url https://pypi.org/simple -r requirements.txt
if errorlevel 1 goto failed

:launch
if /i "%~1"=="--check" (
    "%PY%" -I -X utf8 -m unittest discover -s tests -v
    if errorlevel 1 exit /b 1
    exit /b 0
)
"%PY%" -I -X utf8 rack.py
if errorlevel 1 goto failed
exit /b 0

:missing
echo Install 64-bit Python 3.13 with Tcl/Tk and pip from https://www.python.org/downloads/windows/
echo If .venv uses a different interpreter, try a fresh copy of VoiceRack.
:failed
echo VoiceRack could not start. See README.md and the error above.
pause
exit /b 1

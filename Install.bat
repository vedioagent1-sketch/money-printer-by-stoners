@echo off
rem Money Printer by Stoners - Windows: double-click to install (run it again any time: finished steps are kept).
rem Needs Python 3.11 or newer from python.org (tick "Add python.exe to PATH") and the Microsoft Visual C++
rem Redistributable (x64) - the AI packages cannot start without it. FFmpeg is downloaded by this installer.
rem   Install.bat --new-key    make a new dashboard key (the old one stops working)
cd /d "%~dp0"
set "PY="
for %%V in (3.13 3.12 3.11 3.14) do if not defined PY (py -%%V -c "pass" >nul 2>&1 && set "PY=py -%%V")
if not defined PY (python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python")
if not defined PY (echo. & echo NOT INSTALLED: Python 3.11 or newer. Get it from https://www.python.org/downloads/ & pause & exit /b 1)

set "VENV=work\comic_pipeline\.venv"
echo. & echo == 1/4 Python environment
if not exist "%VENV%\Scripts\python.exe" %PY% -m venv "%VENV%" || (echo NOT INSTALLED: the Python environment & pause & exit /b 1)
"%VENV%\Scripts\python.exe" -m pip install -q --upgrade pip

set "EXTRA="
where nvidia-smi >nul 2>&1 || set "EXTRA=--extra-index-url https://download.pytorch.org/whl/cpu"
echo. & echo == 2/4 Python packages (a few minutes the first time)
rem pkuseg (needed by the voice) builds from source on some Pythons: numpy and Cython must be installed first
"%VENV%\Scripts\python.exe" -m pip install -q numpy cython "setuptools<81" wheel
"%VENV%\Scripts\python.exe" -m pip install -q --no-build-isolation pkuseg==0.0.25
"%VENV%\Scripts\python.exe" -m pip install -r requirements.txt %EXTRA% || (echo NOT INSTALLED: the Python packages & pause & exit /b 1)

echo. & echo == 3/4 Free AI models, voices, fonts and FFmpeg (about 3 GB the first time)
"%VENV%\Scripts\python.exe" work\agency_management\install_assets.py || (echo Some downloads failed - run this installer again, finished downloads are kept & pause & exit /b 1)

echo. & echo == 4/4 Your dashboard key
set "NEWKEY="
if "%~1"=="--new-key" set "NEWKEY=1"
if not exist "work\agency_management\dashboard_owner.json" set "NEWKEY=1"
if defined NEWKEY (
  "%VENV%\Scripts\python.exe" work\agency_management\dashboard.py --new-owner-key
  echo    ^^ copy this key now - you need it to log in. Lost it? Run:  Install.bat --new-key
) else (
  echo    You already have a key. Lost it? Run:  Install.bat --new-key
)

call "%~dp0Start.bat"
echo. & echo Installed. Next time, double-click Start.bat
pause

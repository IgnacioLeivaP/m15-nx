@echo off
rem Magic 2015 for Nintendo Switch: double-click this file to build the SD card folder.
rem It checks the programs, downloads the build dependencies the first time and runs install\install.py.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Magic 2015 for Nintendo Switch - builder

where py >nul 2>nul
if errorlevel 1 (
    echo Python is not installed. Install it, close this window and double-click build.bat again:
    echo     winget install Python.Python.3.12
    echo or download it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^).
    goto :fail
)
py -3 -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
if errorlevel 1 (
    echo Python 3.9 or newer is needed:  winget install Python.Python.3.12
    goto :fail
)
py -3 -c "import PIL, numpy, xxhash, zstandard" >nul 2>nul
if errorlevel 1 (
    echo Installing the Python packages the installer uses: Pillow numpy xxhash zstandard
    py -3 -m pip install --user --disable-pip-version-check Pillow numpy xxhash zstandard
    if errorlevel 1 goto :fail
)

py -3 -B -u install\install.py %*
if errorlevel 1 goto :fail
echo.
pause
exit /b 0

:fail
echo.
echo The build stopped. Read the message above, fix it and double-click build.bat again:
echo the steps that already finished are not repeated.
pause
exit /b 1

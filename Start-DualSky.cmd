@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" "%~dp0dualsky.py" %*
    goto done
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
    if not errorlevel 1 (
        py -3 "%~dp0dualsky.py" %*
        goto done
    )
)
where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
    if not errorlevel 1 (
        python "%~dp0dualsky.py" %*
        goto done
    )
)
echo Python 3.10 or newer is required.
echo Install Python from https://www.python.org/downloads/windows/ and enable Add Python to PATH.
pause
exit /b 1
:done
if errorlevel 1 pause
exit /b

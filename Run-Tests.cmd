@echo off
cd /d "%~dp0"
if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" -m unittest discover -s tests -v
    goto done
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -m unittest discover -s tests -v
) else (
    python -m unittest discover -s tests -v
)
:done
pause

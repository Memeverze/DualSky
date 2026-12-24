@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" "%~dp0export_diagnostics.py" %*
    goto done
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0export_diagnostics.py" %*
) else (
    python "%~dp0export_diagnostics.py" %*
)
:done
pause

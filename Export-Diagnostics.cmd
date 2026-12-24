@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0export_diagnostics.py" %*
) else (
    python "%~dp0export_diagnostics.py" %*
)
pause

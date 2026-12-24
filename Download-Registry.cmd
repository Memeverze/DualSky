@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0download_registry.py"
) else (
    python "%~dp0download_registry.py"
)
pause

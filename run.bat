@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0gitconfig_manager.py"
    exit /b
)
python "%~dp0gitconfig_manager.py"
pause

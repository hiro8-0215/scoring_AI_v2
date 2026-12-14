@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist "%~dp0config\settings.local.yaml" (
    echo [案内] 初回設定が見つかりません。先に Setup.cmd を起動します...
    call "%~dp0Setup.cmd"
    exit /b %ERRORLEVEL%
)

set PYTHONPATH=%~dp0src
python -m grader.cli run %*

echo.
pause

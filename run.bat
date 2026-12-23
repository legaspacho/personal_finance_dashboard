@echo off
rem Double-click to start the dashboard (see run.py for options, e.g. run.bat --skip-prices)
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 run.py %*
) else (
    python run.py %*
)
echo.
pause

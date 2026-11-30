@echo off
REM SeaCorr - Shipborne Marine Atmospheric Corrosion Monitoring System
REM Quick run script for development
REM Usage: run.bat              (starts with actual serial connection)
REM        run.bat --demo       (starts in demo mode with synthetic data)

setlocal EnableExtensions EnableDelayedExpansion

cd /d "%~dp0"

echo ========================================
echo SeaCorr - Quick Start
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Please install Python and add it to PATH.
    exit /b 1
)

echo Checking Python version...
python --version
echo.

REM Pass all arguments to main.py
python main.py %*

if errorlevel 1 (
    echo.
    echo [ERROR] Application failed to start. Check log above.
    pause
    exit /b 1
)

endlocal
exit /b 0

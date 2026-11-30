@echo off
setlocal
cd /d "%~dp0"
set "cpu=%PROCESSOR_ARCHITEW6432%"
if not defined cpu set "cpu=%PROCESSOR_ARCHITECTURE%"
if /I "%cpu%"=="AMD64" (
    "%~dp0bin\AudioLabV6-x64.exe"
) else if /I "%cpu%"=="ARM64" (
    "%~dp0bin\AudioLabV6-arm64.exe"
) else (
    echo This package requires Windows 11 on x64 or ARM64.
    pause
    exit /b 1
)
if errorlevel 1 pause

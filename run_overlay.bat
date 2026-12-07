@echo off
cd /d "%~dp0"
if /I "%~1"=="--lock" (
    python overlay.py %*
) else (
    start "" /b pythonw.exe "%~dp0overlay.py" %*
)

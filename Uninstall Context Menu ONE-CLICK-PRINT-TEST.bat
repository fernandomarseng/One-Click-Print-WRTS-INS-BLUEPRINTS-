@echo off
setlocal

set "MENU_KEY=HKCU\Software\Classes\Directory\Background\shell\ONE-CLICK-PRINT-TEST"

reg delete "%MENU_KEY%" /f >nul 2>&1

if errorlevel 1 (
    echo No entry found, or uninstall failed:
    echo %MENU_KEY%
    pause
    exit /b 1
)

echo Removed context-menu entry: ONE-CLICK-PRINT-TEST
pause
exit /b 0

@echo off
setlocal

REM Install a "Show more options" context-menu item for folder background.
set "MENU_KEY=HKCU\Software\Classes\Directory\Background\shell\ONE-CLICK-PRINT-TEST"
set "SCRIPT_DIR=%~dp0"
set "LAUNCHER=%SCRIPT_DIR%Run One-Click Print.bat"

if not exist "%LAUNCHER%" (
    echo [ERROR] Launcher not found:
    echo         "%LAUNCHER%"
    echo Place this installer in the same folder as "Run One-Click Print.bat".
    pause
    exit /b 1
)

reg add "%MENU_KEY%" /ve /d "ONE-CLICK-PRINT-TEST" /f >nul
reg add "%MENU_KEY%" /v "Icon" /d "imageres.dll,-5324" /f >nul
reg add "%MENU_KEY%\command" /ve /d "cmd.exe /c \"\"%LAUNCHER%\" \"%%V\"\"" /f >nul

if errorlevel 1 (
    echo [ERROR] Failed to install context-menu entry.
    echo Try running this file as your normal user inside Windows.
    pause
    exit /b 1
)

echo Installed successfully.
echo Entry name: ONE-CLICK-PRINT-TEST
echo Location: Show more options ^> ONE-CLICK-PRINT-TEST
pause
exit /b 0

@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "FOUND_PYW="
for /f "delims=" %%P in ('where pythonw 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PYEXE=%%~dpPpython.exe"
        if exist "!PYEXE!" (
            "!PYEXE!" -c "import PyQt6" >nul 2>nul
            if not errorlevel 1 (
                set "FOUND_PYW=%%P"
                goto :launch
            )
        )
    )
)

echo [GB Playground] No Python with PyQt6 found.
echo Install dependencies first:
echo     pip install -r requirements.txt
pause
exit /b 1

:launch
start "" "!FOUND_PYW!" "%~dp0app.py"

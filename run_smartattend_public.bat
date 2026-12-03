@echo off
title SmartAttend Public Master Link
cd /d "%~dp0"

echo ===================================================================
echo               Starting SmartAttend Public Server
echo ===================================================================
echo.

if "%SMARTATTEND_SECRET_KEY%"=="" if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
        if /i "%%~A"=="SMARTATTEND_SECRET_KEY" set "SMARTATTEND_SECRET_KEY=%%~B"
    )
)

if "%SMARTATTEND_SECRET_KEY%"=="" (
    echo Note: SMARTATTEND_SECRET_KEY environment variable is not set.
    echo       Flask will generate a temporary session key for this run.
    echo       For persistent demo sessions, set SMARTATTEND_SECRET_KEY or add it to .env.
    echo.
)

echo 1. Starting SmartAttend Flask backend...
start /b "" ".\.venv\Scripts\python.exe" app.py > nul 2>&1
timeout /t 3 /nobreak > nul

echo 2. Generating your Public Master HTTPS Link...
echo    - Opens on any smartphone, tablet, or external laptop.
echo    - Works across different Wi-Fi networks and mobile cellular data.
echo    - Copy the "https://..." link shown below to open SmartAttend.
echo ===================================================================
echo.

ssh -o StrictHostKeyChecking=no -R 80:127.0.0.1:5000 nokey@localhost.run
pause

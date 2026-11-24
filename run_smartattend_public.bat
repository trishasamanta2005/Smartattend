@echo off
title SmartAttend Public Master Link
echo ===================================================================
echo               Starting SmartAttend Public Server
echo ===================================================================
echo.
echo 1. Starting Flask Application on Port 5000...
start /b "" ".\.venv\Scripts\python.exe" app.py > nul 2>&1
timeout /t 2 > nul

echo.
echo 2. Generating your Public Master HTTPS Link...
echo    (This link works from any phone, laptop, or mobile data network)
echo ===================================================================
echo.
ssh -o StrictHostKeyChecking=no -R 80:127.0.0.1:5000 nokey@localhost.run
pause

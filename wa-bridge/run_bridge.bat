@echo off
title VoiceFlow [3/4] - WhatsApp Web Bridge (:8100)
cd /d "%~dp0"
echo ===============================================================================
echo   VoiceFlow [3/4] - WhatsApp Web Bridge (Node.js)
echo   Bridge Port: http://127.0.0.1:8100
echo ===============================================================================
echo.
node index.js
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] WhatsApp Bridge exited with error code %ERRORLEVEL%.
    pause
)


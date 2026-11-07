@echo off
title VoiceFlow [2/4] - Frontend Dashboard (:5174)
cd /d "%~dp0"
echo ===============================================================================
echo   VoiceFlow [2/4] - Frontend Dashboard (React + Vite)
echo   Opening on: http://localhost:5174/app
echo ===============================================================================
echo.
call npm.cmd run dev
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Frontend exited with error code %ERRORLEVEL%.
    pause
)

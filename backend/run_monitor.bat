@echo off
title VoiceFlow [4/4] - Voice & Brain Telemetry
cd /d "%~dp0\.."
echo ===============================================================================
echo   VoiceFlow [4/4] - Voice, TTS, Brain & Telemetry Monitor
echo   Streaming live events and engine telemetry...
echo ===============================================================================
echo.
"backend\venv\Scripts\python.exe" backend\monitor_engine.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Telemetry Monitor exited with error code %ERRORLEVEL%.
    pause
)


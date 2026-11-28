@echo off
title VoiceFlow [1/4] - Backend API (:8000)
cd /d "%~dp0"
echo ===============================================================================
echo   VoiceFlow [1/4] - Backend API (FastAPI + Uvicorn)
echo   Listening on: http://127.0.0.1:8000  (API Docs: http://127.0.0.1:8000/docs)
echo ===============================================================================
echo.
"venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Backend exited with error code %ERRORLEVEL%.
    pause
)


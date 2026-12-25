@echo off
rem Opens the owner's admin panel. It answers on this computer only, and needs the main owner's login.
curl -s -o nul --max-time 5 http://localhost:8000/health && start "" http://localhost:8000/admin || echo VoiceGuru AI abhi band hai. Pehle start.bat chalayein, phir ye dobara chalayein.

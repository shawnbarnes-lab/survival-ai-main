@echo off
REM ── SurvivalAI — Development launcher ─────────────────────────────────────
REM Points the Electron app at your existing rag_project for dev/testing.
REM Run this from the survivalai-pc directory.

set SCRIPT_DIR=%~dp0
set RAG_PROJECT=%SCRIPT_DIR%..\rag_project

REM Try to find rag_project in common locations
if not exist "%RAG_PROJECT%" (
    set RAG_PROJECT=%USERPROFILE%\rag_project
)
if not exist "%RAG_PROJECT%" (
    echo ERROR: rag_project not found.
    echo Set RAG_PROJECT env var to the directory containing wikipedia_bge.faiss
    pause
    exit /b 1
)

echo SurvivalAI Dev Mode
echo ───────────────────────────────────
echo   RAG data: %RAG_PROJECT%
echo   Backend : Python (conda rag env)
echo ───────────────────────────────────

REM Activate conda env and start Python backend in background
set SURVIVALAI_DATA_DIR=%RAG_PROJECT%
set RAG_PORT=8712
set PYTHONUNBUFFERED=1

REM Start backend in a new window so you can see its logs
start "SurvivalAI Backend" cmd /k "conda activate rag && python %SCRIPT_DIR%backend\service.py"

REM Give backend a moment to start, then launch Electron
timeout /t 5 /nobreak >nul

echo Starting Electron...
npx electron . --dev

REM When Electron exits, kill backend window
taskkill /fi "WINDOWTITLE eq SurvivalAI Backend" /t /f >nul 2>&1

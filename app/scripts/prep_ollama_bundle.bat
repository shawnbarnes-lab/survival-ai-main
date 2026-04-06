@echo off
REM ── Prep Ollama bundle for SurvivalAI build ──────────────────────────────
REM Downloads ollama.exe and copies the qwen3:8b model into ollama_bundle/
REM so electron-builder can include them in the installer.
REM
REM Run AFTER: ollama pull qwen3:8b (so the model is already downloaded)
REM Run BEFORE: build.bat

setlocal
set BUNDLE_DIR=%~dp0..\ollama_bundle
set OLLAMA_VERSION=0.6.2

echo.
echo ╔══════════════════════════════════════════════════════╗
echo ║     SurvivalAI — Ollama Bundle Prep                  ║
echo ╚══════════════════════════════════════════════════════╝
echo.

REM ── Step 1: Create bundle directory ──────────────────────────────────────
if not exist "%BUNDLE_DIR%" mkdir "%BUNDLE_DIR%"
if not exist "%BUNDLE_DIR%\models" mkdir "%BUNDLE_DIR%\models"

REM ── Step 2: Download Ollama for Windows ──────────────────────────────────
echo [1/2] Downloading ollama.exe (v%OLLAMA_VERSION%)...
if not exist "%BUNDLE_DIR%\ollama.exe" (
    curl -L -o "%BUNDLE_DIR%\ollama.exe" "https://github.com/ollama/ollama/releases/download/v%OLLAMA_VERSION%/ollama-windows-amd64.exe"
    if errorlevel 1 (
        echo ERROR: Failed to download ollama.exe
        exit /b 1
    )
    echo       ✓ Downloaded ollama.exe
) else (
    echo       ✓ ollama.exe already exists
)

REM ── Step 3: Copy model files ─────────────────────────────────────────────
echo [2/2] Copying qwen3:8b model files...

REM Ollama stores models in %USERPROFILE%\.ollama\models by default
set OLLAMA_MODELS_SRC=%USERPROFILE%\.ollama\models
if not exist "%OLLAMA_MODELS_SRC%" (
    echo ERROR: Ollama models directory not found at %OLLAMA_MODELS_SRC%
    echo Make sure you have run: ollama pull qwen3:8b
    exit /b 1
)

REM Copy the entire models directory (manifests + blobs)
xcopy /E /I /Y "%OLLAMA_MODELS_SRC%" "%BUNDLE_DIR%\models" >nul
if errorlevel 1 (
    echo ERROR: Failed to copy model files
    exit /b 1
)

echo       ✓ Model files copied

REM ── Summary ──────────────────────────────────────────────────────────────
echo.
echo ╔══════════════════════════════════════════════════════╗
echo ║     Bundle ready!                                    ║
echo ╚══════════════════════════════════════════════════════╝
echo.
echo   ollama_bundle\
echo     ollama.exe       — Ollama server
echo     models\          — qwen3:8b model (~5.2 GB)
echo.
echo   Next: run build.bat to build the installer
echo.

endlocal

#!/bin/bash
# ── SurvivalAI — Development launcher (Linux) ─────────────────────────────────
# Points the Electron app at your existing rag_project for dev/testing.
# Run this from the survivalai-pc directory.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RAG_PROJECT="${SURVIVALAI_DATA_DIR:-/home/nodef/rag_project}"

if [ ! -d "$RAG_PROJECT" ]; then
    echo "ERROR: rag_project not found at $RAG_PROJECT"
    echo "Set SURVIVALAI_DATA_DIR env var to the directory containing wikipedia_bge.faiss"
    exit 1
fi

echo "SurvivalAI Dev Mode (Linux)"
echo "───────────────────────────────────"
echo "  RAG data: $RAG_PROJECT"
echo "  Backend : Python (conda rag env)"
echo "───────────────────────────────────"

export SURVIVALAI_DATA_DIR="$RAG_PROJECT"
export RAG_PORT=8712
export PYTHONUNBUFFERED=1

# Start backend in background
echo "Starting backend..."
eval "$($HOME/miniconda3/bin/conda shell.bash hook)"
conda activate rag
python "$SCRIPT_DIR/backend/service.py" &
BACKEND_PID=$!

# Wait for backend to be ready
echo "Waiting for backend (port $RAG_PORT)..."
for i in $(seq 1 30); do
    if curl -s "http://127.0.0.1:$RAG_PORT/health" >/dev/null 2>&1; then
        echo "  Backend ready!"
        break
    fi
    sleep 2
done

# Launch Electron (disable sandbox for Linux testing)
echo "Starting Electron..."
export ELECTRON_DISABLE_SANDBOX=1
npx electron . --dev --no-sandbox

# Cleanup
echo "Shutting down backend..."
kill $BACKEND_PID 2>/dev/null
wait $BACKEND_PID 2>/dev/null
echo "Done."

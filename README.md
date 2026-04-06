# SurvivalAI PC Edition

Offline Wikipedia search + AI assistant that runs entirely on your machine. No cloud, no API keys, no data collection. Just 6.7 million Wikipedia articles, your own documents, and a local LLM that actually cites its sources.

Originally built as a humanitarian tool — the idea is that knowledge shouldn't require an internet connection.

## What it does

- Full semantic search across all of English Wikipedia (6.7M chunked articles, ~400 words each)
- AI answers powered by Gemma 4 that are formatted like Wikipedia articles with section headers, structured flow, and inline citations
- Upload your own PDFs, text files, DOCX — they get vectorized and searched alongside Wikipedia
- Color-coded source attribution in AI responses (so you can tell what came from Wikipedia vs your documents vs the model's own knowledge at a glance)
- Fair ranking system that guarantees your uploaded documents get representation in results even against Wikipedia's massive index
- Voice input via Whisper, text-to-speech via Piper
- OCR support for scanned PDFs (tesseract-based, processes page by page to keep memory usage reasonable)
- Everything is offline. Seriously, pull the ethernet cable.

## System Requirements

### Minimum
| | |
|---|---|
| OS | Windows 10/11 (64-bit) or Linux |
| CPU | 4 cores |
| RAM | 8 GB |
| GPU | NVIDIA with 6+ GB VRAM |
| Disk | ~32 GB free after install |

### Recommended
| | |
|---|---|
| CPU | 8+ cores |
| RAM | 16 GB |
| GPU | NVIDIA with 10+ GB VRAM |

If your GPU has less than ~10 GB VRAM, Ollama automatically splits the model between GPU and system RAM. It still works, just a bit slower on generation. This is intentional — it means the app runs on a wider range of hardware instead of just high-end cards.

On 8 GB RAM machines, avoid uploading very large scanned PDFs (the OCR step can spike memory). Text-based PDFs are fine.

## How it works

The search pipeline is two-stage: FAISS vector search pulls candidates from both Wikipedia and your documents, then a cross-encoder reranker scores them by actual relevance to your query. When you have documents uploaded, the system reserves ~40% of result slots for your docs so they don't get drowned out by Wikipedia's 6.7 million chunks.

Gemma 4 takes the top results and writes a Wikipedia-style response. Through prompt engineering, every sentence gets tagged by source — the frontend strips out the tags and applies color coding:

- **Blue** — grounded in Wikipedia passages (cited)
- **Green** — grounded in your uploaded documents (cited)
- **Amber** — model's own knowledge filling gaps between sources
- **Rose** — no relevant passages found, answering from training

The text flows naturally with no visible markers — just color shifts. A legend at the bottom of each answer explains what the colors mean.

## Tech stack

| Layer | What | Why |
|-------|------|-----|
| Frontend | Electron | Cross-platform desktop, works offline |
| Backend | Python / Flask | Handles search, embedding, reranking, file ingestion |
| Vector search | FAISS (IVF+PQ compressed) | 6.7M vectors in 273 MB instead of 26 GB |
| Embeddings | BAAI/bge-large-en-v1.5 | 1024-dim, runs on CPU to save VRAM for the LLM |
| Reranker | cross-encoder/ms-marco-MiniLM-L-12-v2 | Dramatically improves result quality over raw vector similarity |
| LLM | Gemma 4 E4B via Ollama | 12B total params, 4.5B active per forward pass, native thinking mode |
| Voice | Whisper (STT) + Piper (TTS) | Both run locally |
| OCR | Tesseract + pdf2image | For scanned PDFs, page-by-page to control memory |
| Text DB | SQLite (WAL mode) | On-demand row lookup, not loaded into RAM |

Embeddings and reranking intentionally run on CPU. This keeps GPU VRAM free for Gemma 4, which is the most latency-sensitive part of the pipeline. On a 16 GB RAM system the total runtime footprint is around 9-10 GB.

## Setup (dev mode)

### Prerequisites

- [Node.js 20+](https://nodejs.org)
- Python 3.10+ (recommend [Miniconda](https://docs.conda.io/en/latest/miniconda.html))
- [Ollama](https://ollama.com/download)
- NVIDIA GPU drivers + CUDA

### 1. Clone and install dependencies

```bash
git clone https://github.com/shawnbarnes-lab/survival-ai-main.git
cd survival-ai-main

# Python
conda create -n rag python=3.10 -y
conda activate rag
pip install -r app/backend/requirements.txt

# Optional: OCR support for scanned PDFs
pip install pytesseract pdf2image PyMuPDF
# Also need system packages:
# Ubuntu/Debian: sudo apt install tesseract-ocr poppler-utils
# Windows: install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki

# Node
cd app
npm install
cd ..
```

### 2. Download data

The Wikipedia index and chunk database aren't in the repo (they're ~20 GB total). Run the first-run script:

```bash
python app/scripts/first_run.py
```

This downloads:
- `data/wiki_ivfpq.faiss` (273 MB) — compressed FAISS search index
- `data/wikipedia_chunks.db` (~19 GB) — SQLite text database

The embedding and reranker models are downloaded automatically on first backend launch (~1.4 GB total).

Gemma 4 is pulled by Ollama on first launch (~9.6 GB).

### 3. Run

```bash
cd app
npx electron . --dev
```

The backend (Flask on port 8712) starts automatically. Ollama is launched if not already running.

## Project structure

```
app/
  main.js              Electron main process, launches backend + Ollama
  preload.js           IPC bridge (frontend <-> Node)
  package.json         Electron + Node dependencies
  renderer/
    index.html         Main UI (three tabs: Search, My Docs, Settings)
    app.js             Frontend logic, streaming AI renderer, source parser
    style.css          Dark theme, Wikipedia article styling, source colors
  backend/
    service.py         Flask API — search, ask, ingest, transcribe, speak
    requirements.txt   Python dependencies
    environment.yml    Conda env definition
  scripts/
    first_run.py       Downloads Wikipedia data from Internet Archive
    build_index.py     Compresses full FAISS index to IVF+PQ
    migrate_chunks.py  Converts pickle chunks to SQLite
    validate_index.py  Sanity checks on index + DB alignment
data/                  Wikipedia FAISS index + SQLite (gitignored, ~20 GB)
models/                Embedding + reranker models (gitignored, ~1.4 GB)
```

## Building the installer

Windows packaging uses PyInstaller (backend) + electron-builder (frontend) + NSIS (installer). The Azure-signed .exe includes everything — Ollama, models, data — so end users just download and run.

Build docs are in the repo wiki (coming soon).

## License

Apache 2.0

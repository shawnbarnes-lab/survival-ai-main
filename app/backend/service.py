#!/usr/bin/env python3
"""
SurvivalAI PC Edition — Backend Service
Target hardware: any 4+ core CPU · 16 GB RAM · NVIDIA GPU 6+ GB VRAM · Windows 10/11

VRAM allocation (adaptive):
  >10 GB VRAM: all Gemma4 layers on GPU (~9.6 GB) + Whisper (0.5 GB)
  ≤10 GB VRAM: partial Gemma4 on GPU, ~2 GB reserved for Whisper + KV cache,
               remaining layers offloaded to system RAM automatically

RAM allocation (16 GB total):
  OS + Windows 10 .............. 4.0 GB
  Electron + Python ............ 1.0 GB
  BGE-large (CPU) .............. 1.3 GB
  Cross-encoder reranker (CPU).. 0.4 GB
  FAISS IVF+PQ (mmap) .......... 3.0 GB  (file-backed, OS pages as needed)
  SQLite chunks (on-demand) .... 0.1 GB  (5 rows per query, not 17GB pkl)
  ─────────────────────────────────────
  Total ........................ 9.8 GB  ✓  6 GB headroom
"""

import os
import sys
import json

# Fix Unicode output on Windows (PyInstaller console uses CP1252 by default)
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
    try: sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
import sqlite3
import time
import tempfile
import shutil
import subprocess
import threading
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple, Generator

import numpy as np
import faiss
import torch
import requests as http_requests
from flask import Flask, request, jsonify, Response, stream_with_context
from flask_cors import CORS
from sentence_transformers import SentenceTransformer, CrossEncoder

# ── Hardware target ────────────────────────────────────────────────────────────
# Default 4 threads — safe for any quad-core+. Override with SAI_CPU_THREADS.
CPU_THREADS = int(os.environ.get('SAI_CPU_THREADS', '4'))
os.environ['OMP_NUM_THREADS']        = str(CPU_THREADS)
os.environ['MKL_NUM_THREADS']        = str(CPU_THREADS)
os.environ['OPENBLAS_NUM_THREADS']   = str(CPU_THREADS)
os.environ['NUMEXPR_NUM_THREADS']    = str(CPU_THREADS)
faiss.omp_set_num_threads(CPU_THREADS)
torch.set_num_threads(CPU_THREADS)

# ── Paths ──────────────────────────────────────────────────────────────────────
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent
else:
    BASE_DIR = Path(__file__).parent

DATA_DIR      = Path(os.environ.get('SURVIVALAI_DATA_DIR',
                     BASE_DIR.parent / 'data'))
USER_DATA_DIR = Path(os.environ.get('SURVIVALAI_USER_DIR',
                     Path.home() / 'AppData' / 'Roaming' / 'SurvivalAI' / 'user_docs'))

# Wikipedia data files — prefer compressed IVF+PQ index
WIKI_FAISS  = DATA_DIR / os.environ.get('SURVIVALAI_FAISS',
              'wiki_ivfpq.faiss' if (DATA_DIR / 'wiki_ivfpq.faiss').exists()
              else 'wikipedia_bge.faiss')
WIKI_DB     = DATA_DIR / 'wikipedia_chunks.db'

# User doc index
USER_FAISS  = USER_DATA_DIR / 'user.faiss'
USER_DB     = USER_DATA_DIR / 'user_chunks.db'
USER_META   = USER_DATA_DIR / 'user_meta.json'

# ── Service config ────────────────────────────────────────────────────────────
HOST            = os.environ.get('RAG_HOST', '127.0.0.1')
PORT            = int(os.environ.get('RAG_PORT', '8712'))

# Embedding + reranker run on CPU to save VRAM for Qwen3+Whisper
EMBED_MODEL     = os.environ.get('RAG_EMBED_MODEL',  'BAAI/bge-large-en-v1.5')
RERANK_MODEL    = os.environ.get('RAG_RERANK_MODEL', 'cross-encoder/ms-marco-MiniLM-L-12-v2')
EMBED_DEVICE    = 'cpu'   # intentional: preserve VRAM for LLM
RERANK_DEVICE   = 'cpu'   # intentional: preserve VRAM for LLM

# Ollama (LLM) — Gemma4 E4B on GPU (12B total, 4.5B active per forward pass)
OLLAMA_HOST     = os.environ.get('OLLAMA_HOST',  'http://127.0.0.1:11434')
OLLAMA_MODEL    = os.environ.get('OLLAMA_MODEL', 'gemma4')

# Ollama auto-splits model layers between GPU VRAM and CPU RAM —
# no manual layer count needed. Works on any VRAM size (6 GB+).

# Whisper STT — small model, GPU, ~500MB VRAM
WHISPER_MODEL   = os.environ.get('WHISPER_MODEL',  'small')
WHISPER_DEVICE  = 'cuda' if torch.cuda.is_available() else 'cpu'
WHISPER_COMPUTE = 'float16' if WHISPER_DEVICE == 'cuda' else 'int8'

# Piper TTS — CPU, zero VRAM
if getattr(sys, 'frozen', False):
    _PIPER_DEFAULT = str(BASE_DIR / 'piper' / 'piper.exe')
    _PIPER_VOICE_DEFAULT = str(BASE_DIR / 'piper' / 'en_US-amy-medium.onnx')
else:
    _PIPER_DEFAULT = shutil.which('piper') or 'piper'
    _PIPER_VOICE_DEFAULT = str(BASE_DIR / 'piper_voices' / 'en_US-amy-medium.onnx')
PIPER_BIN       = os.environ.get('PIPER_BIN', _PIPER_DEFAULT)
PIPER_VOICE     = os.environ.get('PIPER_VOICE', _PIPER_VOICE_DEFAULT)

# OCR binaries — tesseract + poppler bundled alongside service.exe
if getattr(sys, 'frozen', False):
    _tesseract_dir = BASE_DIR / 'tesseract'
    _poppler_dir = BASE_DIR / 'poppler' / 'Library' / 'bin'
    if _tesseract_dir.exists():
        os.environ.setdefault('TESSDATA_PREFIX', str(_tesseract_dir / 'tessdata'))
        os.environ['PATH'] = str(_tesseract_dir) + os.pathsep + os.environ['PATH']
    if _poppler_dir.exists():
        os.environ['PATH'] = str(_poppler_dir) + os.pathsep + os.environ['PATH']

# RAG
RAG_CTX_CHUNKS  = int(os.environ.get('RAG_CTX_CHUNKS', '5'))
RAG_CTX_CHARS   = int(os.environ.get('RAG_CTX_CHARS',  '900'))
CHUNK_SIZE      = 400
CHUNK_OVERLAP   = 50
NPROBE          = int(os.environ.get('SAI_NPROBE', '128'))  # IVF search quality

# ── Globals ────────────────────────────────────────────────────────────────────
model:    Optional[SentenceTransformer] = None
reranker: Optional[CrossEncoder]       = None

wiki_index  = None          # memory-mapped, no RAM copy
wiki_db_con = None          # SQLite connection — thread-local below
wiki_total  = 0

user_index  = None
user_db_con = None
user_meta:  List[Dict] = []
user_id_map: List[int] = []   # maps FAISS position → SQLite row id

whisper_model = None
_whisper_lock = threading.Lock()
ollama_process = None

app = Flask(__name__)
CORS(app)

# Per-thread SQLite connections (SQLite connections aren't thread-safe)
_wiki_local = threading.local()
_user_local = threading.local()


def get_wiki_con() -> Optional[sqlite3.Connection]:
    if not WIKI_DB.exists():
        return None
    if not hasattr(_wiki_local, 'con'):
        con = sqlite3.connect(str(WIKI_DB), check_same_thread=False)
        con.execute("PRAGMA cache_size=-32768")   # 32MB per-thread page cache
        con.execute("PRAGMA temp_store=MEMORY")
        con.row_factory = sqlite3.Row
        _wiki_local.con = con
    return _wiki_local.con


def get_user_con() -> Optional[sqlite3.Connection]:
    if not USER_DB.exists():
        return None
    if not hasattr(_user_local, 'con'):
        con = sqlite3.connect(str(USER_DB), check_same_thread=False)
        con.execute("PRAGMA cache_size=-16384")
        con.execute("PRAGMA temp_store=MEMORY")
        con.row_factory = sqlite3.Row
        _user_local.con = con
    return _user_local.con


def lookup_chunks(con: sqlite3.Connection, ids: List[int]) -> Dict[int, Tuple[str, str]]:
    """Fetch only the rows we need. O(k) not O(21M)."""
    if not ids or con is None:
        return {}
    placeholders = ','.join('?' * len(ids))
    rows = con.execute(
        f"SELECT id, title, text FROM chunks WHERE id IN ({placeholders})",
        ids
    ).fetchall()
    return {r['id']: (r['title'], r['text']) for r in rows}


# ── Startup ────────────────────────────────────────────────────────────────────
def init():
    global model, reranker, wiki_index, wiki_total

    print('=' * 64)
    print('SurvivalAI PC Edition')
    print('Requires: 4+ core CPU · 16 GB RAM · NVIDIA 6+ GB VRAM')
    print('=' * 64)
    print(f'  Data dir     : {DATA_DIR}')
    print(f'  User dir     : {USER_DATA_DIR}')
    print(f'  CPU threads  : {CPU_THREADS}')
    print(f'  Embed device : {EMBED_DEVICE}  (preserving VRAM for LLM)')
    print(f'  Whisper dev  : {WHISPER_DEVICE}')
    print()

    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Embedding model on CPU — ~1.3 GB RAM, frees VRAM for Qwen3
    print(f'[1/3] Loading embedding model on CPU…')
    print(f'      {EMBED_MODEL}')
    model = SentenceTransformer(EMBED_MODEL, device=EMBED_DEVICE)
    model.max_seq_length = 512
    print(f'      ✓  RAM cost ~1.3 GB  VRAM cost: 0')

    # Reranker on CPU
    print(f'\n[2/3] Loading reranker on CPU…')
    print(f'      {RERANK_MODEL}')
    reranker = CrossEncoder(RERANK_MODEL, device=RERANK_DEVICE)
    print(f'      ✓  RAM cost ~0.4 GB  VRAM cost: 0')

    # FAISS index — memory-mapped, no RAM spike
    print(f'\n[3/3] Opening FAISS index (memory-mapped)…')
    if WIKI_FAISS.exists():
        size_gb = WIKI_FAISS.stat().st_size / 1e9
        print(f'      {WIKI_FAISS.name}  ({size_gb:.1f} GB on disk)')
        # Try memory-mapped first (Linux), fall back to normal read (Windows)
        try:
            wiki_index = faiss.read_index(
                str(WIKI_FAISS),
                faiss.IO_FLAG_MMAP | faiss.IO_FLAG_READ_ONLY
            )
        except RuntimeError:
            wiki_index = faiss.read_index(str(WIKI_FAISS))
        if hasattr(wiki_index, 'nprobe'):
            wiki_index.nprobe = NPROBE
        wiki_total = wiki_index.ntotal
        print(f'      ✓  {wiki_total:,} vectors  nprobe={getattr(wiki_index,"nprobe","n/a")}')
        print(f'      RAM used: ~{size_gb:.1f} GB (OS pages on demand, not all at once)')
    else:
        print(f'      WARNING: {WIKI_FAISS} not found')
        print(f'      Run scripts/build_index.py to build compressed index')

    # SQLite chunks check
    if WIKI_DB.exists():
        con = get_wiki_con()
        count = con.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
        print(f'\n      Chunks DB: {count:,} rows  ({WIKI_DB.stat().st_size/1e6:.0f} MB)')
        print(f'      RAM at runtime: ~50 MB (on-demand lookup)')
    else:
        print(f'\n      WARNING: {WIKI_DB} not found')
        print(f'      Run scripts/migrate_chunks.py to convert pkl → SQLite')

    # Load user index if exists
    _load_user_index()

    print()
    print('─' * 64)
    print(f'  VRAM budget:')
    print(f'    Gemma4 E4B (via Ollama) ....... auto-split GPU/CPU')
    print(f'    Whisper Small ................. ~0.5 GB  GPU')
    print(f'    Headroom ...................... ~1.5 GB')
    print(f'    Embedder + Reranker ........... 0.0 GB  (CPU)')
    print(f'  RAM budget:')
    print(f'    BGE embedder .................. ~1.3 GB')
    print(f'    Reranker ...................... ~0.4 GB')
    print(f'    FAISS mmap .................... ~{WIKI_FAISS.stat().st_size/1e9:.1f} GB' if WIKI_FAISS.exists() else '    FAISS mmap .................... n/a')
    print(f'    SQLite chunks ................. ~0.1 GB')
    print('─' * 64)
    print(f'SurvivalAI ready → http://{HOST}:{PORT}')
    print('─' * 64)


# ── User index ─────────────────────────────────────────────────────────────────
def _open_user_db(write=False):
    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(USER_DB))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("""
        CREATE TABLE IF NOT EXISTS chunks (
            id    INTEGER PRIMARY KEY AUTOINCREMENT,
            name  TEXT NOT NULL,
            title TEXT NOT NULL,
            text  TEXT NOT NULL
        )
    """)
    con.commit()
    con.row_factory = sqlite3.Row
    return con


def _load_user_index():
    global user_index, user_meta, user_id_map
    if USER_FAISS.exists():
        try:
            user_index = faiss.read_index(str(USER_FAISS))
            print(f'  User index: {user_index.ntotal} vectors')
        except Exception as e:
            print(f'  User index load failed: {e}')
    if USER_META.exists():
        user_meta = json.loads(USER_META.read_text())
    # Rebuild FAISS→SQLite id map from DB
    if USER_DB.exists() and user_index is not None:
        con = _open_user_db()
        user_id_map = [r['id'] for r in con.execute("SELECT id FROM chunks ORDER BY id").fetchall()]
        con.close()


def _save_user_index():
    if user_index and user_index.ntotal > 0:
        faiss.write_index(user_index, str(USER_FAISS))
    USER_META.write_text(json.dumps(user_meta, indent=2))


# ── Embedding ──────────────────────────────────────────────────────────────────
def embed(texts: List[str]) -> np.ndarray:
    with torch.no_grad():
        vecs = model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            batch_size=32,
        ).astype('float32')
    return vecs


# ── Search ─────────────────────────────────────────────────────────────────────
def search_wiki(qvec: np.ndarray, k: int) -> List[Dict]:
    if wiki_index is None or wiki_index.ntotal == 0:
        return []
    k = min(k, wiki_index.ntotal)
    distances, indices = wiki_index.search(qvec, k)
    ids = [int(i) for i in indices[0] if i >= 0]
    if not ids:
        return []
    con = get_wiki_con()
    if con is None:
        return []
    rows = lookup_chunks(con, ids)
    hits = []
    for dist, idx in zip(distances[0], indices[0]):
        if idx < 0 or idx not in rows:
            continue
        title, text = rows[idx]
        hits.append({
            'title': title, 'text': text,
            'score': float(dist), 'source': 'wiki', 'chunk_id': int(idx),
        })
    return hits


def search_user(qvec: np.ndarray, k: int) -> List[Dict]:
    global user_index
    if user_index is None or user_index.ntotal == 0:
        return []
    k = min(k, user_index.ntotal)
    distances, indices = user_index.search(qvec, k)
    con = get_user_con()
    if con is None:
        return []
    # Map FAISS positions to actual SQLite row IDs via user_id_map
    faiss_to_sql = {}
    for i in indices[0]:
        if 0 <= i < len(user_id_map):
            faiss_to_sql[int(i)] = user_id_map[int(i)]
    sql_ids = list(faiss_to_sql.values())
    if not sql_ids:
        return []
    rows = {r['id']: (r['title'], r['text'], r['name'])
            for r in con.execute(
                f"SELECT id, title, text, name FROM chunks WHERE id IN ({','.join('?'*len(sql_ids))})",
                sql_ids
            ).fetchall()}
    hits = []
    for dist, idx in zip(distances[0], indices[0]):
        idx = int(idx)
        sql_id = faiss_to_sql.get(idx)
        if sql_id is None or sql_id not in rows:
            continue
        title, text, name = rows[sql_id]
        hits.append({
            'title': title, 'text': text, 'doc': name,
            'score': float(dist), 'source': 'user', 'chunk_id': sql_id,
        })
    return hits


def rerank(query: str, hits: List[Dict], top_k: int) -> List[Dict]:
    if not hits or reranker is None:
        return hits[:top_k]
    pairs = [[query, f"{h['title']}: {h['text'][:512]}"] for h in hits]
    with torch.no_grad():
        scores = reranker.predict(pairs, batch_size=8)
    for h, s in zip(hits, scores):
        h['rerank_score'] = float(s)
    hits.sort(key=lambda x: x['rerank_score'], reverse=True)

    # Guarantee user doc representation when both sources present
    user_hits = [h for h in hits if h.get('source') == 'user']
    wiki_hits = [h for h in hits if h.get('source') != 'user']
    if user_hits and wiki_hits and top_k >= 4:
        # Reserve ~40% of slots for user docs (at least 2)
        user_slots = max(2, top_k * 2 // 5)
        wiki_slots = top_k - user_slots
        merged = wiki_hits[:wiki_slots] + user_hits[:user_slots]
        merged.sort(key=lambda x: x['rerank_score'], reverse=True)
        return merged

    return hits[:top_k]


# ── Text extraction for user docs ──────────────────────────────────────────────
def extract_text(path: str) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in ('.txt', '.md', '.csv'):
        return p.read_text(encoding='utf-8', errors='replace')
    if ext == '.pdf':
        # Try native text extraction first (fast)
        try:
            import pdfplumber
            pages = []
            with pdfplumber.open(str(p)) as pdf:
                for page in pdf.pages:
                    t = page.extract_text()
                    if t and t.strip():
                        pages.append(t)
            if pages:
                return '\n\n'.join(pages)
        except ImportError:
            pass
        # Fallback: OCR for scanned/image PDFs — process page-by-page to avoid OOM
        try:
            from pdf2image import convert_from_path
            import pytesseract
            import pymupdf
            total_pages = len(pymupdf.open(str(p)))
            print(f'  [OCR] Scanned PDF detected — {total_pages} pages, running OCR on {p.name}…',
                  flush=True)
            import gc
            pages = []
            for i in range(1, total_pages + 1):
                imgs = convert_from_path(str(p), dpi=200, first_page=i, last_page=i,
                                         thread_count=4)
                if imgs:
                    t = pytesseract.image_to_string(imgs[0])
                    if t and t.strip():
                        pages.append(t)
                    imgs[0].close()
                    del imgs
                    gc.collect()
                if i % 20 == 0:
                    print(f'  [OCR] {i}/{total_pages} pages…', flush=True)
            print(f'  [OCR] Done — {len(pages)} pages with text', flush=True)
            if pages:
                return '\n\n'.join(pages)
        except ImportError:
            raise RuntimeError('pip install pdfplumber pdf2image pytesseract')
        raise ValueError('No text found — PDF may be empty or unsupported')
    if ext in ('.docx', '.doc'):
        try:
            import docx
            return '\n'.join(para.text for para in docx.Document(str(p)).paragraphs)
        except ImportError:
            raise RuntimeError('pip install python-docx')
    return p.read_text(encoding='utf-8', errors='replace')


def chunk_text(text: str, title: str) -> List[Dict]:
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunks.append({'title': title, 'text': ' '.join(words[i:i + CHUNK_SIZE])})
        i += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks


# ── Ollama helpers ─────────────────────────────────────────────────────────────
def start_ollama_if_needed():
    global ollama_process
    try:
        r = http_requests.get(f'{OLLAMA_HOST}/api/tags', timeout=3)
        if r.status_code == 200:
            print('  Ollama: already running')
            return
    except Exception:
        pass

    candidates = [
        str(BASE_DIR / 'ollama' / 'ollama.exe'),
        str(BASE_DIR / 'ollama' / 'ollama'),
        shutil.which('ollama') or '',
    ]
    ollama_bin = next((c for c in candidates if c and Path(c).exists()), 'ollama')

    env = {
        **os.environ,
        'OLLAMA_MODELS': str(BASE_DIR / 'ollama_models'),
        # Force primary GPU
        'CUDA_VISIBLE_DEVICES': '0',
    }
    print(f'  Ollama: starting ({ollama_bin})…')
    try:
        ollama_process = subprocess.Popen(
            [ollama_bin, 'serve'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        for _ in range(30):
            time.sleep(0.5)
            try:
                if http_requests.get(f'{OLLAMA_HOST}/api/tags', timeout=2).status_code == 200:
                    print('  Ollama: ready')
                    return
            except Exception:
                pass
        print('  Ollama: WARNING — slow to start')
    except FileNotFoundError:
        print(f'  Ollama: not found at {ollama_bin}')


def ensure_model_pulled():
    try:
        r   = http_requests.get(f'{OLLAMA_HOST}/api/tags', timeout=5)
        names = [m.get('name', '') for m in r.json().get('models', [])]
        base  = OLLAMA_MODEL.split(':')[0]
        if any(base in n for n in names):
            print(f'  Model {OLLAMA_MODEL}: already present')
            return
    except Exception:
        pass

    print(f'  Pulling {OLLAMA_MODEL} (first run only, ~9.6 GB)…')
    try:
        with http_requests.post(
            f'{OLLAMA_HOST}/api/pull',
            json={'name': OLLAMA_MODEL},
            stream=True, timeout=3600,
        ) as r:
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                status = d.get('status', '')
                total  = d.get('total', 0)
                done   = d.get('completed', 0)
                pct    = done / total * 100 if total else 0
                if 'pulling' in status or 'verifying' in status:
                    print(f'  {status} {pct:.1f}%', end='\r', flush=True)
        print(f'\n  Model {OLLAMA_MODEL}: ready')
    except Exception as e:
        print(f'  WARNING: model pull failed: {e}')


# ── Whisper STT ────────────────────────────────────────────────────────────────
def get_whisper():
    global whisper_model
    with _whisper_lock:
        if whisper_model is None:
            try:
                from faster_whisper import WhisperModel
                print(f'  Loading Whisper {WHISPER_MODEL} on {WHISPER_DEVICE}…')
                whisper_model = WhisperModel(
                    WHISPER_MODEL,
                    device=WHISPER_DEVICE,
                    compute_type=WHISPER_COMPUTE,
                )
                print('  Whisper: ready')
            except ImportError:
                print('  Whisper: faster-whisper not installed')
    return whisper_model


# ── LLM prompt builder ─────────────────────────────────────────────────────────
SYSTEM_PROMPT = (
    "You are SurvivalAI, an encyclopedic assistant.\n"
    "Write like a Wikipedia article: use ## section headers, neutral encyclopedic tone, "
    "structured flow (overview → details → practical notes). Cite sources as [1], [2], etc.\n\n"
    "COLOR-CODE your response using source tags. Wrap EVERY sentence in exactly one:\n"
    "  [[w]]text[[/w]] — based on Wikipedia passages (cite with [N])\n"
    "  [[u]]text[[/u]] — based on user document passages (cite with [N])\n"
    "  [[g]]text[[/g]] — your knowledge filling gaps, connecting ideas, or adding practical detail\n"
    "  [[n]]text[[/n]] — no passages found; answering from your training only\n\n"
    "Ground ~80% in context passages. ~20% your knowledge for flow and gaps. "
    "Never fabricate statistics, dates, names, or dosages. "
    "Every word must be inside a source tag. "
    "Be clear, simple, and accessible — your answers may help people in real need."
)


def build_rag_prompt(question: str, hits: List[Dict]) -> str:
    if hits:
        ctx = '\n\n'.join(
            f"[{i}] ({'Wikipedia' if h.get('source')=='wiki' else 'User doc'}) — "
            f"{h.get('title','')}\n{h.get('text','')[:RAG_CTX_CHARS]}"
            for i, h in enumerate(hits, 1)
        )
        return (
            f"{SYSTEM_PROMPT}\n\n"
            f"CONTEXT:\n{ctx}\n\n"
            f"QUESTION: {question}\n\n"
            f"Write a Wikipedia-style article answering the question. "
            f"Use [[w]] for Wikipedia-sourced text, [[u]] for user-doc text, "
            f"[[g]] for your own additions. Cite passages as [1], [2], etc."
        )
    else:
        return (
            f"{SYSTEM_PROMPT}\n\n"
            f"CONTEXT: No relevant passages found.\n\n"
            f"QUESTION: {question}\n\n"
            f"No sources matched. Answer from your knowledge using [[n]] tags throughout. "
            f"Note briefly that no sources were found, then answer as best you can."
        )


def stream_ollama(prompt: str) -> Generator[str, None, None]:
    payload = {
        'model':  OLLAMA_MODEL,
        'prompt': prompt,
        'stream': True,
        'think':  True,            # Gemma4 native thinking mode
        'options': {
            'temperature':  0.6,
            'top_p':        0.95,
            'num_ctx':      4096,
            'num_thread':   CPU_THREADS,
            # !! DO NOT set num_gpu — Ollama auto-splits layers between GPU VRAM
            # and CPU RAM.  This is intentional for broad hardware compatibility:
            # users with low VRAM but decent RAM still run the full model.
            # Forcing num_gpu breaks that fallback.  Leave it alone.
        },
    }
    try:
        with http_requests.post(
            f'{OLLAMA_HOST}/api/generate',
            json=payload, stream=True, timeout=300,
        ) as resp:
            if resp.status_code != 200:
                yield f'data: {json.dumps({"type":"error","message":f"Ollama {resp.status_code}"})}\n\n'
                return
            in_think = False
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except Exception:
                    continue
                think_tok = chunk.get('thinking', '')
                ans_tok   = chunk.get('response', '')
                if think_tok:
                    yield f'data: {json.dumps({"type":"thinking","token":think_tok})}\n\n'
                if ans_tok:
                    if '<think>' in ans_tok:
                        in_think = True
                    if in_think:
                        yield f'data: {json.dumps({"type":"thinking","token":ans_tok})}\n\n'
                        if '</think>' in ans_tok:
                            in_think = False
                    else:
                        yield f'data: {json.dumps({"type":"answer","token":ans_tok})}\n\n'
                if chunk.get('done'):
                    yield f'data: {json.dumps({"type":"done"})}\n\n'
                    return
    except Exception as e:
        yield f'data: {json.dumps({"type":"error","message":str(e)})}\n\n'


# ── Routes ─────────────────────────────────────────────────────────────────────
@app.route('/health')
def health():
    wiki_con  = get_wiki_con()
    wiki_rows = wiki_con.execute('SELECT COUNT(*) FROM chunks').fetchone()[0] if wiki_con else 0
    return jsonify({
        'status':           'healthy',
        'wiki_index_size':  wiki_total,
        'wiki_chunks':      wiki_rows,
        'user_docs':        len(user_meta),
        'gpu_available':    torch.cuda.is_available(),
        'gpu_name':         torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        'embed_device':     EMBED_DEVICE,
        'whisper_device':   WHISPER_DEVICE,
        'ram_mode':         'sqlite+mmap',
    })


@app.route('/ollama/status')
def ollama_status():
    try:
        r      = http_requests.get(f'{OLLAMA_HOST}/api/tags', timeout=3)
        models = [m['name'] for m in r.json().get('models', [])]
        ready  = any(OLLAMA_MODEL.split(':')[0] in m for m in models)
        return jsonify({'running': True, 'models': models, 'model_ready': ready})
    except Exception:
        return jsonify({'running': False, 'models': [], 'model_ready': False})


@app.route('/search', methods=['POST', 'GET'])
def search():
    if request.method == 'GET':
        q       = request.args.get('q', '').strip()
        k       = min(int(request.args.get('k', 5)), 20)
        sources = request.args.get('sources', 'all')
    else:
        d       = request.json or {}
        q       = d.get('q', '').strip()
        k       = min(int(d.get('k', 5)), 20)
        sources = d.get('sources', 'all')

    if not q:
        return jsonify({'error': 'No query'}), 400

    t0 = time.time()
    try:
        qvec        = embed([q])
        candidate_k = max(k * 5, 50)
        hits = []
        if sources in ('all', 'wiki'):
            hits += search_wiki(qvec, candidate_k)
        if sources in ('all', 'user'):
            hits += search_user(qvec, candidate_k)
        hits = rerank(q, hits, k)
        for h in hits:
            h['text'] = h['text'][:600]
        return jsonify({
            'query': q, 'results': hits,
            'num_results': len(hits),
            'search_time_ms': round((time.time() - t0) * 1000, 1),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/ask', methods=['POST'])
def ask():
    d        = request.json or {}
    question = d.get('q', '').strip()
    k        = min(int(d.get('k', RAG_CTX_CHUNKS)), 10)
    sources  = d.get('sources', 'all')

    if not question:
        return jsonify({'error': 'No question'}), 400

    try:
        qvec        = embed([question])
        candidate_k = max(k * 4, 20)
        hits = []
        if sources in ('all', 'wiki'):
            hits += search_wiki(qvec, candidate_k)
        if sources in ('all', 'user'):
            hits += search_user(qvec, candidate_k)
        hits = rerank(question, hits, k)
    except Exception as e:
        return jsonify({'error': f'RAG: {e}'}), 500

    prompt  = build_rag_prompt(question, hits)
    sources_payload = [
        {'title': h.get('title',''), 'source': h.get('source',''),
         'text': h.get('text','')[:200]}
        for h in hits
    ]

    def event_stream():
        yield f'data: {json.dumps({"type":"sources","sources":sources_payload})}\n\n'
        yield from stream_ollama(prompt)

    return Response(
        stream_with_context(event_stream()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


@app.route('/transcribe', methods=['POST'])
def transcribe():
    if 'audio' not in request.files:
        return jsonify({'error': 'No audio'}), 400
    w = get_whisper()
    if w is None:
        return jsonify({'error': 'Whisper unavailable'}), 503
    f   = request.files['audio']
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.webm')
    try:
        f.save(tmp.name); tmp.close()
        segs, info = w.transcribe(tmp.name, beam_size=5)
        text = ' '.join(s.text for s in segs).strip()
        return jsonify({'text': text, 'language': info.language,
                        'duration_s': round(info.duration, 2)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        try: os.unlink(tmp.name)
        except Exception: pass


@app.route('/speak', methods=['POST'])
def speak():
    text = (request.json or {}).get('text', '').strip()
    if not text:
        return jsonify({'error': 'No text'}), 400
    if not (Path(PIPER_BIN).exists() or shutil.which('piper')):
        return jsonify({'error': 'Piper not installed'}), 503
    if not Path(PIPER_VOICE).exists():
        return jsonify({'error': f'Voice model not found: {PIPER_VOICE}'}), 503
    try:
        import wave, io
        proc = subprocess.run(
            [PIPER_BIN, '--model', PIPER_VOICE, '--output_raw'],
            input=text.encode(), capture_output=True, timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode())
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(22050)
            wf.writeframes(proc.stdout)
        buf.seek(0)
        return Response(buf.read(), mimetype='audio/wav')
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/ingest', methods=['POST'])
def ingest_upload():
    if 'file' not in request.files:
        return jsonify({'error': 'No file'}), 400
    f   = request.files['file']
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=Path(f.filename).suffix)
    try:
        f.save(tmp.name); tmp.close()
        return jsonify(_ingest_file(tmp.name, f.filename))
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        try: os.unlink(tmp.name)
        except Exception: pass


@app.route('/ingest_path', methods=['POST'])
def ingest_path():
    path = (request.json or {}).get('path', '').strip()
    if not path or not os.path.isfile(path):
        return jsonify({'error': 'File not found'}), 400
    try:
        return jsonify(_ingest_file(path, Path(path).name))
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _ingest_file(path: str, display_name: str) -> Dict:
    global user_index, user_id_map
    text = extract_text(path)
    if not text.strip():
        raise ValueError('No text found')
    title  = Path(display_name).stem.replace('_', ' ').replace('-', ' ')
    chunks = chunk_text(text, title)
    if not chunks:
        raise ValueError('No chunks produced')

    texts = [c['text'] for c in chunks]
    vecs  = embed(texts)
    dim   = vecs.shape[1]

    if user_index is None or user_index.d != dim:
        user_index = faiss.IndexFlatIP(dim)
    user_index.add(vecs)

    con = _open_user_db(write=True)
    con.executemany(
        "INSERT INTO chunks(name, title, text) VALUES (?,?,?)",
        [(display_name, c['title'], c['text']) for c in chunks]
    )
    con.commit()
    # Rebuild id map from DB to stay in sync with FAISS order
    all_ids = [r['id'] for r in con.execute("SELECT id FROM chunks ORDER BY id").fetchall()]
    con.close()
    user_id_map = all_ids

    # Invalidate thread-local connection so it re-opens with fresh data
    if hasattr(_user_local, 'con'):
        del _user_local.con

    user_meta[:] = [m for m in user_meta if m['name'] != display_name]
    user_meta.append({
        'name':   display_name,
        'chunks': len(chunks),
        'added':  time.strftime('%Y-%m-%d %H:%M:%S'),
    })
    _save_user_index()
    return {'ok': True, 'name': display_name, 'chunks': len(chunks)}


@app.route('/docs')
def docs_list():
    return jsonify({'docs': user_meta})


@app.route('/docs', methods=['DELETE'])
def docs_clear():
    global user_index, user_id_map
    user_index = None
    user_id_map = []
    user_meta.clear()
    for f in [USER_FAISS, USER_DB, USER_META]:
        if Path(str(f)).exists():
            Path(str(f)).unlink()
    if hasattr(_user_local, 'con'):
        del _user_local.con
    return jsonify({'ok': True})


@app.route('/docs/<name>', methods=['DELETE'])
def docs_delete(name):
    global user_index, user_id_map
    con = _open_user_db(write=True)
    con.execute("DELETE FROM chunks WHERE name = ?", (name,))
    con.commit()
    remaining = con.execute("SELECT id, title, text FROM chunks ORDER BY id").fetchall()
    con.close()
    if hasattr(_user_local, 'con'):
        del _user_local.con

    user_meta[:] = [m for m in user_meta if m['name'] != name]

    if remaining:
        texts = [r['text'] for r in remaining]
        vecs  = embed(texts)
        user_index = faiss.IndexFlatIP(vecs.shape[1])
        user_index.add(vecs)
        user_id_map = [r['id'] for r in remaining]
    else:
        user_index = None
        user_id_map = []

    _save_user_index()
    return jsonify({'ok': True})


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    init()
    threading.Thread(
        target=lambda: (start_ollama_if_needed(), ensure_model_pulled()),
        daemon=True,
    ).start()
    # threaded=True: Flask handles concurrent STT/search/LLM requests
    app.run(host=HOST, port=PORT, debug=False, threaded=True)

#!/usr/bin/env python3
"""
SurvivalAI — IVF+PQ Index Builder
Compresses the full float32 Wikipedia FAISS index from ~26GB down to ~2-3GB
with only marginal recall loss, bringing runtime RAM from 64GB → ~8-10GB.

Usage (from rag_project or survivalai-pc directory):
    conda activate rag
    python scripts/build_index.py

Env overrides:
    SURVIVALAI_DATA_DIR  — directory containing wikipedia_bge.faiss and wikipedia_chunks_complete.pkl
    SAI_NLIST            — IVF nlist (default 8192)
    SAI_M                — PQ sub-quantizers (default 48, must divide 384 evenly)
    SAI_NBITS            — PQ bits (default 8)
    SAI_TRAIN_SAMPLE     — training sample size (default 1000000)
    SAI_OUT              — output index filename (default wiki_ivfpq.faiss)
"""

import os
import sys
import time
import pickle
import numpy as np
from pathlib import Path

import faiss
import torch

# ── Config ────────────────────────────────────────────────────────────────────
DATA_DIR     = Path(os.environ.get('SURVIVALAI_DATA_DIR',
               Path(__file__).parent.parent.parent / 'rag_project'))

SRC_FAISS    = DATA_DIR / 'wikipedia_bge.faiss'
SRC_CHUNKS   = DATA_DIR / 'wikipedia_chunks_complete.pkl'
OUT_FAISS    = DATA_DIR / os.environ.get('SAI_OUT', 'wiki_ivfpq.faiss')

DIM          = 1024         # bge-large-en-v1.5 output dimension
NLIST        = int(os.environ.get('SAI_NLIST',        '8192'))
M            = int(os.environ.get('SAI_M',            '32'))    # must divide DIM evenly
NBITS        = int(os.environ.get('SAI_NBITS',        '8'))
TRAIN_SAMPLE = int(os.environ.get('SAI_TRAIN_SAMPLE', '1000000'))
BATCH_SIZE   = int(os.environ.get('SAI_BATCH',        '100000'))

# ── Validation ────────────────────────────────────────────────────────────────
assert DIM % M == 0, f"M={M} must evenly divide DIM={DIM}"

def fmt_gb(path: Path) -> str:
    return f"{path.stat().st_size / 1e9:.2f} GB"

def fmt_sec(s: float) -> str:
    m = int(s // 60)
    return f"{m}m {s % 60:.0f}s" if m else f"{s:.1f}s"

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("=" * 64)
    print("SurvivalAI — IVF+PQ Index Builder")
    print("=" * 64)
    print(f"  Source index : {SRC_FAISS}  ({fmt_gb(SRC_FAISS) if SRC_FAISS.exists() else 'MISSING'})")
    print(f"  Output index : {OUT_FAISS}")
    print(f"  Config       : nlist={NLIST}  m={M}  nbits={NBITS}  dim={DIM}")
    print(f"  Train sample : {TRAIN_SAMPLE:,} vectors")
    print()

    if not SRC_FAISS.exists():
        print(f"ERROR: Source FAISS index not found: {SRC_FAISS}")
        sys.exit(1)

    # ── Step 1: Load source index (memory-mapped, no RAM spike) ──────────────
    t0 = time.time()
    print("[1/5] Loading source index (memory-mapped)…")
    src = faiss.read_index(str(SRC_FAISS), faiss.IO_FLAG_MMAP | faiss.IO_FLAG_READ_ONLY)
    n_total = src.ntotal
    print(f"      ✓ {n_total:,} vectors  ({fmt_sec(time.time() - t0)})")

    # ── Step 2: Draw training sample ──────────────────────────────────────────
    t0 = time.time()
    train_n = min(TRAIN_SAMPLE, n_total)
    print(f"\n[2/5] Extracting {train_n:,} training vectors…")

    rng = np.random.default_rng(42)
    sample_ids = rng.choice(n_total, size=train_n, replace=False).astype(np.int64)
    sample_ids.sort()

    train_vecs = np.empty((train_n, DIM), dtype=np.float32)

    # Reconstruct in batches to avoid OOM
    for i in range(0, train_n, BATCH_SIZE):
        batch = sample_ids[i : i + BATCH_SIZE]
        reconstructed = np.empty((len(batch), DIM), dtype=np.float32)
        src.reconstruct_batch(batch, reconstructed)
        train_vecs[i : i + len(batch)] = reconstructed
        pct = min(i + BATCH_SIZE, train_n) / train_n * 100
        print(f"      {pct:.0f}%", end="\r", flush=True)

    print(f"      ✓ training vectors ready  ({fmt_sec(time.time() - t0)})")

    # ── Step 3: Build and train the IVF+PQ index ─────────────────────────────
    t0 = time.time()
    print(f"\n[3/5] Training IVF{NLIST},PQ{M}x{NBITS} index…")
    print(f"      Expected RAM for final index: ~{(n_total * M * NBITS // 8) / 1e9:.2f} GB")

    quantizer = faiss.IndexFlatIP(DIM)
    new_index = faiss.IndexIVFPQ(quantizer, DIM, NLIST, M, NBITS)
    new_index.metric_type = faiss.METRIC_INNER_PRODUCT

    # Normalize training vectors (bge uses cosine / IP)
    faiss.normalize_L2(train_vecs)
    new_index.train(train_vecs)
    del train_vecs  # free RAM

    # Raise nprobe for better recall at search time
    new_index.nprobe = min(128, NLIST // 8)
    print(f"      ✓ trained  nprobe={new_index.nprobe}  ({fmt_sec(time.time() - t0)})")

    # ── Step 4: Add all vectors in batches ────────────────────────────────────
    t0 = time.time()
    print(f"\n[4/5] Adding {n_total:,} vectors in batches of {BATCH_SIZE:,}…")

    ids = np.arange(n_total, dtype=np.int64)
    buf = np.empty((BATCH_SIZE, DIM), dtype=np.float32)

    for start in range(0, n_total, BATCH_SIZE):
        end = min(start + BATCH_SIZE, n_total)
        batch_size = end - start
        batch_buf = buf[:batch_size]
        src.reconstruct_batch(ids[start:end], batch_buf)
        faiss.normalize_L2(batch_buf)
        new_index.add(batch_buf)

        pct = end / n_total * 100
        elapsed = time.time() - t0
        eta = elapsed / pct * (100 - pct) if pct > 0 else 0
        print(f"      {pct:5.1f}%  {end:>12,}/{n_total:,}  ETA {fmt_sec(eta)}", end="\r", flush=True)

    print(f"\n      ✓ {new_index.ntotal:,} vectors added  ({fmt_sec(time.time() - t0)})")

    # ── Step 5: Save ──────────────────────────────────────────────────────────
    t0 = time.time()
    print(f"\n[5/5] Saving to {OUT_FAISS}…")
    faiss.write_index(new_index, str(OUT_FAISS))
    print(f"      ✓ saved  {fmt_gb(OUT_FAISS)}  ({fmt_sec(time.time() - t0)})")

    # ── Summary ───────────────────────────────────────────────────────────────
    print()
    print("=" * 64)
    old_size = SRC_FAISS.stat().st_size / 1e9
    new_size = OUT_FAISS.stat().st_size  / 1e9
    print(f"  Original index : {old_size:.2f} GB")
    print(f"  Compressed     : {new_size:.2f} GB  ({new_size/old_size*100:.1f}% of original)")
    print(f"  Compression    : {old_size/new_size:.1f}x")
    print()
    print("  Next step: run scripts/validate_index.py to check recall")
    print("  Then update SAI_FAISS env var to point at wiki_ivfpq.faiss")
    print("=" * 64)


if __name__ == '__main__':
    main()

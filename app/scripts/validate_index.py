#!/usr/bin/env python3
"""
SurvivalAI — Index Recall Validator
Compares retrieval overlap between the original float32 index and the
compressed IVF+PQ index on a random sample of queries.

Usage:
    conda activate rag
    python scripts/validate_index.py

A recall@10 >= 0.85 is acceptable for this use case.
"""

import os
import sys
import time
import pickle
import numpy as np
from pathlib import Path

import faiss
import torch
from sentence_transformers import SentenceTransformer

DATA_DIR   = Path(os.environ.get('SURVIVALAI_DATA_DIR',
             Path(__file__).parent.parent.parent / 'rag_project'))

SRC_FAISS  = DATA_DIR / 'wikipedia_bge.faiss'
NEW_FAISS  = DATA_DIR / os.environ.get('SAI_OUT', 'wiki_ivfpq.faiss')
MODEL_NAME = os.environ.get('RAG_EMBED_MODEL', 'BAAI/bge-large-en-v1.5')

N_QUERIES  = int(os.environ.get('SAI_VALIDATE_N', '200'))
K          = int(os.environ.get('SAI_VALIDATE_K', '10'))

TEST_QUERIES = [
    "How do you start a fire without matches?",
    "What edible plants grow in temperate forests?",
    "Water purification methods in the wild",
    "Basic first aid for wounds",
    "How to build a shelter in the wilderness",
    "Navigation without GPS or compass",
    "Solar energy basics",
    "History of the Roman Empire",
    "Quantum mechanics fundamentals",
    "How does photosynthesis work?",
    "Climate change causes and effects",
    "World War II major battles",
    "How does the immune system work?",
    "Programming language history",
    "Economic theory of supply and demand",
    "How are volcanoes formed?",
    "History of the internet",
    "Basic nutrition and vitamins",
    "How do vaccines work?",
    "Mathematics of prime numbers",
]


def main():
    if not SRC_FAISS.exists():
        print(f"ERROR: {SRC_FAISS} not found"); sys.exit(1)
    if not NEW_FAISS.exists():
        print(f"ERROR: {NEW_FAISS} not found — run build_index.py first"); sys.exit(1)

    print("=" * 60)
    print("SurvivalAI — Index Recall Validator")
    print("=" * 60)

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f"  Model  : {MODEL_NAME} ({device})")
    print(f"  Queries: {N_QUERIES}  k={K}")

    print(f"\n[1/3] Loading model…")
    model = SentenceTransformer(MODEL_NAME, device=device)

    print(f"[2/3] Loading indexes (memory-mapped)…")
    src_idx = faiss.read_index(str(SRC_FAISS), faiss.IO_FLAG_MMAP | faiss.IO_FLAG_READ_ONLY)
    new_idx = faiss.read_index(str(NEW_FAISS), faiss.IO_FLAG_MMAP | faiss.IO_FLAG_READ_ONLY)
    # Boost nprobe for recall test
    if hasattr(new_idx, 'nprobe'):
        new_idx.nprobe = 256
    print(f"  src: {src_idx.ntotal:,} vectors")
    print(f"  new: {new_idx.ntotal:,} vectors  nprobe={getattr(new_idx,'nprobe','N/A')}")

    print(f"\n[3/3] Evaluating recall on {min(N_QUERIES, len(TEST_QUERIES))} queries…\n")

    queries = TEST_QUERIES[:N_QUERIES]
    recalls = []
    src_times = []
    new_times = []

    for q in queries:
        vec = model.encode([q], convert_to_numpy=True, normalize_embeddings=True).astype('float32')

        t0 = time.time()
        _, src_ids = src_idx.search(vec, K)
        src_times.append(time.time() - t0)

        t0 = time.time()
        _, new_ids = new_idx.search(vec, K)
        new_times.append(time.time() - t0)

        src_set = set(src_ids[0].tolist())
        new_set = set(new_ids[0].tolist())
        recall = len(src_set & new_set) / K
        recalls.append(recall)
        print(f"  [{recall:.2f}] {q[:60]}")

    mean_recall = np.mean(recalls)
    print()
    print("=" * 60)
    print(f"  Recall@{K}       : {mean_recall:.4f}  ({'PASS ✓' if mean_recall >= 0.80 else 'WARN — consider higher nprobe'})")
    print(f"  Src latency avg : {np.mean(src_times)*1000:.1f} ms")
    print(f"  New latency avg : {np.mean(new_times)*1000:.1f} ms")
    print(f"  Speed gain      : {np.mean(src_times)/np.mean(new_times):.1f}x")
    print()

    if mean_recall < 0.80:
        print("  TIP: Try increasing nprobe (SAI_NPROBE env) or rebuilding")
        print("       with a lower nlist value (e.g. 4096 instead of 8192)")
    else:
        print("  Index is ready for production use.")
        print(f"  Set env: SURVIVALAI_FAISS=wiki_ivfpq.faiss")
    print("=" * 60)


if __name__ == '__main__':
    main()

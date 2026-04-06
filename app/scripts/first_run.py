#!/usr/bin/env python3
"""
SurvivalAI PC Edition — First Run Data Setup
Downloads or verifies the Wikipedia knowledge base.

Run this once after installing, before launching the app:
    python scripts/first_run.py

Or it runs automatically on first app launch if data is missing.

Data sources (in order of preference):
  1. SURVIVALAI_DATA_DIR already populated (user copied from another machine)
  2. Internet Archive download (free, no account needed)
  3. Manual: user provides a path to existing rag_project

Set SURVIVALAI_DATA_DIR env var to override the default data location.
"""

import os
import sys
import json
import time
import shutil
import hashlib
import urllib.request
import urllib.error
from pathlib import Path

# ── Config ────────────────────────────────────────────────────────────────────
DEFAULT_DATA_DIR = Path(os.environ.get(
    'SURVIVALAI_DATA_DIR',
    Path(os.environ.get('APPDATA', Path.home())) / 'SurvivalAI' / 'data'
))

# Internet Archive item — upload your files here once, get permanent free hosting
# Replace with your actual IA item ID after uploading
IA_ITEM_ID = os.environ.get('SAI_IA_ITEM', 'survivalai-wikipedia-index-v1')

# Files to download (name → sha256 or None to skip verification)
REQUIRED_FILES = {
    'wiki_ivfpq.faiss':              None,  # compressed index (~2-3 GB)
    'wikipedia_chunks_complete.pkl': None,  # text chunks (~17 GB)
}

IA_BASE_URL = f'https://archive.org/download/{IA_ITEM_ID}'


def fmt_bytes(n: int) -> str:
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def download_file(url: str, dest: Path, expected_sha256: str = None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.part')

    # Resume if partial download exists
    start_byte = tmp.stat().st_size if tmp.exists() else 0

    req = urllib.request.Request(url)
    if start_byte:
        req.add_header('Range', f'bytes={start_byte}-')
        print(f"  Resuming from {fmt_bytes(start_byte)}…")

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            total = int(resp.headers.get('Content-Length', 0)) + start_byte
            mode = 'ab' if start_byte else 'wb'
            downloaded = start_byte
            t0 = time.time()

            with open(tmp, mode) as f:
                while True:
                    chunk = resp.read(1024 * 1024)  # 1MB chunks
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    elapsed = time.time() - t0
                    speed = (downloaded - start_byte) / elapsed if elapsed > 0 else 0
                    pct = downloaded / total * 100 if total else 0
                    eta = (total - downloaded) / speed if speed > 0 else 0
                    print(
                        f"  {pct:5.1f}%  {fmt_bytes(downloaded)}/{fmt_bytes(total)}"
                        f"  {fmt_bytes(speed)}/s  ETA {eta:.0f}s   ",
                        end='\r', flush=True
                    )
            print()
    except urllib.error.HTTPError as e:
        if e.code == 416:
            print("  File already complete.")
        else:
            raise

    # Verify hash if provided
    if expected_sha256:
        print("  Verifying checksum…", end=' ')
        sha = hashlib.sha256()
        with open(tmp, 'rb') as f:
            while chunk := f.read(8 * 1024 * 1024):
                sha.update(chunk)
        actual = sha.hexdigest()
        if actual != expected_sha256:
            tmp.unlink()
            raise ValueError(f"Checksum mismatch!\n  expected: {expected_sha256}\n  got:      {actual}")
        print("OK ✓")

    tmp.rename(dest)
    print(f"  ✓ {dest.name}")


def check_existing(data_dir: Path) -> dict:
    status = {}
    for fname in REQUIRED_FILES:
        p = data_dir / fname
        status[fname] = p.exists() and p.stat().st_size > 1024 * 1024  # >1MB
    return status


def main():
    print("=" * 64)
    print("SurvivalAI PC Edition — Knowledge Base Setup")
    print("=" * 64)
    print(f"  Data directory: {DEFAULT_DATA_DIR}")
    print()

    data_dir = DEFAULT_DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)

    status = check_existing(data_dir)

    all_present = all(status.values())
    if all_present:
        print("✓ All knowledge base files already present. Nothing to download.")
        print()
        print("  To launch SurvivalAI, run:")
        print("    npm start   (from survivalai-pc directory)")
        return

    print("Knowledge base files:")
    for fname, present in status.items():
        icon = "✓" if present else "✗"
        print(f"  {icon} {fname}")
    print()

    # Check if user has an existing rag_project to copy from
    rag_project = Path(__file__).parent.parent.parent / 'rag_project'
    if rag_project.exists():
        print(f"Found existing rag_project at: {rag_project}")
        print("Checking for compatible files…")
        copied = False
        for fname in REQUIRED_FILES:
            src = rag_project / fname
            dst = data_dir / fname
            if src.exists() and not status[fname]:
                print(f"  Copying {fname} ({src.stat().st_size / 1e9:.1f} GB)…")
                shutil.copy2(src, dst)
                print(f"  ✓ copied")
                copied = True
        if copied:
            print("\n✓ Files copied from existing rag_project.")
            return

    # Download from Internet Archive
    print(f"Downloading from Internet Archive ({IA_ITEM_ID})…")
    print("This is a large download. Ensure you have:")
    print("  • A stable internet connection")
    print("  • ~20 GB of free disk space")
    print("  • Time (may take several hours on slow connections)")
    print()

    for fname, expected_hash in REQUIRED_FILES.items():
        if status[fname]:
            print(f"  ✓ {fname} already present, skipping")
            continue
        url = f"{IA_BASE_URL}/{fname}"
        dest = data_dir / fname
        print(f"\nDownloading {fname}…")
        print(f"  URL: {url}")
        try:
            download_file(url, dest, expected_hash)
        except Exception as e:
            print(f"\n  ERROR: {e}")
            print(f"\n  Manual download: {url}")
            print(f"  Place in: {data_dir}")
            sys.exit(1)

    print()
    print("=" * 64)
    print("✓ Knowledge base ready!")
    print()
    print("  Launch SurvivalAI with: npm start")
    print("=" * 64)


if __name__ == '__main__':
    main()

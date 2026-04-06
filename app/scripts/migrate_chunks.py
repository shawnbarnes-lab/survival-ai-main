#!/usr/bin/env python3
"""
SurvivalAI — Chunk Migration: PKL → SQLite
Converts wikipedia_chunks_complete.pkl (17GB held entirely in RAM)
to a SQLite database (on-demand row lookup, ~50MB RAM at runtime).

Run once before distributing or testing on low-RAM machines:
    conda activate rag
    python scripts/migrate_chunks.py

Takes ~20-40 minutes. Safe to interrupt and resume — it skips already-migrated rows.

Env overrides:
    SURVIVALAI_DATA_DIR  — directory containing the pkl and output db
    SAI_PKL              — override pkl filename (default: wikipedia_chunks_complete.pkl)
    SAI_DB               — override db filename  (default: wikipedia_chunks.db)
    SAI_BATCH            — insert batch size     (default: 50000)
"""

import os
import sys
import pickle
import sqlite3
import time
from pathlib import Path

DATA_DIR  = Path(os.environ.get('SURVIVALAI_DATA_DIR',
            Path(__file__).parent.parent.parent / 'rag_project'))
PKL_PATH  = DATA_DIR / os.environ.get('SAI_PKL', 'wikipedia_chunks_complete.pkl')
DB_PATH   = DATA_DIR / os.environ.get('SAI_DB',  'wikipedia_chunks.db')
BATCH     = int(os.environ.get('SAI_BATCH', '50000'))


def fmt_time(s):
    m = int(s // 60)
    return f"{m}m {s%60:.0f}s" if m else f"{s:.1f}s"


def open_db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA cache_size=-65536")   # 64MB page cache
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute("""
        CREATE TABLE IF NOT EXISTS chunks (
            id    INTEGER PRIMARY KEY,
            title TEXT    NOT NULL,
            text  TEXT    NOT NULL
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_id ON chunks(id)")
    con.commit()
    return con


def already_migrated(con: sqlite3.Connection) -> int:
    row = con.execute("SELECT COUNT(*) FROM chunks").fetchone()
    return row[0] if row else 0


def main():
    print("=" * 60)
    print("SurvivalAI — Chunk Migration: PKL → SQLite")
    print("=" * 60)
    print(f"  Source : {PKL_PATH}")
    print(f"  Output : {DB_PATH}")
    print()

    if not PKL_PATH.exists():
        print(f"ERROR: {PKL_PATH} not found")
        sys.exit(1)

    pkl_gb = PKL_PATH.stat().st_size / 1e9
    print(f"[1/3] Loading PKL ({pkl_gb:.1f} GB) — this will spike RAM once…")
    t0 = time.time()
    with open(PKL_PATH, 'rb') as f:
        chunks = pickle.load(f)
    total = len(chunks)
    print(f"      ✓ {total:,} chunks loaded in {fmt_time(time.time()-t0)}")

    con = open_db(DB_PATH)
    done = already_migrated(con)

    if done == total:
        print(f"\n✓ Already fully migrated ({total:,} rows). Nothing to do.")
        con.close()
        return

    if done > 0:
        print(f"\n[2/3] Resuming from row {done:,} of {total:,}…")
    else:
        print(f"\n[2/3] Writing {total:,} chunks to SQLite…")

    t0 = time.time()
    batch = []
    written = done

    for i in range(done, total):
        c = chunks[i]
        if isinstance(c, (list, tuple)):
            title, text = str(c[0]), str(c[1])
        elif isinstance(c, dict):
            title = str(c.get('title', ''))
            text  = str(c.get('text', ''))
        else:
            title, text = '', str(c)

        batch.append((i, title, text))

        if len(batch) >= BATCH:
            con.executemany(
                "INSERT OR REPLACE INTO chunks(id, title, text) VALUES (?,?,?)",
                batch
            )
            con.commit()
            written += len(batch)
            batch.clear()
            elapsed = time.time() - t0
            pct = written / total * 100
            eta = elapsed / written * (total - written) if written else 0
            print(f"      {pct:5.1f}%  {written:>12,}/{total:,}  ETA {fmt_time(eta)}    ",
                  end='\r', flush=True)

    if batch:
        con.executemany(
            "INSERT OR REPLACE INTO chunks(id, title, text) VALUES (?,?,?)",
            batch
        )
        con.commit()

    print(f"\n      ✓ {total:,} rows written  ({fmt_time(time.time()-t0)})")

    print(f"\n[3/3] Verifying…")
    count = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    db_mb = DB_PATH.stat().st_size / 1e6

    # Run a quick lookup test
    row = con.execute("SELECT id, title, text FROM chunks WHERE id = 42").fetchone()
    con.close()

    print(f"      Rows   : {count:,}")
    print(f"      Size   : {db_mb:.0f} MB  (was {pkl_gb*1024:.0f} MB pkl)")
    print(f"      Sample : [{row[0]}] {row[1][:50]}")
    print()

    if count != total:
        print(f"WARNING: count mismatch ({count} vs {total}). Re-run to fix.")
        sys.exit(1)

    print("=" * 60)
    print("✓ Migration complete.")
    print()
    print(f"  Runtime RAM for chunks: ~{db_mb/1024:.0f} GB → ~50 MB")
    print(f"  The backend now reads rows on demand, not all at once.")
    print()
    print(f"  You can delete the pkl to reclaim disk space:")
    print(f"    del \"{PKL_PATH}\"   (Windows)")
    print(f"    rm  \"{PKL_PATH}\"   (Linux)")
    print("=" * 60)


if __name__ == '__main__':
    main()

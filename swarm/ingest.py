"""Stream ingestor: persists every company stream packet before the server drops it.

The match server keeps only the last 16 ticks. This polls the $0 HTTP cursor
(GET /v1/company/stream) and stores each packet in SQLite (WAL), keyed by
(stream_epoch, seq). Safe to restart: it resumes from the stored cursor.

Run:  python3 -m swarm.ingest            (reads SPACERACE_API_URL / _TOKEN from .env)
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("SWARM_DB", ROOT / "runs" / "stream.db"))
POLL_SECONDS = float(os.environ.get("SWARM_POLL_SECONDS", "2.5"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS packets (
    stream_epoch INTEGER NOT NULL,
    seq          INTEGER NOT NULL,
    tick         INTEGER,
    kind         TEXT NOT NULL,
    data         TEXT NOT NULL,
    received_at  REAL NOT NULL,
    PRIMARY KEY (stream_epoch, seq)
);
CREATE INDEX IF NOT EXISTS packets_kind_tick ON packets (kind, tick);
CREATE TABLE IF NOT EXISTS cursor (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    stream_epoch INTEGER NOT NULL,
    last_seq     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS gaps (
    detected_at  REAL NOT NULL,
    stream_epoch INTEGER NOT NULL,
    from_seq     INTEGER NOT NULL,
    to_seq       INTEGER NOT NULL,
    note         TEXT
);
"""


def load_env(path=ROOT / ".env"):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def connect(db_path=DB_PATH):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    return db


def get_cursor(db):
    row = db.execute("SELECT stream_epoch, last_seq FROM cursor WHERE id = 1").fetchone()
    return row if row else (None, 0)


def store_page(db, page, epoch, last_seq):
    """Store one page of packets and advance the cursor in one transaction."""
    now = time.time()
    # The cursor endpoint stopped returning stream_epoch around tick 1962; keep the stored epoch then.
    server_epoch = page.get("stream_epoch", epoch if epoch is not None else 0)
    with db:
        if epoch is not None and server_epoch != epoch:
            db.execute(
                "INSERT INTO gaps VALUES (?,?,?,?,?)",
                (now, server_epoch, 0, 0, f"epoch reset {epoch} -> {server_epoch}"),
            )
            last_seq = 0
        epoch = server_epoch
        min_seq = page.get("min_available_seq") or 0
        if min_seq > last_seq + 1:
            db.execute(
                "INSERT INTO gaps VALUES (?,?,?,?,?)",
                (now, epoch, last_seq + 1, min_seq - 1, "evicted before we read it"),
            )
        for pkt in page.get("packets", []):
            db.execute(
                "INSERT OR IGNORE INTO packets VALUES (?,?,?,?,?,?)",
                (epoch, pkt["seq"], pkt.get("tick"), pkt["kind"],
                 json.dumps(pkt.get("data"), separators=(",", ":")), now),
            )
            last_seq = max(last_seq, pkt["seq"])
        db.execute(
            "INSERT INTO cursor (id, stream_epoch, last_seq) VALUES (1,?,?) "
            "ON CONFLICT(id) DO UPDATE SET stream_epoch=excluded.stream_epoch, last_seq=excluded.last_seq",
            (epoch, last_seq),
        )
    return epoch, last_seq


def run():
    load_env()
    base = os.environ["SPACERACE_API_URL"].rstrip("/")
    headers = {
        "Authorization": f"Bearer {os.environ['SPACERACE_API_TOKEN']}",
        "Accept-Encoding": "gzip",
        "X-Spacerace-Source": "daemon",
    }
    db = connect()
    epoch, last_seq = get_cursor(db)
    backoff = 0.5
    with httpx.Client(base_url=base, headers=headers, timeout=20) as client:
        while True:
            try:
                # A new epoch restarts seq numbering, so re-read from 0 after a reset.
                resp = client.get("/v1/company/stream", params={"after_seq": last_seq, "limit": 1000})
                if resp.status_code == 429 or resp.status_code >= 502:
                    wait = max(float(resp.headers.get("Retry-After", 0)), backoff)
                    print(f"[ingest] http {resp.status_code}, retry in {wait:.1f}s", flush=True)
                    time.sleep(wait)
                    backoff = min(backoff * 2, 5.0)
                    continue
                resp.raise_for_status()
                page = resp.json()
                if epoch is not None and page.get("stream_epoch", epoch) != epoch and last_seq != 0:
                    epoch, last_seq = store_page(db, {**page, "packets": []}, epoch, last_seq)
                    continue
                before = last_seq
                epoch, last_seq = store_page(db, page, epoch, last_seq)
                backoff = 0.5
                if last_seq != before:
                    print(f"[ingest] tick {page.get('current_tick')} epoch {epoch} seq {before} -> {last_seq}", flush=True)
                if page.get("has_more"):
                    continue
            except (httpx.HTTPError, json.JSONDecodeError, KeyError) as exc:
                print(f"[ingest] error: {exc!r}, retry in {backoff:.1f}s", flush=True)
                time.sleep(backoff)
                backoff = min(backoff * 2, 5.0)
                continue
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        sys.exit(0)

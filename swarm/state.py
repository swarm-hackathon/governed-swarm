"""Shared state + local packet store. Only the adapter writes sim data here."""
import json, sqlite3, threading
from pathlib import Path

RUNS = Path(__file__).resolve().parent.parent / "runs"


class State:
    def __init__(self, path=RUNS / "swarm.db"):
        Path(path).parent.mkdir(exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self.lock = threading.Lock()
        self.db.executescript(
            "create table if not exists packets(epoch int, seq int, tick int, kind text, data text,"
            " primary key(epoch, seq));"
            "create table if not exists kv(k text primary key, v text);")
        self.pulse = {}

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("select v from kv where k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.lock, self.db:
            self.db.execute("insert or replace into kv values(?,?)", (key, json.dumps(value)))

    def add_packet(self, epoch, p):
        # Packet and cursor commit together (protocol 4.1: persist (epoch, seq) atomically).
        with self.lock, self.db:
            self.db.execute("insert or ignore into packets values(?,?,?,?,?)",
                            (epoch, p["seq"], p.get("tick"), p["kind"], json.dumps(p.get("data"))))
            self.db.execute("insert or replace into kv values('cursor',?)", (json.dumps([epoch, p["seq"]]),))
        if p["kind"] == "telemetry_pulse":
            self.pulse = p["data"]

    def packets(self, kind, after_seq=0):
        epoch = (self.get("cursor") or [0, 0])[0]
        with self.lock:
            rows = self.db.execute("select seq, data from packets where epoch=? and kind=? and seq>?"
                                   " order by seq", (epoch, kind, after_seq)).fetchall()
        return [(s, json.loads(d)) for s, d in rows]

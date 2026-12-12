"""Persistent store. Every stream packet is written idempotently keyed by (stream_epoch, seq),
and fanned out into typed tables in the same transaction so nothing evaporates after the
server's 16-tick ring buffer."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS stream_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  stream_epoch INTEGER NOT NULL,
  last_seq INTEGER NOT NULL,
  last_tick INTEGER,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS epochs (
  stream_epoch INTEGER PRIMARY KEY,
  first_seen_at REAL NOT NULL,
  first_tick INTEGER,
  hello TEXT
);
CREATE TABLE IF NOT EXISTS gaps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  stream_epoch INTEGER, from_seq INTEGER, to_seq INTEGER, tick INTEGER,
  reason TEXT, at REAL
);
CREATE TABLE IF NOT EXISTS packets (
  stream_epoch INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  tick INTEGER NOT NULL,
  kind TEXT NOT NULL,
  data TEXT NOT NULL,
  received_at REAL NOT NULL,
  PRIMARY KEY (stream_epoch, seq)
);
CREATE INDEX IF NOT EXISTS packets_kind_tick ON packets(kind, tick);

CREATE TABLE IF NOT EXISTS telemetry (
  tick INTEGER PRIMARY KEY,
  cash REAL, credit_debt REAL, beamed_power_revenue_usd REAL, orbital_compute_revenue_usd REAL,
  in_transit_count INTEGER, command_queue_len INTEGER,
  weather_clearance TEXT, wind_shear_ms REAL, cloud_cover REAL, lightning_risk REAL,
  next_clear_eta_ticks INTEGER, data TEXT
);
CREATE TABLE IF NOT EXISTS assembly_telemetry (
  tick INTEGER NOT NULL, assembly_id TEXT NOT NULL,
  label TEXT, node_id TEXT, in_transit INTEGER, link_tier TEXT,
  health REAL, fuel_t REAL, battery_kwh REAL, bus_temp_k REAL, has_fault INTEGER,
  next_pass_tick INTEGER, data TEXT,
  PRIMARY KEY (tick, assembly_id)
);
CREATE TABLE IF NOT EXISTS action_receipts (
  stream_epoch INTEGER, seq INTEGER, tick INTEGER, ok INTEGER, summary TEXT,
  created_id TEXT, command_id TEXT, data TEXT,
  PRIMARY KEY (stream_epoch, seq)
);
CREATE TABLE IF NOT EXISTS command_queue (
  command_id TEXT PRIMARY KEY, target_node TEXT, queued_tick INTEGER,
  queued_for_pass_tick INTEGER, execute_tick INTEGER, data TEXT
);
CREATE TABLE IF NOT EXISTS flights (
  id TEXT PRIMARY KEY, tick INTEGER, assembly_id TEXT, phase TEXT, outcome TEXT,
  from_node TEXT, to_node TEXT, diagnostic TEXT,
  achieved_apoapsis_m REAL, achieved_periapsis_m REAL, booster_recovered INTEGER,
  propellant_used_t REAL, data TEXT
);
CREATE TABLE IF NOT EXISTS geoscan_cells (
  body_id TEXT, lat_deg REAL, lon_deg REAL, scanned_tick INTEGER,
  noise_sigma REAL, terrain_slope_deg REAL, boulder_hazard REAL, horizon_sun_mask REAL,
  co2_atm_available INTEGER, grades TEXT,
  PRIMARY KEY (body_id, lat_deg, lon_deg, scanned_tick)
);
CREATE TABLE IF NOT EXISTS assays (
  node_id TEXT, tick INTEGER, survey_level INTEGER, direct_survey INTEGER,
  revealed_deposits TEXT, discovered_quirk TEXT,
  PRIMARY KEY (node_id, survey_level)
);
CREATE TABLE IF NOT EXISTS order_fills (
  id TEXT PRIMARY KEY, tick INTEGER, node_id TEXT, commodity TEXT,
  buyer_id TEXT, seller_id TEXT, price REAL, quantity REAL
);
CREATE TABLE IF NOT EXISTS events (
  stream_epoch INTEGER, seq INTEGER, tick INTEGER, severity TEXT, category TEXT, message TEXT,
  PRIMARY KEY (stream_epoch, seq)
);
CREATE TABLE IF NOT EXISTS dms (
  id TEXT PRIMARY KEY, tick INTEGER, sender_id TEXT, recipient_id TEXT, topic TEXT, body TEXT
);

-- Snapshots of public endpoints (catalog, macro, orderbook, rfps, listings, leaderboard, state)
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL, tick INTEGER, fetched_at REAL NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_source ON snapshots(source, fetched_at);

-- Strategic layer -> control plane hand-off. The daemon executes plans when conditions allow.
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,            -- launch | actions
  params TEXT NOT NULL,
  status TEXT NOT NULL,          -- proposed | pending | dispatched | done | failed | cancelled | rejected | blocked
  not_before_tick INTEGER, created_at REAL NOT NULL, updated_at REAL NOT NULL, note TEXT
);
-- Single-writer lease: only the holder may POST actions. One row, renewed by the live daemon.
CREATE TABLE IF NOT EXISTS writer_lease (
  id INTEGER PRIMARY KEY CHECK (id = 1), owner TEXT NOT NULL, expires_at REAL NOT NULL
);
-- Every governor decision (allow / block) with the rule that fired.
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tick INTEGER, role TEXT, intent TEXT, rule TEXT,
  allowed INTEGER, detail TEXT, at REAL
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tick INTEGER, severity TEXT, source TEXT, message TEXT, at REAL
);
-- Metered-endpoint ledger (cold-recovery snapshots) so we never exceed the free DSN quota by accident.
CREATE TABLE IF NOT EXISTS metered_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT, tick INTEGER, at REAL
);

-- Control-plane outbox: every POST /v1/company/actions we intend, keyed by deterministic key.
CREATE TABLE IF NOT EXISTS outbox (
  idempotency_key TEXT PRIMARY KEY,
  tick INTEGER, intent TEXT, actions TEXT NOT NULL,
  status TEXT NOT NULL,          -- planned | dry_run | sent | rejected | error
  response TEXT, created_at REAL NOT NULL, sent_at REAL
);
"""

# Added after the first release; applied with ALTER TABLE so existing databases keep working.
PLAN_COLUMNS = {
    "role": "TEXT",                 # manager | flight | economics | site (who proposed it)
    "after_plan": "INTEGER",        # plan id whose receipts must all be ok before this one may dispatch
    "est_cost_usd": "REAL",
    "receipts_expected": "INTEGER",
    "receipts_ok": "INTEGER DEFAULT 0",
    "dispatched_tick": "INTEGER",
}


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(plans)")}
            for col, typ in PLAN_COLUMNS.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE plans ADD COLUMN {col} {typ}")

    # ------------------------------------------------------------- cursor
    def cursor_state(self) -> tuple[int | None, int]:
        row = self.conn.execute("SELECT stream_epoch, last_seq FROM stream_state WHERE id=1").fetchone()
        return (row["stream_epoch"], row["last_seq"]) if row else (None, 0)

    def set_cursor(self, epoch: int, seq: int, tick: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO stream_state(id, stream_epoch, last_seq, last_tick, updated_at) VALUES (1,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET stream_epoch=excluded.stream_epoch, last_seq=excluded.last_seq, "
            "last_tick=COALESCE(excluded.last_tick, last_tick), updated_at=excluded.updated_at",
            (epoch, seq, tick, time.time()),
        )

    def record_epoch(self, hello: dict) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO epochs(stream_epoch, first_seen_at, first_tick, hello) VALUES (?,?,?,?)",
            (hello.get("stream_epoch", 0), time.time(), hello.get("current_tick"), json.dumps(hello)),
        )

    def record_gap(self, epoch: int, from_seq: int, to_seq: int | None, tick: int | None, reason: str) -> None:
        self.conn.execute(
            "INSERT INTO gaps(stream_epoch, from_seq, to_seq, tick, reason, at) VALUES (?,?,?,?,?,?)",
            (epoch, from_seq, to_seq, tick, reason, time.time()),
        )

    # ------------------------------------------------------------ packets
    def ingest(self, epoch: int, packets: Iterable[dict]) -> list[dict]:
        """Persist packets atomically with the cursor. Returns only newly-seen packets."""
        new: list[dict] = []
        with self.lock:
            cur_epoch, cur_seq = self.cursor_state()
            if cur_epoch != epoch:
                cur_seq = 0
            max_seq, max_tick = cur_seq, None
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for p in packets:
                    seq = p.get("seq")
                    if seq is None:
                        continue
                    c = self.conn.execute(
                        "INSERT OR IGNORE INTO packets(stream_epoch, seq, tick, kind, data, received_at) VALUES (?,?,?,?,?,?)",
                        (epoch, seq, p.get("tick", 0), p.get("kind", "?"), json.dumps(p.get("data")), time.time()),
                    )
                    if c.rowcount:
                        self._fanout(epoch, p)
                        new.append(p)
                    if seq > max_seq:
                        max_seq, max_tick = seq, p.get("tick")
                self.set_cursor(epoch, max_seq, max_tick)
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        return new

    def _fanout(self, epoch: int, p: dict) -> None:
        kind, d, seq, tick = p["kind"], p.get("data") or {}, p["seq"], p.get("tick")
        x = self.conn.execute
        if kind == "telemetry_pulse":
            w = d.get("home_weather") or {}
            x(
                "INSERT OR REPLACE INTO telemetry VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d.get("tick", tick), d.get("cash"), d.get("credit_debt"), d.get("beamed_power_revenue_usd"),
                 d.get("orbital_compute_revenue_usd"), d.get("in_transit_count"), d.get("command_queue_len"),
                 w.get("clearance"), w.get("wind_shear_ms"), w.get("cloud_cover"), w.get("lightning_risk"),
                 w.get("next_clear_eta_ticks"), json.dumps(d)),
            )
            for a in d.get("assemblies") or []:
                x(
                    "INSERT OR REPLACE INTO assembly_telemetry VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (d.get("tick", tick), a.get("assembly_id"), a.get("label"), a.get("node_id"),
                     int(bool(a.get("in_transit"))), a.get("link_tier"), a.get("health"), a.get("fuel_t"),
                     a.get("battery_kwh"), a.get("bus_temp_k"),
                     int(bool(a.get("has_fault") or a.get("fault_flag"))), a.get("next_pass_tick"), json.dumps(a)),
                )
        elif kind == "action_receipt":
            x("INSERT OR IGNORE INTO action_receipts VALUES (?,?,?,?,?,?,?,?)",
              (epoch, seq, tick, int(bool(d.get("ok"))), d.get("summary"), d.get("created_id"),
               d.get("command_id"), json.dumps(d)))
            if d.get("command_id"):
                self._cmd(d, tick)
        elif kind == "command_queued":
            self._cmd(d, tick)
        elif kind == "flight_playback":
            x("INSERT OR REPLACE INTO flights VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (d.get("id"), d.get("tick", tick), d.get("assembly_id"), d.get("phase"), d.get("outcome"),
               d.get("from_node"), d.get("to_node"), d.get("diagnostic"), d.get("achieved_apoapsis_m"),
               d.get("achieved_periapsis_m"), int(bool(d.get("booster_recovered"))),
               d.get("propellant_used_t"), json.dumps(d)))
        elif kind == "recon_geoscan":
            for c in d.get("cells") or []:
                x("INSERT OR REPLACE INTO geoscan_cells VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (c.get("body_id", d.get("body_id")), c.get("lat_deg"), c.get("lon_deg"), c.get("scanned_tick"),
                   c.get("noise_sigma"), c.get("terrain_slope_deg"), c.get("boulder_hazard"),
                   c.get("horizon_sun_mask"), int(bool(c.get("co2_atm_available"))), json.dumps(c.get("grades"))))
        elif kind == "assay_discovery":
            x("INSERT OR REPLACE INTO assays VALUES (?,?,?,?,?,?)",
              (d.get("node_id"), tick, d.get("survey_level"), int(bool(d.get("direct_survey"))),
               json.dumps(d.get("revealed_deposits")), d.get("discovered_quirk")))
        elif kind == "order_fill":
            x("INSERT OR IGNORE INTO order_fills VALUES (?,?,?,?,?,?,?,?)",
              (d.get("id"), d.get("tick", tick), d.get("node_id"), d.get("commodity"), d.get("buyer_id"),
               d.get("seller_id"), d.get("price"), d.get("quantity")))
        elif kind == "event":
            x("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?)",
              (epoch, seq, d.get("tick", tick), d.get("severity"), d.get("category"), d.get("message")))
        elif kind == "dm_received":
            x("INSERT OR IGNORE INTO dms VALUES (?,?,?,?,?,?)",
              (d.get("id"), d.get("tick", tick), d.get("sender_id"), d.get("recipient_id"), d.get("topic"),
               d.get("body")))

    def _cmd(self, d: dict, tick: int | None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO command_queue VALUES (?,?,?,?,?,?)",
            (d.get("command_id"), d.get("target_node"), d.get("queued_tick", tick), d.get("queued_for_pass_tick"),
             d.get("execute_tick"), json.dumps(d)),
        )

    # ---------------------------------------------------------- snapshots
    def snapshot(self, source: str, data: Any, tick: int | None = None) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO snapshots(source, tick, fetched_at, data) VALUES (?,?,?,?)",
                (source, tick, time.time(), json.dumps(data)),
            )

    def latest_snapshot(self, source: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data FROM snapshots WHERE source=? ORDER BY id DESC LIMIT 1", (source,)
        ).fetchone()
        return json.loads(row["data"]) if row else None

    # ------------------------------------------------------------- outbox
    def outbox_get(self, key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM outbox WHERE idempotency_key=?", (key,)).fetchone()

    def outbox_put(self, key: str, tick: int | None, intent: str, actions: list[dict], status: str,
                   response: Any = None) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO outbox(idempotency_key, tick, intent, actions, status, response, created_at, sent_at) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(idempotency_key) DO UPDATE SET status=excluded.status, "
                "response=excluded.response, sent_at=excluded.sent_at",
                (key, tick, intent, json.dumps(actions), status, json.dumps(response) if response is not None else None,
                 time.time(), time.time() if status in ("sent", "rejected", "error") else None),
            )

    # -------------------------------------------------------------- plans
    def add_plan(self, kind: str, params: dict, not_before_tick: int | None = None, note: str | None = None, *,
                 role: str = "manager", after_plan: int | None = None, est_cost_usd: float = 0.0,
                 status: str = "pending") -> int:
        with self.lock:
            c = self.conn.execute(
                "INSERT INTO plans(kind, params, status, not_before_tick, created_at, updated_at, note, role, "
                "after_plan, est_cost_usd) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (kind, json.dumps(params), status, not_before_tick, time.time(), time.time(), note, role,
                 after_plan, est_cost_usd))
            return int(c.lastrowid)

    def plan(self, plan_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()

    def mark_dispatched(self, plan_id: int, tick: int | None, receipts_expected: int, note: str | None = None) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE plans SET status='dispatched', dispatched_tick=?, receipts_expected=?, receipts_ok=0, "
                "note=COALESCE(?, note), updated_at=? WHERE id=?",
                (tick, receipts_expected, note, time.time(), plan_id))

    def add_receipt(self, plan_id: int) -> tuple[int, int]:
        with self.lock:
            self.conn.execute("UPDATE plans SET receipts_ok=COALESCE(receipts_ok,0)+1, updated_at=? WHERE id=?",
                              (time.time(), plan_id))
            r = self.plan(plan_id)
            return r["receipts_ok"], r["receipts_expected"] or 1

    def decision(self, tick: int | None, role: str, intent: str, rule: str, allowed: bool, detail: dict) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO decisions(tick, role, intent, rule, allowed, detail, at) "
                              "VALUES (?,?,?,?,?,?,?)",
                              (tick, role, intent, rule, int(allowed), json.dumps(detail), time.time()))

    def lease_acquire(self, owner: str, ttl_s: float) -> bool:
        """Take or renew the writer lease. False while another owner holds an unexpired one."""
        now = time.time()
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                r = self.conn.execute("SELECT owner, expires_at FROM writer_lease WHERE id=1").fetchone()
                if r is not None and r["owner"] != owner and r["expires_at"] > now:
                    return False
                self.conn.execute("INSERT INTO writer_lease(id, owner, expires_at) VALUES (1,?,?) "
                                  "ON CONFLICT(id) DO UPDATE SET owner=excluded.owner, expires_at=excluded.expires_at",
                                  (owner, now + ttl_s))
                return True
            finally:
                self.conn.execute("COMMIT")

    def lease_release(self, owner: str) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM writer_lease WHERE id=1 AND owner=?", (owner,))

    def lease_holder(self) -> str | None:
        r = self.conn.execute("SELECT owner, expires_at FROM writer_lease WHERE id=1").fetchone()
        return r["owner"] if r is not None and r["expires_at"] > time.time() else None

    def pending_plans(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM plans WHERE status='pending' ORDER BY id").fetchall()

    def set_plan_status(self, plan_id: int, status: str, note: str | None = None) -> None:
        with self.lock:
            self.conn.execute("UPDATE plans SET status=?, note=COALESCE(?, note), updated_at=? WHERE id=?",
                              (status, note, time.time(), plan_id))

    def alert(self, tick: int | None, severity: str, source: str, message: str) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO alerts(tick, severity, source, message, at) VALUES (?,?,?,?,?)",
                              (tick, severity, source, message, time.time()))

    def metered(self, endpoint: str, tick: int | None) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO metered_calls(endpoint, tick, at) VALUES (?,?,?)",
                              (endpoint, tick, time.time()))

    def metered_since(self, endpoint: str, since_tick: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM metered_calls WHERE endpoint=? AND tick>=?",
                                 (endpoint, since_tick)).fetchone()[0]

    # -------------------------------------------------------------- query
    def latest_telemetry(self) -> dict | None:
        row = self.conn.execute("SELECT data FROM telemetry ORDER BY tick DESC LIMIT 1").fetchone()
        return json.loads(row["data"]) if row else None

    def query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

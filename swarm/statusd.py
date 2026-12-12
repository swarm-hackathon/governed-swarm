"""Lane 5: read-only status server for judges and teammates.

    python -m swarm.statusd            # serves http://0.0.0.0:8080/status

Reads runs/ only (the packet store and receipts.jsonl). It never calls the sim, so it can't
spend money, hit metered endpoints, or race the single writer."""
import json, os, sqlite3, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from swarm.state import RUNS

PORT = int(os.environ.get("STATUS_PORT", "8080"))


def _db():
    path = RUNS / "swarm.db"
    if not path.exists():
        return None
    con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _receipts(limit=20):
    path = RUNS / "receipts.jsonl"
    if not path.exists():
        return [], {"allowed": 0, "blocked": 0}
    rows, counts = [], {"allowed": 0, "blocked": 0}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            counts["allowed" if r.get("allowed") else "blocked"] += 1
            rows.append(r)
    return rows[-limit:], counts


def status():
    out = {"server_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": "runs/ (read-only)"}
    con = _db()
    if con is None:
        out["stream"] = "no packet store yet (is the ingest running?)"
    else:
        with con:
            p = con.execute("select tick, data from packets where kind='telemetry_pulse'"
                            " order by seq desc limit 1").fetchone()
            n = con.execute("select count(*) c, max(seq) s from packets").fetchone()
            kinds = {r["kind"]: r["c"] for r in con.execute("select kind, count(*) c from packets group by kind")}
            events = [json.loads(r["data"]) for r in con.execute(
                "select data from packets where kind='event' order by seq desc limit 5")]
            phases = {r["k"]: json.loads(r["v"]) for r in con.execute("select k, v from kv where k like 'done:%'")}
        if p:
            d = json.loads(p["data"])
            out.update(tick=p["tick"], cash=d.get("cash"), credit_debt=d.get("credit_debt"),
                       beamed_power_revenue_usd=d.get("beamed_power_revenue_usd"),
                       orbital_compute_revenue_usd=d.get("orbital_compute_revenue_usd"),
                       weather=(d.get("home_weather") or {}).get("clearance"),
                       assemblies=[{k: a.get(k) for k in ("assembly_id", "label", "node_id", "health",
                                                          "battery_kwh", "has_fault", "link_tier")}
                                   for a in d.get("assemblies") or []])
        out["stream"] = {"packets": n["c"], "latest_seq": n["s"], "by_kind": kinds}
        out["recent_events"] = [{k: e.get(k) for k in ("tick", "severity", "category", "message")} for e in events]
        out["phases_done"] = sorted(phases)
    recent, counts = _receipts()
    out["decisions"] = counts
    out["recent_decisions"] = [{k: r.get(k) for k in ("ts", "agent", "action", "rule", "allowed")} for r in recent]
    return out


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] in ("/status", "/"):
            body, code = status(), 200
        elif self.path == "/healthz":
            body, code = {"ok": True}, 200
        else:
            body, code = {"error": "not_found", "paths": ["/status", "/healthz"]}, 404
        raw = json.dumps(body, default=str, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):  # JSON lines for Azure Log Analytics
        print(json.dumps({"ts": time.time(), "svc": "statusd", "req": fmt % args}), flush=True)


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(json.dumps({"ts": time.time(), "svc": "statusd", "msg": "listening", "port": PORT}), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())

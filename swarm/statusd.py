"""Lane 5: read-only status server for judges and teammates.

    python -m swarm.statusd            # serves http://0.0.0.0:8080/status

Reads runs/ (the packet store and receipts.jsonl) plus two FREE, wait-free GETs for the score:
/v1/company/whoami (NEV) and /v1/leaderboard (rank), cached for 30 s. It never posts, never
reads metered state, and so can't spend money or race the single writer."""
import gzip, json, os, sqlite3, ssl, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from swarm.state import RUNS

PORT = int(os.environ.get("STATUS_PORT", "8080"))


_score = {"at": 0.0, "data": {}, "history": []}
_lock = threading.Lock()


def _get(path):
    base, tok = os.environ.get("SPACERACE_URL", "").rstrip("/"), os.environ.get("SPACERACE_API_TOKEN", "")
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + tok, "Accept-Encoding": "gzip",
                                                       "X-Spacerace-Source": "custom"})
    with urllib.request.urlopen(req, timeout=10, context=ssl.create_default_context()) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return json.loads(raw)


def score():
    """NEV and rank from free endpoints, at most one fetch per 30 s."""
    with _lock:
        if time.time() - _score["at"] < 30 or not os.environ.get("SPACERACE_API_TOKEN"):
            return dict(_score["data"], nev_history=_score["history"][-240:])
        _score["at"] = time.time()
        try:
            who = _get("/v1/company/whoami")
            d = {"company": who.get("name"), "nev_tick": who.get("tick"), "nev": who.get("net_economic_value"),
                 "off_earth_assets_value": who.get("physical_off_earth_assets_value")}
            rows = sorted((_get("/v1/leaderboard").get("leaderboard") or []), key=lambda r: r.get("rank") or 1e9)
            mine = next((r for r in rows if (r.get("score") or {}).get("company_id") == who.get("company_id")), None)
            d.update(rank=mine.get("rank") if mine else None, teams=len(rows))
            _score["data"] = d
            if d["nev"] is not None:
                _score["history"].append([d["nev_tick"], round(d["nev"])])
        except Exception as e:  # keep serving the last good score
            _score["data"] = dict(_score["data"], score_error=type(e).__name__)
        return dict(_score["data"], nev_history=_score["history"][-240:])


def gate_state():
    """Local gate state (swarm/localgov.py): rules, last 50 gate decisions, undertakings, traces."""
    path = RUNS / "governance.db"
    if not path.exists():
        return {"note": "no governance.db yet (nothing has been gated on this machine)"}
    con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    q = lambda sql: [dict(r) for r in con.execute(sql)]
    try:
        und = q("select mission, checkpoint, updated from undertakings order by created")
        for u in und:
            u["steps"] = [dict(r) for r in con.execute(
                "select step, target_tick, status from steps where mission=? order by sent_ts", (u["mission"],))]
        gate = q("select ts, agent, kind, verdict, rule, reason, tick, cash from gate order by id desc limit 50")
        return {"llm_backend": os.environ.get("LLM_BACKEND", "anthropic"), "kill_switch": (RUNS / "KILL").exists(),
                "rules": q("select id, text, verdict from rules order by rowid"),
                "gate_counts": {r["verdict"]: r["n"] for r in q("select verdict, count(*) n from gate group by verdict")},
                "gate_last_50": gate, "undertakings": und,
                "traces_count": q("select count(*) n from traces")[0]["n"],
                "live_tasks": q("select id, parent, role, goal, depth, status from tasks where status in ('open','proposed')")}
    finally:
        con.close()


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
    out = {"server_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "source": "runs/ plus free whoami/leaderboard (read-only)"}
    out.update(score())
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
    out["gate"] = gate_state()
    recent, counts = _receipts()
    out["decisions"] = counts
    out["recent_decisions"] = [{k: r.get(k) for k in ("ts", "agent", "action", "rule", "allowed")} for r in recent]
    try:  # rules, gate decisions, traces and checkpoints, all local (swarm/governance.py)
        from swarm import governance
        out["governance"] = governance.summary()
    except Exception as e:
        out["governance"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:120])}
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

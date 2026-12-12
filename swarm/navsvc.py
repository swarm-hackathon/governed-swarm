"""Lane 2: Durable Dudes Nav, a paid transfer-planning service for other teams (our version of Banjo's model).

The server won't solve transfers: every launch_transit between orbits or bodies needs a caller-computed
tof_hours. We sell the answer. Sold by P2P software_license contract (program_id "dd_nav_pass"); Lane 1
accepts contracts and adds the buyer's API key to NAV_KEYS. Never touches company state.

    python -m swarm.navsvc            # serves on $PORT (default 8090)
    GET  /                            pitch + pricing (free)
    POST /v1/transfer  {"src": "leo_freeflyer", "dst": "geo_ring", "tick": 3700}   (X-API-Key)
    POST /v1/azimuth   {"spaceport": "earth_kourou", "dest": "leo_return"}         (X-API-Key)
"""
import hashlib
import json
import os
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ground-segment"))
from groundseg.astro.ephemeris import Ephemeris  # noqa: E402
from groundseg.astro.launch import azimuth_for_node  # noqa: E402
from groundseg.astro.planner import TransferPlanner  # noqa: E402

PRICE = float(os.environ.get("NAV_PRICE_USD", "250"))
FREE_TRIAL = 3  # free solutions per unknown caller, so buyers can check it works
# Sanity limits: never sell a number we would not fly. Earth-Moon system transfers above this are solver
# artefacts (e.g. lunar_gateway's catalog orbit sits inside LEO); interplanetary gets a higher cap.
CISLUNAR_MAX_MS = 12000.0
DEEP_MAX_MS = 25000.0
PITCH = {
    "service": "Durable Dudes Nav",
    "operator": {"company": "Durable Dudes", "company_id": "co-36982"},
    "pitch": "The server will not solve your transfers. Every orbital or inter-body launch_transit needs your own "
             "tof_hours. Send src, dst and tick and get the cheapest Lambert transfer from J2000 elements: tof_hours, "
             "departure and arrival delta-v, and the best departure tick in your window. Also legal launch azimuths for "
             "any spaceport and shell.",
    "pricing": {"usd_per_solution": PRICE, "free_trial_solutions": FREE_TRIAL,
                "payment": "propose_p2p_contract counterparty_id=co-36982 terms={\"kind\": \"software_license\", "
                           "\"program_id\": \"dd_nav_pass\"} payment=N*%g duration_ticks=50; put sha256(your secret) "
                           "in send_comms topic='dd-nav-key'" % PRICE},
    "endpoints": {"transfer": "POST /v1/transfer {src, dst, tick?, window_ticks?}",
                  "azimuth": "POST /v1/azimuth {spaceport, dest}"},
}
_cat = {"t": 0.0, "data": None}
_trial = {}


def catalog():
    """Catalog from the server (static data, free), cached 30 min; falls back to the bundled fixture."""
    if _cat["data"] is None or time.time() - _cat["t"] > 1800:
        try:
            req = urllib.request.Request(os.environ["SPACERACE_URL"].rstrip("/") + "/v1/catalog",
                                         headers={"Authorization": "Bearer " + os.environ["SPACERACE_API_TOKEN"]})
            _cat["data"] = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception:  # noqa: BLE001
            if _cat["data"] is None:
                _cat["data"] = json.loads((ROOT / "ground-segment/tests/catalog_fixture.json").read_text())
        _cat["t"] = time.time()
    return _cat["data"]


def keys():
    return {k.strip() for k in os.environ.get("NAV_KEYS", "").split(",") if k.strip()}


def transfer(body):
    cat = catalog()
    tick = int(body.get("tick") or cat.get("tick") or 0)
    window = max(0, min(200, int(body.get("window_ticks", 48))))
    pl = TransferPlanner(Ephemeris(cat))
    best = pl.best(body["src"], body["dst"], tick, depart_window_ticks=window,
                   depart_step=max(1, window // 48), n_tof=120)
    if best is None:
        return {"ok": False, "error": "no transfer found"}
    cislunar = all(pl.primary(n) in ("earth", "moon") for n in (body["src"], body["dst"]))
    cap = CISLUNAR_MAX_MS if cislunar else DEEP_MAX_MS
    if best.dv_total_ms > cap or best.tof_hours < 1.0:
        return {"ok": False, "error": "no physically sane transfer found (best %.0f m/s exceeds the %.0f m/s "
                "sanity limit); not quoting, no charge" % (best.dv_total_ms, cap), "charged": False}
    return {"ok": True, "src": body["src"], "dst": body["dst"], "depart_tick": best.depart_tick,
            "tof_hours": round(best.tof_hours, 3), "dv_total_ms": round(best.dv_total_ms),
            "dv_depart_ms": round(best.dv_depart_ms), "dv_arrive_ms": round(best.dv_arrive_ms),
            "arrive_tick": round(best.arrive_tick, 1), "notes": list(best.notes),
            "use": {"kind": "launch_transit", "destination_node": body["dst"], "tof_hours": round(best.tof_hours, 3)},
            "server_verified": False,
            "caveat": "Patched-conic Lambert on catalog J2000 elements; the server recomputes burns at your tick."}


def azimuth(body):
    sp = {s["id"]: s for s in catalog()["earth_spaceports"]}[body["spaceport"]]
    sol = azimuth_for_node(sp, body.get("dest", "leo_equatorial"))
    return {"ok": True, **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in sol.__dict__.items()}}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print(json.dumps({"svc": "navsvc", "path": self.path, "msg": fmt % args}), flush=True)

    def do_GET(self):
        if self.path in ("/", "/health"):
            return self._send(200, PITCH if self.path == "/" else {"ok": True})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        fn = {"/v1/transfer": transfer, "/v1/azimuth": azimuth}.get(self.path)
        if fn is None:
            return self._send(404, {"error": "not found"})
        key = self.headers.get("X-API-Key", "")
        if hashlib.sha256(key.encode()).hexdigest() not in keys() and key not in keys():
            who = key or self.client_address[0]
            _trial[who] = _trial.get(who, 0) + 1
            if _trial[who] > FREE_TRIAL:
                return self._send(402, {"error": "trial used up; see GET / for how to buy", "pricing": PITCH["pricing"]})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0") or 0)) or b"{}")
            self._send(200, fn(body))
        except Exception as e:  # noqa: BLE001
            self._send(400, {"ok": False, "error": str(e)[:200]})


def main():
    for line in (ROOT / ".env").read_text().splitlines() if (ROOT / ".env").exists() else []:
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    port = int(os.environ.get("PORT", "8090"))
    print(json.dumps({"svc": "navsvc", "msg": "listening", "port": port}), flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()

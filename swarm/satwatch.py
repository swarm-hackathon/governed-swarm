"""Lane 3 check: is each off-Earth asset alive and earning what the estimate said?

    python3 -m swarm.satwatch [path/to/db] [last_n_ticks]

Reads stored telemetry_pulse and event packets only (runs/swarm.db from `swarm.main ingest`, or
runs/stream.db). No network calls, nothing metered. Works on either packet table layout.
"""
import json
import sqlite3
import sys
from pathlib import Path

RUNS = Path(__file__).resolve().parent.parent / "runs"
EST_PER_TICK = {"leo": 1270.0, "meo_ring": 2320.0, "sso_polar": 2370.0, "geo_ring": 2920.0}  # econtable, tick 2661


def load(path, n):
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    pulses = db.execute("select tick, data from packets where kind='telemetry_pulse'"
                        " order by tick desc limit ?", (n + 1,)).fetchall()
    pulses = [(t, json.loads(d)) for t, d in reversed(pulses)]
    since = pulses[0][0] if pulses else 0
    events = db.execute("select tick, data from packets where kind='event' and tick>=? order by tick",
                        (since,)).fetchall()
    return pulses, [(t, json.loads(d)) for t, d in events]


def report(pulses, events):
    out = []
    if len(pulses) < 2:
        return ["not enough telemetry stored yet"]
    (t0, first), (t1, last) = pulses[0], pulses[-1]
    span = max(1, t1 - t0)
    out.append("ticks %d..%d | cash $%s | debt $%s" % (t0, t1, f"{last.get('cash', 0):,.0f}",
                                                    f"{last.get('credit_debt', 0):,.0f}"))
    for key in ("beamed_power_revenue_usd", "orbital_compute_revenue_usd"):
        a, b = first.get(key, 0.0), last.get(key, 0.0)
        vals = [p.get(key, 0.0) for _, p in pulses]
        rising = all(y >= x for x, y in zip(vals, vals[1:]))
        # The spec does not say whether this counter is a running total or a per-tick figure.
        out.append("%-28s first %.0f, last %.0f, mean %.0f | if a running total: $%.0f per tick%s"
                   % (key, a, b, sum(vals) / len(vals), (b - a) / span,
                      "" if rising else " (it fell at least once, so it is per-tick: use the mean)"))
    out.append("cash change per tick over the window: $%.0f (includes any spending)"
               % ((last.get("cash", 0) - first.get("cash", 0)) / span))

    seen = {}
    for _, p in pulses:
        for a in p.get("assemblies") or []:
            seen.setdefault(a.get("assembly_id"), []).append(a)
    if not seen:
        out.append("no assemblies in telemetry")
    for aid, rows in seen.items():
        a = rows[-1]
        temps = [r["bus_temp_k"] for r in rows if r.get("bus_temp_k") is not None]
        pr = [r["power_ratio"] for r in rows if r.get("power_ratio") is not None]
        health = [r["health"] for r in rows if r.get("health") is not None]
        flags = []
        if a.get("has_fault") or a.get("fault_flag"):
            flags.append("FAULT")
        if temps and max(temps) > 332:
            flags.append("HOT (duty is capped above 332 K)")
        if temps and min(temps) < 248:
            flags.append("COLD")
        if pr and min(pr) < 0.95:
            flags.append("POWER SHORT on %d of %d ticks" % (sum(1 for x in pr if x < 0.95), len(pr)))
        if len(health) > 1 and health[-1] < health[0]:
            flags.append("HEALTH FALLING %.2f -> %.2f" % (health[0], health[-1]))
        node = a.get("node_id", "?")
        est = EST_PER_TICK.get("leo" if node.startswith("leo") else node)
        out.append("%s [%s] at %s%s | health %s | bus %s K | power %s | battery %s kWh | %s"
                   % (aid, a.get("label"), node, " (in transit)" if a.get("in_transit") else "",
                      a.get("health", a.get("health_bucket")),
                      "%.0f..%.0f" % (min(temps), max(temps)) if temps else "?",
                      "%.2f..%.2f" % (min(pr), max(pr)) if pr else a.get("power_ok"),
                      a.get("battery_kwh", "?"), ", ".join(flags) or "ok"))
        if est and "sat" in str(a.get("label", "")):
            out.append("    estimate for a two-transmitter power sat here: $%.0f per tick" % est)
    for t, e in events[-12:]:
        if e.get("severity") in ("warning", "alert", "critical", "error") or e.get("category") == "impact":
            out.append("  event %d [%s] %s" % (t, e.get("severity"), (e.get("message") or "")[:150]))
    return out


if __name__ == "__main__":
    default = RUNS / "swarm.db" if (RUNS / "swarm.db").exists() else RUNS / "stream.db"
    path = sys.argv[1] if len(sys.argv) > 1 else default
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 64
    print("\n".join(report(*load(path, n))))

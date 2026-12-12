"""Lane 3 one-screen table: what to build next, where to put it, and whether it pays back.

    python3 -m swarm.econtable

Reads three free endpoints (catalog, market macro, whoami). Sends no actions and reads no metered
snapshot. Revenue figures are estimates from the physics spec until a satellite of ours reports
real revenue; the formulas are:
    power   MWh/tick = generation_kw / 1000 * 8.64 h * sunlit fraction * orbit coupling
    compute PFLOP/tick = 4.5 per cluster * sunlit fraction (no battery sized for eclipse)
    price   = base / (1 + 0.65 * world_supply / demand_capacity)
"""
import json
import os
import urllib.request
from pathlib import Path

from swarm.agents import site

ROOT = Path(__file__).resolve().parent.parent
MATCH_TICKS = 10080
CASH_FLOOR = 1_000_000          # swarm/supervisor.py CASH_RESERVE
ROCKET_AND_FUEL = 435_000       # upper estimate: lifter 308.6k + propellant 126k (not yet server-confirmed)
TICKS_TO_ORBIT = 60             # build, fuel, weather hold, ascent, deploy: a guess until mission 2 has flown
# node: (sunlit fraction, power coupling) from PHYSICS_SPEC section 5; sunlit is the low end of the range
ORBITS = {"leo_return": (0.66, 0.62), "leo_equatorial": (0.66, 0.62), "sso_polar": (0.88, 0.88),
          "meo_ring": (0.86, 0.88), "geo_ring": (0.96, 1.00)}


def env():
    out = dict(os.environ)
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out.setdefault(k.strip(), v.strip())
    return out


def get(path, e):
    base = e.get("SPACERACE_API_URL") or e.get("SPACERACE_URL")
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + e["SPACERACE_API_TOKEN"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def price(sector, extra=0.0, growth=1.0):
    """Clearing price if world supply were growth x today's plus `extra` from us."""
    q = sector["tick_world_supply"] * growth + extra
    return sector["base_price_usd"] / (1.0 + 0.65 * q / sector["demand_capacity"])


def output_per_tick(bp, mods, sunlit, coupling):
    """(MWh, PFLOP) per tick for one satellite of blueprint bp."""
    gen_kw = sum(420.0 for k in bp["modules"] if k == "solar_power_transmitter")
    clusters = sum(1 for k in bp["modules"] if k == "compute_cluster")
    return gen_kw / 1000.0 * 8.64 * sunlit * coupling, 4.5 * clusters * sunlit


def main():
    e = env()
    cat, macro, who = get("/v1/catalog", e), get("/v1/market/macro", e), get("/v1/company/whoami", e)
    tick, cash = who["tick"], who["cash_usd"]
    left = MATCH_TICKS - tick
    mult = who["home_spaceport"]["manufacturing_cost_mult"]
    sec = macro["sectors"]
    pw, cp = sec["beamed_energy"], sec["orbital_compute"]
    nodes = {n["id"]: n for n in cat["nodes"]}
    credit = cat["economy"]["company"]

    print("tick %d, %d left | cash $%s, floor $%s | revenue so far: power $%.0f, compute $%.0f"
          % (tick, left, f"{cash:,.0f}", f"{CASH_FLOOR:,.0f}", who["beamed_power_revenue_usd"],
             who["orbital_compute_revenue_usd"]))
    for name, s in (("power", pw), ("compute", cp)):
        print("  %-7s market: $%.0f per %s, %.0f%% of demand capacity (%.1f of %.1f)"
              % (name, s["clearing_price_usd"], s["unit_label"], 100 * s["saturation_ratio"],
                 s["tick_world_supply"], s["demand_capacity"]))

    print("\n%-16s %-14s %7s %5s %9s %9s %8s %11s %11s  %s"
          % ("payload", "orbit", "debris%", "t", "mission$", "$/tick", "payback", "net now", "net if 3x", "note"))
    rows = []
    for bp in (site.POWER_SAT, site.POWER_SAT_LITE, site.COMPUTE_SAT):
        kit, mass = site.blueprint_cost(cat["modules"], mult, bp)
        mission = kit + ROCKET_AND_FUEL
        for node, (sunlit, coupling) in ORBITS.items():
            mwh, pflop = output_per_tick(bp, cat["modules"], sunlit, coupling)
            now = mwh * price(pw, mwh) + pflop * price(cp, pflop)
            crowded = mwh * price(pw, mwh, 3.0) + pflop * price(cp, pflop, 3.0)
            earn_ticks = max(0, left - TICKS_TO_ORBIT)
            risk = nodes.get(node, {}).get("collision_risk_pct", 0.0)
            note = "" if node.startswith("leo") else "needs an upper-stage transfer (Lane 2 to confirm)"
            if risk > 20:
                note = (note + "; " if note else "") + "heavy debris: relies on evade_conjunction every tick"
            rows.append((now * earn_ticks - mission, bp["name"], node, risk, mission, now,
                         mission / now if now else 0, crowded * earn_ticks - mission, note, mass))
    for net, name, node, risk, mission, rev, payback, net3, note, mass in sorted(rows, reverse=True):
        print("%-16s %-14s %7.1f %5.1f %9s %9s %8.0f %11s %11s  %s"
              % (name, node, risk, mass, f"{mission:,.0f}", f"{rev:,.0f}", payback, f"{net:,.0f}", f"{net3:,.0f}", note))

    best = max(r for r in rows if r[2].startswith("leo"))
    n_afford = int((cash - CASH_FLOOR) // best[4])
    print("\nNext build: %s to %s. Cash above the floor pays for %d more mission(s) at $%s each."
          % (best[1], best[2], n_afford, f"{best[4]:,.0f}"))
    print("Stop building when payback (%.0f ticks) + %d ticks to orbit exceeds ticks left: after tick %d."
          % (best[6], TICKS_TO_ORBIT, MATCH_TICKS - TICKS_TO_ORBIT - best[6]))
    rate = credit["credit_interest_per_tick"]
    hold = best[6] + TICKS_TO_ORBIT
    print("Credit: line $%s at %.3f%% per tick. Borrowing one mission and repaying at payback costs about "
          "$%s interest against about $%s earned by match end: worth it only once cash is at the floor."
          % (f"{credit['max_credit_line']:,.0f}", 100 * rate, f"{best[4] * rate * hold:,.0f}", f"{best[0]:,.0f}"))


if __name__ == "__main__":
    main()

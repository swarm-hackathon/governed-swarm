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
import math
import os
import urllib.request
from pathlib import Path

from swarm.agents import site

ROOT = Path(__file__).resolve().parent.parent
MATCH_TICKS = 10080
CASH_FLOOR = 1_000_000          # swarm/supervisor.py CASH_RESERVE
ROCKET_AND_FUEL = 435_000       # upper estimate: lifter 308.6k + propellant 126k (not yet server-confirmed)
LIFT_T = 13.5                   # starter lifter payload from the catalog blueprint; kits plus cargo
LIT_SHARE = {"highland_basin": 0.5, "shackleton_rim": 0.67, "malapert_ridge": 0.6,
             "mare_tranquillitatis": 0.4, "moon": 0.4}   # measured, ticks 3648-3740
TANKER_T = 20.0                 # propellant cargo per tanker flight; PR 19 puts the no-margin limit at 24.7 t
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

    # --- Can we get the scarce inputs at all? Earth spot refused refined_rare and zero_g_semiconductors at
    # tick 2850 ("does not sell raw planetary ores or space exports ... mine/fabricate off-Earth or buy
    # from players via post_market_order"), so the only sources are player sell orders or our own mining.
    book = get("/v1/market/orderbook", e).get("orders", [])
    print("\nSCARCE INPUTS (Earth spot refused refined_rare, zero_g_semiconductors and rare_earths at ticks "
          "2850 and 2863; it does sell silicon):")
    for com in ("refined_rare", "zero_g_semiconductors", "rare_earths"):
        sells = sorted((o["limit_price"], o["remaining_qty"], o["node_id"]) for o in book
                       if o["commodity"] == com and o["side"] == "sell")
        buys = sorted(((o["limit_price"], o["remaining_qty"], o["node_id"]) for o in book
                       if o["commodity"] == com and o["side"] == "buy"), reverse=True)
        print("  %-22s sell orders: %s | best bid: %s"
              % (com, ", ".join("%.1f t at $%s (%s)" % (q, f"{p:,.0f}", n) for p, q, n in sells[:3]) or "NONE",
                 "%.1f t at $%s (%s)" % (buys[0][1], f"{buys[0][0]:,.0f}", buys[0][2]) if buys else "none"))
    print("  Every row below is BLOCKED until one of these has a source. Assets appraise at about 0.8 x import "
          "cost (0.88 x when active off-Earth) but cost 1.55 x to build here, so spending without revenue lowers NEV.")

    # --- Mining: the way to become the seller. One rig; revenue depends almost entirely on ore grade,
    # which nobody knows until a survey (the catalog publishes no deposits).
    rig_usd, rig_t = site.blueprint_cost(cat["modules"], mult, site.MINING_RIG)
    by_kind = {m["kind"]: m for m in cat["modules"]}
    dig = by_kind["extractor"]["extraction_rate_t"]
    refine_cap = by_kind["processor"]["process_rate"] * 0.48 / 1.6   # t refined per tick if ore is not the limit
    bid = max([o["limit_price"] for o in book if o["commodity"] == "refined_rare" and o["side"] == "buy"] or [0])
    earth = cat["spot_prices_earth"]["refined_rare"]
    print("\nMINING RIG %s (%s): kit $%s, %.1f t; with rocket and fuel about $%s before any lander or return leg."
          % (site.MINING_RIG["name"], "+".join(site.MINING_RIG["modules"]), f"{rig_usd:,.0f}", rig_t,
             f"{rig_usd + ROCKET_AND_FUEL:,.0f}"))
    print("  Assumes ore per tick = %.1f t x grade (unverified), refining 1.6 t ore -> 0.48 t refined." % dig)
    print("  %-7s %12s %14s %16s %16s" % ("grade", "ore t/tick", "refined t/tick",
                                          "$/tick at $%dk bid" % (bid / 1000), "$/tick at Earth $%dk" % (earth / 1000)))
    lit = LIT_SHARE.get(site.RIG_SITE, 0.5)
    print("  At %s the rig works about %.0f%% of the time (it sleeps through the night), included below."
          % (site.RIG_SITE, 100 * lit))
    for grade in (0.004, 0.02, 0.05, 0.10, 0.25):
        ore = dig * grade * lit
        ref = min(ore * 0.48 / 1.6, refine_cap)
        print("  %-7.3f %12.3f %14.4f %16s %16s" % (grade, ore, ref, f"{ref * bid:,.0f}", f"{ref * earth:,.0f}"))
    print("  The refined metal only earns once it is at a market: the $%s bid is at leo_freeflyer, Earth pays on "
          "reentry. Used ourselves, 0.4 t + 0.45 t semis feeds one 420 kW transmitter." % f"{bid:,.0f}")

    # --- What it costs to get the rig there. The rig has no engine, so the lifter's upper stage carries it
    # all the way and must be refuelled in LEO from tanker flights (refuel_assembly loads from node cargo).
    # Stage: 9.99 t dry, hydrolox 455 s, 110 t tanks; it reaches LEO with about 12.5 t left under 11.6 t (PR 19).
    pad_spot = cat["spot_prices_by_hub"].get(who["home_spaceport_id"], cat["spot_prices_earth"])
    lox, lh2 = pad_spot["lox"] * 1.07, pad_spot["lh2"] * 1.07
    usd_per_t_prop = 0.857 * lox + 0.143 * lh2
    print("  Delivery (upper stage refuelled in LEO, %.0f t of propellant per tanker flight):" % TANKER_T)
    print("  %-42s %8s %9s %8s %11s" % ("leg, delta-v source", "dv m/s", "prop t", "tankers", "mission $"))
    for label, dv in (("LEO -> lunar rim, textbook direct landing", 5900.0),
                      ("LEO -> lunar rim, team Lambert solver", 9088.0),
                      ("LEO -> nea_itokawa, solver (about 900 ticks)", 7349.0),
                      ("LEO -> lunar orbit only, solver", 7372.0)):
        dry = 9.99 + rig_t
        prop = dry * (math.exp(dv / (455.0 * 9.80665)) - 1.0)
        tankers = max(0, math.ceil((prop - 12.5) / TANKER_T))
        cost = rig_usd + (1 + tankers) * ROCKET_AND_FUEL + max(0.0, prop - 12.5) * usd_per_t_prop
        fits = "" if prop <= 110.0 else "  NOT POSSIBLE: exceeds the stage's 110 t tanks"
        print("  %-42s %8.0f %9.1f %8d %11s%s" % (label, dv, prop, tankers, f"{cost:,.0f}", fits))
    hub = cat["spot_prices_by_hub"].get("leo_return", {})
    if hub:
        hub_usd = 48.0 * (0.857 * hub["lox"] + 0.143 * hub["lh2"]) * 1.07
        print("  %-42s %8.0f %9.1f %8d %11s  one launch; only if a LEO hub sells propellant (unverified)"
              % ("Lane 2 plan (PR 25): buy 48 t at leo_return", 5900.0, 60.0, 0,
                 f"{rig_usd + ROCKET_AND_FUEL + hub_usd:,.0f}"))
    print("  No leg above brings refined metal back: the solver gives about 8.0 km/s from the lunar rim to LEO.")

    # --- Shipyard route. Satellites cannot be bought on Earth (receipt at tick 2524), so every route is:
    # fly a yard kit plus fabrication inputs to orbit, deploy the yard, fabricate the satellite there.
    port = who["home_spaceport_id"]
    spot = cat["spot_prices_by_hub"].get(port, cat["spot_prices_earth"])
    k_imp = cat["economy"]["market"]["price_elasticity"]

    def bom_cost(bp, raw=False):
        need = site.bom(cat["modules"], bp)
        if raw:
            need = site.raw_inputs(need)[0]
        # ask spread 1.07, times the average of the exponential price impact over the purchase
        usd = sum(spot[c] * t * 1.07 * (math.exp(k_imp * t) - 1) / (k_imp * t) for c, t in need.items())
        return usd, sum(need.values())

    yard_usd, yard_t = site.blueprint_cost(cat["modules"], mult, site.SHIPYARD)
    print("\nyard kit (%s): $%s, %.2f t. Lift per flight assumed %.1f t (stand-proven: 11.6 t). "
          "Rocket + fuel per flight $%s (upper estimate)."
          % ("+".join(site.SHIPYARD["modules"]), f"{yard_usd:,.0f}", yard_t, LIFT_T, f"{ROCKET_AND_FUEL:,.0f}"))
    print("%-34s %7s %6s %10s | %8s %8s %11s | %8s %8s %11s"
          % ("route", "flights", "lift t", "cost $", "LEO $/tk", "payback", "LEO net", "GEO $/tk", "payback", "GEO net"))
    ref_usd, ref_t = site.blueprint_cost(cat["modules"], mult, site.REFINERY_YARD)
    rows = []
    for first, raw in ((True, False), (False, False), (True, True), (False, True)):
        if raw and first:
            print("-- if Earth will not sell refined_rare / zero_g_semiconductors: refinery yard ($%s, %.1f t), "
                  "fly rare_earths + silicon and make both in orbit" % (f"{ref_usd:,.0f}", ref_t))
        for bp in (site.POWER_SAT, site.POWER_SAT_3, site.POWER_SAT_5):
            usd, tonnes = bom_cost(bp, raw)
            y_usd, y_t = (ref_usd, ref_t) if raw else (yard_usd, yard_t)
            lift = tonnes + (y_t if first else 0.0)
            flights = math.ceil(lift / LIFT_T)
            cost = usd + (y_usd if first else 0.0) + flights * ROCKET_AND_FUEL
            wait = flights * TICKS_TO_ORBIT + math.ceil(tonnes)  # fab_rate 1.0 read as one tonne per tick
            cells = []
            for node in ("leo_return", "geo_ring"):
                mwh, _ = output_per_tick(bp, cat["modules"], *ORBITS[node])
                rev = mwh * price(pw, mwh)
                cells += [rev, cost / rev, rev * max(0, left - wait) - cost]
            name = (("refinery + " if raw else "yard + ") if first else "next: ") + bp["name"]
            rows.append((name, flights, lift, cost, cells))
            print("%-34s %7d %6.1f %10s | %8s %8.0f %11s | %8s %8.0f %11s"
                  % (name, flights, lift, f"{cost:,.0f}", f"{cells[0]:,.0f}", cells[1], f"{cells[2]:,.0f}",
                     f"{cells[3]:,.0f}", cells[4], f"{cells[5]:,.0f}"))
    print("LEO debris risk now: leo_return %.0f%%, leo_freeflyer %.0f%%, leo_equatorial %.0f%%; geo_ring %.0f%%, "
          "meo_ring %.0f%%." % tuple(nodes[n]["collision_risk_pct"] for n in
                                    ("leo_return", "leo_freeflyer", "leo_equatorial", "geo_ring", "meo_ring")))
    print("GEO columns need every flight (yard and cargo) to reach geo_ring: Lane 2 to confirm.")

    spendable = cash - CASH_FLOOR
    # First revenue should not wait for a third rocket: keep the opening route to two flights.
    fits = [r for r in rows if r[0].startswith("yard +") and r[3] <= spendable and r[1] <= 2]
    best = max(fits, key=lambda r: r[4][2]) if fits else None
    if best:
        print("\nIf the inputs become available, first route: %s (%d flights, $%s; cash above the floor is $%s)."
              % (best[0], best[1], f"{best[3]:,.0f}", f"{spendable:,.0f}"))
    rate = credit["credit_interest_per_tick"]
    print("Credit: line $%s at %.3f%% per tick, so $500k held for 600 ticks costs about $%s."
          % (f"{credit['max_credit_line']:,.0f}", 100 * rate, f"{500_000 * rate * 600:,.0f}"))
    print("Unverified: that parts and avionics are needed in orbit too (assumed yes); fabrication time.")


if __name__ == "__main__":
    main()

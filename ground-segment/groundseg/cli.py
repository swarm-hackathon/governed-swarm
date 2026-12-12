"""Subsystem 5 entry point: operator / strategic CLI over OUR database and solvers.

Read-only and local-compute commands are free. Anything that spends money or mutates company
state goes through the plans queue (executed by the daemon, dry-run unless GROUNDSEG_LIVE=1) or
requires an explicit --yes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from pathlib import Path

from . import config
from .astro.ephemeris import Ephemeris
from .astro.launch import azimuth_for_node, solve_azimuth
from .astro.planner import TransferPlanner
from .client import ApiError, SpaceRaceClient
from .control import actions as A
from .db import Store

FSW_DIR = Path(__file__).parent / "fsw"
FSW = {"ascent": "ascent.py", "booster_landing": "booster_landing.py"}


def _store(cfg: config.Config) -> Store:
    return Store(cfg.db_path)


def _catalog(cfg: config.Config, store: Store, refresh: bool = False) -> dict:
    cat = None if refresh else store.latest_snapshot("catalog")
    if cat is None:
        cat = SpaceRaceClient(cfg, source="custom").catalog()
        store.snapshot("catalog", cat, cat.get("tick"))
    return cat


def _p(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


# ---------------------------------------------------------------- commands
def cmd_daemon(args, cfg):
    from .control.daemon import Daemon
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(cfg.db_path.parent / "daemon.log")])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    d = Daemon(cfg, ingest_only=args.ingest_only)

    async def main():
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, d.stop)
        await d.run()

    asyncio.run(main())


def cmd_status(args, cfg):
    st = _store(cfg)
    who = SpaceRaceClient(cfg, source="custom").whoami()
    epoch, seq = st.cursor_state()
    print(f"{who['name']} ({who['company_id']})  tick {who['tick']}  cash ${who['cash_usd']:,.0f}  "
          f"NEV ${who['net_economic_value']:,.0f}  home {who['home_spaceport_id']}")
    w = who["home_spaceport"].get("weather", {})
    print(f"home weather: {w.get('clearance')} shear {w.get('wind_shear_ms', 0):.1f} m/s "
          f"lightning {w.get('lightning_risk', 0):.2f} next-clear {w.get('next_clear_eta_ticks')}")
    lag = who["stream_latest_seq"] - seq if epoch is not None else None
    print(f"ingestor cursor: epoch={epoch} seq={seq} (server latest {who['stream_latest_seq']}, lag {lag})")
    t = st.latest_telemetry()
    if t:
        for a in t.get("assemblies", []):
            print(f"  {a.get('assembly_id'):24s} {a.get('label', ''):20s} {a.get('node_id', ''):18s} "
                  f"{a.get('link_tier', ''):18s} health={a.get('health', a.get('health_bucket'))} "
                  f"fuel={a.get('fuel_t')}")
        if not t.get("assemblies"):
            print("  (no assemblies)")
    print("recent alerts:")
    for r in st.query("SELECT tick, severity, source, message FROM alerts ORDER BY id DESC LIMIT 10"):
        print(f"  [{r['tick']}] {r['severity']:8s} {r['source']:10s} {r['message'][:140]}")
    print("plans:")
    for r in st.query("SELECT id, kind, status, note FROM plans ORDER BY id DESC LIMIT 10"):
        print(f"  #{r['id']} {r['kind']:8s} {r['status']:10s} {(r['note'] or '')[:120]}")


def cmd_transfer(args, cfg):
    st = _store(cfg)
    cat = _catalog(cfg, st, args.refresh)
    pl = TransferPlanner(Ephemeris(cat))
    tick = args.tick if args.tick is not None else SpaceRaceClient(cfg, source="custom").whoami()["tick"]
    sols = pl.porkchop(args.src, args.dst, tick, depart_window_ticks=args.window, depart_step=args.step,
                       n_tof=args.n_tof)
    if not sols:
        print("no solution")
        return
    best = pl.best(args.src, args.dst, tick, depart_window_ticks=args.window, depart_step=args.step,
                   n_tof=args.n_tof)
    print(f"{args.src} -> {args.dst}  (case {best.case})")
    print(f"BEST: depart tick {best.depart_tick}  tof_hours={best.tof_hours:.3f}  "
          f"dv {best.dv_total_ms:.0f} m/s (dep {best.dv_depart_ms:.0f} + arr {best.dv_arrive_ms:.0f})  "
          f"arrive ~tick {best.arrive_tick:.1f}")
    for n in best.notes:
        print("  note:", n)
    print("top alternatives:")
    seen = set()
    for s in sols:
        k = (s.depart_tick, round(s.tof_hours, -1))
        if k in seen:
            continue
        seen.add(k)
        print(f"  depart {s.depart_tick:6d}  tof {s.tof_hours:9.2f} h  dv {s.dv_total_ms:7.0f} m/s")
        if len(seen) >= 8:
            break


def cmd_azimuth(args, cfg):
    cat = _catalog(cfg, _store(cfg))
    sp = {s["id"]: s for s in cat["earth_spaceports"]}[args.spaceport]
    sol = azimuth_for_node(sp, args.dest) if args.inc is None else solve_azimuth(
        sp["lat_deg"], sp["min_azimuth_deg"], sp["max_azimuth_deg"], args.inc)
    _p(sol.__dict__)


def cmd_sim(args, cfg):
    from .flightsim import vm
    from .flightsim.rk4 import STARTER_LIFTER, Env, Sim, Vehicle
    bp = STARTER_LIFTER
    if args.blueprint:
        bp = json.loads(Path(args.blueprint).read_text())
    step = vm.load((FSW_DIR / FSW["ascent"]).read_text())
    bstep = vm.load((FSW_DIR / FSW["booster_landing"]).read_text())
    cat = _catalog(cfg, _store(cfg))
    sp = {s["id"]: s for s in cat["earth_spaceports"]}[args.spaceport or cfg_home(cfg)]
    az = azimuth_for_node(sp, args.dest).azimuth_deg
    ok_a = ok_b = 0
    seeds = [None] + list(range(args.seeds))
    margins = []
    for sd in seeds:
        env = Env(lat_deg=sp["lat_deg"], elevation_m=sp["elevation_m"], azimuth_deg=az,
                  live_wind_shear_ms=args.wind, seed=sd, target_alt_m=args.target_alt)
        r = Sim(Vehicle.from_blueprint(bp, args.payload), env).run_ascent(step, bstep)
        ok_a += r.success
        ok_b += bool(r.booster and r.booster.success)
        if r.success:
            margins.append(r.prop_remaining_t)
        if args.verbose or not r.success:
            print(f"seed {sd}: {r.outcome} {r.diagnostic} | booster: "
                  f"{r.booster.diagnostic if r.booster else 'n/a'}")
    print(f"{sp['id']} az {az:.2f} -> {args.dest}, payload {args.payload} t, shear {args.wind} m/s")
    print(f"ascent success {ok_a}/{len(seeds)}, booster recovery {ok_b}/{len(seeds)}, "
          f"min upper-stage margin {min(margins) if margins else float('nan'):.2f} t")


def cfg_home(cfg) -> str:
    return SpaceRaceClient(cfg, source="custom").whoami()["home_spaceport_id"]


def cmd_lint(args, cfg):
    from .flightsim import vm
    bad = 0
    for phase, f in FSW.items():
        src = (FSW_DIR / f).read_text()
        probs = vm.lint(src)
        print(f"{f:22s} {len(src.encode()):6d} B  {'OK' if not probs else probs}")
        bad += bool(probs)
    sys.exit(1 if bad else 0)


def cmd_bootstrap(args, cfg):
    """Queue the plan sequence that restores launch capability (dry-run unless LIVE)."""
    st = _store(cfg)
    cl = SpaceRaceClient(cfg, source="custom")
    who = cl.whoami()
    cat = _catalog(cfg, st)
    home = who["home_spaceport_id"]
    from .flightsim.rk4 import STARTER_LIFTER
    need = A.propellant_split(STARTER_LIFTER["stages"])
    prices = cat["spot_prices_by_hub"].get(home, cat["spot_prices_earth"])
    prop_cost = sum(prices[c] * 1.07 * t for c, t in need.items())
    sp = {s["id"]: s for s in cat["earth_spaceports"]}[home]
    build_cost = 199_088.9 * sp["manufacturing_cost_mult"]
    label = args.label
    tick = who["tick"]
    steps = [
        ("upload fsw", [A.upload_flight_software(f"dd-{ph}-v3", ph, (FSW_DIR / f).read_text())
                        for ph, f in FSW.items()]),
        ("build lifter", [A.build_assembly("bp_starter_lifter_mk1", home, label=label)]),
        ("buy propellant", [a for c, t in need.items() for a in A.spot_trade(home, c, round(t * 1.01, 2))]),
        ("refuel + bind", [A.refuel_assembly(label, **{f"{c}": t for c, t in need.items()}),
                           A.bind_flight_software(label, "ascent", "dd-ascent-v3"),
                           A.bind_flight_software(label, "booster_landing", "dd-booster_landing-v3")]),
    ]
    print(f"Bootstrap @ {home} tick {tick}: est. build ${build_cost:,.0f} + propellant ${prop_cost:,.0f} "
          f"(cash ${who['cash_usd']:,.0f})")
    costs = {"build lifter": build_cost, "buy propellant": prop_cost}
    roles = {"upload fsw": "flight", "build lifter": "flight", "buy propellant": "economics",
             "refuel + bind": "flight"}
    for i, (name, acts) in enumerate(steps):
        for a in acts:
            A.validate(a)
        print(f"  step {i + 1} [{roles[name]}]: {name}: {len(acts)} action(s)"
              + (" (after step %d's receipts)" % i if i else ""))
    if args.dest:
        print(f"  step {len(steps) + 1} [flight]: launch -> {args.dest} (after receipts; waits for clear weather)")
    print(f"  cash floor ${cfg.cash_floor:,.0f}: the governor blocks any step that would go below it")
    if not args.queue:
        print("\n(not queued; re-run with --queue to hand these to the daemon)")
        return
    prev = None
    for name, acts in steps:
        prev = st.add_plan("actions", {"intent": f"bootstrap-{name.replace(' ', '-')}", "actions": acts},
                           note=name, role=roles[name], after_plan=prev, est_cost_usd=costs.get(name, 0.0))
    if args.dest:
        st.add_plan("launch", {"assembly_id": label, "destination_node": args.dest}, note="bootstrap launch",
                    role="flight", after_plan=prev)
    print(f"queued. Daemon will execute ({'LIVE' if cfg.live else 'DRY-RUN: set GROUNDSEG_LIVE=1 to send'}).")


def cmd_strategize(args, cfg):
    """One Claude call (via the Durable API when configured). Stores proposals; sends nothing."""
    from .strategy import strategist
    st = _store(cfg)
    if args.show_brief:
        _p(strategist.brief(st, cfg))
        return
    assessment, results = strategist.run(cfg, st)
    print(assessment)
    for pid, prop, probs in results:
        head = f"#{pid} proposed" if pid else "DROPPED"
        print(f"  {head} [{prop.get('role')}] {prop.get('title')} (est ${prop.get('est_cost_usd') or 0:,.0f})")
        for x in probs:
            print(f"      - {x}")
    print("\nNothing is queued until the manager runs `groundseg approve <id>`.")


def cmd_plans(args, cfg):
    for r in _store(cfg).query("SELECT * FROM plans ORDER BY id DESC LIMIT ?", (args.n,)):
        dep = f" after #{r['after_plan']}" if r["after_plan"] else ""
        rc = f" receipts {r['receipts_ok']}/{r['receipts_expected']}" if r["receipts_expected"] else ""
        print(f"#{r['id']} {r['status']:10s} [{r['role'] or 'manager'}] {r['kind']}{dep}{rc} "
              f"${r['est_cost_usd'] or 0:,.0f}  {(r['note'] or '')[:110]}")


def cmd_plan_set(args, cfg):
    """Manager decisions: approve / reject a proposal, or resolve a plan stuck waiting for receipts."""
    st = _store(cfg)
    allowed = {"approve": ({"proposed", "blocked"}, "pending"), "reject": ({"proposed", "pending", "blocked"}, "rejected")}
    for pid in args.ids:
        r = st.plan(pid)
        if r is None:
            print(f"#{pid}: no such plan")
            continue
        if args.cmd == "plan-set":
            frm, to = {"dispatched"}, args.status
        else:
            frm, to = allowed[args.cmd]
        if r["status"] not in frm:
            print(f"#{pid}: is {r['status']}, cannot {args.cmd}")
            continue
        st.set_plan_status(pid, to)
        st.decision(None, "manager", r["note"] or r["kind"], f"manager:{args.cmd}", to in ("pending", "done"),
                    {"plan": pid, "from": r["status"], "to": to})
        print(f"#{pid}: {r['status']} -> {to}")


def cmd_queue_launch(args, cfg):
    pid = _store(cfg).add_plan("launch", {"assembly_id": args.assembly, "destination_node": args.dest,
                                          "allow_caution": args.allow_caution, "max_dv_ms": args.max_dv,
                                          "transfer_mode": args.mode}, note="cli")
    print(f"plan #{pid} queued")


def cmd_qualify(args, cfg):
    """METERED HITL stand: $2,000/run. Never retried automatically."""
    if not args.yes:
        print("This costs $2,000 per run. Re-run with --yes to confirm.")
        return
    body = {"blueprint_id": args.blueprint, "phase": args.phase,
            "script": (FSW_DIR / FSW[args.phase if args.phase in FSW else "ascent"]).read_text()}
    if args.phase == "ascent":
        body["booster_script"] = (FSW_DIR / FSW["booster_landing"]).read_text()
        if args.azimuth is not None:
            body["launch_azimuth_deg"] = args.azimuth
    if args.seed is not None:
        body["dispersion_seed"] = args.seed
    if args.payload:
        body["payload_mass_t"] = args.payload
    try:
        res = SpaceRaceClient(cfg, source="custom").test_stand_flight(body)
    except ApiError as e:
        print(f"stand error {e.status}: {e.body}")
        return
    st = _store(cfg)
    st.snapshot(f"hitl_{args.phase}", res)
    _p({k: v for k, v in res.items() if k not in ("telemetry", "booster_telemetry")})


def cmd_query(args, cfg):
    for r in _store(cfg).query(args.sql):
        print(dict(r))


def cmd_market(args, cfg):
    st = _store(cfg)
    m = st.latest_snapshot("market_macro") or SpaceRaceClient(cfg, source="custom").market_macro()
    _p(m)
    r = st.latest_snapshot("rfps")
    if r:
        for x in (r.get("rfps") or [])[:20]:
            print(x.get("id"), x.get("status"), x.get("title", x.get("name")), x.get("ceiling_payout",
                                                                                     x.get("payout")))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="groundseg", description="Durable Dudes Space Race Ground Segment")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("daemon", help="run ingestor + fast-loop control daemon")
    s.add_argument("--ingest-only", action="store_true", help="persist stream + market data, never dispatch")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_daemon)

    sub.add_parser("status", help="company + ingestor + alerts + plans").set_defaults(fn=cmd_status)

    s = sub.add_parser("transfer", help="porkchop / Lambert tof_hours planner")
    s.add_argument("src")
    s.add_argument("dst")
    s.add_argument("--tick", type=int)
    s.add_argument("--window", type=int, default=0, help="departure window to scan (ticks)")
    s.add_argument("--step", type=int, default=1)
    s.add_argument("--n-tof", type=int, default=120)
    s.add_argument("--refresh", action="store_true", help="refetch catalog")
    s.set_defaults(fn=cmd_transfer)

    s = sub.add_parser("azimuth", help="launch azimuth solver")
    s.add_argument("spaceport")
    s.add_argument("dest", nargs="?", default="leo_equatorial")
    s.add_argument("--inc", type=float)
    s.set_defaults(fn=cmd_azimuth)

    s = sub.add_parser("sim", help="local RK4 Monte Carlo of ascent + booster FSW ($0)")
    s.add_argument("--dest", default="leo_equatorial")
    s.add_argument("--spaceport")
    s.add_argument("--seeds", type=int, default=20)
    s.add_argument("--wind", type=float, default=8.0)
    s.add_argument("--payload", type=float, default=0.0)
    s.add_argument("--target-alt", type=float, default=400_000.0)
    s.add_argument("--blueprint", help="JSON blueprint file (defaults to Starter Lifter Mk-I)")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_sim)

    sub.add_parser("lint", help="check FSW against the VM grammar").set_defaults(fn=cmd_lint)

    s = sub.add_parser("bootstrap", help="plan: upload FSW, build+fuel lifter, bind, launch")
    s.add_argument("--label", default="DD-Lifter-1")
    s.add_argument("--dest", default=None, help="also queue a launch plan to this node")
    s.add_argument("--queue", action="store_true")
    s.set_defaults(fn=cmd_bootstrap)

    s = sub.add_parser("strategize", help="ask Claude for role-tagged proposals (stored, never sent)")
    s.add_argument("--show-brief", action="store_true", help="print what the model would see; no model call")
    s.set_defaults(fn=cmd_strategize)

    s = sub.add_parser("plans", help="list plans with role, dependency and receipt progress")
    s.add_argument("-n", type=int, default=20)
    s.set_defaults(fn=cmd_plans)

    for name, hlp in (("approve", "manager: move proposals to pending"), ("reject", "manager: reject plans")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("ids", type=int, nargs="+")
        s.set_defaults(fn=cmd_plan_set)
    s = sub.add_parser("plan-set", help="resolve a plan stuck waiting for receipts")
    s.add_argument("ids", type=int, nargs=1)
    s.add_argument("status", choices=["done", "failed"])
    s.set_defaults(fn=cmd_plan_set)

    s = sub.add_parser("queue-launch", help="queue a launch plan for the daemon")
    s.add_argument("assembly")
    s.add_argument("dest")
    s.add_argument("--allow-caution", action="store_true")
    s.add_argument("--max-dv", type=float)
    s.add_argument("--mode", choices=["hohmann", "lambert", "fast_burn", "low_energy"])
    s.set_defaults(fn=cmd_queue_launch)

    s = sub.add_parser("qualify", help="METERED HITL flight stand ($2,000)")
    s.add_argument("--phase", default="ascent", choices=["ascent", "booster_landing"])
    s.add_argument("--blueprint", default="bp_starter_lifter_mk1")
    s.add_argument("--azimuth", type=float)
    s.add_argument("--seed", type=int)
    s.add_argument("--payload", type=float)
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_qualify)

    s = sub.add_parser("query", help="SQL over the local DB")
    s.add_argument("sql")
    s.set_defaults(fn=cmd_query)

    sub.add_parser("market", help="latest macro market + RFPs").set_defaults(fn=cmd_market)

    args = ap.parse_args(argv)
    cfg = config.load()
    args.fn(args, cfg)


if __name__ == "__main__":
    main()

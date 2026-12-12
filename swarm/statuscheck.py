"""Lane 1 status snapshot for the team: one Markdown page from free reads and local logs.

    python -m swarm.statuscheck            # prints STATUS.md content
    python -m swarm.statuscheck --short    # 2-line summary for the group chat

Free endpoints only (whoami, leaderboard, p2p listings/contracts, rfps); never company state or telemetry.
"""
import json
import sqlite3
import subprocess
import sys
import time

from swarm.adapter import Sim
from swarm.state import RUNS, State

OUR_ID = "co-36982"
START_NEV = 4_159_271


def _assets(db=RUNS / "swarm.db"):
    if not db.exists():
        return []
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    row = con.execute("select data from packets where kind='telemetry_pulse' order by tick desc limit 1").fetchone()
    return (json.loads(row[0]).get("assemblies") or []) if row else []


def _recent(kind, n, db=RUNS / "swarm.db"):
    if not db.exists():
        return []
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    return [(t, json.loads(d)) for t, d in
            con.execute("select tick, data from packets where kind=? order by tick desc limit ?", (kind, n))]


def _think(n=3):
    f = RUNS / "think.log"
    if not f.exists():
        return []
    return [l.strip() for l in f.read_text(errors="ignore").splitlines() if l.startswith("[think] tick")][-n:]


def _swarm():
    """Agent-swarm stats from local logs: supervisor decisions by agent, think cycles, team proposals, merged PRs."""
    by = {}
    f = RUNS / "receipts.jsonl"
    for line in (f.read_text(errors="ignore").splitlines() if f.exists() else []):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        a = by.setdefault(r.get("agent", "?"), [0, 0])
        a[0 if r.get("allowed") else 1] += 1
    tl = (RUNS / "think.log").read_text(errors="ignore").splitlines() if (RUNS / "think.log").exists() else []
    cycles = [l for l in tl if l.startswith("[think] tick")]
    holds = sum(1 for l in cycles if ": hold " in l)
    needs = sum(1 for l in tl if "needs_team" in l)
    accepted = sum(1 for l in tl if l.startswith("[contracts] accept"))
    try:
        merged = len(subprocess.run(["gh", "pr", "list", "-R", "swarm-hackathon/governed-swarm", "--state", "merged",
                                     "--limit", "200", "--json", "number", "--jq", ".[].number"],
                                    capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout.split())
    except Exception:
        merged = None
    return {"by_agent": by, "cycles": len(cycles), "holds": holds, "needs_team": needs, "accepted": accepted,
            "merged_prs": merged}


def _prs():
    try:
        out = subprocess.run(["gh", "pr", "list", "-R", "swarm-hackathon/governed-swarm", "--state", "open",
                              "--json", "number,title,author", "--jq", '.[]|"#\\(.number) \\(.title) (\\(.author.login))"'],
                             capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout.strip()
        return out.splitlines()
    except Exception:
        return ["(gh unavailable)"]


def snapshot():
    api = Sim(State())
    who = api.whoami()
    rows = api.leaderboard().get("leaderboard") or []
    me = next((r for r in rows if (r.get("score") or {}).get("company_id") == OUR_ID), {})
    top = [(r["rank"], r["score"]["name"], r["score"]["net_economic_value"]) for r in rows[:3]]
    listings = [l for l in api._call("GET", "/v1/p2p/listings", retry=True).get("listings", [])
                if l.get("company_id") == OUR_ID or l.get("provider_id") == OUR_ID]
    contracts = api._call("GET", "/v1/p2p/contracts", retry=True).get("contracts", [])
    rfps = api._call("GET", "/v1/rfps", retry=True).get("rfps", [])
    open_rfps = [r for r in rfps if (r.get("bid_deadline_tick") or 0) > who["tick"]]
    return {"tick": who["tick"], "cash": who["cash_usd"], "nev": who["net_economic_value"],
            "off_earth": who.get("physical_off_earth_assets_value", 0.0), "rank": me.get("rank"), "teams": len(rows),
            "power_rev": who.get("beamed_power_revenue_usd", 0.0), "compute_rev": who.get("orbital_compute_revenue_usd", 0.0),
            "top": top, "listings": listings, "contracts": contracts, "open_rfps": open_rfps,
            "assets": _assets(), "events": _recent("event", 5), "receipts": _recent("action_receipt", 5),
            "think": _think(), "prs": _prs(), "swarm": _swarm()}


def markdown(s):
    t = time.strftime("%H:%M PT", time.localtime())
    L = ["# Durable Dudes status (%s, tick %d)" % (t, s["tick"]), "",
         "Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.", "",
         "| | |", "|---|---|",
         "| NEV | $%s (start $%s, %+.1f%%) |" % (f"{s['nev']:,.0f}", f"{START_NEV:,}", 100 * (s["nev"] / START_NEV - 1)),
         "| Rank | %s of %s |" % (s["rank"], s["teams"]),
         "| Cash | $%s |" % f"{s['cash']:,.0f}",
         "| Off-Earth assets | $%s |" % f"{s['off_earth']:,.0f}",
         "| Revenue (power / compute) | $%s / $%s |" % (f"{s['power_rev']:,.0f}", f"{s['compute_rev']:,.0f}"),
         "| Leaders | %s |" % "; ".join("%d %s $%.1fM" % (r, n, v / 1e6) for r, n, v in s["top"]), "",
         "## Assets in space"]
    L += ["- %s `%s` at %s: health %s, bus %s K%s" % (a.get("label"), a.get("assembly_id"), a.get("node_id"),
                                                    a.get("health"), a.get("bus_temp_k"), ", FAULT" if a.get("has_fault") else "")
          for a in s["assets"]] or ["- none"]
    L += ["", "## Our listings"] + (["- `%s` %s $%s" % (l.get("id") or l.get("listing_id"), l.get("service_kind"),
                                                         l.get("unit_price")) for l in s["listings"]] or ["- none"])
    L += ["", "## Contracts"] + (["- `%s` %s from %s, $%s: %s" % (c.get("id"), c.get("status"), c.get("proposer_id"),
                                                                  c.get("payment"), (c.get("terms") or {}).get("kind"))
                                  for c in s["contracts"]] or ["- none"])
    L += ["", "## Open RFPs"] + (["- `%s` %s, payout $%s, bids close tick %s" % (r.get("id"), r.get("kind"),
                                                                               r.get("payout"), r.get("bid_deadline_tick"))
                                  for r in s["open_rfps"]] or ["- none open"])
    w = s["swarm"]
    L += ["", "## Agent swarm", "",
          "- Think loop: %d cycles (%d hold), %d proposals sent to the team, %d contracts auto-accepted" %
          (w["cycles"], w["holds"], w["needs_team"], w["accepted"]),
          "- PRs merged: %s; open: %d" % (w["merged_prs"], len(s["prs"])),
          "", "| Agent | Allowed | Blocked |", "|---|---|---|"]
    L += ["| %s | %d | %d |" % (k, v[0], v[1]) for k, v in sorted(w["by_agent"].items())]
    L += ["", "## Think loop (last decisions)"] + (["- " + x[:300] for x in s["think"]] or ["- none"])
    L += ["", "## Latest sim receipts"] + ["- %d: %s" % (t, str(r.get("summary"))[:200]) for t, r in s["receipts"]]
    L += ["", "## Latest events"] + ["- %d [%s] %s" % (t, e.get("severity"), str(e.get("message"))[:200]) for t, e in s["events"]]
    L += ["", "## Open PRs"] + (["- " + p for p in s["prs"]] or ["- none"])
    return "\n".join(L) + "\n"


def _swarm_line(w):
    sup = ", ".join("%s %d/%d" % (k, v[0], v[1]) for k, v in sorted(w["by_agent"].items()))
    return ("Swarm: think %d cycles (%d hold), %d proposals to team, %d contracts auto-accepted; supervisor allow/block %s; "
            "PRs merged %s" % (w["cycles"], w["holds"], w["needs_team"], w["accepted"], sup or "none", w["merged_prs"]))


def short(s):
    return _swarm_line(s["swarm"]) + "\n" + ("[Lane 1 status, tick %d] NEV $%.2fM (rank %s/%s), cash $%.2fM, revenue $%s. Listings %d, contracts %d, open RFPs %d, "
            "assets in space %d. Latest think: %s"
            % (s["tick"], s["nev"] / 1e6, s["rank"], s["teams"], s["cash"] / 1e6, f"{s['power_rev'] + s['compute_rev']:,.0f}",
               len(s["listings"]), len(s["contracts"]), len(s["open_rfps"]), len(s["assets"]),
               (s["think"][-1].split(") ", 1)[-1][:160] if s["think"] else "none")))


if __name__ == "__main__":
    snap = snapshot()
    print(short(snap) if "--short" in sys.argv else markdown(snap))

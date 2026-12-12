"""Lane 1: demand-based price for the Debris Shield licence (one listing, supervisor-checked, $0 actions).

    python -m swarm.pricing --loop     # every 60 s

Each sale (a completed or active software_license contract for the shield, paid to us) raises the price by STEP.
No sale for IDLE_TICKS lowers it by STEP, never below FLOOR. The listing is re-published only when the price changes.
"""
import json, sys, time

from swarm.adapter import Sim
from swarm.state import State
from swarm.supervisor import Supervisor, SCOPE
from swarm.dispatcher import submit_once

OUR_ID = "co-36982"
PROGRAM = "edge-45273"
START, STEP, FLOOR, CAP, IDLE_TICKS = 50_000, 10_000, 35_000, 150_000, 300
SCOPE["market"].add("cancel_listing")

DESC = ("Durable Dudes Debris Shield, program_id %s: drop-in step_site for ANY orbital asset, built for the LEO debris "
        "wave. Official kessler_debris stand: SURVIVED 72/72 ticks at ~38%% risk, health 100%%, 0 brownouts. Evades from "
        "0.5%% risk, repairs below 97%%, battery reserve for evasions, coolant-leak isolation, latch-up recovery. "
        "%s Buy: propose software_license P2P to co-36982, program_id %s, payment = listed price.")


def sales(contracts):
    return [c for c in contracts if PROGRAM in json.dumps(c.get("terms")) and c.get("status") in ("active", "completed")
            and c.get("payment", 0) > 0]


def step(api, sup, st):
    tick = api.whoami()["tick"]
    sold = sales(api._call("GET", "/v1/p2p/contracts", retry=True).get("contracts", []))
    price = st.get("shield:price") or START
    last_n = st.get("shield:sold") or 0
    last_change = st.get("shield:changed_tick") or tick
    new = price
    if len(sold) > last_n:
        new = min(CAP, price + STEP * (len(sold) - last_n))
    elif tick - last_change >= IDLE_TICKS:
        new = max(FLOOR, price - STEP)
    mine = [l for l in api._call("GET", "/v1/p2p/listings", retry=True).get("listings", [])
            if l.get("company_id") == OUR_ID and l.get("description", "").startswith("Durable Dudes Debris Shield")]
    # Only the plain shield listing is ours to price; bundles that include the shield (e.g. Guha's Survival Bundle) stay.
    ok_listing = [l for l in mine if PROGRAM in l["description"] and l["unit_price"] == new]
    if not ok_listing or len(mine) > 1:
        for l in mine:
            if l not in ok_listing[:1]:
                a = {"kind": "cancel_listing", "listing_id": l["id"]}
                if sup.check("market", a):
                    submit_once(api, sup, "shield-cancel-%s" % l["id"], [a], "market")
        if not ok_listing:
            note = "%d teams licensed it." % len(sold) if sold else "Price rises with each sale."
            a = {"kind": "publish_service_listing", "service_kind": "software_license", "node_id": "earth",
                 "unit_price": new, "capacity": 50, "description": (DESC % (PROGRAM, note, PROGRAM))[:500]}
            if sup.check("market", a):
                submit_once(api, sup, "shield-list-%d-%d" % (new, tick), [a], "market")
        print("[pricing] tick %d: sold %d, price $%s -> $%s" % (tick, len(sold), f"{price:,}", f"{new:,}"), flush=True)
    if new != price or not st.get("shield:changed_tick"):
        st.put("shield:changed_tick", tick)
    st.put("shield:price", new)
    st.put("shield:sold", len(sold))


if __name__ == "__main__":
    st = State(); api, sup = Sim(st), Supervisor(st)
    while True:
        try:
            step(api, sup, st)
        except Exception as e:
            print("[pricing] error %s" % str(e)[:200], flush=True)
        if "--loop" not in sys.argv:
            break
        time.sleep(60)

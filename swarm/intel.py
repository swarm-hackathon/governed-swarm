"""Lane 1 market intel: buy and run SQL queries on Banjoberg Terminal (co-36927), the full match history.

    python -m swarm.intel buy N        # register our key hash, prepay N*$40 via P2P (supervised, scope "intel")
    python -m swarm.intel sql "SELECT ..."   # one query (uses one credit), prints rows as JSON lines
    python -m swarm.intel account

The secret lives only in .env as BANJO_SECRET (created on first buy; never printed or logged).
We never send them our plans (their "intel discount" asks for our strategy: no).
"""
import hashlib, json, secrets, sys, time, urllib.request

from swarm import econtable
from swarm.adapter import Sim
from swarm.state import State
from swarm.supervisor import Supervisor
from swarm.dispatcher import submit_once

BANJO = "https://banjo-lake.redpebble-74d184a2.westus3.azurecontainerapps.io"
BANJO_ID = "co-36927"
PRICE = 40.0


def _secret():
    s = econtable.env().get("BANJO_SECRET")
    if not s:
        s = secrets.token_hex(24)
        with open(econtable.ROOT / ".env", "a") as f:
            f.write("\nBANJO_SECRET=%s\n" % s)
    return s


def _http(method, path, body=None):
    req = urllib.request.Request(BANJO + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"X-API-Key": _secret(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def buy(n):
    st = State()
    api, sup = Sim(st), Supervisor(st)
    digest = hashlib.sha256(_secret().encode()).hexdigest()
    key = "intel-%d" % int(time.time())
    reg = {"kind": "send_comms", "recipient_id": BANJO_ID, "topic": "banjo-data-key", "body": digest}
    pay = {"kind": "propose_p2p_contract", "counterparty_id": BANJO_ID, "payment": n * PRICE, "duration_ticks": 50,
           "terms": {"kind": "software_license", "program_id": "banjoberg_data_pass"}}
    if sup.check("intel", reg):
        print(json.dumps(submit_once(api, sup, key + "-reg", [reg], "intel"))[:400])
    if sup.check("intel", pay, est_cost=n * PRICE):
        print(json.dumps(submit_once(api, sup, key + "-pay", [pay], "intel"))[:400])


def sql(q):
    return _http("POST", "/v1/query", {"sql": q})


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "account"
    if cmd == "buy":
        buy(int(sys.argv[2]))
    elif cmd == "sql":
        print(json.dumps(sql(sys.argv[2]))[:20000])
    else:
        print(json.dumps(_http("GET", "/v1/account")))

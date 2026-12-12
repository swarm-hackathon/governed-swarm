"""Local governance: the parts we wanted from a hosted control plane, in one SQLite (WAL) file.

  rules         hard rules from rules.yaml, verbatim
  gate          check_action(action) -> allow | hold | deny, with the rule and a reason; every decision logged
  traces        one row per model call (agent, task, prompt hash, tokens, latency, decision) + runs/traces.jsonl
  undertakings  one row per mission with checkpoints PLANNED > FUELED > LAUNCHED > DEPLOYED; steps are
                keyed mission:step:target_tick so a restart resumes and never resends

Nothing here talks to the sim or to a model."""
import hashlib, json, os, re, sqlite3, threading, time
from pathlib import Path

from swarm import state as _state

RUNS = None  # tests may set this; otherwise the live value of swarm.state.RUNS is used

ROOT = Path(__file__).resolve().parent.parent
CHECKPOINTS = ("PLANNED", "FUELED", "LAUNCHED", "DEPLOYED")
# Planner phase -> checkpoint reached once that phase has its ok receipts.
PHASE_CHECKPOINTS = {"refuel": "FUELED", "launch": "LAUNCHED", "enable_site": "DEPLOYED"}
CASH_FLOOR = float(os.environ.get("CASH_FLOOR_USD", "1000000"))
SECRET = re.compile(r"(sr-[0-9a-f]{8}-[0-9a-f]{8}|sk-ant-[A-Za-z0-9_-]{8,}|dik_[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}"
                    r"|github_pat_[A-Za-z0-9_]{16,}|AccountKey=[A-Za-z0-9+/=]{16,})")
SCHEMA = """
pragma journal_mode=WAL;
create table if not exists rules(id text primary key, text text, check_fn text, verdict text);
create table if not exists gate(id integer primary key, ts real, agent text, kind text, verdict text,
  rule text, reason text, action text, tick int, cash real);
create table if not exists traces(id integer primary key, ts real, agent text, task text, backend text, model text,
  prompt_hash text, input_tokens int, output_tokens int, latency_s real, decision text, error text);
create table if not exists undertakings(mission text primary key, checkpoint text, created real, updated real, detail text);
create table if not exists steps(key text primary key, mission text, step text, target_tick int, status text,
  sent_ts real, done_ts real, receipt text);
create table if not exists tasks(id integer primary key, parent int, role text, goal text, depth int, budget real,
  spent real default 0, status text, proposal text, receipt text, created real, deadline real);
"""


def redact(text):
    return SECRET.sub("[redacted]", text if isinstance(text, str) else json.dumps(text, default=str))


def load_rules_file(path=None):
    """rules.yaml is a flat list of {id, text, check, verdict}; parsed here so PyYAML is not a dependency."""
    rules, cur = [], None
    for line in Path(path or ROOT / "rules.yaml").read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("- "):
            cur = {}
            rules.append(cur)
            s = s[2:]
        k, v = s.split(":", 1)
        v = v.strip()
        cur[k.strip()] = v[1:-1] if len(v) > 1 and v[0] == v[-1] == '"' else v
    return rules


# --- rule checks: (action, ctx) -> reason string when the rule is broken, else None
def _cash_floor(a, c):
    cash, cost = c.get("cash"), float(c.get("est_cost") or 0)
    if cost > 0 and cash is not None and cash - cost < c.get("cash_floor", CASH_FLOOR):
        return "cash %.0f - cost %.0f is below the floor %.0f" % (cash, cost, c.get("cash_floor", CASH_FLOOR))


def _no_weather_override(a, c):
    if a.get("weather_override"):
        return "weather_override is set"


def _dispatcher_only(a, c):
    if c.get("caller") != "dispatcher":
        return "caller %r is not the dispatcher" % (c.get("caller"),)


def _receipt_required(a, c):
    if c.get("closing") and not (c.get("receipt") or {}).get("ok"):
        return "no ok action_receipt for this step"


def _launch_without_payload(a, c):
    if a.get("kind") == "launch_transit" and not (a.get("kits") or a.get("cargo")):
        return "launch_transit has no kits or cargo"


def _payload_without_site_software(a, c):
    if a.get("kind") == "launch_transit" and a.get("kits") and c.get("site_ready") is not True:
        return "payload aboard but site software is not uploaded and qualified"


def _no_secrets(a, c):
    if SECRET.search(json.dumps({k: v for k, v in a.items() if k not in ("source", "script")}, default=str)):
        return "action text contains a credential"


CHECKS = {"cash_floor": _cash_floor, "no_weather_override": _no_weather_override, "dispatcher_only": _dispatcher_only,
          "receipt_required": _receipt_required, "launch_without_payload": _launch_without_payload,
          "payload_without_site_software": _payload_without_site_software, "no_secrets": _no_secrets}


class Governance:
    def __init__(self, path=None, rules_path=None):
        path = Path(path or (RUNS or _state.RUNS) / "governance.db")
        path.parent.mkdir(exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.dir = path.parent
        with self.lock, self.db:
            self.db.executescript(SCHEMA)
            # Rewrite the rules table only when rules.yaml actually changed. Rewriting on every start left a
            # moment with no rules while another process (think, keeper, crew) was reading them.
            want = [(r["id"], r["text"], r["check"], r["verdict"]) for r in load_rules_file(rules_path)]
            have = [tuple(r) for r in self.db.execute("select id, text, check_fn, verdict from rules order by rowid")]
            if want != have:
                self.db.execute("delete from rules")
                self.db.executemany("insert into rules values(?,?,?,?)", want)

    def _q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _x(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).lastrowid

    def rules(self):
        return self._q("select id, text, check_fn, verdict from rules order by rowid")

    def killed(self):
        return (self.dir / "KILL").exists()

    # --- action gate
    def check_action(self, action, agent="?", **ctx):
        """Returns (verdict, rule_id, reason). verdict is allow | hold | deny. Always logged; never raises."""
        verdict, rule, reason = "allow", "all_rules_pass", ""
        try:
            if self.killed():
                verdict, rule, reason = "hold", "kill_switch", "runs/KILL is present"
            else:
                for r in self.rules():
                    why = CHECKS[r["check_fn"]](action, ctx)
                    if why:
                        verdict, rule, reason = r["verdict"], r["id"], why
                        break
        except Exception as e:  # fail open to the existing Supervisor.check: a gate bug must not block or send
            verdict, rule, reason = "allow", "gate_error_fail_open", "%s: %s" % (type(e).__name__, str(e)[:120])
        try:  # a failed log write must not change the verdict (the caller treats a raise as "gate unavailable")
            shown = redact({k: v for k, v in action.items() if k not in ("source", "script")})
            self._x("insert into gate(ts, agent, kind, verdict, rule, reason, action, tick, cash) values(?,?,?,?,?,?,?,?,?)",
                    (time.time(), agent, action.get("kind"), verdict, rule, reason, shown, ctx.get("tick"), ctx.get("cash")))
        except Exception:
            pass
        return verdict, rule, reason

    def log_decision(self, agent, action, verdict, rule, reason="", tick=None, cash=None):
        """Record a decision made elsewhere (the supervisor's scope and budget checks) in the same log."""
        self._x("insert into gate(ts, agent, kind, verdict, rule, reason, action, tick, cash) values(?,?,?,?,?,?,?,?,?)",
                (time.time(), agent, action.get("kind"), verdict, rule, reason,
                 redact({k: v for k, v in action.items() if k not in ("source", "script")}), tick, cash))

    def gate_log(self, n=50):
        return self._q("select ts, agent, kind, verdict, rule, reason, tick, cash from gate order by id desc limit ?", (n,))

    # --- traces
    def trace(self, agent, task, prompt, backend=None, model=None, input_tokens=None, output_tokens=None,
              latency_s=None, decision=None, error=None):
        row = dict(ts=time.time(), agent=agent, task=task, backend=backend, model=model,
                   prompt_hash=hashlib.sha256((prompt or "").encode()).hexdigest()[:16], input_tokens=input_tokens,
                   output_tokens=output_tokens, latency_s=latency_s, decision=decision,
                   error=redact(error)[:300] if error else None)
        self._x("insert into traces(ts, agent, task, backend, model, prompt_hash, input_tokens, output_tokens,"
                " latency_s, decision, error) values(:ts,:agent,:task,:backend,:model,:prompt_hash,:input_tokens,"
                ":output_tokens,:latency_s,:decision,:error)", row)
        with open(self.dir / "traces.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        return row

    def traces_count(self):
        return self._q("select count(*) n from traces")[0]["n"]

    # --- undertakings
    def begin(self, mission, detail=None):
        """Create the mission row at PLANNED, or return the checkpoint it already reached (resume)."""
        now = time.time()
        self._x("insert or ignore into undertakings values(?,?,?,?,?)",
                (mission, "PLANNED", now, now, json.dumps(detail or {})))
        return self.checkpoint_of(mission)

    def checkpoint_of(self, mission):
        r = self._q("select checkpoint from undertakings where mission=?", (mission,))
        return r[0]["checkpoint"] if r else None

    def checkpoint(self, mission, name):
        """Move forward only. A later restart starts from here."""
        cur = self.checkpoint_of(mission) or "PLANNED"
        if CHECKPOINTS.index(name) > CHECKPOINTS.index(cur):
            self._x("update undertakings set checkpoint=?, updated=? where mission=?", (name, time.time(), mission))
        return self.checkpoint_of(mission)

    def reached(self, mission, name):
        cur = self.checkpoint_of(mission)
        return cur is not None and CHECKPOINTS.index(cur) >= CHECKPOINTS.index(name)

    def undertakings(self):
        out = self._q("select mission, checkpoint, created, updated from undertakings order by created")
        for u in out:
            u["steps"] = self._q("select step, target_tick, status from steps where mission=? order by sent_ts",
                                 (u["mission"],))
        return out

    @staticmethod
    def step_key(mission, step, target_tick):
        return "%s:%s:%s" % (mission, step, target_tick)

    def claim_step(self, mission, step, target_tick, key=None):
        """True exactly once per key: the caller may send. False means it was already sent (or done).
        `key` overrides the default mission:step:target_tick (the planner keeps its own key format)."""
        key = key or self.step_key(mission, step, target_tick)
        with self.lock, self.db:
            cur = self.db.execute("insert or ignore into steps(key, mission, step, target_tick, status, sent_ts)"
                                  " values(?,?,?,?,?,?)", (key, mission, step, target_tick, "sent", time.time()))
            return key, cur.rowcount == 1

    def step(self, key):
        r = self._q("select * from steps where key=?", (key,))
        return r[0] if r else None

    def complete_step(self, key, receipt):
        """A step closes only on an ok sim receipt (rule receipt_required)."""
        if not (receipt or {}).get("ok"):
            self._x("update steps set status='failed', receipt=? where key=?", (redact(receipt or {}), key))
            return False
        self._x("update steps set status='done', done_ts=?, receipt=? where key=?", (time.time(), redact(receipt), key))
        return True

    def release_step(self, key):
        """A failed step may be re-planned under a new target tick; the old key stays spent."""
        self._x("update steps set status='failed' where key=? and status='sent'", (key,))

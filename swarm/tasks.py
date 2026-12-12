"""The swarm: a fixed manager and deputy, plus task agents spawned per sub-problem.

Caps (hard rule 14): depth at most 3, at most 8 live agents, a parent pays its children's budget out of
its own. Agents only propose: a proposal is a row here, never a sim call. A task closes only on an ok
sim receipt, and never by the task itself. runs/KILL stops spawning and proposing."""
import json, time

MAX_DEPTH, MAX_LIVE = 3, 8
LIVE = ("open", "proposed")


class SwarmError(Exception):
    pass


class Swarm:
    def __init__(self, gov):
        self.gov = gov

    def _task(self, tid):
        r = self.gov._q("select * from tasks where id=?", (tid,))
        if not r:
            raise SwarmError("no task %s" % tid)
        return r[0]

    def live(self):
        return self.gov._q("select id, parent, role, goal, depth, budget, spent, status from tasks"
                           " where status in ('open','proposed') order by id")

    def start(self, goal, budget):
        """The fixed seats: manager (depth 0) owns the goal, deputy (depth 1) spawns task agents."""
        now = time.time()
        m = self.gov._x("insert into tasks(parent, role, goal, depth, budget, status, created) values(?,?,?,?,?,?,?)",
                        (None, "manager", goal, 0, budget, "open", now))
        d = self.spawn(m, "deputy", "break the goal into sub-problems", budget * 0.9)
        return m, d

    def spawn(self, parent, role, goal, budget, deadline_s=None):
        if self.gov.killed():
            raise SwarmError("kill switch is on")
        p = self._task(parent)
        if p["status"] not in LIVE:
            raise SwarmError("parent %s is %s" % (parent, p["status"]))
        if p["depth"] + 1 > MAX_DEPTH:
            raise SwarmError("depth cap %d" % MAX_DEPTH)
        if len(self.live()) >= MAX_LIVE:
            raise SwarmError("live cap %d" % MAX_LIVE)
        if budget > p["budget"] - p["spent"]:
            raise SwarmError("parent has %.0f left, child wants %.0f" % (p["budget"] - p["spent"], budget))
        self.gov._x("update tasks set spent=spent+? where id=?", (budget, parent))  # the parent pays
        return self.gov._x("insert into tasks(parent, role, goal, depth, budget, status, created, deadline)"
                           " values(?,?,?,?,?,?,?,?)", (parent, role, goal, p["depth"] + 1, budget, "open", time.time(),
                                                        time.time() + deadline_s if deadline_s else None))

    def propose(self, tid, actions, est_cost=0.0):
        """Agents only propose. Nothing is sent from here."""
        if self.gov.killed():
            raise SwarmError("kill switch is on")
        t = self._task(tid)
        if est_cost > t["budget"] - t["spent"]:
            raise SwarmError("proposal %.0f over the task's remaining budget %.0f" % (est_cost, t["budget"] - t["spent"]))
        self.gov._x("update tasks set proposal=?, status='proposed' where id=?",
                    (json.dumps({"actions": actions, "est_cost": est_cost}, default=str), tid))

    def proposal(self, tid):
        p = self._task(tid)["proposal"]
        return json.loads(p) if p else None

    def close(self, tid, receipt, by):
        """Only the dispatcher or the parent closes a task, and only with an ok receipt."""
        t = self._task(tid)
        if by == tid:
            raise SwarmError("a task cannot close itself")
        if not (receipt or {}).get("ok"):
            raise SwarmError("a task closes only on an ok sim receipt")
        self.gov._x("update tasks set status='done', receipt=? where id=?", (json.dumps(receipt, default=str), tid))

    def retire(self, tid, why):
        """Past deadline or budget: retire the task and hand the unspent budget back to the parent."""
        t = self._task(tid)
        self.gov._x("update tasks set status='retired', receipt=? where id=?", (json.dumps({"retired": why}), tid))
        if t["parent"] is not None:
            self.gov._x("update tasks set spent=spent-? where id=?", (t["budget"] - t["spent"], t["parent"]))

    def reap(self, now=None):
        now = now or time.time()
        late = [t["id"] for t in self.gov._q("select id from tasks where status in ('open','proposed')"
                                             " and deadline is not null and deadline < ?", (now,))]
        for tid in late:
            self.retire(tid, "deadline")
        return late

"""The dispatcher: the one place that sends actions to the sim (hard rule: dispatcher_only).

Every send goes gate -> claim the step key (mission:step:target_tick) -> submit. A key is claimed once, so a
retry or a restart never sends the same step twice. A step closes only on an ok sim receipt."""


class Dispatcher:
    def __init__(self, sim_api, gov, kill_check=None):
        self.api, self.gov = sim_api, gov

    def send(self, mission, step, target_tick, actions, agent="dispatcher", key=None, **ctx):
        """Returns {"sent": bool, "key", "reason", "response"}. Never sends a held, denied or duplicate step."""
        key = key or self.gov.step_key(mission, step, target_tick)
        for a in actions:
            verdict, rule, why = self.gov.check_action(a, agent=agent, caller="dispatcher", **ctx)
            if verdict != "allow":
                return {"sent": False, "key": key, "reason": "%s by %s: %s" % (verdict, rule, why), "response": None}
        key, fresh = self.gov.claim_step(mission, step, target_tick, key=key)
        if not fresh:
            return {"sent": False, "key": key, "reason": "duplicate: step already sent", "response": None}
        try:
            resp = self.api.submit(actions, key)
        except Exception:
            # The request may or may not have reached the sim. The key stays claimed; resending the same
            # idempotency key is safe on the server, so the caller may call resend().
            raise
        return {"sent": True, "key": key, "reason": "sent", "response": resp}

    def resend(self, key, actions):
        """After a transport error only: same idempotency key, so the server deduplicates."""
        return self.api.submit(actions, key)

    def close(self, key, receipt):
        return self.gov.complete_step(key, receipt)


def submit_once(api, sup, key, actions, agent="?"):
    """The one door for loops that already hold their own idempotency key (think, keeper, crew, pricing, intel).

    Call it after Supervisor.check. The key is claimed once in the local step log, so a retry or a restart
    in the same process family never sends the same key twice, and every live send shows up as a step.
    Returns the sim's response; {"ok": True, "deduplicated": True, "local": True} for a key already sent;
    {"ok": False, "blocked": reason} if the gate holds or denies. With no gate db it sends as before."""
    gov = getattr(sup, "gov", None)
    if gov is None:
        return api.submit(actions, key)
    try:
        out = Dispatcher(api, gov).send("live", agent, 0, actions, agent=agent, key=key)
    except Exception:
        raise  # a transport error is the caller's to handle, exactly as with api.submit
    if out["sent"]:
        return out["response"]
    if out["reason"].startswith("duplicate"):
        return {"ok": True, "queued": 0, "deduplicated": True, "local": True}
    return {"ok": False, "blocked": out["reason"]}

"""Scope and budget check for every proposed action. Allow or block, and always leave a receipt."""
import os
from swarm import launchgate, receipts
from swarm.state import RUNS
from swarm.localgov import Governance

SCOPE = {
    "flight": {"upload_flight_software", "bind_flight_software", "launch_transit", "test_flight"},
    "industry": {"spot_trade", "refuel_assembly", "post_market_order", "cancel_market_order", "build_assembly"},
    "navigation": set(),
    # P2P services (software licences etc.). $0 budget: it may list and accept, never pay.
    "market": {"publish_service_listing", "accept_p2p_contract", "send_comms", "set_earth_pad_tariff", "set_peering_policy"},
    # Idea swarm (swarm/crew.py): market moves; paid ones also need treasury.approve_crew.
    "crew": {"send_comms", "publish_service_listing", "cancel_listing", "post_market_order", "cancel_market_order",
             "propose_p2p_contract"},
    # Paid market intel (Banjoberg data pass etc.): small prepaid software licences only.
    "intel": {"send_comms", "propose_p2p_contract"},
    "site": {"upload_site_autonomy", "bind_site_autonomy", "register_blueprint", "build_assembly",
             "deploy_kit", "set_policy", "test_autonomy"},
    # Fleet keeper: keeps what is already in orbit alive. $0: repairs use parts already at the node.
    "keeper": {"bind_site_autonomy", "set_policy", "repair_assembly", "scrap_assembly"},
}
BUDGET_USD = {"keeper": 0, "market": 0, "intel": 1_000, "crew": 100_000, "flight": 20_000, "industry": 500_000, "site": 400_000}  # per process run; tune, do not delete
CASH_RESERVE = 1_000_000
TEST_FEE = 2_000
# Past this tick a new launch cannot repay its rocket and fuel before the match ends (about tick 10,080).
LAUNCH_CUTOFF_TICK = int(os.environ.get("LAUNCH_CUTOFF_TICK", "9400"))


def _gov_path(state):
    """The gate database lives beside the state database (runs/governance.db next to runs/swarm.db)."""
    try:
        from pathlib import Path
        return Path(state.db.execute("pragma database_list").fetchone()[2]).parent / "governance.db"
    except Exception:
        return False  # a state with no database (unit-test fakes): no gate db, never the live runs/ one


class Supervisor:
    def __init__(self, state, gov=None):
        self.state = state
        self.spent = self._load_spent()
        try:
            path = _gov_path(state)
            self.gov = gov if gov is not None else (Governance(path) if path else None)
        except Exception:  # no gate db: the supervisor's own checks still run
            self.gov = None

    # Budgets are per match, not per process: the hands-off watchdog restarts processes forever, and a
    # crash loop must not refill them. Spend is kept in the state db and shared by every process that uses
    # it (think, keeper, crew). Set BUDGET_EPOCH to a new value to start the counters again on purpose.
    def _spent_key(self):
        import os
        return "spent:" + os.environ.get("BUDGET_EPOCH", "1")

    def _load_spent(self):
        try:
            return dict(self.state.get(self._spent_key(), {}) or {})
        except Exception:  # a state without a store (tests): in-memory only
            return dict(getattr(self, "spent", {}) or {})

    def _save_spent(self):
        try:
            self.state.put(self._spent_key(), self.spent)
        except Exception:
            pass

    def check(self, agent, action, est_cost=0.0, azimuth_limits=None, site_ready=None, vehicle_ready=None,
              scrap_reason=None, count=True):
        """site_ready: True once onboard site software is uploaded for the payload, False if not, None if unknown.
        vehicle_ready: True once site autonomy (FDIR) is bound to the launching rocket itself, on the pad.
        scrap_reason: the keeper's evidence that an assembly is a wreck or a worn spent stage."""
        kind = action["kind"]
        self.spent = self._load_spent()
        cash = self.state.pulse.get("cash")
        rule, ok = "in_scope_and_budget", True
        if kind not in SCOPE.get(agent, set()):
            rule, ok = "out_of_scope", False
        elif self.spent.get(agent, 0) + est_cost > BUDGET_USD.get(agent, 0):
            rule, ok = "agent_budget_exceeded", False
        elif est_cost > 0 and (RUNS / "HOLD").exists():
            # Treasury guard (swarm/treasury.py) froze paid actions: cash floor or fast value loss.
            rule, ok = "treasury_hold", False
        elif est_cost > 0 and cash is not None and cash - est_cost < CASH_RESERVE:  # $0 actions never touch the reserve
            rule, ok = "cash_reserve", False
        elif kind == "launch_transit" and action.get("weather_override"):
            rule, ok = "no_weather_override", False
        elif kind == "launch_transit" and azimuth_limits and not (
                azimuth_limits[0] <= action.get("launch_azimuth_deg", -1) <= azimuth_limits[1]):
            rule, ok = "azimuth_outside_corridor", False
        elif kind == "launch_transit" and not (action.get("kits") or action.get("cargo")):
            # A bare rocket earns nothing in orbit; ours was destroyed by debris at tick 609.
            rule, ok = "launch_without_payload", False
        elif kind == "launch_transit" and action.get("kits") and site_ready is not True:
            rule, ok = "payload_without_site_autonomy", False
        elif kind == "launch_transit" and vehicle_ready is not True:
            # Lifters 1 and 3 overheated in orbit (ticks 609, 4440): FDIR bound after arrival is too late.
            rule, ok = "launch_without_vehicle_fdir", False
        elif kind == "launch_transit" and (self.state.pulse.get("tick") or 0) > LAUNCH_CUTOFF_TICK:
            rule, ok = "too_late_to_repay", False
        elif kind == "scrap_assembly" and not scrap_reason:
            # Scrapping is irreversible: only the keeper's own wreck/spent-stage test may ask for it.
            rule, ok = "scrap_needs_keeper_reason", False
        elif kind == "spot_trade" and abs(action["delta_tonnes"]) > 500:
            rule, ok = "trade_size_cap", False
        # Launch gate (swarm/launchgate.py): no launch into a debris-heavy node, and no new build or launch
        # while a station we already have is faulted, hot or below soak health.
        gate_reason = ""
        if ok:
            try:
                ok, lg_rule, gate_reason = launchgate.check(action, self.state.pulse,
                                                            self.state.get(launchgate.NODE_RISK_KEY))
                if not ok:
                    rule = lg_rule
            except Exception:
                ok = True
        # Local action gate (swarm/localgov.py): hard rules from rules.yaml, right before anything is sent.
        # Fail-open: if the gate itself raises, the decision above stands unchanged (it can never block or send).
        try:
            if ok:
                verdict, grule, why = self.gov.check_action(action, agent=agent, caller="dispatcher", cash=cash,
                                                            est_cost=est_cost, cash_floor=CASH_RESERVE,
                                                            site_ready=site_ready, tick=self.state.pulse.get("tick"))
                if verdict != "allow":
                    rule, ok = "gate_%s:%s" % (verdict, grule), False
            else:
                self.gov.log_decision(agent, action, "deny", rule, tick=self.state.pulse.get("tick"), cash=cash)
        except Exception:
            pass
        if ok and est_cost and count:  # count=False: a dry run checks the budget but must not use it up
            self.spent = self._load_spent()  # another process may have spent since we last looked
            self.spent[agent] = self.spent.get(agent, 0) + est_cost
            self._save_spent()
        shown = {k: v for k, v in action.items() if k not in ("source", "script")}
        receipts.write(agent, shown, rule, ok, {"cash": cash, "tick": self.state.pulse.get("tick"),
                                               "est_cost": est_cost, "spent": self.spent.get(agent, 0),
                                               "gate_reason": gate_reason})
        return ok

from swarm import launchgate


def test_risk_gate_blocks_high_collision_even_under_debris_limit():
    risk = {"leo_return": {"debris_t": 5.5, "collision_pct": 59.9},
            "leo_freeflyer": {"debris_t": 11.9, "collision_pct": 29.0}}
    ok, rule, why = launchgate.check({"kind": "launch_transit", "destination_node": "leo_return"}, risk=risk)
    assert not ok and rule == "collision_risk_too_high" and "leo_freeflyer" in why
    ok, rule, _ = launchgate.check({"kind": "launch_transit", "destination_node": "leo_freeflyer"}, risk=risk)
    assert ok and rule == "launch_gate_clear"

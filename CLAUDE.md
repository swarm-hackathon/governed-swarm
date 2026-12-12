# Governed Swarm (hackathon, build window 10:30 to 3:00)

Goal: get as far as possible in the Durable Intelligence sim (launch, escape orbit, return, autonomous industry).

Architecture:
- swarm/planner.py: Claude, sets phase goals, re-plans on failure. Called between phases only.
- swarm/agents/: flight (deterministic control code, no LLM in the hot loop), navigation, industry.
- swarm/supervisor.py: checks each proposed action against the agent's scope and budget; allow or block.
- swarm/receipts.py: one JSON line per decision (agent, action, rule, allowed/blocked, state snapshot) to runs/.
- swarm/adapter.py: the only code that talks to the sim. swarm/state.py: shared state, written only by the adapter.

Rules: speed over polish. Small working increments. Never put an LLM call between a sensor read and a thrust command.
Plan doc: https://claude.ai/artifact/3nZ6WZH1w9QvqLhKUdgZJG

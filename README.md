# Governed Swarm: Ground Segment for Space Race

Python 3.9. Put `SPACERACE_URL` and `SPACERACE_API_TOKEN` in `.env` (never commit it).

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m swarm.main status      # free
    .venv/bin/python -m swarm.main sim         # free local ascent tuning
    .venv/bin/python -m swarm.main qualify     # official test flight, $2,000 game money
    .venv/bin/python -m swarm.main run         # dry run, submits nothing
    .venv/bin/python -m swarm.main run --live  # buy fuel, load, upload, launch; keeps streaming

Run only ONE live process per team. Receipts and stream packets are in `runs/`.
Do not poll `/v1/company/state`: it is metered ($2,500+ over quota).

## Governance without Durable (default)

The swarm runs at full quality with no Durable API. `LLM_BACKEND=anthropic` (default) calls Claude directly;
`LLM_BACKEND=durable` plus `DURABLE_API_URL/KEY/PROJECT` routes the same calls through the Durable proxy.
Locally, `swarm/supervisor.py` gates every action against the hard rules (listed in `swarm/governance.py`),
every allow/block and every Claude call is a receipt in `runs/receipts.jsonl`, and each mission phase is
checkpointed in `runs/swarm.db` only on the sim's own ok receipt, so a restart resumes and never double-sends.
`python -m swarm.governance` prints rules, gate decisions, traces and checkpoints; `/status` serves the same
under `governance`. Tests: `python -m pytest tests -q` (no network, no money).

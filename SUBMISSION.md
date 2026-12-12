Governed Swarm (Durable Dudes): an agent swarm that runs a space company in the Space Race sim. Plain code owns every write; models only advise. Governance runs locally, with no hosted control plane in the path.

Architecture
- Adapter and ingestor: the only code that talks to the sim. Every stream packet is stored keyed (stream_epoch, seq), with gap detection and backfill, because the server keeps only 16 ticks.
- Dispatcher: the one sender. Each step has the idempotency key mission:step:target_tick, is claimed once, and closes only when the sim's action_receipt is ok. HTTP 200 means queued.
- Local governance (SQLite, WAL), in swarm/localgov.py:
  - rules: the hard rules from rules.yaml, verbatim (cash floor, no weather override, dispatcher only, receipt required, no launch without payload, no payload without site software, no secrets in logs).
  - action gate: check_action returns allow, hold or deny with a reason, right before submit. Held and denied actions are logged and never sent. runs/KILL holds everything.
  - undertakings: one row per mission with checkpoints PLANNED, FUELED, LAUNCHED, DEPLOYED. A restart resumes from the last checkpoint and resends nothing.
  - traces: every model call (agent, task, prompt hash, tokens, latency, decision), also as JSON lines.
- Swarm: a fixed manager and deputy; task agents are spawned per sub-problem (depth 3, 8 live, the parent pays the budget). Agents only propose; tasks close on receipts.
- Models: LLM_BACKEND=anthropic by default (Claude Fable 5.2, called between phases only). azure (Claude on Foundry) is a config switch with no code change. A failed call retries with backoff, then the hand-written mission plan runs.
- Onboard software: Python-subset ascent GNC and site autonomy, qualified on local RK4 twins before the paid stands.
- Cloud: Azure Container Apps runs the ingest, a nav service, and /status, which shows NEV, the rules, the last 50 gate decisions, undertakings and trace counts.

What we learned live
- $24 of probes showed Earth won't sell rare materials, so we held instead of a $1.75M build.
- The one mission flown outside the rules (site software bound after arrival) lost a station; the rule "no payload without site software" now sits in the gate.

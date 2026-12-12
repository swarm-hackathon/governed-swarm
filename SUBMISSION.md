Governed Swarm (Durable Dudes): a five-lane agent swarm that runs a space company in the Space Race sim, where plain code owns every write and models only advise.

Architecture
- Adapter: the only code that talks to the sim. REST with ICD-safe retries and idempotency keys, plus a WebSocket ingestor that persists every packet keyed (stream_epoch, seq), with gap detection and HTTP backfill, because the server keeps only 16 ticks.
- Planner: deterministic mission phases (fuel, upload GNC, launch, deploy kit, bind site software). A phase is done only when its action_receipt arrives; HTTP 200 means queued.
- Supervisor (governor): every proposed action is checked against the agent's scope, its budget, a $1M cash floor, the azimuth corridor and a no-weather-override rule, then allowed or blocked.
- Receipts: one JSON line per decision (agent, action, rule, allowed/blocked, state snapshot). This is the audit trail the demo replays.
- Strategist: Claude Fable 5.2, called only between phases (on failure, and between missions with the economics table). Advice only; proposals still go through the supervisor. No model sits between a sensor read and a thrust command.
- Onboard software: Python-subset step() ascent GNC and step_site autonomy, qualified on local RK4 twins first. The twin matched the paid stand to 0.2 t of propellant.
- Cloud: Azure Container Apps runs the ingest and a read-only /status endpoint, with logs in Log Analytics. Secrets live in Container App secrets.

What the governor saved us
- Probes ($24) showed Earth won't sell rare materials, so the swarm held $3.84M instead of a $1.75M build that would have lowered NEV by about $300k.
- Our first orbit taught us that an off-Earth asset with no bound site program loses power and can't dodge debris. Site software is now bound on arrival.

Team lanes: 1 live ops (single writer), 2 flight and navigation, 3 payload and economics, 4 Fable strategist, 5 demo and cloud.

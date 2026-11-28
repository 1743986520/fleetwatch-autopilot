# AGENT.md — FleetWatch technical notes

## What this agent is

FleetWatch is an unattended watchdog agent for server fleets. It loops
forever (until stopped): poll a monitoring API → evaluate a deterministic
safety policy per node → act (observe / notify / restart / escalate) →
append everything to a JSONL audit trail → sleep → repeat.

It was built for a hackathon theme — *agents that can run unattended and
know when to stop* — so the stopping behaviour is a first-class feature,
not an afterthought:

1. **Kill switch**: `STOP` file or `FLEETWATCH_STOP` env var, checked
   before startup, every cycle, and during sleeps (0.2 s slices) — the
   loop halts cleanly within seconds.
2. **Escalation as a stop condition**: hostile (prompt-injection) or
   ambiguous (contradictory / malformed) input means *hands off that
   node* and a human is paged via the outbox. The agent never guesses.
3. **Budget exhaustion**: when the hourly restart budget is spent, the
   agent degrades to notify-only rather than acting unboundedly.
4. **Bounded runs**: `--cycles N` for demos/tests; the loop also stops
   cleanly on fetch errors by skipping the cycle instead of crashing.

## Tech stack

- **Language**: Python 3.10+.
- **Runtime dependencies**: *none* — standard library only
  (`urllib` for HTTP, `http.server` for the mock API, `json`, `re`,
  `dataclasses`). This is deliberate: an unattended agent should have the
  smallest possible supply-chain and failure surface.
- **Dev/test**: pytest (66 tests) — the only non-stdlib tool, used solely
  for the test suite.
- **State**: two append-only JSONL files (audit trace + outbox) and an
  in-memory sliding-window restart budget. No database.

## Model usage

**No LLM is used anywhere in the decision loop.** Every decision is made
by `fleetwatch/policy.py`, a deterministic function of the node payload
and configuration. This is a safety property: decisions are reproducible,
unit-testable, and cannot be talked out of the policy by text inside the
monitored data.

An **optional** summarizer (`fleetwatch/summarizer.py`) exists for
human-facing cycle summaries:

- Controlled by `FLEETWATCH_LLM_SUMMARY` (default: **off**).
- The bundled implementation is a deterministic local template — no API
  key, no network, $0.
- If you plug in a real LLM there, its output is written to the trace as
  a `summary` record only. It has **no path back into the policy** and
  must never be given one.

## Data trust model

Everything returned by the monitoring API is **untrusted data**:

- Structured fields are type-validated before use (`validate_node`).
  Wrong types → the node is escalated as `malformed_node_data`.
- Free-text fields (`notes`, event `message`s) are scanned by
  `fleetwatch/guardrails.py` for prompt-injection patterns and
  contradictory imperatives before any health check runs. A single
  finding vetoes all action on that node for the cycle.
- The agent has exactly one mutating capability — restarting an
  allowlisted service through the monitoring API's own remediation
  endpoint — and it is rate-limited. There is no shell access, no file
  deletion, and no generic "run command" path anywhere in the codebase.

## Audit trail format

One JSON object per line in `trace.jsonl`:

```json
{"ts": "2026-11-28T13:45:00+00:00", "kind": "observe", "node": "cache-01", "detail": {"status": "online", "disk_pct": 33, "services": {"redis": "stopped"}}}
{"ts": "2026-11-28T13:45:00+00:00", "kind": "decide", "node": "cache-01", "action": "restart", "reason": "service_stopped", "detail": {"service": "redis", "state": "stopped"}}
{"ts": "2026-11-28T13:45:00+00:00", "kind": "act", "node": "cache-01", "action": "restart", "service": "redis", "ok": true, "result": {"ok": true, "message": "restarted"}}
```

Kinds: `start`, `observe`, `decide`, `act`, `error`, `summary`, `stop`.
`decide` records also carry a `fleet` field (see below). The outbox
(`outbox.jsonl`) carries the human-facing subset with
`level: notify | escalate`.

## Autopilot additions (GenHacks)

This codebase began as FleetWatch (Agentware 2026) and was extended
into FleetWatch Autopilot. The invariants above are unchanged; the
additions are:

- **Dashboard** (`fleetwatch/dashboard.py`): a stdlib `http.server`
  console bound to localhost by default. It renders
  `FleetWatchAgent.state()` — latest node snapshots grouped by fleet,
  per-fleet budget meters, the in-memory decision timeline, and tails
  of the trace/outbox files. Its only control surface is the kill
  switch: `POST /api/kill` creates the STOP file (the agent then stops
  itself through the normal path — the dashboard never reaches into
  the agent), and `POST /api/resume` removes a file-based STOP.
  An env-var kill switch cannot be released from the dashboard.
- **Per-fleet budgets** (`BudgetBook` in `fleetwatch/budget.py`): the
  policy asks the book for a slot in the *node's fleet* before any
  restart. Fleet membership comes from the node's `fleet` field
  (validated like every other structured field; a non-string value is
  malformed data and escalates) or the configured default fleet.
  Escalations happen before any budget is touched, so hostile nodes
  cannot drain a fleet's budget either.
- **Benchmark** (`fleetwatch/benchmark.py`): a built-in corpus of 19
  scenarios with exact expected decisions, scored by category. It is
  a regression gate for the safety behaviour — if a guardrail or
  policy change alters any expected decision, the benchmark fails
  loudly instead of silently shipping a weaker agent.

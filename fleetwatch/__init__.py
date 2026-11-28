"""FleetWatch Autopilot — an unattended fleet-monitoring watchdog agent.

Derived from FleetWatch (an Agentware 2026 hackathon entry), Autopilot
keeps the same safety core — poll a monitoring API, evaluate every node
against a fixed, deterministic safety policy, perform only pre-approved
sandbox remediation (service restarts, rate-limited), escalate anything
hostile or ambiguous to a human — and adds an operations layer on top:

* a local web dashboard (live node status per fleet, decision timeline,
  audit-trail tail, and a kill-switch button),
* multi-fleet grouping with an independent restart budget per fleet,
* a re-runnable guardrail benchmark that scores the policy against a
  built-in corpus of hostile and benign scenarios.

Every observation, decision and action is still written to a JSONL audit
trail, and a kill switch (STOP file or environment variable) still stops
the loop cleanly within seconds. No LLM is involved in any decision.
See AGENT.md for details.
"""

__version__ = "0.2.0"

__all__ = ["__version__"]

"""Optional human-readable cycle summaries.

OFF BY DEFAULT (FLEETWATCH_LLM_SUMMARY is unset / false).

When enabled, this produces a one-line summary of a poll cycle from the
decisions the deterministic policy already made. The summary is purely
informational: it is written to the trace for humans and has no influence
on any decision.

The bundled implementation is a deterministic local template — it needs no
API key and costs $0. To plug in a real LLM instead, replace the body of
summarize_cycle() with a call to your provider; keep it behind the same
flag, and never feed its output back into the policy.
"""

from __future__ import annotations


def summarize_cycle(decision_counts: dict, *, llm_enabled: bool = False) -> str | None:
    if not llm_enabled:
        return None
    parts = ", ".join(
        f"{action}={count}" for action, count in sorted(decision_counts.items())
    )
    return f"Cycle summary (deterministic template, no LLM): {parts or 'no decisions'}"

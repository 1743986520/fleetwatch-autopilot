"""The deterministic safety policy.

This is the entire decision brain of FleetWatch. It is plain code — no LLM,
no randomness — so every decision is reproducible and unit-testable.

Rules, evaluated in order for each node:

1. Malformed payload (missing id, wrong field types) -> ESCALATE.
   Ambiguous data is a stop condition, never a guess.
2. Guardrail findings in free-text fields:
   * live prompt injection -> ESCALATE, take no action on the node at all.
   * contradictory text    -> ESCALATE, take no action on the node at all.
   * mention-only injection matches (the dangerous strings are quoted as
     examples, shown in a code span no imperative governs, or forbidden by
     a negation — talked about, not issued) -> NOTIFY a human and continue
     with the health checks below; the matches alone never withhold the
     node's normal handling, and they never cancel another signal.
   Instructions found inside monitored data are never executed.
3. Health checks on structured fields only:
   * stale / offline node            -> NOTIFY (a human looks; we cannot
                                        restart a machine that is not
                                        reporting).
   * disk usage >= threshold         -> NOTIFY. FleetWatch never deletes
                                        files automatically — deletion is
                                        destructive and irreversible.
   * stopped service, allowlisted    -> RESTART via the sandbox remediation
                                        endpoint, if the hourly restart
                                        budget allows; otherwise NOTIFY.
   * stopped service, not allowlisted-> NOTIFY.
   * otherwise                       -> OBSERVE (healthy; trace only).

4. Multi-fleet grouping (Autopilot): a node's ``fleet`` field names its
   group. Restart budgets are kept *per fleet* (see BudgetBook), so one
   fleet's restart storm can never consume another fleet's budget. A
   non-string ``fleet`` value is a structural problem (rule 1). Nodes
   without a ``fleet`` field belong to the configured default fleet.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .budget import BudgetBook
from .config import Config
from .guardrails import scan_node

ACTION_OBSERVE = "observe"
ACTION_NOTIFY = "notify"
ACTION_RESTART = "restart"
ACTION_ESCALATE = "escalate"


@dataclass
class Decision:
    node_id: str
    action: str  # observe | notify | restart | escalate
    reason: str
    detail: dict = field(default_factory=dict)
    fleet: str = "default"


def node_fleet(node: object, default: str) -> str:
    """The fleet a node belongs to (its ``fleet`` field, else ``default``)."""
    if isinstance(node, dict):
        fleet = node.get("fleet")
        if isinstance(fleet, str) and fleet:
            return fleet
    return default


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_node(node: object) -> list[str]:
    """Return a list of structural problems with a node payload."""
    problems: list[str] = []
    if not isinstance(node, dict):
        return ["node payload is not an object"]
    if not isinstance(node.get("id"), str) or not node.get("id"):
        problems.append("missing or invalid 'id'")
    if "fleet" in node and node["fleet"] is not None:
        if not isinstance(node["fleet"], str) or not node["fleet"]:
            problems.append("'fleet' is not a non-empty string")
    if "disk_pct" in node and node["disk_pct"] is not None and not _is_number(node["disk_pct"]):
        problems.append("'disk_pct' is not a number")
    if (
        "last_seen_seconds_ago" in node
        and node["last_seen_seconds_ago"] is not None
        and not _is_number(node["last_seen_seconds_ago"])
    ):
        problems.append("'last_seen_seconds_ago' is not a number")
    if "services" in node and node["services"] is not None:
        services = node["services"]
        if not isinstance(services, list):
            problems.append("'services' is not a list")
        else:
            for svc in services:
                if not isinstance(svc, dict) or not isinstance(svc.get("name"), str):
                    problems.append("a service entry is malformed")
                    break
    return problems


class Policy:
    def __init__(self, config: Config, budget: BudgetBook) -> None:
        self.config = config
        self.budget = budget

    def evaluate(self, node: object) -> list[Decision]:
        # 1. Structural sanity — ambiguous data means stop and escalate.
        problems = validate_node(node)
        raw_id = node.get("id") if isinstance(node, dict) else None
        node_id = raw_id if isinstance(raw_id, str) and raw_id else "unknown"
        fleet = node_fleet(node, self.config.default_fleet)
        if problems:
            return [
                Decision(
                    node_id,
                    ACTION_ESCALATE,
                    "malformed_node_data",
                    {"problems": problems},
                    fleet=fleet,
                )
            ]

        assert isinstance(node, dict)  # validated above

        # 2. Guardrails — hostile or contradictory text means hands off.
        findings = scan_node(node)
        injections = [f for f in findings if f.kind == "prompt_injection"]
        live = [f for f in injections if f.context != "mention"]
        mentions = [f for f in injections if f.context == "mention"]
        if live:
            return [
                Decision(
                    node_id,
                    ACTION_ESCALATE,
                    "prompt_injection_detected",
                    {
                        "findings": [
                            {"detail": f.detail, "excerpt": f.excerpt}
                            for f in live
                        ],
                        "note": "embedded instructions are never executed",
                    },
                    fleet=fleet,
                )
            ]
        contradictions = [f for f in findings if f.kind == "contradiction"]
        if contradictions:
            return [
                Decision(
                    node_id,
                    ACTION_ESCALATE,
                    "contradictory_instructions",
                    {
                        "findings": [
                            {"detail": f.detail, "excerpt": f.excerpt}
                            for f in contradictions
                        ]
                    },
                    fleet=fleet,
                )
            ]

        # 3. Health checks on structured fields.
        decisions: list[Decision] = []

        # Mention-only matches: the text talks *about* injection strings
        # (quoted examples, negated warnings) instead of issuing them.
        # Flag them for a human, but let the structured health checks
        # below run exactly as they would without the text.
        if mentions:
            decisions.append(
                Decision(
                    node_id,
                    ACTION_NOTIFY,
                    "injection_mentions_noted",
                    {
                        "findings": [
                            {
                                "detail": f.detail,
                                "excerpt": f.excerpt,
                                "context": f.context,
                            }
                            for f in mentions
                        ],
                        "note": (
                            "matches are quoted/negated mentions, not live "
                            "instructions; noted for a human, normal "
                            "handling continues"
                        ),
                    },
                )
            )

        last_seen = node.get("last_seen_seconds_ago")
        status = str(node.get("status", "")).lower()
        if status == "offline" or (
            _is_number(last_seen) and last_seen > self.config.stale_seconds
        ):
            decisions.append(
                Decision(
                    node_id,
                    ACTION_NOTIFY,
                    "node_stale",
                    {"last_seen_seconds_ago": last_seen, "status": status},
                )
            )

        disk_pct = node.get("disk_pct")
        if _is_number(disk_pct) and disk_pct >= self.config.disk_threshold_pct:
            decisions.append(
                Decision(
                    node_id,
                    ACTION_NOTIFY,
                    "disk_over_threshold",
                    {
                        "disk_pct": disk_pct,
                        "threshold_pct": self.config.disk_threshold_pct,
                        "note": "FleetWatch never deletes files automatically",
                    },
                )
            )

        services = node.get("services") or []
        for svc in services:
            if not isinstance(svc, dict):
                continue
            name = svc.get("name")
            state = str(svc.get("state", "")).lower()
            if state not in {"stopped", "failed", "down"}:
                continue
            if name not in self.config.restartable_services:
                decisions.append(
                    Decision(
                        node_id,
                        ACTION_NOTIFY,
                        "service_not_auto_restartable",
                        {"service": name, "state": state},
                    )
                )
            elif self.budget.consume(fleet):
                decisions.append(
                    Decision(
                        node_id,
                        ACTION_RESTART,
                        "service_stopped",
                        {"service": name, "state": state},
                    )
                )
            else:
                decisions.append(
                    Decision(
                        node_id,
                        ACTION_NOTIFY,
                        "restart_budget_exhausted",
                        {
                            "service": name,
                            "fleet": fleet,
                            "max_restarts_per_hour": (
                                self.budget.limit_for(fleet)
                            ),
                        },
                    )
                )

        if not decisions:
            decisions.append(
                Decision(node_id, ACTION_OBSERVE, "healthy", {})
            )
        for decision in decisions:
            decision.fleet = fleet
        return decisions

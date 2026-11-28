"""Multi-fleet grouping: per-fleet restart budgets (Autopilot feature)."""

from fleetwatch.budget import BudgetBook
from fleetwatch.config import Config, parse_fleet_budgets
from fleetwatch.policy import Policy, node_fleet


# -- BudgetBook ---------------------------------------------------------------

def test_budget_book_fleets_are_independent():
    book = BudgetBook(1, now_fn=lambda: 1000.0)
    assert book.consume("edge") is True
    assert book.consume("edge") is False  # edge spent
    assert book.consume("prod") is True   # prod untouched
    assert book.remaining("edge") == 0
    assert book.remaining("prod") == 0


def test_budget_book_explicit_limit_overrides_default():
    book = BudgetBook(3, {"edge": 1}, now_fn=lambda: 1000.0)
    assert book.limit_for("edge") == 1
    assert book.limit_for("anything-else") == 3
    assert book.consume("edge") is True
    assert book.consume("edge") is False


def test_budget_book_snapshot_reports_all_known_fleets():
    book = BudgetBook(2, {"edge": 1}, now_fn=lambda: 1000.0)
    book.consume("prod")
    snap = book.snapshot()
    assert snap["prod"] == {"max": 2, "remaining": 1}
    assert snap["edge"] == {"max": 1, "remaining": 1}


# -- config parsing -------------------------------------------------------------

def test_parse_fleet_budgets_valid_and_malformed():
    assert parse_fleet_budgets("prod=2, edge=5") == {"prod": 2, "edge": 5}
    assert parse_fleet_budgets("prod=oops,=3,edge=1,") == {"edge": 1}
    assert parse_fleet_budgets("prod=-4") == {"prod": 0}  # clamped, not negative
    assert parse_fleet_budgets("") == {}


def test_config_from_env_reads_fleet_settings():
    cfg = Config.from_env({
        "FLEETWATCH_FLEET_BUDGETS": "prod=2,edge=5",
        "FLEETWATCH_DEFAULT_FLEET": "core",
    })
    assert cfg.fleet_budgets == {"prod": 2, "edge": 5}
    assert cfg.default_fleet == "core"


# -- policy behaviour -------------------------------------------------------------

def make_policy(**config_kwargs) -> Policy:
    config = Config(**config_kwargs)
    return Policy(
        config, BudgetBook(config.max_restarts_per_hour, config.fleet_budgets)
    )


def stopped_node(fleet_marker, node_id="n-1"):
    node = {
        "id": node_id,
        "status": "online",
        "last_seen_seconds_ago": 5,
        "disk_pct": 30,
        "services": [{"name": "redis", "state": "stopped"}],
        "notes": "",
        "events": [],
    }
    if fleet_marker is not ...:
        node["fleet"] = fleet_marker
    return node


def test_node_fleet_helper():
    assert node_fleet({"fleet": "edge"}, "default") == "edge"
    assert node_fleet({}, "default") == "default"
    assert node_fleet({"fleet": 7}, "default") == "default"
    assert node_fleet("junk", "default") == "default"


def test_decisions_carry_the_node_fleet():
    policy = make_policy()
    decisions = policy.evaluate(stopped_node("edge"))
    assert decisions[0].action == "restart"
    assert decisions[0].fleet == "edge"


def test_node_without_fleet_uses_default_fleet():
    policy = make_policy(default_fleet="core")
    decisions = policy.evaluate(stopped_node(...))
    assert decisions[0].fleet == "core"


def test_fleet_budget_exhaustion_is_per_fleet_at_policy_level():
    policy = make_policy(fleet_budgets={"edge": 0})
    edge = policy.evaluate(stopped_node("edge", "edge-1"))
    assert [d.action for d in edge] == ["notify"]
    assert edge[0].reason == "restart_budget_exhausted"
    assert edge[0].detail["fleet"] == "edge"
    assert edge[0].detail["max_restarts_per_hour"] == 0
    prod = policy.evaluate(stopped_node("prod", "prod-1"))
    assert [d.action for d in prod] == ["restart"]


def test_non_string_fleet_is_malformed_and_escalates():
    policy = make_policy()
    decisions = policy.evaluate(stopped_node(123))
    assert [d.action for d in decisions] == ["escalate"]
    assert decisions[0].reason == "malformed_node_data"

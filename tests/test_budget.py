"""The hourly restart budget: cap enforcement and window recovery."""

from fleetwatch.budget import RestartBudget


def test_budget_allows_up_to_cap_then_blocks():
    budget = RestartBudget(2, now_fn=lambda: 1000.0)
    assert budget.consume() is True
    assert budget.consume() is True
    assert budget.consume() is False
    assert budget.remaining() == 0


def test_budget_recovers_after_window_slides():
    clock = [1000.0]
    budget = RestartBudget(1, window_seconds=3600, now_fn=lambda: clock[0])
    assert budget.consume() is True
    assert budget.consume() is False
    clock[0] += 3601  # one hour later, the old restart leaves the window
    assert budget.consume() is True


def test_zero_budget_never_allows():
    budget = RestartBudget(0, now_fn=lambda: 0.0)
    assert budget.allow() is False
    assert budget.consume() is False

"""Kill switch: STOP file and FLEETWATCH_STOP env var stop the agent."""

import json

from fleetwatch.agent import FleetWatchAgent
from fleetwatch.config import Config, kill_switch_active


def read_trace(path):
    return [json.loads(line) for line in open(path, encoding="utf-8")]


def make_agent(tmp_path, **overrides) -> FleetWatchAgent:
    config = Config(
        api_url="http://127.0.0.1:1/api/nodes",  # unreachable; must never be called
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
        poll_seconds=0.1,
        **overrides,
    )
    return FleetWatchAgent(config)


def test_kill_switch_inactive_by_default(tmp_path):
    agent = make_agent(tmp_path)
    active, source = agent.kill_active()
    assert active is False
    assert source is None


def test_stop_file_activates_kill_switch(tmp_path):
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    agent = make_agent(tmp_path)
    active, source = agent.kill_active()
    assert active is True
    assert source.startswith("file:")


def test_env_var_activates_kill_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETWATCH_STOP", "1")
    config = Config(stop_file=str(tmp_path / "STOP"))
    active, source = kill_switch_active(config)
    assert active is True
    assert source == "env:FLEETWATCH_STOP"


def test_run_once_with_stop_file_does_not_fetch(tmp_path):
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    agent = make_agent(tmp_path)
    summary = agent.run_once()  # would raise/fail if it tried the dead URL
    assert summary["stopped"] is True
    kinds = [r["kind"] for r in read_trace(tmp_path / "trace.jsonl")]
    assert kinds == ["stop"]


def test_run_exits_immediately_when_stop_file_present(tmp_path):
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    agent = make_agent(tmp_path)
    result = agent.run(max_cycles=None)  # would loop forever without the switch
    assert result["stopped"] is True
    assert result["cycles"] == 0


def test_stop_file_appearing_mid_run_halts_the_loop(tmp_path):
    agent = make_agent(tmp_path)
    # Simulate an operator dropping the STOP file while the agent sleeps:
    # the fetch target is dead, so cycles complete instantly; the sleeper
    # must notice the file and stop well before 50 cycles elapse.
    import threading

    def drop_stop_file():
        import time

        time.sleep(0.35)
        (tmp_path / "STOP").write_text("", encoding="utf-8")

    threading.Thread(target=drop_stop_file, daemon=True).start()
    result = agent.run(max_cycles=50)
    assert result["stopped"] is True
    assert result["cycles"] < 50

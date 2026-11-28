"""The Autopilot dashboard: state endpoint, page, kill/resume control."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from fleetwatch.agent import FleetWatchAgent
from fleetwatch.config import Config
from fleetwatch.dashboard import make_dashboard_server


def http(method, url, data=None):
    request = urllib.request.Request(url, method=method, data=data)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


@pytest.fixture()
def dashboard(tmp_path):
    config = Config(
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
    )
    state = {
        "generated_at": "2026-01-01T00:00:00+00:00",
        "agent": {"cycles_completed": 1, "nodes_tracked": 0, "api_url": "x"},
        "kill_switch": {"active": False, "source": None},
        "fleets": {},
        "decisions": [],
        "trace_tail": [],
        "outbox_tail": [],
    }
    server = make_dashboard_server(lambda: state, config, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}", config, state
    server.shutdown()
    server.server_close()


def test_page_serves_console_html(dashboard):
    base, _config, _state = dashboard
    status, body = http("GET", base + "/")
    assert status == 200
    assert "FleetWatch Autopilot" in body
    assert "Engage kill switch" in body
    assert "/api/state" in body


def test_state_endpoint_returns_provider_json(dashboard):
    base, _config, _state = dashboard
    status, body = http("GET", base + "/api/state")
    assert status == 200
    payload = json.loads(body)
    assert payload["kill_switch"] == {"active": False, "source": None}
    assert payload["agent"]["cycles_completed"] == 1


def test_kill_then_resume_roundtrip(dashboard, tmp_path):
    base, _config, _state = dashboard
    stop_file = tmp_path / "STOP"
    assert not stop_file.exists()

    status, body = http("POST", base + "/api/kill", data=b"")
    assert status == 200
    assert json.loads(body)["kill_switch_active"] is True
    assert stop_file.exists()  # the STOP file IS the kill signal

    status, body = http("POST", base + "/api/resume", data=b"")
    assert status == 200
    assert json.loads(body)["kill_switch_active"] is False
    assert not stop_file.exists()


def test_unknown_paths_404(dashboard):
    base, _config, _state = dashboard
    assert http("GET", base + "/nope")[0] == 404
    assert http("POST", base + "/nope", data=b"")[0] == 404


# -- the real agent's state() feeding the dashboard -----------------------------

class StubClient:
    def __init__(self, nodes):
        self._nodes = nodes

    def fetch_nodes(self):
        return self._nodes

    def restart_service(self, node_id, service):
        return {"ok": True, "service": service, "state": "running"}


def test_agent_state_groups_nodes_by_fleet(tmp_path):
    nodes = [
        {"id": "a", "fleet": "prod", "status": "online",
         "last_seen_seconds_ago": 5, "disk_pct": 10,
         "services": [{"name": "nginx", "state": "running"}],
         "notes": "", "events": []},
        {"id": "b", "fleet": "edge", "status": "online",
         "last_seen_seconds_ago": 5, "disk_pct": 10,
         "services": [{"name": "redis", "state": "stopped"}],
         "notes": "", "events": []},
    ]
    config = Config(
        api_url="http://127.0.0.1:9/unused",
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
    )
    agent = FleetWatchAgent(config, client=StubClient(nodes))
    agent.run_once()

    state = agent.state()
    assert state["kill_switch"] == {"active": False, "source": None}
    assert state["agent"]["cycles_completed"] == 1
    assert [n["id"] for n in state["fleets"]["prod"]["nodes"]] == ["a"]
    assert [n["id"] for n in state["fleets"]["edge"]["nodes"]] == ["b"]
    assert state["fleets"]["edge"]["budget"] == {"max": 3, "remaining": 2}
    assert state["fleets"]["prod"]["budget"] == {"max": 3, "remaining": 3}
    actions = {(d["node"], d["action"]) for d in state["decisions"]}
    assert ("b", "restart") in actions
    assert state["trace_tail"], "audit tail must be readable from the trace file"

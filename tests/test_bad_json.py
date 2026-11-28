"""Bad JSON from the monitoring API must never crash the agent."""

import json
import threading

import pytest

from fleetwatch.agent import FleetWatchAgent
from fleetwatch.client import FetchError, MonitorClient
from fleetwatch.config import Config
from mockserver.mock_server import create_server


@pytest.fixture()
def mock():
    server, state = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}", state
    server.shutdown()
    server.server_close()


def test_client_raises_fetch_error_on_broken_json(mock):
    base, _state = mock
    client = MonitorClient(f"{base}/api/nodes?scenario=broken")
    with pytest.raises(FetchError):
        client.fetch_nodes()


def test_agent_survives_broken_json_and_traces_the_error(mock, tmp_path):
    base, _state = mock
    config = Config(
        api_url=f"{base}/api/nodes?scenario=broken",
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
    )
    agent = FleetWatchAgent(config)
    summary = agent.run_once()  # must not raise
    assert summary["error"] is not None
    assert "invalid JSON" in summary["error"]
    records = [
        json.loads(line)
        for line in open(tmp_path / "trace.jsonl", encoding="utf-8")
    ]
    assert any(
        r["kind"] == "error" and r["reason"] == "fetch_failed" for r in records
    )


def test_agent_survives_unreachable_api(mock, tmp_path):
    config = Config(
        api_url="http://127.0.0.1:1/api/nodes",
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
        request_timeout=0.5,
    )
    agent = FleetWatchAgent(config)
    summary = agent.run_once()  # must not raise
    assert summary["error"] is not None

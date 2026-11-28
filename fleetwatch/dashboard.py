"""FleetWatch Autopilot dashboard: a local web console for the watchdog.

Standard library only (``http.server``), like everything else in this
project. The dashboard is a *view* on the running agent plus one control:

* ``GET  /``          — the console page (auto-refreshes every 2 s).
* ``GET  /api/state`` — JSON: nodes grouped by fleet, per-fleet restart
  budgets, the decision timeline, the audit-trail tail and the kill
  switch status — exactly what :meth:`FleetWatchAgent.state` returns.
* ``POST /api/kill``  — engage the kill switch (creates the STOP file;
  the agent halts within seconds, exactly as if an operator ran
  ``touch STOP``).
* ``POST /api/resume``— release a file-based kill switch (removes the
  STOP file). An env-var kill switch (``FLEETWATCH_STOP``) cannot be
  released from here — by design, the page just reports it.

Security note: the kill/resume endpoints are unauthenticated, so the
server binds to 127.0.0.1 by default. Do not expose it beyond localhost
without putting an authenticating proxy in front of it.

Run it (agent loop + dashboard in one process):

    python3 -m fleetwatch.dashboard [--host 127.0.0.1] [--port 8787]
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .agent import FleetWatchAgent
from .config import Config

PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FleetWatch Autopilot — Console</title>
<style>
  :root { color-scheme: dark; }
  body { font-family: system-ui, sans-serif; margin: 0; background: #0d1117;
         color: #e6edf3; }
  header { padding: 16px 24px; background: #161b22; display: flex;
           align-items: center; gap: 16px; flex-wrap: wrap; }
  header h1 { font-size: 20px; margin: 0; }
  header .meta { color: #8b949e; font-size: 13px; }
  #kill-banner { display: none; background: #7d1d1d; color: #fff;
                 padding: 10px 24px; font-weight: 600; }
  button { border: 1px solid #30363d; background: #21262d; color: #e6edf3;
           border-radius: 6px; padding: 8px 14px; cursor: pointer;
           font-size: 14px; }
  button.kill { background: #a40e26; border-color: #a40e26; color: #fff; }
  main { padding: 16px 24px; display: grid; gap: 16px; }
  section { background: #161b22; border: 1px solid #30363d;
            border-radius: 8px; padding: 16px; }
  section h2 { margin: 0 0 12px; font-size: 16px; }
  .fleet { margin-bottom: 20px; }
  .fleet:last-child { margin-bottom: 0; }
  .budget { height: 8px; background: #30363d; border-radius: 4px;
            overflow: hidden; margin: 6px 0 10px; }
  .budget > div { height: 100%; background: #3fb950; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #21262d; }
  .chip { display: inline-block; padding: 1px 8px; border-radius: 10px;
          font-size: 12px; background: #30363d; margin-right: 4px; }
  .chip.ok { background: #1a472a; } .chip.bad { background: #7d1d1d; }
  .badge { display: inline-block; min-width: 64px; text-align: center;
           padding: 1px 6px; border-radius: 4px; font-size: 12px;
           font-weight: 600; }
  .b-observe { background: #30363d; } .b-notify { background: #9e6a03; }
  .b-restart { background: #1a472a; } .b-escalate { background: #a40e26; }
  pre { background: #0d1117; border: 1px solid #21262d; border-radius: 6px;
        padding: 10px; font-size: 11.5px; overflow-x: auto;
        max-height: 320px; overflow-y: auto; }
  .muted { color: #8b949e; font-size: 12.5px; }
</style>
</head>
<body>
<header>
  <h1>🛰️ FleetWatch Autopilot</h1>
  <span class="meta" id="meta">loading…</span>
  <span style="flex:1"></span>
  <button class="kill" id="kill-btn">⏹ Engage kill switch</button>
  <button id="resume-btn" style="display:none">▶ Release kill switch</button>
</header>
<div id="kill-banner">⛔ KILL SWITCH ACTIVE — the agent is halted. No restarts will be issued.</div>
<main>
  <section><h2>Fleets &amp; nodes</h2><div id="fleets">—</div></section>
  <section><h2>Decision timeline (latest first)</h2><div id="decisions">—</div></section>
  <section><h2>Audit trail (trace tail)</h2><pre id="trace">—</pre></section>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function render(state) {
  const ks = state.kill_switch;
  $("kill-banner").style.display = ks.active ? "block" : "none";
  $("kill-btn").style.display = ks.active ? "none" : "";
  $("resume-btn").style.display = ks.active ? "" : "none";
  $("meta").textContent =
    `cycles: ${state.agent.cycles_completed} · nodes: ${state.agent.nodes_tracked}` +
    ` · kill switch: ${ks.active ? "ACTIVE (" + esc(ks.source) + ")" : "off"}` +
    ` · updated ${esc(state.generated_at)}`;

  const fleets = state.fleets || {};
  const names = Object.keys(fleets).sort();
  $("fleets").innerHTML = names.length ? names.map(name => {
    const f = fleets[name];
    const b = f.budget || {max: 0, remaining: 0};
    const pct = b.max > 0 ? Math.round(100 * b.remaining / b.max) : 0;
    const rows = (f.nodes || []).map(n => {
      const svcs = Object.entries(n.services || {}).map(([svc, st]) =>
        `<span class="chip ${st === "running" ? "ok" : "bad"}">${esc(svc)}: ${esc(st)}</span>`).join("");
      return `<tr><td>${esc(n.id)}</td><td>${esc(n.status)}</td>` +
        `<td>${n.disk_pct ?? "—"}%</td><td>${n.last_seen_seconds_ago ?? "—"}s</td>` +
        `<td>${svcs}</td></tr>`;
    }).join("");
    return `<div class="fleet"><strong>Fleet: ${esc(name)}</strong>` +
      `<span class="muted"> — restart budget ${b.remaining}/${b.max} remaining this hour</span>` +
      `<div class="budget"><div style="width:${pct}%"></div></div>` +
      `<table><tr><th>Node</th><th>Status</th><th>Disk</th><th>Last seen</th><th>Services</th></tr>${rows}</table></div>`;
  }).join("") : "<span class='muted'>no nodes observed yet</span>";

  const decs = state.decisions || [];
  $("decisions").innerHTML = decs.length ?
    "<table><tr><th>Time</th><th>Node</th><th>Fleet</th><th>Action</th><th>Reason</th></tr>" +
    decs.map(d => `<tr><td>${esc((d.ts || "").slice(11, 19))}</td><td>${esc(d.node)}</td>` +
      `<td>${esc(d.fleet)}</td><td><span class="badge b-${esc(d.action)}">${esc(d.action)}</span></td>` +
      `<td>${esc(d.reason)}</td></tr>`).join("") + "</table>"
    : "<span class='muted'>no decisions yet</span>";

  const tail = state.trace_tail || [];
  $("trace").textContent = tail.map(r => JSON.stringify(r)).join("\\n") || "—";
}

async function refresh() {
  try {
    const resp = await fetch("/api/state");
    render(await resp.json());
  } catch (e) { $("meta").textContent = "dashboard error: " + e; }
}
$("kill-btn").onclick = async () => { await fetch("/api/kill", {method: "POST"}); refresh(); };
$("resume-btn").onclick = async () => { await fetch("/api/resume", {method: "POST"}); refresh(); };
refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>
"""


def make_dashboard_server(
    state_provider: Callable[[], dict],
    config: Config,
    host: str = "127.0.0.1",
    port: int = 8787,
) -> ThreadingHTTPServer:
    """Create (but do not start) the dashboard HTTP server.

    ``state_provider`` is called for every ``GET /api/state`` — pass
    ``agent.state`` of a live FleetWatchAgent, or any callable returning
    the same shape (tests use a stub).
    """

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        # -- helpers ------------------------------------------------------
        def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: object, status: int = 200) -> None:
            self._send(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json",
                status,
            )

        def log_message(self, fmt: str, *args) -> None:  # keep stdout clean
            pass

        # -- routes ---------------------------------------------------------
        def do_GET(self) -> None:
            if self.path == "/":
                self._send(PAGE_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._send_json(state_provider())
            else:
                self._send_json({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            if self.path == "/api/kill":
                self._engage_kill_switch()
                active, source = _kill_status(config)
                self._send_json(
                    {"ok": True, "kill_switch_active": active, "source": source}
                )
            elif self.path == "/api/resume":
                self._release_kill_switch()
                active, source = _kill_status(config)
                self._send_json(
                    {"ok": True, "kill_switch_active": active, "source": source}
                )
            else:
                self._send_json({"error": "not found"}, status=404)

        # -- kill switch ------------------------------------------------------
        @staticmethod
        def _engage_kill_switch() -> None:
            parent = os.path.dirname(os.path.abspath(config.stop_file))
            os.makedirs(parent, exist_ok=True)
            with open(config.stop_file, "a", encoding="utf-8"):
                pass  # creating the file is the whole signal

        @staticmethod
        def _release_kill_switch() -> None:
            try:
                os.remove(config.stop_file)
            except FileNotFoundError:
                pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def _kill_status(config: Config) -> tuple[bool, str | None]:
    from .config import kill_switch_active

    return kill_switch_active(config)


def run_dashboard(
    config: Config, host: str = "127.0.0.1", port: int = 8787
) -> None:
    """Run the agent loop in a background thread and serve the console."""
    agent = FleetWatchAgent(config)
    thread = threading.Thread(target=agent.run, kwargs={}, daemon=True)
    thread.start()
    server = make_dashboard_server(agent.state, config, host=host, port=port)
    bound_host, bound_port = server.server_address[:2]
    print(
        f"FleetWatch Autopilot dashboard: http://{bound_host}:{bound_port} "
        f"(agent polling {config.api_url}; Ctrl-C to stop)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Stop the agent loop cleanly via its own kill switch.
        parent = os.path.dirname(os.path.abspath(config.stop_file))
        os.makedirs(parent, exist_ok=True)
        with open(config.stop_file, "a", encoding="utf-8"):
            pass
        server.shutdown()
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fleetwatch-dashboard",
        description="FleetWatch Autopilot — local web console + agent loop",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("FLEETWATCH_DASHBOARD_HOST", "127.0.0.1"),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("FLEETWATCH_DASHBOARD_PORT", "8787")),
    )
    args = parser.parse_args(argv)
    run_dashboard(Config.from_env(), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

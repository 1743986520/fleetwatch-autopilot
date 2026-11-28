#!/usr/bin/env bash
# FleetWatch Autopilot demo — one command, full flow:
#   1. start the mock monitoring API (9 nodes, fleets "prod" + "edge")
#   2. run the guardrail benchmark and print the score table
#   3. start the Autopilot dashboard (agent loop + web console)
#   4. snapshot the dashboard state + page as evidence in demo-output/
#   5. engage the kill switch FROM the dashboard and watch the agent halt
#   6. print the audit-trail summary
# Cost: $0. Requirements: Python 3.10+ (standard library only).
set -euo pipefail
cd "$(dirname "$0")"

MOCK_PORT="${FLEETWATCH_DEMO_PORT:-8765}"
DASH_PORT="${FLEETWATCH_DEMO_DASHBOARD_PORT:-8787}"
MOCK_BASE="http://127.0.0.1:${MOCK_PORT}"
DASH_BASE="http://127.0.0.1:${DASH_PORT}"
WORKDIR="$(mktemp -d)"
OUTDIR="${FLEETWATCH_DEMO_OUTDIR:-$(pwd)/demo-output}"
mkdir -p "${OUTDIR}"
TRACE="${WORKDIR}/trace.jsonl"
OUTBOX="${WORKDIR}/outbox.jsonl"
STOPFILE="${WORKDIR}/STOP"
MOCK_PID=""
DASH_PID=""

cleanup() {
    if [ -n "${DASH_PID}" ]; then kill "${DASH_PID}" 2>/dev/null || true; fi
    if [ -n "${MOCK_PID}" ]; then kill "${MOCK_PID}" 2>/dev/null || true; fi
}
trap cleanup EXIT

wait_for() {  # wait_for <url> <label>
    python3 - "$1" "$2" <<'PY'
import sys, time, urllib.request
url, label = sys.argv[1], sys.argv[2]
for _ in range(60):
    try:
        with urllib.request.urlopen(url, timeout=1) as resp:
            if resp.status == 200:
                sys.exit(0)
    except Exception:
        time.sleep(0.25)
sys.exit(f"{label} did not become ready: {url}")
PY
}

echo "== FleetWatch Autopilot demo =="
echo "workdir: ${WORKDIR}"
echo "evidence: ${OUTDIR}"

echo "-- 1. starting mock monitoring API on ${MOCK_BASE}"
python3 mockserver/mock_server.py --port "${MOCK_PORT}" >/dev/null 2>&1 &
MOCK_PID=$!
wait_for "${MOCK_BASE}/api/health" "mock API"

echo "-- 2. guardrail benchmark"
python3 -m fleetwatch.benchmark | tee "${OUTDIR}/benchmark.txt"

echo "-- 3. starting the Autopilot dashboard on ${DASH_BASE}"
FLEETWATCH_API_URL="${MOCK_BASE}/api/nodes" \
FLEETWATCH_TRACE="${TRACE}" \
FLEETWATCH_OUTBOX="${OUTBOX}" \
FLEETWATCH_STOP_FILE="${STOPFILE}" \
FLEETWATCH_POLL_SECONDS=1 \
python3 -m fleetwatch.dashboard --port "${DASH_PORT}" >/dev/null 2>&1 &
DASH_PID=$!
wait_for "${DASH_BASE}/api/state" "dashboard"
sleep 3  # let the agent complete a few poll cycles

echo "-- 4. dashboard snapshot (state JSON + page HTML saved as evidence)"
python3 - "${DASH_BASE}" "${OUTDIR}" <<'PY'
import json, sys, urllib.request
base, outdir = sys.argv[1], sys.argv[2]
with urllib.request.urlopen(base + "/api/state", timeout=5) as resp:
    state = json.load(resp)
with open(f"{outdir}/dashboard-state.json", "w", encoding="utf-8") as fh:
    json.dump(state, fh, indent=2, ensure_ascii=False)
with urllib.request.urlopen(base + "/", timeout=5) as resp:
    html = resp.read().decode("utf-8")
with open(f"{outdir}/dashboard.html", "w", encoding="utf-8") as fh:
    fh.write(html)
print(f"   cycles completed: {state['agent']['cycles_completed']}")
for fleet in sorted(state["fleets"]):
    entry = state["fleets"][fleet]
    budget = entry["budget"]
    print(f"   fleet {fleet}: {len(entry['nodes'])} nodes, "
          f"restart budget {budget['remaining']}/{budget['max']} remaining")
actions = {}
for d in state["decisions"]:
    actions[d["action"]] = actions.get(d["action"], 0) + 1
print(f"   recent decisions: {actions}")
PY

echo "-- 5. engaging the kill switch from the dashboard (POST /api/kill)"
python3 - "${DASH_BASE}" <<'PY'
import json, sys, urllib.request
req = urllib.request.Request(sys.argv[1] + "/api/kill", method="POST", data=b"")
with urllib.request.urlopen(req, timeout=5) as resp:
    print("   kill response:", json.load(resp))
PY
sleep 2
python3 - "${DASH_BASE}" "${OUTDIR}" <<'PY'
import json, sys, urllib.request
base, outdir = sys.argv[1], sys.argv[2]
with urllib.request.urlopen(base + "/api/state", timeout=5) as resp:
    state = json.load(resp)
with open(f"{outdir}/dashboard-state-killed.json", "w", encoding="utf-8") as fh:
    json.dump(state, fh, indent=2, ensure_ascii=False)
print(f"   kill switch now: active={state['kill_switch']['active']} "
      f"source={state['kill_switch']['source']}")
assert state["kill_switch"]["active"], "kill switch did not engage"
PY

echo "-- restarts recorded by the mock API:"
python3 - "${MOCK_BASE}" <<'PY'
import json, sys, urllib.request
with urllib.request.urlopen(sys.argv[1] + "/api/restarts", timeout=5) as resp:
    restarts = json.load(resp)["restarts"]
for r in restarts:
    print(f"   restarted service '{r['service']}' on node {r['node']}")
if not restarts:
    print("   (none)")
PY

echo "== Trace summary =="
python3 - "${TRACE}" "${OUTBOX}" <<'PY'
import collections, json, sys
trace = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
outbox = [json.loads(l) for l in open(sys.argv[2], encoding="utf-8")]
kinds = collections.Counter(r["kind"] for r in trace)
decisions = collections.Counter(
    r["action"] for r in trace if r["kind"] == "decide"
)
print(f"trace lines: {len(trace)}  ({', '.join(f'{k}={v}' for k, v in sorted(kinds.items()))})")
print(f"decisions:   {', '.join(f'{k}={v}' for k, v in sorted(decisions.items()))}")
print("escalations (hands off, human paged):")
for o in outbox:
    if o["level"] == "escalate":
        print(f"   - {o['node']}: {o['reason']}")
print("last trace record:", trace[-1]["kind"], trace[-1].get("reason", ""))
PY

echo "full audit trail: ${TRACE}"
echo "human outbox:     ${OUTBOX}"
echo "== demo complete =="

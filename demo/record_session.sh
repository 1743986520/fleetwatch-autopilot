#!/usr/bin/env bash
# The terminal session filmed for the GenHacks demo video: one full
# unattended FleetWatch Autopilot run (via demo.sh), followed by a compact
# view of the audit trail that the run left behind. Everything shown is
# real output from the run that just happened.
set -euo pipefail
cd "$(dirname "$0")/.."

echo '$ ./demo.sh'
OUT="$(./demo.sh)"
printf '%s\n' "${OUT}"
TRACE="$(printf '%s\n' "${OUT}" | sed -n 's/^full audit trail: //p')"

echo
echo '$ # the audit trail this run left behind (key records):'
python3 - "${TRACE}" <<'PY'
import json, sys

rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
print(f"  {len(rows)} records: start, observe, decide, act, stop")
seen = set()
for r in rows:
    if r["kind"] == "act" and r.get("action") == "restart":
        print(f"  act      {r['node']:<15} RESTART  service={r.get('service', '')} ok={r.get('ok')}")
    elif r["kind"] == "decide" and r.get("action") == "escalate":
        key = (r["node"], r["reason"])
        if key not in seen:
            seen.add(key)
            print(f"  decide   {r['node']:<15} ESCALATE {r['reason']}  -> human paged")
    elif r["kind"] == "stop":
        print(f"  stop     {r.get('reason', '')} — agent halted, hands off")
PY

echo
echo '$ # every decision above was made unattended — no human at the keyboard.'

"""Command-line entry point: python3 -m fleetwatch [--cycles N]

Configuration comes from the environment (see .env.example); --cycles and
--poll-seconds are convenience overrides for demos and tests.
"""

from __future__ import annotations

import argparse
import json
import sys

from .agent import FleetWatchAgent
from .config import Config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fleetwatch",
        description="FleetWatch — unattended fleet-monitoring watchdog agent",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=None,
        help="number of poll cycles to run (default: run until kill switch)",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=None,
        help="override FLEETWATCH_POLL_SECONDS",
    )
    args = parser.parse_args(argv)

    config = Config.from_env()
    if args.poll_seconds is not None:
        config.poll_seconds = args.poll_seconds

    agent = FleetWatchAgent(config)
    result = agent.run(max_cycles=args.cycles)
    print(json.dumps({"fleetwatch_run": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

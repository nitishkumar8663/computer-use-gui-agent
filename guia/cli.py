"""CLI: run a plan file against a browser.

Usage:
    python -m guia run plan.json [--out runs/<id>] [--url-base ...]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .browser import CdpBridgeBrowser
from .errors import GuiaError
from .runner import Runner


def cmd_run(args) -> int:
    plan_path = Path(args.plan)
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read plan {plan_path}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(plan, list):
        print("plan must be a JSON list of steps", file=sys.stderr)
        return 2
    run_dir = Path(args.out) if args.out else None
    try:
        with CdpBridgeBrowser() as browser:
            runner = Runner(browser, run_dir=run_dir,
                            run_id=args.run_id)
            result = runner.run(plan)
    except GuiaError as exc:
        print(f"browser error: {exc}", file=sys.stderr)
        return 1
    print(result.transcript())
    if run_dir:
        print(f"evidence: {run_dir}")
    return 0 if result.ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="guia", description="Computer-use GUI agent")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="run a plan JSON file")
    run_p.add_argument("plan", help="plan JSON file")
    run_p.add_argument("--out", default=None,
                       help="run directory for step log + screenshots")
    run_p.add_argument("--run-id", default="run")
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

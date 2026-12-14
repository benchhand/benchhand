# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``benchhand-provider`` command: ``benchhand-provider conformance [options] -- <provider command...>``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .conformance import (
    EXIT_INCOMPLETE,
    SuiteError,
    Timers,
    load_inputs,
    load_manifest,
    run_conformance,
)
from .conformance import session as timers


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="benchhand-provider")
    commands = parser.add_subparsers(dest="command", required=True)
    kit = commands.add_parser(
        "conformance",
        help="run the conformance kit against a provider command",
        description="Drive a provider over stdio as the host would, and check every reply against the contract. "
        "Each case passes, fails, is incomplete (a kit input or --manifest is missing) or doesn't apply. "
        "Exit 0 when every case passes or doesn't apply, 1 when one fails, 2 when one is incomplete or the kit "
        "can't run. Writes are watched in the project root and the TMPDIR each session gets; HOME is passed "
        "through unwatched.",
    )
    kit.add_argument(
        "--manifest", type=Path, help="the provider's benchhand-provider.toml, for manifest agreement"
    )
    kit.add_argument(
        "--inputs",
        type=Path,
        help='JSON: {"<kind>/<hook>": {"call": {}, "slow": {}, "outside": {}, "overlap": {}}}',
    )
    kit.add_argument("--only", help="comma-separated case names")
    kit.add_argument("--format", choices=("text", "json"), default="text")
    kit.add_argument(
        "--env", action="append", default=[], metavar="NAME", help="pass this variable to the provider"
    )
    kit.add_argument("--initialize-timeout", type=float, default=timers.INITIALIZE_SECONDS)
    kit.add_argument(
        "--hook-timeout", type=float, help="every hook's deadline (default: manifest, then section 8)"
    )
    kit.add_argument("--cancel-grace", type=float, default=timers.CANCEL_GRACE_SECONDS)
    kit.add_argument("--shutdown-timeout", type=float, default=timers.SHUTDOWN_SECONDS)
    kit.add_argument("--exit-timeout", type=float, default=timers.EXIT_SECONDS)
    kit.add_argument(
        "--probe-deadline", type=float, default=0.5, help="the deadline the timeout case gives a slow call"
    )
    kit.add_argument("provider", nargs=argparse.REMAINDER, help="-- <provider command...>")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    command = args.provider[1:] if args.provider[:1] == ["--"] else args.provider
    if not command:
        parser.error("give the provider command after --")
    try:
        manifest = load_manifest(args.manifest) if args.manifest else None
        timers = Timers(
            initialize=args.initialize_timeout,
            hook=args.hook_timeout,
            cancel_grace=args.cancel_grace,
            shutdown=args.shutdown_timeout,
            exit=args.exit_timeout,
            manifest_timeouts={k: float(v) for k, v in (manifest or {}).get("timeouts", {}).items()},
        )
        report = run_conformance(
            command,
            manifest=manifest,
            inputs=load_inputs(args.inputs) if args.inputs else None,
            timers=timers,
            probe_deadline=args.probe_deadline,
            pass_env=args.env,
            only=args.only.split(",") if args.only else None,
        )
    except (SuiteError, OSError, ValueError) as exc:
        print(f"conformance incomplete: {exc}", file=sys.stderr)
        return EXIT_INCOMPLETE
    print(report.to_json() if args.format == "json" else report.to_text())
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())

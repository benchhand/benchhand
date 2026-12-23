# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m release_eval agents <manifest>``: run the agent suite on a round's manifest; ``agents
--host-check``: check each host before the cut (spec 017 R12, FR-026)."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .agent_hosts import DEFAULT_HOSTS, PROFILES, HostProfile
from .agent_runner import AgentSetup, host_check, run_suite
from .agent_tasks import TaskError, load_tasks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    _add_agents(commands)
    return run_agents(parser.parse_args(argv))


def _add_agents(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    agents = commands.add_parser(
        "agents", help="run the agent suite on a round's manifest, or check the hosts"
    )
    agents.add_argument("manifest", nargs="?", type=Path, help="the round's manifest.json")
    agents.add_argument("--host-check", action="store_true", help="check each host headless, then exit")
    agents.add_argument("--hosts", default=",".join(DEFAULT_HOSTS), help="comma-separated: claude, codex, pi")
    agents.add_argument("--task", action="append", dest="tasks", help="run only this task id; repeatable")
    agents.add_argument("--runs", type=int, default=3, help="runs per task and host (FR-024: 3)")
    agents.add_argument("--benchhand", type=Path, help="the candidate's benchhand; default: the one on PATH")


def run_agents(arguments: argparse.Namespace) -> int:
    """The ``agents`` command: the host check, or the suite under ``<round>/agents/``. The manifest and the
    executable are resolved here, so a path relative to the caller's folder keeps working in each run's folder."""
    hosts = [name.strip() for name in arguments.hosts.split(",") if name.strip()]
    unknown = [name for name in hosts if name not in PROFILES]
    found = _benchhand(arguments)
    manifest = None if arguments.manifest is None else arguments.manifest.resolve()
    if unknown or found is None:
        problem = (
            f"unknown hosts {', '.join(unknown)}" if unknown else "no benchhand on PATH; pass --benchhand"
        )
        print(f"eval-agents: {problem}", file=sys.stderr)
        return 2
    profiles = [PROFILES[name] for name in hosts]
    if arguments.host_check:
        return _host_check(profiles, found)
    if manifest is None:
        print("eval-agents: name the round's manifest.json, or pass --host-check", file=sys.stderr)
        return 2
    return _run_suite(arguments, profiles, found, manifest)


def _benchhand(arguments: argparse.Namespace) -> Path | None:
    """The resolved benchhand the command names, else the one on PATH, else None."""
    found = arguments.benchhand or (Path(on_path) if (on_path := shutil.which("benchhand")) else None)
    return None if found is None else found.resolve()


def _host_check(profiles: list[HostProfile], benchhand: Path) -> int:
    scratch = Path(tempfile.mkdtemp(prefix="benchhand-host-check-"))
    try:
        setup = AgentSetup(benchhand, scratch, dict(os.environ))
        checks = [host_check(profile, scratch / profile.name, setup) for profile in profiles]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for check in checks:
        print(check.line())
    return 0 if all(check.benchhand_only and check.resume == "delivered" for check in checks) else 1


def _run_suite(
    arguments: argparse.Namespace, profiles: list[HostProfile], benchhand: Path, manifest: Path
) -> int:
    try:
        tasks = [task for task in load_tasks() if not arguments.tasks or task.id in arguments.tasks]
    except TaskError as error:
        print(f"eval-agents: {error}", file=sys.stderr)
        return 1
    setup = AgentSetup(benchhand, manifest.parent, dict(os.environ))
    verdicts = run_suite(manifest, tasks, profiles, setup, arguments.runs)
    return 0 if all(verdict.status == "pass" for verdict in verdicts) else 1

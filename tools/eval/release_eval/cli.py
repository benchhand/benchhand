# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m release_eval agents <manifest>``: run the agent suite on a round's manifest; ``agents
--host-check``: check each host before the cut (spec 017 R12, FR-026); ``round <tag>``: install a candidate and run
the fuzz targets and the agent suite on it; ``report <round-dir>``: write the round's report and finding drafts."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .agent_hosts import DEFAULT_HOSTS, PROFILES, HostProfile
from .agent_runner import AgentSetup, host_check, run_suite
from .agent_tasks import PORTING_BEAD, PORTING_TASKS, RETIRED_TASKS, TaskError, load_tasks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    _add_agents(commands)
    _add_round(commands)
    arguments = parser.parse_args(argv)
    if arguments.command == "smoke":
        from release_eval.smoke import run_smoke

        return run_smoke(arguments.dist.resolve())
    if arguments.command == "round":
        return run_round_command(arguments)
    if arguments.command == "report":
        return run_report_command(arguments)
    return run_agents(arguments)


def _add_round(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    round_ = commands.add_parser("round", help="install a candidate and run its round (steps 1 to 6 and 8)")
    round_.add_argument("tag", help="the candidate tag, rc/vX.Y.Z-rc.N")
    round_.add_argument("--harness", help="a later harness commit to run instead of the tag's own (R4)")
    smoke = commands.add_parser("smoke", help="run the eval_smoke selection on a folder of release wheels")
    smoke.add_argument("dist", type=Path, help="the folder of wheels, BENCHHAND_RC_DIST")
    report = commands.add_parser("report", help="write a round's report.md and findings.json (step 7)")
    report.add_argument("round_dir", type=Path, help="the round's folder under .git/agent-scratch/eval/")


def run_round_command(arguments: argparse.Namespace) -> int:
    """The ``round`` command: 0 when every step ran to its end, else 1. The report comes from ``report``."""
    from release_eval.round import run_round

    states = run_round(arguments.tag, arguments.harness)
    print(json.dumps(states, sort_keys=True))
    return 0 if all(state == "complete" for state in states.values()) else 1


def run_report_command(arguments: argparse.Namespace) -> int:
    """The ``report`` command: 0 when the verdict is clean, 1 when it isn't, 2 when the round can't be reported.
    Earlier rounds are the folders beside it."""
    from release_eval.findings import FindingsError
    from release_eval.report import ReportRefusedError, write_report
    from release_eval.round import earlier_rounds

    round_dir = arguments.round_dir.resolve()
    try:
        report = write_report(round_dir, earlier_rounds(round_dir.parent, round_dir.name))
    except (ReportRefusedError, FindingsError, FileNotFoundError) as error:
        print(f"eval-report: {error}", file=sys.stderr)
        return 2
    print(f"{report.manifest['round']}: {report.verdict.state}")
    return 0 if report.verdict.clean else 1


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


def candidate_problem(manifest: Path, benchhand: Path) -> str | None:
    """Why ``benchhand`` isn't the candidate executable the round's ``manifest`` names, or None when it is. The
    round names the one it installed, so a run on another one is refused before it writes anything a report could
    credit to the candidate (FR-004)."""
    try:
        named = json.loads(manifest.read_text(encoding="utf-8")).get("benchhand")
    except (OSError, ValueError, AttributeError) as error:
        return f"{manifest} can't be read: {error}"
    if not isinstance(named, str) or not named:
        return f"{manifest} names no candidate benchhand; run the agent suite through eval-round"
    if Path(named).resolve() != benchhand:
        return f"{benchhand} isn't the candidate's benchhand, {named}, that {manifest} names"
    return None


def unrunnable_tasks(requested: list[str], runnable: set[str]) -> list[str]:
    """One line per requested task id that has no task file: a required one with no v8 port yet names the bead that
    ports it, a retired id names its retirement reason, any other says it is unknown. A request naming one refuses as a whole, so no run is credited for the tasks that did run
    while the named one silently didn't (a task list that filters to nothing would otherwise read as a pass)."""
    lines = []
    for task_id in dict.fromkeys(requested):
        if task_id in runnable:
            continue
        if task_id in PORTING_TASKS:
            lines.append(
                f"task {task_id} is required but not covered (porting: {PORTING_BEAD}) and can't run: "
                f"{PORTING_TASKS[task_id]}"
            )
        elif task_id in RETIRED_TASKS:
            lines.append(f"task {task_id} is retired and can't run: {RETIRED_TASKS[task_id]}")
        else:
            lines.append(f"task {task_id} is unknown; the runnable tasks are {', '.join(sorted(runnable))}")
    return lines


def _run_suite(
    arguments: argparse.Namespace, profiles: list[HostProfile], benchhand: Path, manifest: Path
) -> int:
    """The suite on ``manifest``: 0 when every task passed, 1 when one didn't, 2 when it can't run, on another
    executable than the candidate's or into a folder that already holds runs: those runs never ran to their end."""
    problem = candidate_problem(manifest, benchhand)
    if problem is not None:
        print(f"eval-agents: {problem}", file=sys.stderr)
        return 2
    try:
        available = load_tasks()
    except TaskError as error:
        print(f"eval-agents: {error}", file=sys.stderr)
        return 2
    refused = unrunnable_tasks(arguments.tasks or [], {task.id for task in available})
    if refused:
        print("eval-agents: " + "; ".join(refused), file=sys.stderr)
        return 2
    tasks = [task for task in available if not arguments.tasks or task.id in arguments.tasks]
    setup = AgentSetup(benchhand, manifest.parent, dict(os.environ))
    try:
        verdicts = run_suite(manifest, tasks, profiles, setup, arguments.runs)
    except FileExistsError as error:
        print(f"eval-agents: {error}", file=sys.stderr)
        return 2
    return 0 if all(verdict.status == "pass" for verdict in verdicts) else 1

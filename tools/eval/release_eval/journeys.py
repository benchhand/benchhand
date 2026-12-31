# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user journeys of ``journeys/`` (spec 017, US3; bead bhn-y884v): each journey's ``journey.md`` in the
pi-user-journeys format, and the ``steps.yaml`` beside it, joined by step id, which the scripted runner makes as MCP
calls (``release_eval.journey_run``).

``lint`` runs the format's own structural lint (``journeys/journeys.py``, copied in by journey-init), then keeps the
two files in step. Each ``steps.yaml`` must meet ``journeys/steps.schema.json`` and name its journey's id. Its step
ids must be the ``journey.md`` step ids, each once and in the same order. Its project must be a folder of
``tests/fixtures/``, each tool a registered tool id, and its ``after`` another journey, with no cycle. Both files are
static, so CI may run the lint; it never runs a journey.

``python -m release_eval.journeys lint`` exits 1 on any problem. ``python -m release_eval.journeys run <id>
[--mode scripted|agent]`` runs one journey as pytest under the ``journey`` marker, with no pytest argument passed on
and none of the user's pytest environment left in; ``--mode agent --host <host>`` runs it through an agent host
(``release_eval.journey_agent``). Either exits 0 only when the run wrote a new manifest of its mode that says
``pass``."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from release_eval.agent_hosts import PROFILES
from release_eval.agent_tasks import named_tools, registered_tool_ids

REPO_ROOT = Path(__file__).resolve().parents[3]
JOURNEYS_DIR = REPO_ROOT / "journeys"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
STEPS_FILE = "steps.yaml"
JOURNEY_FILE = "journey.md"
SCHEMA_FILE = "steps.schema.json"
HELPER_FILE = "journeys.py"
JOURNEY_ID = re.compile(r"^J[0-9]+$")
DO_PREFIX = "- **Do:**"
RUNS_DIR = REPO_ROOT / ".benchhand" / "journeys"
"""Where each run keeps its project copy, relay log and manifest: ``<id>/<run>/``, which git ignores."""
MODES = ("scripted", "agent")
PYTEST_TARGET = "tests/test_journeys.py"
SELECTED = "BENCHHAND_JOURNEY"


class JourneyError(ValueError):
    """A journey whose files don't read or don't agree."""


@dataclass(frozen=True)
class Journey:
    """One journey: its folder, the front matter and step ids of its ``journey.md``, and its ``steps.yaml``."""

    id: str
    folder: Path
    version: str
    step_ids: tuple[str, ...]
    steps: Mapping[str, Any]
    digests: Mapping[str, str] = field(default_factory=dict)
    """The sha256 of each file's bytes as ``load_journey`` read them, which the run's manifest names."""
    do: Mapping[str, str] = field(default_factory=dict)
    """Each step's Do line of ``journey.md``, by step id, which an agent run builds its task from."""


@cache
def format_helper(journeys_dir: Path = JOURNEYS_DIR) -> ModuleType:
    """The format's own helper, ``journeys/journeys.py``, which journey-init copies in and the repository keeps
    byte for byte: its lint, its front matter parser and its step heading."""
    spec = importlib.util.spec_from_file_location("pi_user_journeys_helper", journeys_dir / HELPER_FILE)
    if spec is None or spec.loader is None:
        raise JourneyError(f"{journeys_dir / HELPER_FILE} doesn't load")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _validator(journeys_dir: Path) -> Draft202012Validator:
    return Draft202012Validator(json.loads((journeys_dir / SCHEMA_FILE).read_text(encoding="utf-8")))


def journey_folders(journeys_dir: Path = JOURNEYS_DIR) -> list[Path]:
    """Each journey folder: a directory that holds a ``journey.md`` or a ``steps.yaml``, so a folder with one of
    the two files is found, and refused by ``load_journey``, not skipped."""
    return sorted(
        {
            path.parent
            for name in (JOURNEY_FILE, STEPS_FILE)
            for path in journeys_dir.glob(f"*/{name}")
            if path.is_file()
        }
    )


def _do_lines(text: str, helper: ModuleType) -> dict[str, str]:
    """Each step's Do line of a ``journey.md``'s text, its continuation lines joined to it by single spaces. A step
    with none, or an empty one, is left out."""
    found: dict[str, list[str]] = {}
    step: str | None = None
    taking = False
    for line in text.splitlines():
        if match := helper.STEP_HEADING.match(line):
            step, taking = match[1], False
        elif step is not None and line.startswith(DO_PREFIX):
            found[step], taking = [line.removeprefix(DO_PREFIX).strip()], True
        elif step is not None and taking and line.startswith("  ") and line.strip():
            found[step].append(line.strip())
        else:
            taking = False
    return {name: " ".join(part for part in parts if part) for name, parts in found.items() if any(parts)}


def _intent(text: str, helper: ModuleType) -> tuple[str, str, tuple[str, ...], dict[str, str]]:
    """The id, version, step ids, in order, and Do lines of a ``journey.md``'s text."""
    front = helper.parse_frontmatter(text) or {}
    ids = tuple(match[1] for line in text.splitlines() if (match := helper.STEP_HEADING.match(line)))
    return str(front.get("id", "")), str(front.get("version", "")), ids, _do_lines(text, helper)


def load_journey(folder: Path, journeys_dir: Path = JOURNEYS_DIR) -> Journey:
    """The journey in ``folder``, refused when its ``steps.yaml`` is missing, doesn't read or breaks the schema."""
    helper = format_helper(journeys_dir)
    for name in (JOURNEY_FILE, STEPS_FILE):
        if not (folder / name).is_file():
            other = STEPS_FILE if name == JOURNEY_FILE else JOURNEY_FILE
            raise JourneyError(f"{folder.name}: no {name} beside {other}")
    try:
        raw = {name: (folder / name).read_bytes() for name in (JOURNEY_FILE, STEPS_FILE)}
        journey_id, version, step_ids, do = _intent(raw[JOURNEY_FILE].decode("utf-8"), helper)
        steps = yaml.safe_load(raw[STEPS_FILE].decode("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise JourneyError(f"{folder.name}/{STEPS_FILE} doesn't read: {error}") from error
    problems = sorted(
        _validator(journeys_dir).iter_errors(steps), key=lambda error: list(error.absolute_path)
    )
    if problems:
        where = "/".join(str(part) for part in problems[0].absolute_path) or "the file"
        raise JourneyError(f"{folder.name}/{STEPS_FILE}: {where} breaks the schema: {problems[0].message}")
    digests = {name: hashlib.sha256(content).hexdigest() for name, content in raw.items()}
    return Journey(journey_id, folder, version, step_ids, steps, digests, do)


def _calls(journey: Journey) -> list[Mapping[str, Any]]:
    return [call for step in journey.steps["steps"] for call in step["calls"]]


def _do_problems(journey: Journey) -> list[str]:
    """Each step needs a Do line, since an agent run is asked what it says, and no Do line may name a tool, since
    the agent suite's prompts never do: a run measures the server's guidance."""
    name = f"{journey.folder.name}/{JOURNEY_FILE}"
    problems = [f"{name}: step {step} has no Do line" for step in journey.step_ids if step not in journey.do]
    tools = registered_tool_ids()
    for step, text in journey.do.items():
        problems += [
            f"{name}: the Do line of {step} names the tool {tool}" for tool in named_tools(text, tools)
        ]
    return problems


def sync_problems(journey: Journey, fixtures_dir: Path = FIXTURES_DIR) -> list[str]:
    """Where ``journey``'s two files disagree, or its ``steps.yaml`` names what doesn't exist."""
    name = f"{journey.folder.name}/{STEPS_FILE}"
    problems = []
    if journey.steps["journey"] != journey.id:
        problems.append(f"{name}: names journey {journey.steps['journey']}, {JOURNEY_FILE} is {journey.id}")
    scripted = [step["id"] for step in journey.steps["steps"]]
    if len(set(scripted)) != len(scripted):
        problems.append(f"{name}: a step id appears twice: {scripted}")
    for missing in [step for step in journey.step_ids if step not in scripted]:
        problems.append(f"{name}: no calls for {JOURNEY_FILE} step {missing}")
    for extra in [step for step in scripted if step not in journey.step_ids]:
        problems.append(f"{name}: step {extra} isn't a step of {JOURNEY_FILE}")
    if not problems and tuple(scripted) != journey.step_ids:
        problems.append(f"{name}: the steps are in another order than {JOURNEY_FILE}'s: {scripted}")
    problems += _do_problems(journey)
    if not (fixtures_dir / journey.steps["project"]).is_dir():
        problems.append(f"{name}: project {journey.steps['project']} is no folder of tests/fixtures/")
    registered = set(registered_tool_ids())
    for tool in sorted({call["tool"] for call in _calls(journey)} - registered):
        problems.append(f"{name}: {tool} is no registered tool")
    return problems


def journey_chain(journey: Journey, journeys: Mapping[str, Journey]) -> list[Journey]:
    """``journey`` with its ``after`` journeys before it, the first to run first."""
    chain = [journey]
    while (after := chain[0].steps.get("after")) is not None:
        if after not in journeys or any(after == each.id for each in chain):
            raise JourneyError(f"{journey.id}: after names no journey, or comes back to {after}")
        chain.insert(0, journeys[after])
    return chain


def _after_problems(journeys: Mapping[str, Journey]) -> list[str]:
    """An ``after`` that names no journey, or a chain of them that comes back to where it started."""
    problems = []
    for journey in journeys.values():
        seen = [journey.id]
        after = journey.steps.get("after")
        while after is not None:
            if after not in journeys:
                problems.append(f"{journey.folder.name}/{STEPS_FILE}: after names no journey: {after}")
                break
            if after in seen:
                problems.append(f"{journey.folder.name}/{STEPS_FILE}: after comes back to {after}: {seen}")
                break
            seen.append(after)
            after = journeys[after].steps.get("after")
    return problems


def load_all(journeys_dir: Path = JOURNEYS_DIR) -> tuple[dict[str, Journey], list[str]]:
    """Every journey that loads, by id, and a problem for each one that doesn't."""
    journeys: dict[str, Journey] = {}
    problems = []
    for folder in journey_folders(journeys_dir):
        try:
            journey = load_journey(folder, journeys_dir)
        except JourneyError as error:
            problems.append(str(error))
            continue
        journeys[journey.id] = journey
    return journeys, problems


def lint(journeys_dir: Path = JOURNEYS_DIR, fixtures_dir: Path = FIXTURES_DIR) -> list[str]:
    """Every problem of the journeys directory: the format's structural lint's, then each journey's sync
    problems. An empty list is clean; a directory with no journey is a problem, so a lint over nothing never
    passes."""
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            status = format_helper(journeys_dir).cmd_lint(journeys_dir)
    except (OSError, ValueError) as error:
        return [f"the format lint refused {journeys_dir.name}/: {error}"]
    problems = [
        line.removeprefix("ERROR ") for line in output.getvalue().splitlines() if line.startswith("ERROR ")
    ]
    if status != 0 and not problems:
        problems.append(f"the format lint exited {status}")
    journeys, load_problems = load_all(journeys_dir)
    problems += load_problems
    if not journeys and not load_problems:
        problems.append(f"{journeys_dir.name}/ holds no journey")
    for journey in journeys.values():
        problems += sync_problems(journey, fixtures_dir)
    return problems + _after_problems(journeys)


PYTEST_ENVIRONMENT = (
    "PYTEST_ADDOPTS",
    "PYTEST_PLUGINS",
    "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
    "PYTEST_DEBUG_TEMPROOT",
)
"""The variables of the user's environment that change what pytest collects, runs or loads: a run drops them."""


def _manifests(journey_id: str, runs_dir: Path) -> set[Path]:
    return set((runs_dir / journey_id).glob("*/manifest.json"))


def _completed(journey_id: str, known: set[Path], runs_dir: Path, mode: str = "scripted") -> str | None:
    """Why no new ``mode`` run of ``journey_id`` passed, or None when one wrote a manifest that says ``pass``: a
    process's exit status alone is no proof that a journey ran, as a collect-only or a deselected pytest run exits 0
    too."""
    written = sorted(_manifests(journey_id, runs_dir) - known)
    if not written:
        return f"the {mode} run exited 0 but no run of {journey_id} wrote a manifest, so no journey ran"
    try:
        manifest = json.loads(written[-1].read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return f"{written[-1]} doesn't read: {error}"
    if (
        not isinstance(manifest, dict)
        or manifest.get("journey") != journey_id
        or manifest.get("mode") != mode
        or manifest.get("result") != "pass"
    ):
        return f"{written[-1]} doesn't say that the {mode} run of {journey_id} passed"
    return None


def _refused(why: str) -> int:
    print(f"refused: {why}", file=sys.stderr)
    return 2


def _scripted(journey_id: str) -> int:
    """Pytest's status for the journey, run with no argument of the user's passed on and no option of their
    environment left in."""
    command = [sys.executable, "-m", "pytest", "-m", "journey", "-p", "no:randomly", "--timeout=0", "-rA"]
    environ = {name: value for name, value in os.environ.items() if name not in PYTEST_ENVIRONMENT}
    environ[SELECTED] = journey_id
    return subprocess.run([*command, PYTEST_TARGET], cwd=REPO_ROOT, env=environ, check=False).returncode


def _agent(journey: Journey, journeys: Mapping[str, Journey], host: str, runs_dir: Path) -> int:
    """The agent run's status, 0 when its result is ``pass``; a host that isn't installed, or has no credential, is
    refused before anything is made."""
    from release_eval.journey_agent import (  # noqa: PLC0415 - journey_agent imports this module
        AgentLaunch,
        host_problem,
        run_agent_journey,
    )

    profile = PROFILES[host]
    if (why := host_problem(profile, os.environ)) is not None:
        return _refused(why)
    outcome = run_agent_journey(
        journey, journeys, AgentLaunch(profile, dict(os.environ), Path(sys.prefix), runs_dir)
    )
    print(outcome.report())
    return 0 if outcome.result == "pass" else 1


def _journey_problems(journeys: Mapping[str, Journey], journey_id: str, mode: str) -> list[str]:
    """What stops ``journey_id`` from running in ``mode``: the sync problems of it and, for an agent run, of the
    journeys it runs after, whose Do lines the agent gets too, and any ``after`` that doesn't resolve."""
    journey = journeys[journey_id]
    problems: list[str] = []
    for each in journey_chain(journey, journeys) if mode == "agent" else [journey]:
        problems += sync_problems(each)
    return problems + _after_problems(journeys)


def _run(journey_id: str, mode: str, runs_dir: Path = RUNS_DIR, host: str | None = None) -> int:
    """Run one journey: scripted, as pytest, or through an agent host. The exit status is 0 only when the run
    passed and wrote a new manifest of its mode that says ``pass``."""
    if mode == "scripted" and host is not None:
        return _refused(f"--host {host} belongs to --mode agent; a scripted run has no host")
    if mode == "agent" and host is None:
        return _refused(f"agent mode needs --host, one of {', '.join(PROFILES)}")
    journeys, problems = load_all()
    if journey_id not in journeys:
        known = ", ".join(sorted(journeys)) or "none"
        return _refused(f"no journey {journey_id} loads (journeys: {known})")
    if problems := problems + _journey_problems(journeys, journey_id, mode):
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    before = _manifests(journey_id, runs_dir)
    status = (
        _agent(journeys[journey_id], journeys, host, runs_dir) if host is not None else _scripted(journey_id)
    )
    if status != 0:
        return status
    why = _completed(journey_id, before, runs_dir, mode)
    if why is not None:
        print(f"refused: {why}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval.journeys", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("lint", help="check journeys/ and keep each journey.md and steps.yaml in step")
    run = commands.add_parser("run", help="run one journey on demand")
    run.add_argument("journey")
    run.add_argument("--mode", choices=MODES, default="scripted")
    run.add_argument("--host", choices=sorted(PROFILES), help="the agent host, for --mode agent")
    arguments = parser.parse_args(argv)
    if arguments.command == "lint":
        problems = lint()
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    if not JOURNEY_ID.fullmatch(arguments.journey):
        parser.error(f"a journey id is J<n>, not {arguments.journey!r}")
    return _run(arguments.journey, arguments.mode, host=arguments.host)


if __name__ == "__main__":
    sys.exit(main())

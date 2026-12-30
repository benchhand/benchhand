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
[--mode scripted|agent]`` runs one journey as pytest under the ``journey`` marker. Agent mode isn't built and is
refused."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from release_eval.agent_tasks import registered_tool_ids

REPO_ROOT = Path(__file__).resolve().parents[3]
JOURNEYS_DIR = REPO_ROOT / "journeys"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
STEPS_FILE = "steps.yaml"
JOURNEY_FILE = "journey.md"
SCHEMA_FILE = "steps.schema.json"
HELPER_FILE = "journeys.py"
JOURNEY_ID = re.compile(r"^J[0-9]+$")
RUNS_DIR = REPO_ROOT / ".benchhand" / "journeys"
"""Where each run keeps its project copy, relay log and manifest: ``<id>/<run>/``, which git ignores."""
MODES = ("scripted", "agent")
AGENT_REFUSAL = (
    "agent mode isn't built yet: a later slice of bhn-y884v builds a task from the journey's Do lines and runs it "
    "through the agent suite's relay; run --mode scripted"
)
PYTEST_TARGET = "tests/test_journeys.py"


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
    """Each journey folder: a directory that holds a ``journey.md``."""
    return sorted(path.parent for path in journeys_dir.glob(f"*/{JOURNEY_FILE}") if path.is_file())


def _intent(folder: Path, helper: ModuleType) -> tuple[str, str, tuple[str, ...]]:
    """The id, version and step ids, in order, of ``folder``'s ``journey.md``."""
    text = (folder / JOURNEY_FILE).read_text(encoding="utf-8")
    front = helper.parse_frontmatter(text) or {}
    ids = tuple(match[1] for line in text.splitlines() if (match := helper.STEP_HEADING.match(line)))
    return str(front.get("id", "")), str(front.get("version", "")), ids


def load_journey(folder: Path, journeys_dir: Path = JOURNEYS_DIR) -> Journey:
    """The journey in ``folder``, refused when its ``steps.yaml`` is missing, doesn't read or breaks the schema."""
    helper = format_helper(journeys_dir)
    journey_id, version, step_ids = _intent(folder, helper)
    steps_path = folder / STEPS_FILE
    if not steps_path.is_file():
        raise JourneyError(f"{folder.name}: no {STEPS_FILE} beside {JOURNEY_FILE}")
    try:
        steps = yaml.safe_load(steps_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise JourneyError(f"{folder.name}/{STEPS_FILE} doesn't read: {error}") from error
    problems = sorted(
        _validator(journeys_dir).iter_errors(steps), key=lambda error: list(error.absolute_path)
    )
    if problems:
        where = "/".join(str(part) for part in problems[0].absolute_path) or "the file"
        raise JourneyError(f"{folder.name}/{STEPS_FILE}: {where} breaks the schema: {problems[0].message}")
    return Journey(journey_id, folder, version, step_ids, steps)


def _calls(journey: Journey) -> list[Mapping[str, Any]]:
    return [call for step in journey.steps["steps"] for call in step["calls"]]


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
    if not (fixtures_dir / journey.steps["project"]).is_dir():
        problems.append(f"{name}: project {journey.steps['project']} is no folder of tests/fixtures/")
    registered = set(registered_tool_ids())
    for tool in sorted({call["tool"] for call in _calls(journey)} - registered):
        problems.append(f"{name}: {tool} is no registered tool")
    return problems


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


def _run(journey_id: str, mode: str, pytest_args: Sequence[str]) -> int:
    if mode == "agent":
        print(f"refused: {AGENT_REFUSAL}", file=sys.stderr)
        return 2
    journeys, problems = load_all()
    if journey_id not in journeys:
        known = ", ".join(sorted(journeys)) or "none"
        print(f"refused: no journey {journey_id} loads (journeys: {known})", file=sys.stderr)
        return 2
    problems += sync_problems(journeys[journey_id])
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    command = [sys.executable, "-m", "pytest", "-m", "journey", "-p", "no:randomly", "--timeout=0", "-rA"]
    environ = {**os.environ, "BENCHHAND_JOURNEY": journey_id}
    return subprocess.run(
        [*command, *pytest_args, PYTEST_TARGET], cwd=REPO_ROOT, env=environ, check=False
    ).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval.journeys", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("lint", help="check journeys/ and keep each journey.md and steps.yaml in step")
    run = commands.add_parser("run", help="run one journey on demand")
    run.add_argument("journey")
    run.add_argument("--mode", choices=MODES, default="scripted")
    run.add_argument("pytest_args", nargs="*", help="passed on to pytest, after --")
    arguments = parser.parse_args(argv)
    if arguments.command == "lint":
        problems = lint()
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    if not JOURNEY_ID.fullmatch(arguments.journey):
        parser.error(f"a journey id is J<n>, not {arguments.journey!r}")
    return _run(arguments.journey, arguments.mode, arguments.pytest_args)


if __name__ == "__main__":
    sys.exit(main())

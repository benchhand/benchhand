# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``task eval-round <tag>``: steps 1 to 4, 6 and 8 of a round (spec 017, plan, How a round runs).

The round makes a scratch directory and checks out the harness there with ``git worktree add`` (the tag, unless a
later harness commit is named, R4), and installs the candidate's verified wheels beside it (``install.py``). It reads
the plan the cut froze from the tag's own tree, never the harness's: the release scope under ``## Scope`` of
``docs/phases/rcN-eval-fuzz.md`` and the simple cases, the fuzz cases and each fuzz cell's budget from
``docs/phases/rcN-eval-fuzz.plan.json``. It writes them into the manifest with the candidate's ``benchhand``, so the
report reconciles every result against the frozen plan, and writes the prerequisite check's answer (FR-003, FR-004).
It then runs each step through the runner's lane: the
simple suite, the fuzz targets at the ``round`` profile, and the agent suite. Every step, the agent plan included,
comes from that worktree, so the harness the manifest names is the one that ran. The inventory is gone (ADR-0031),
so there is no regeneration or ``cited`` step, and the journeys run on demand, with an agent driving them: the round
leaves their ``journey:<id>`` lines to that run, and the report needs one for each (FR-018).

Every step runs in its own process group under the runner's bounds. A step still running at the round's 24-hour
deadline is killed, and its group and everything it launched are reaped before the round goes on (FR-049, SC-009).
The step's own result lines tell what it observed: a case it started with its checks unobserved is ``incomplete``
and one it never started is ``unrun`` (FR-050); ``release_eval.report`` reads them. Step 8 removes the worktree with
``git worktree remove`` and deletes the scratch directory (FR-005); the round's results stay under
``.git/agent-scratch/eval/<round>/`` for ``task eval-report``."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from release_eval import findings as findings_module
from release_eval.agent_tasks import (
    MISSING_TASK,
    PORTING_BEAD,
    PORTING_TASKS,
    REQUIRED_TASKS,
    TASKS_FOLDER,
    load_tasks,
)
from release_eval.install import (
    CHECKOUT,
    MANIFEST_SCHEMA,
    Command,
    Installation,
    InstallRefusedError,
    eval_root,
    install_candidate,
    run_command,
    write_manifest,
)
from release_eval.results import manifest_digest, result_line
from release_eval.round_plugin import DIGEST_VARIABLE, SUITE_DIR_VARIABLE, SUITE_VARIABLE
from release_eval.runner import (
    Breach,
    ChildLimits,
    CleanupFailedError,
    Lane,
    LaneStoppedError,
    Placement,
    child_environment,
    resolve_in_scratch,
)
from release_eval.scope import (
    Prerequisites,
    catalogue_facts,
    check_prerequisites,
    materialise_folder,
    probe_installed,
    scope_of,
    tree_files,
)

DEADLINE_SECONDS = 24 * 3600
"""One full round on one runner (SC-009)."""
SIMPLE_MEMORY_CAP_BYTES = 8 << 30
FUZZ_MEMORY_CAP_BYTES = 16 << 30
AGENTS_MEMORY_CAP_BYTES = 32 << 30
"""The summed memory of each step's process tree: starting values the dry run freezes (FR-050)."""
COMPLETE_EXIT_CODES = (0, 1)
"""pytest and the agent suite exit 1 when a case failed: the step still ran to its end."""
ROUND_DOCUMENT = "docs/phases/{round}-eval-fuzz.md"
ROUND_PLAN = "docs/phases/{round}-eval-fuzz.plan.json"
CATALOGUE_FOLDER = "docs/architecture/capabilities"
"""The round's plan as the cut froze it: the simple cases, the fuzz cases and each cell's budget (plan, The round loop,
step 1)."""
PLAN_KEYS = ("simple", "fuzz", "cells")


@dataclass(frozen=True)
class Step:
    """One step of a round: a child in its own process group, with its bounds."""

    name: str
    argv: Sequence[str | Path]
    placement: Placement
    limits: ChildLimits


def _line(step: Step, state: str, **fields: object) -> dict[str, object]:
    return {"step": step.name, "state": state, **fields}


def run_steps(
    steps: Sequence[Step],
    round_dir: Path,
    digest: str,
    deadline_seconds: float = DEADLINE_SECONDS,
    lane: Lane | None = None,
) -> dict[str, str]:
    """Run ``steps`` in order within ``deadline_seconds`` of wall clock, and write each one's ``steps.jsonl`` line
    with the manifest's digest. A step that doesn't end by the deadline is killed and reaped, and a step the
    deadline arrives before is ``unstarted``. A reap that fails stops the lane: it starts nothing new (FR-049).
    Gives each step's state: ``complete``, ``deadline``, ``memory``, ``scratch_total``, ``failed`` or
    ``unstarted``."""
    lane = lane or Lane()
    end = time.monotonic() + deadline_seconds
    states: dict[str, str] = {}
    round_dir.mkdir(parents=True, exist_ok=True)
    for step in steps:
        states[step.name], extra = _run_step(step, lane, end - time.monotonic(), round_dir)
        with (round_dir / "steps.jsonl").open("a", encoding="utf-8") as file:
            file.write(result_line(digest, _line(step, states[step.name], **extra)) + "\n")
    return states


def _run_step(step: Step, lane: Lane, left: float, round_dir: Path) -> tuple[str, dict[str, object]]:
    if left <= 0:
        return "unstarted", {}
    try:
        with lane.start(step.argv, step.placement, step.limits) as child:
            run = child.run(left)
    except (LaneStoppedError, CleanupFailedError) as error:
        return ("unstarted" if isinstance(error, LaneStoppedError) else "failed"), {"reason": str(error)}
    logs = round_dir / "logs"
    logs.mkdir(exist_ok=True)
    (logs / f"{step.name}.stdout").write_bytes(run.stdout)
    (logs / f"{step.name}.stderr").write_bytes(run.stderr)
    extra: dict[str, object] = {
        "returncode": run.returncode,
        "elapsed_seconds": round(run.elapsed_seconds, 1),
    }
    if isinstance(run.breach, Breach):
        return run.breach.value, extra
    return ("complete" if run.returncode in COMPLETE_EXIT_CODES else "failed"), extra


def earlier_rounds(root: Path, round_id: str) -> list[Path]:
    """The folders of the rounds before ``round_id`` under ``root``, oldest first."""
    number = int(round_id.removeprefix("rc"))
    found = [
        (int(path.name.removeprefix("rc")), path)
        for path in root.glob("rc[0-9]*")
        if path.name.removeprefix("rc").isdigit() and int(path.name.removeprefix("rc")) < number
    ]
    return [path for _, path in sorted(found)]


def _suite_environment(worktree: Path, round_dir: Path, digest: str, suite: str) -> dict[str, str]:
    return child_environment() | {
        "BENCHHAND_EVAL_INSTALLED": "1",
        "PYTHONPATH": str(worktree / "tools" / "eval"),
        SUITE_DIR_VARIABLE: str(round_dir / suite),
        SUITE_VARIABLE: suite,
        DIGEST_VARIABLE: digest,
    }


def _pytest_argv(installation: Installation, *selection: str) -> list[str | Path]:
    """pytest on the candidate's interpreter, serial and in file order, with the round's plugin."""
    argv: list[str | Path] = [installation.python, "-m", "pytest", "-p", "no:xdist", "-p", "no:randomly"]
    return [*argv, "-p", "no:cacheprovider", "-p", "release_eval.round_plugin", "--timeout=0", *selection]


def simple_step(installation: Installation, worktree: Path, round_dir: Path, digest: str) -> Step:
    """The simple suite, the ``eval_smoke`` cases but the corpus replay, from the harness worktree on the
    candidate's interpreter (FR-015, FR-016). The replay runs in the fuzz step."""
    environment = _suite_environment(worktree, round_dir, digest, "simple")
    argv = _pytest_argv(installation, "-m", "eval_smoke and not fuzz")
    return Step(
        "simple",
        argv,
        Placement(worktree.parent, worktree, environment),
        ChildLimits(SIMPLE_MEMORY_CAP_BYTES),
    )


def fuzz_step(
    installation: Installation, worktree: Path, round_dir: Path, digest: str, open_dir: Path | None
) -> Step:
    """The fuzz targets at the ``round`` profile, from the harness worktree on the candidate's interpreter: serial,
    in file order, the corpus replay and the open findings' reproducers first (FR-030)."""
    environment = _suite_environment(worktree, round_dir, digest, "fuzz") | {
        "HYPOTHESIS_PROFILE": "round",
        "BENCHHAND_EVAL_ROUND_DIR": str(round_dir),
    }
    if open_dir is not None:
        environment["BENCHHAND_EVAL_OPEN_REPRODUCERS"] = str(open_dir)
    argv = _pytest_argv(installation, "-m", "fuzz", "tests/fuzz")
    return Step(
        "fuzz", argv, Placement(worktree.parent, worktree, environment), ChildLimits(FUZZ_MEMORY_CAP_BYTES)
    )


def agents_step(installation: Installation, manifest: Path, scratch: Path, worktree: Path) -> Step:
    """The agent suite of the harness worktree on the round's manifest (plan, step 6.4; R4). The host credentials
    in this process's environment reach the suite, which passes each host only its own (FR-047)."""
    environment = dict(os.environ) | {
        "PYTHONPATH": os.pathsep.join(str(worktree / folder) for folder in ("tools/eval", "tools/release"))
    }
    argv = [sys.executable, "-m", "release_eval", "agents", manifest, "--benchhand", installation.benchhand]
    return Step(
        "agents", argv, Placement(scratch, scratch, environment), ChildLimits(AGENTS_MEMORY_CAP_BYTES)
    )


class PlanError(ValueError):
    """The tag's tree holds no usable frozen plan, so the round has nothing to reconcile its results against."""


def frozen_plan(
    commit: str,
    round_id: str,
    planned_flags: Callable[[tuple[str, ...]], Sequence[str]],
    command: Command = run_command,
) -> dict[str, Any]:
    """The plan the cut froze in the tree of the tag's ``commit``, never the harness's (spec 017, Release scope;
    FR-028): the scope of ``ROUND_DOCUMENT`` and the cases and cells of ``ROUND_PLAN``, with the flags
    ``planned_flags`` gives for that scope, checked against the manifest schema's ``frozen``. A file the tag lacks
    stops the round, as does a plan that doesn't match."""
    document = f"{commit}:{ROUND_DOCUMENT.format(round=round_id)}"
    scope = scope_of(command(["git", "show", document], CHECKOUT), document)
    path = f"{commit}:{ROUND_PLAN.format(round=round_id)}"
    try:
        plan = json.loads(command(["git", "show", path], CHECKOUT))
    except ValueError as error:
        raise PlanError(f"{path} isn't JSON: {error}") from error
    if not isinstance(plan, dict) or sorted(plan) != sorted(PLAN_KEYS):
        raise PlanError(f"{path} must hold exactly {', '.join(PLAN_KEYS)}")
    frozen = {"scope": list(scope), **plan, "flags": sorted(set(planned_flags(scope)))}
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))["properties"]["frozen"]
    errors = sorted(Draft202012Validator(schema).iter_errors(frozen), key=str)
    if errors:
        raise PlanError(f"{path} doesn't match the manifest's frozen plan: {errors[0].message}")
    return frozen


def write_plan(round_dir: Path, worktree: Path) -> None:
    """The agent tasks of the harness worktree, one ``plan.jsonl`` line each: a task the suite never starts is
    ``unrun`` in the report (FR-050). Each task a release requires is planned whatever task files the harness holds
    (``agent_tasks.REQUIRED_TASKS``): one the harness has no file for, as an older harness may not, is planned
    required with why, and so is each that has no v8 port yet, with the bead that ports it
    (``agent_tasks.PORTING_TASKS``); the report names each required but not covered."""
    folder = round_dir / "agent-plan"
    folder.mkdir(parents=True, exist_ok=True)
    tasks = load_tasks(worktree / TASKS_FOLDER.relative_to(CHECKOUT))
    held = {task.id for task in tasks}
    lines = [json.dumps({"case": task.id, "kind": "agent"}) for task in tasks]
    lines += [
        json.dumps({"case": task, "kind": "agent", "required": True, "missing": MISSING_TASK})
        for task in REQUIRED_TASKS
        if task not in held and task not in PORTING_TASKS
    ]
    lines += [
        json.dumps({"case": task, "kind": "agent", "required": True, "porting": PORTING_BEAD})
        for task in sorted(PORTING_TASKS)
    ]
    (folder / "plan.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def clean_up(scratch: Path, worktree: Path, command: Command = run_command) -> None:
    """Step 8: remove the worktree with ``git worktree remove`` and delete the scratch directory (FR-005). Only
    the path the round made is touched: the scratch directory, after it resolves to itself."""
    resolve_in_scratch(scratch, scratch)
    if worktree.exists():
        command(["git", "worktree", "remove", "--force", worktree], CHECKOUT)
    try:
        shutil.rmtree(scratch)
    except OSError as error:
        raise CleanupFailedError(f"the scratch directory {scratch} wasn't deleted: {error}") from error


def run_round(
    tag: str,
    harness: str | None = None,
    deadline_seconds: float = DEADLINE_SECONDS,
    command: Command = run_command,
    scratch_factory: Callable[[], Path] = lambda: Path(tempfile.mkdtemp(prefix="benchhand-eval-")),
) -> dict[str, str]:
    """The round of ``tag``: the states of its steps. It refuses a round whose folder already exists, so no result
    of an earlier run is reused (FR-041). The scratch directory and the worktree are removed on every exit."""
    scratch = scratch_factory()
    worktree = scratch / "harness"
    try:
        command(["git", "worktree", "add", "--detach", worktree, harness or tag], CHECKOUT)
        installation = install_candidate(tag, scratch, command)
        checked: list[Prerequisites] = []

        def planned_flags(scope: tuple[str, ...]) -> list[str]:
            checked.append(check_candidate(scope, installation, scratch, command))
            return checked[0].flags_planned

        frozen = frozen_plan(
            installation.manifest.commit, installation.manifest.round, planned_flags, command
        )
        manifest = dataclasses.replace(
            installation.manifest,
            harness_revision=command(["git", "rev-parse", "HEAD"], worktree).strip(),
            benchhand=str(installation.benchhand.resolve()),
            frozen=frozen,
        )
        root = eval_root(CHECKOUT, command)
        if (root / manifest.round).exists():
            raise InstallRefusedError(f"{root / manifest.round} exists: a round reuses no result")
        path = write_manifest(root, manifest)
        digest = manifest_digest(path)
        round_dir = path.parent
        earlier = _prepare(round_dir, worktree, checked[0], frozen["scope"])
        steps = [
            simple_step(installation, worktree, round_dir, digest),
            fuzz_step(installation, worktree, round_dir, digest, earlier),
            agents_step(installation, path, scratch, worktree),
        ]
        return run_steps(steps, round_dir, digest, deadline_seconds)
    finally:
        clean_up(scratch, worktree, command)


def check_candidate(
    scope: Sequence[str], installation: Installation, scratch: Path, command: Command
) -> Prerequisites:
    """The prerequisite check of ``scope`` on the installed candidate, against the catalogue and the tree of the
    tag's commit, read from git: the harness worktree may be a later revision and only runs the suites."""
    commit = installation.manifest.commit
    folder = materialise_folder(commit, CATALOGUE_FOLDER, scratch / "catalogue", CHECKOUT, command)
    files = tree_files(commit, CHECKOUT, command)
    return check_prerequisites(
        scope,
        catalogue_facts(folder),
        probe_installed(installation.python, scratch, files.__contains__, command),
    )


def _prepare(round_dir: Path, worktree: Path, answer: Prerequisites, scope: Sequence[str]) -> Path | None:
    """Write the prerequisite check's ``answer`` for the frozen ``scope``, with the manifest's digest, and the agent
    plan, and the open findings' reproducers for the fuzz step to replay first. Gives the reproducer folder, or None
    when no earlier finding is open. An earlier summary that can't be read, or that is missing while its round has
    finding drafts, stops the round: its open findings would go unreplayed."""
    document = answer.document(scope, manifest_digest(round_dir / "manifest.json"))
    (round_dir / "prerequisites.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    write_plan(round_dir, worktree)
    earlier, unread = findings_module.read_earlier_rounds(earlier_rounds(round_dir.parent, round_dir.name))
    if unread:
        raise findings_module.FindingsError(
            f"earlier findings can't be read: {', '.join(unread)}; restore each, or run its round's report again"
        )
    folder = round_dir / "open-reproducers"
    return folder if findings_module.open_reproducer_files(earlier, folder) else None

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``task eval-round <tag>``: steps 1 to 4, 6 and 8 of a round (spec 017, plan, How a round runs).

The round makes a scratch directory and checks out the harness there with ``git worktree add`` (the tag, unless a
later harness commit is named, R4), installs the candidate's verified wheels beside it (``install.py``), writes the
manifest and the prerequisite check's answer (FR-003, FR-004), and runs each step through the runner's lane: the
fuzz targets at the ``round`` profile, and the agent suite. The inventory is gone (ADR-0031), so there is no
regeneration or ``cited`` step.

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

from release_eval import findings as findings_module
from release_eval.agent_tasks import load_tasks
from release_eval.install import (
    CHECKOUT,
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
    catalogue_facts,
    check_prerequisites,
    probe_installed,
    release_scope,
)

DEADLINE_SECONDS = 24 * 3600
"""One full round on one runner (SC-009)."""
FUZZ_MEMORY_CAP_BYTES = 16 << 30
AGENTS_MEMORY_CAP_BYTES = 32 << 30
"""The summed memory of each step's process tree: starting values the dry run freezes (FR-050)."""
COMPLETE_EXIT_CODES = (0, 1)
"""pytest and the agent suite exit 1 when a case failed: the step still ran to its end."""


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


def fuzz_step(
    installation: Installation, worktree: Path, round_dir: Path, digest: str, open_dir: Path | None
) -> Step:
    """The fuzz targets at the ``round`` profile, from the harness worktree on the candidate's interpreter: serial,
    in file order, the corpus replay and the open findings' reproducers first (FR-030)."""
    environment = child_environment() | {
        "BENCHHAND_EVAL_INSTALLED": "1",
        "HYPOTHESIS_PROFILE": "round",
        "BENCHHAND_EVAL_ROUND_DIR": str(round_dir),
        "PYTHONPATH": str(worktree / "tools" / "eval"),
        SUITE_DIR_VARIABLE: str(round_dir / "fuzz"),
        SUITE_VARIABLE: "fuzz",
        DIGEST_VARIABLE: digest,
    }
    if open_dir is not None:
        environment["BENCHHAND_EVAL_OPEN_REPRODUCERS"] = str(open_dir)
    argv = [
        installation.python,
        "-m",
        "pytest",
        "-p",
        "no:xdist",
        "-p",
        "no:randomly",
        "-p",
        "no:cacheprovider",
    ]
    argv += ["-p", "release_eval.round_plugin", "--timeout=0", "-m", "fuzz", "tests/fuzz"]
    return Step(
        "fuzz", argv, Placement(worktree.parent, worktree, environment), ChildLimits(FUZZ_MEMORY_CAP_BYTES)
    )


def agents_step(installation: Installation, manifest: Path, scratch: Path) -> Step:
    """The agent suite on the round's manifest (plan, step 6.4). The host credentials in this process's environment
    reach the suite, which passes each host only its own (FR-047)."""
    environment = dict(os.environ) | {
        "PYTHONPATH": os.pathsep.join(str(CHECKOUT / folder) for folder in ("tools/eval", "tools/release"))
    }
    argv = [sys.executable, "-m", "release_eval", "agents", manifest, "--benchhand", installation.benchhand]
    return Step(
        "agents", argv, Placement(scratch, scratch, environment), ChildLimits(AGENTS_MEMORY_CAP_BYTES)
    )


def write_plan(round_dir: Path) -> None:
    """The agent tasks the round means to run, one ``plan.jsonl`` line each: a task the suite never starts is
    ``unrun`` in the report (FR-050)."""
    folder = round_dir / "agent-plan"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"case": task.id, "kind": "agent"}) for task in load_tasks()]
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
        manifest = dataclasses.replace(
            installation.manifest, harness_revision=command(["git", "rev-parse", "HEAD"], worktree).strip()
        )
        root = eval_root(CHECKOUT, command)
        if (root / manifest.round).exists():
            raise InstallRefusedError(f"{root / manifest.round} exists: a round reuses no result")
        path = write_manifest(root, manifest)
        digest = manifest_digest(path)
        round_dir = path.parent
        earlier = _prepare(round_dir, worktree, installation, root, command)
        steps = [
            fuzz_step(installation, worktree, round_dir, digest, earlier),
            agents_step(installation, path, scratch),
        ]
        return run_steps(steps, round_dir, digest, deadline_seconds)
    finally:
        clean_up(scratch, worktree, command)


def _prepare(
    round_dir: Path, worktree: Path, installation: Installation, root: Path, command: Command
) -> Path | None:
    """Write the prerequisite check's answer and the agent plan, and the open findings' reproducers for the fuzz step
    to replay first. Gives the reproducer folder, or None when no earlier finding is open."""
    round_id = round_dir.name
    scope = release_scope(worktree / "docs" / "phases" / f"{round_id}-eval-fuzz.md")
    facts = catalogue_facts(worktree / "docs" / "architecture" / "capabilities")
    answer = check_prerequisites(scope, facts, probe_installed(installation.python, worktree, command))
    (round_dir / "prerequisites.json").write_text(
        json.dumps(answer.document(scope), indent=2) + "\n", encoding="utf-8"
    )
    write_plan(round_dir)
    kept = [path / "findings.json" for path in earlier_rounds(root, round_id)]
    earlier = [findings_module.load_json(path) for path in kept if path.is_file()]
    folder = round_dir / "open-reproducers"
    return folder if findings_module.open_reproducer_files(earlier, folder) else None

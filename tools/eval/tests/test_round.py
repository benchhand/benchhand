# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round runner and its prerequisite check (spec 017 FR-003, FR-005, FR-049, FR-050, SC-009, R11): the release
scope read from ``## Scope`` of a round document, a capability the candidate lacks or ships disabled, a step killed
at the deadline with its process group reaped before the verdict is written, and step 8's cleanup."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
import release_eval.round as round_module
from capability_catalogue.catalogue import Catalogue
from release_eval.agent_tasks import MISSING_TASK, PORTING_BEAD, REQUIRED_TASKS, RETIRED_TASKS
from release_eval.cli import main
from release_eval.install import CHECKOUT, CommandFailedError, Installation
from release_eval.report import build_report
from release_eval.round import (
    PlanError,
    Step,
    agents_step,
    clean_up,
    earlier_rounds,
    frozen_plan,
    fuzz_step,
    run_steps,
    simple_step,
    write_plan,
)
from release_eval.round_plugin import DIGEST_VARIABLE, SUITE_DIR_VARIABLE
from release_eval.runner import ChildLimits, Placement
from release_eval.scope import (
    CapabilityFacts,
    FlagFact,
    Installed,
    ProbeError,
    ScopeError,
    catalogue_facts,
    check_prerequisites,
    probe_installed,
    release_scope,
)
from round_support import Round

DOCUMENT = """# rc.10 eval and fuzz round

## Manifest

The candidate's `rc/v0.3.0-rc.10` wheels, see `not-a-capability-id-in-scope`.

## Scope

Phase 1: `record-store`, `job-service`
Phase 3: `mcp-server` and again `record-store`.

## Plan

`flow-engine` is not in the scope.
"""


def test_the_scope_is_the_capability_ids_of_the_scope_section_alone(tmp_path: Path) -> None:
    document = tmp_path / "rc10-eval-fuzz.md"
    document.write_text(DOCUMENT)

    assert release_scope(document) == ("record-store", "job-service", "mcp-server")


@pytest.mark.parametrize("text", ["# no scope\n", "## Scope\n\nnothing here\n\n## Plan\n`flow-engine`\n"])
def test_a_document_without_a_scope_or_with_an_empty_one_is_refused(tmp_path: Path, text: str) -> None:
    document = tmp_path / "doc.md"
    document.write_text(text)

    with pytest.raises(ScopeError):
        release_scope(document)


CATALOGUE = {
    "record-store": CapabilityFacts(
        ("record.read",), ("packages/benchhand-core/src/benchhand_core/project/store.py",)
    ),
    "job-service": CapabilityFacts(("jobs.start", "jobs.status"), ()),
    "model-build": CapabilityFacts(("model.build",), ()),
    "setup": CapabilityFacts((), ()),
    "flow-engine": CapabilityFacts(("flow.advance",), ()),
}


def installed(tools: dict | None = None, flags: dict | None = None, files: set | None = None) -> Installed:
    present = files if files is not None else {"packages/benchhand-core/src/benchhand_core/project/store.py"}
    return Installed(
        tools
        if tools is not None
        else {"record.read": None, "jobs.start": "jobs-start", "jobs.status": None},
        flags if flags is not None else {"jobs-start": FlagFact(enabled=True, on=False)},
        present.__contains__,
    )


def test_a_flag_that_is_off_as_shipped_but_can_be_turned_on_is_no_failure_and_is_reported() -> None:
    answer = check_prerequisites(("record-store", "job-service"), CATALOGUE, installed())

    assert answer.capabilities == {
        "record-store": {"state": "ok", "reason": ""},
        "job-service": {"state": "ok", "reason": ""},
    }
    assert answer.flags_planned == ["jobs-start"]


@pytest.mark.parametrize(
    ("capability", "setup", "state"),
    [
        ("job-service", {"flags": {"jobs-start": FlagFact(enabled=False, on=False)}}, "disabled"),
        ("job-service", {"flags": {}}, "disabled"),
        ("job-service", {"tools": {"jobs.start": "jobs-start"}}, "missing"),
        ("record-store", {"files": set()}, "missing"),
        ("model-build", {}, "missing"),
        ("setup", {}, "missing"),
        ("unknown-capability", {}, "missing"),
    ],
    ids=[
        "flag disabled",
        "flag undefined",
        "a tool absent",
        "an evidence file absent",
        "its tool absent",
        "nothing observable",
        "not in the catalogue",
    ],
)
def test_a_capability_the_candidate_lacks_or_ships_disabled_fails_the_check(
    capability: str, setup: dict, state: str
) -> None:
    answer = check_prerequisites((capability,), CATALOGUE, installed(**setup))

    assert answer.capabilities[capability]["state"] == state
    assert answer.capabilities[capability]["reason"]
    assert answer.flags_planned == []


def step(name: str, script: str, folder: Path) -> Step:
    return Step(
        name,
        [sys.executable, "-c", script],
        Placement(folder, folder),
        ChildLimits(4 << 30),
    )


def shell_step(name: str, script: str, folder: Path) -> Step:
    return Step(name, ["sh", "-c", script], Placement(folder, folder), ChildLimits(4 << 30))


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class StartedFirstClock:
    """The clock of ``release_eval.round`` and ``release_eval.runner``. It stands still until the child has written
    ``gate``, so the deadline can't arrive before the child started however busy the host is. Each later sleep of
    the runner then moves the clock on to the next of ``readings``, so the watcher gets a sample before the deadline
    and crosses it on a later poll. After the last reading the clock runs on with the real one, so the reap still
    gets real time. If the child never writes ``gate`` within ``patience`` real seconds, the clock is released
    and the wait fails, so cleanup runs."""

    def __init__(self, gate: Path, readings: Sequence[float], patience: float = 30.0) -> None:
        self.gate, self.readings, self.patience = gate, list(readings), patience
        self.start = time.monotonic()
        self.step = 0
        self.released_at: float | None = None

    def monotonic(self) -> float:
        if self.released_at is not None:
            return self.start + self.readings[-1] + (time.monotonic() - self.released_at)
        return self.start + (self.readings[self.step - 1] if self.step else 0.0)

    def time(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if self.released_at is not None:
            time.sleep(seconds)
            return
        waited = time.monotonic()
        while not self.gate.exists() or not self.gate.read_text().endswith("\n"):  # written whole by one echo
            if time.monotonic() - waited > self.patience:
                self.released_at = time.monotonic()
                pytest.fail(f"the child wrote no pid to {self.gate} within {self.patience} seconds")
            time.sleep(0.005)
        self.step += 1
        if self.step >= len(self.readings):
            self.released_at = time.monotonic()


def test_a_step_past_the_deadline_is_killed_and_its_group_reaped_before_the_verdict_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "scratch"
    folder.mkdir()
    pid_file = folder / "pid"
    hang = f"sleep 60 & echo $! > {pid_file}; wait"
    fixture = Round(tmp_path / "eval", steps={}, fuzz={}, agents={}).write()
    clock = StartedFirstClock(pid_file, readings=[20.0, 30.0])
    monkeypatch.setattr("release_eval.round.time", clock)
    monkeypatch.setattr("release_eval.runner.time", clock)

    states = run_steps(
        [shell_step("fuzz", hang, folder), step("agents", "print('never')", folder)],
        fixture.folder,
        fixture.digest(),
        deadline_seconds=30.0,
    )

    assert states == {"fuzz": "deadline", "agents": "unstarted"}
    assert not alive(int(pid_file.read_text()))
    report = build_report(fixture.folder)
    assert report.steps == {"fuzz": "deadline", "agents": "unstarted"}
    assert report.verdict.state == "incomplete"
    # The watcher saw 20 s of the 30, then crossed the deadline on the next poll: an early kill would record 20.
    (line,) = [
        json.loads(text)
        for text in (fixture.folder / "steps.jsonl").read_text().splitlines()
        if '"step": "fuzz"' in text
    ]
    assert 30.0 <= line["elapsed_seconds"] < 30.0 + 10


@pytest.mark.parametrize(("code", "state"), [(0, "complete"), (1, "complete"), (2, "failed"), (5, "failed")])
def test_a_step_that_exits_after_a_failing_case_ran_to_its_end_and_one_that_crashed_did_not(
    tmp_path: Path, code: int, state: str
) -> None:
    folder = tmp_path / "scratch"
    folder.mkdir()
    fixture = Round(tmp_path / "eval", steps={}).write()

    states = run_steps([step("fuzz", f"raise SystemExit({code})", folder)], fixture.folder, fixture.digest())

    assert states == {"fuzz": state}
    (line,) = [json.loads(text) for text in (fixture.folder / "steps.jsonl").read_text().splitlines()[-1:]]
    assert (line["step"], line["state"], line["returncode"], line["manifest"]) == (
        "fuzz",
        state,
        code,
        fixture.digest(),
    )


def test_a_step_the_deadline_arrives_before_is_not_started(tmp_path: Path) -> None:
    folder = tmp_path / "scratch"
    folder.mkdir()
    marker = folder / "ran"
    fixture = Round(tmp_path / "eval", steps={}).write()

    states = run_steps(
        [step("fuzz", f"open({str(marker)!r}, 'w')", folder)],
        fixture.folder,
        fixture.digest(),
        deadline_seconds=0,
    )

    assert states == {"fuzz": "unstarted"} and not marker.exists()


def test_the_rounds_before_a_round_are_its_earlier_folders_oldest_first(tmp_path: Path) -> None:
    for name in ("rc10", "rc9", "rc2", "rc11", "notes"):
        (tmp_path / name).mkdir()

    assert [path.name for path in earlier_rounds(tmp_path, "rc10")] == ["rc2", "rc9"]


def test_the_fuzz_step_runs_the_round_profile_serially_from_the_worktree_on_the_candidates_interpreter(
    tmp_path: Path,
) -> None:
    python = tmp_path / "venv" / "bin" / "python"
    installation = Installation(tmp_path / "venv", tmp_path / "suite", Round(tmp_path).manifest())
    worktree = tmp_path / "scratch" / "harness"

    built = fuzz_step(installation, worktree, tmp_path / "round", "d" * 64, tmp_path / "open")

    assert built.argv[:3] == [python, "-m", "pytest"]
    assert built.argv[-3:] == ["-m", "fuzz", "tests/fuzz"]
    assert {"-p", "no:randomly", "no:xdist", "release_eval.round_plugin"} <= set(map(str, built.argv))
    environment = built.placement.env or {}
    assert environment["HYPOTHESIS_PROFILE"] == "round"
    assert environment["BENCHHAND_EVAL_INSTALLED"] == "1"
    assert environment["BENCHHAND_EVAL_OPEN_REPRODUCERS"] == str(tmp_path / "open")
    assert (environment[SUITE_DIR_VARIABLE], environment[DIGEST_VARIABLE]) == (
        str(tmp_path / "round" / "fuzz"),
        "d" * 64,
    )
    assert built.placement.cwd == worktree


def test_the_agents_step_names_the_manifest_and_the_candidates_benchhand(tmp_path: Path) -> None:
    installation = Installation(tmp_path / "venv", tmp_path / "suite", Round(tmp_path).manifest())

    built = agents_step(installation, tmp_path / "manifest.json", tmp_path, tmp_path / "harness")

    assert [str(part) for part in built.argv[1:]] == [
        "-m",
        "release_eval",
        "agents",
        str(tmp_path / "manifest.json"),
        "--benchhand",
        str(tmp_path / "venv" / "bin" / "benchhand"),
    ]


def test_every_agent_task_is_planned_so_one_the_suite_never_starts_is_unrun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A01, A03, A09 and A11 are ported (bhn-nti2s), so they are planned to run; a task still waiting on a port is
    planned as required with its porting bead."""
    write_plan(tmp_path / "ported", CHECKOUT)
    monkeypatch.setattr(round_module, "PORTING_TASKS", {"A98": "waits on its port"})
    write_plan(tmp_path / "waiting", CHECKOUT)

    ported, waiting = (
        [
            json.loads(line)
            for line in (tmp_path / name / "agent-plan" / "plan.jsonl").read_text().splitlines()
        ]
        for name in ("ported", "waiting")
    )

    runnable = [f"A{number:02d}" for number in range(1, 14) if f"A{number:02d}" not in RETIRED_TASKS]
    assert ported == [{"case": task, "kind": "agent"} for task in runnable]
    assert runnable == ["A01", "A03", "A06", "A07", "A09", "A11", "A13"]
    assert waiting == [
        *ported,
        {"case": "A98", "kind": "agent", "required": True, "porting": PORTING_BEAD},
    ]


def test_cleanup_removes_the_worktree_with_git_and_deletes_the_scratch_directory(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    worktree = scratch / "harness"
    worktree.mkdir(parents=True)
    (scratch / "wheels").mkdir()
    calls: list[Sequence[str | Path]] = []

    def command(argv: Sequence[str | Path], cwd: Path) -> str:
        calls.append(list(argv))
        return ""

    clean_up(scratch, worktree, command)

    assert calls == [["git", "worktree", "remove", "--force", worktree]]
    assert not scratch.exists()


def test_the_probe_of_the_candidate_gives_its_tools_flags_and_evidence_files(tmp_path: Path) -> None:
    site = tmp_path / "site-packages"
    (site / "benchhand_core" / "jobs").mkdir(parents=True)
    (site / "benchhand_core" / "jobs" / "service.py").write_text("")
    answer = {
        "tools": {"jobs.start": "jobs-start", "jobs.status": None},
        "flags": {"jobs-start": {"state": "ENABLED", "on": False}, "old": {"state": "DISABLED", "on": True}},
        "site": str(site),
    }

    tree = {"tools/probe/probe.py"}

    found = probe_installed(Path("python"), tmp_path, tree.__contains__, lambda argv, cwd: json.dumps(answer))

    assert found.tools == {"jobs.start": "jobs-start", "jobs.status": None}
    assert found.flags == {
        "jobs-start": FlagFact(enabled=True, on=False),
        "old": FlagFact(enabled=False, on=True),
    }
    assert found.has_file("packages/benchhand-core/src/benchhand_core/jobs/service.py")
    assert not found.has_file("packages/benchhand-core/src/benchhand_core/jobs/supervisor.py")
    assert found.has_file("tools/probe/probe.py")


@pytest.mark.parametrize("output", ["not json", json.dumps({"tools": {}})])
def test_a_probe_that_gives_nothing_usable_stops_the_check(tmp_path: Path, output: str) -> None:
    with pytest.raises(ProbeError):
        probe_installed(Path("python"), tmp_path, lambda path: True, lambda argv, cwd: output)


def test_a_capability_s_facts_are_its_tools_but_the_dropped_ones_and_its_evidence_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalogue = Catalogue(
        {
            "capabilities": [{"id": "jobs", "evidence": ["jobs/service.py#JobService"]}, {"id": "build"}],
            "tools": [
                {"name": "jobs.start", "capability": "jobs", "status": "main"},
                {"name": "jobs.gone", "capability": "jobs", "status": "dropped"},
                {"name": "model.build", "capability": "build", "status": "planned"},
            ],
        }
    )
    monkeypatch.setattr("capability_catalogue.catalogue.load_catalogue", lambda folder: catalogue)

    facts = catalogue_facts(Path("capabilities"))

    assert {name: (fact.tools, fact.evidence) for name, fact in facts.items()} == {
        "jobs": (("jobs.start",), ("jobs/service.py",)),
        "build": (("model.build",), ()),
    }


def a_harness(root: Path, task_ids: Sequence[str]) -> Path:
    """A harness worktree with its own agent tasks, ``task_ids``, each a copy of the checkout's A06 under another
    id, and a stub agent suite: ``python -m release_eval`` writes the file it ran from and the tasks beside it."""
    package = root / "tools" / "eval" / "release_eval"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(
        "import json, pathlib, sys\n"
        "tasks = pathlib.Path(__file__).parents[1] / 'agent' / 'tasks'\n"
        "out = pathlib.Path(sys.argv[2]).parent / 'ran.json'\n"
        "out.write_text(json.dumps({'file': __file__, 'tasks': sorted(p.stem for p in tasks.glob('A*.yaml'))}))\n"
    )
    tasks = root / "tools" / "eval" / "agent" / "tasks"
    tasks.mkdir(parents=True)
    original = (CHECKOUT / "tools" / "eval" / "agent" / "tasks" / "A06.yaml").read_text()
    for task_id in task_ids:
        (tasks / f"{task_id}.yaml").write_text(original.replace("\nid: A06\n", f"\nid: {task_id}\n"))
    return root


def test_the_agent_suite_runs_from_the_selected_harness_not_the_invoking_checkout(tmp_path: Path) -> None:
    harness = a_harness(tmp_path / "harness", ["A90", "A91"])
    installation = Installation(tmp_path / "venv", tmp_path / "suite", Round(tmp_path).manifest())
    manifest = tmp_path / "round" / "manifest.json"
    manifest.parent.mkdir()
    built = agents_step(installation, manifest, tmp_path, harness)

    subprocess.run(  # noqa: S603
        [str(part) for part in built.argv], cwd=built.placement.cwd, env=built.placement.env, check=True
    )
    ran = json.loads((tmp_path / "round" / "ran.json").read_text())

    assert Path(ran["file"]).is_relative_to(harness)
    assert ran["tasks"] == ["A90", "A91"]


def test_the_agent_plan_lists_the_tasks_of_the_selected_harness_and_each_required_task_it_lacks(
    tmp_path: Path,
) -> None:
    """The harness's own tasks are planned to run, and each task a release requires that it holds no file for is
    planned required but not covered, so an older harness never drops one."""
    harness = a_harness(tmp_path / "harness", ["A90", "A91"])

    write_plan(tmp_path / "round", harness)

    planned = [
        json.loads(line)
        for line in (tmp_path / "round" / "agent-plan" / "plan.jsonl").read_text().splitlines()
    ]
    assert planned == [
        {"case": "A90", "kind": "agent"},
        {"case": "A91", "kind": "agent"},
        *(
            {"case": task, "kind": "agent", "required": True, "missing": MISSING_TASK}
            for task in REQUIRED_TASKS
        ),
    ]


def test_the_simple_step_runs_the_simple_suite_from_the_worktree_on_the_candidates_interpreter(
    tmp_path: Path,
) -> None:
    installation = Installation(tmp_path / "venv", tmp_path / "suite", Round(tmp_path).manifest())
    worktree = tmp_path / "scratch" / "harness"

    built = simple_step(installation, worktree, tmp_path / "round", "d" * 64)

    assert built.argv[:3] == [installation.python, "-m", "pytest"]
    assert built.argv[-2:] == ["-m", "eval_smoke and not fuzz"]
    environment = built.placement.env or {}
    assert environment["BENCHHAND_EVAL_INSTALLED"] == "1"
    assert (environment[SUITE_DIR_VARIABLE], environment[DIGEST_VARIABLE]) == (
        str(tmp_path / "round" / "simple"),
        "d" * 64,
    )
    assert built.placement.cwd == worktree


PLAN = {
    "simple": ["tests/test_cli_wide.py::test_a"],
    "fuzz": ["tests/fuzz/test_f09.py::test_a"],
    "cells": {"F9/a": 1},
}


def a_tag_tree(files: dict[str, str], shown: list[str]) -> object:
    """``git show <commit>:<path>`` on a tree of ``files``, each object it shows appended to ``shown``."""

    def command(argv: Sequence[str | Path], cwd: Path) -> str:
        assert [str(part) for part in argv[:2]] == ["git", "show"]
        shown.append(str(argv[2]))
        path = str(argv[2]).partition(":")[2]
        if path not in files:
            raise CommandFailedError(f"{path} isn't in the tree")
        return files[path]

    return command


def test_the_frozen_plan_is_the_tags_scope_and_plan_files(tmp_path: Path) -> None:
    shown: list[str] = []
    files = {
        "docs/phases/rc10-eval-fuzz.md": DOCUMENT,
        "docs/phases/rc10-eval-fuzz.plan.json": json.dumps(PLAN),
    }

    scopes: list[tuple[str, ...]] = []

    def planned(scope: tuple[str, ...]) -> list[str]:
        scopes.append(scope)
        return ["jobs-start", "mcp-serve", "jobs-start"]

    frozen = frozen_plan("a" * 40, "rc10", planned, a_tag_tree(files, shown))  # type: ignore[arg-type]

    assert frozen == {
        "scope": ["record-store", "job-service", "mcp-server"],
        **PLAN,
        "flags": ["jobs-start", "mcp-serve"],
    }
    assert scopes == [("record-store", "job-service", "mcp-server")]
    assert shown == [
        f"{'a' * 40}:docs/phases/rc10-eval-fuzz.md",
        f"{'a' * 40}:docs/phases/rc10-eval-fuzz.plan.json",
    ]


def test_a_flag_that_is_no_flag_name_stops_the_round() -> None:
    files = {
        "docs/phases/rc10-eval-fuzz.md": DOCUMENT,
        "docs/phases/rc10-eval-fuzz.plan.json": json.dumps(PLAN),
    }

    with pytest.raises(PlanError):
        frozen_plan("a" * 40, "rc10", lambda scope: [""], a_tag_tree(files, []))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("plan", "error"),
    [
        (None, CommandFailedError),
        ("{not json", PlanError),
        (json.dumps({"simple": PLAN["simple"], "cells": PLAN["cells"]}), PlanError),
        (json.dumps(PLAN | {"simple": []}), PlanError),
        (json.dumps(PLAN | {"cells": {"F9/a": True}}), PlanError),
    ],
    ids=["no plan file", "not JSON", "no fuzz cases", "no simple case", "a bool as a budget"],
)
def test_a_tag_without_a_usable_frozen_plan_stops_the_round(plan: str | None, error: type) -> None:
    files = {"docs/phases/rc10-eval-fuzz.md": DOCUMENT}
    if plan is not None:
        files["docs/phases/rc10-eval-fuzz.plan.json"] = plan

    with pytest.raises(error):
        frozen_plan("a" * 40, "rc10", lambda scope: [], a_tag_tree(files, []))  # type: ignore[arg-type]


def test_a_standalone_agent_run_on_another_benchhand_is_refused_before_it_writes(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    for path in sorted((fixture.folder / "agents").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (fixture.folder / "agents").rmdir()
    other = tmp_path / "other" / "benchhand"

    code = main(
        ["agents", str(fixture.folder / "manifest.json"), "--benchhand", str(other), "--task", "none"]
    )

    assert code == 2
    assert not (fixture.folder / "agents").exists()


def test_the_rounds_agent_step_over_agent_output_already_there_does_not_complete(tmp_path: Path) -> None:
    fixture = Round(tmp_path, steps={"simple": "complete", "fuzz": "complete"}).write()
    installation = Installation(tmp_path / "venv", tmp_path / "suite", fixture.manifest())
    built = agents_step(installation, fixture.folder / "manifest.json", tmp_path, CHECKOUT)

    states = run_steps([built], fixture.folder, fixture.digest())

    assert states == {"agents": "failed"}
    report = build_report(fixture.folder)
    assert report.steps["agents"] == "failed"
    assert not report.verdict.clean

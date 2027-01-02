# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F8 concurrent edits (spec 017 FR-027, FR-034, US6 scenario 2, research R10).

The write tools are those the published registry gives ``write`` access. A cell runs where the competing save or
session reaches the tool's write (``release_eval.coverage.F8_REACHING``): ``record.edit`` on the v8 seed
(``v8_seed_project``), through the debug entry on ``benchhand mcp``'s edge, runs the three scripted orderings of an
editor's save of the file it edits, before its reads, at its write boundary (the one-path write's first fault
point, after its reads) and after its write, each with its expected result; then random delays within the call
(``release_eval.concurrent_edits``). ``record.edit`` keeps every completed save whole, so a lost save fails even with a
conflict finding. Two stdio sessions that initialise the v8 project at once are checked to read one project id, but
their cell is retired: two inits one after the other give what two that overlap give. Every other F8 cell is retired,
named not covered in the round's report (``coverage.uncovered``), and skipped by name: a tool still a stub names its
bead, a tool behind a release flag that is off by default names the flag, and a tool in ``UNSEEDED`` says why no seed
reaches its write.

The write tools are discovered on that v8 edge (``f08_offered``). A tool the published registry holds but the edge
hides, one whose descriptor doesn't set ``v8_layout``, is skipped by its retired cell's name. ``release.approve`` and
``release.compose`` find no open project on a v8 folder that was never opened, before any write. Their scripted
orderings stay as refusal cases (``REFUSALS``): each keeps the editor's save whole, and none is credited as a cell,
since no write was raced. On the prototype's seed the CLI's edge refuses the folder itself with
``project.old_layout`` before it binds or writes anything, so no call there reaches a tool."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import tomllib
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import INIT_UNCONFIRMED
from hypothesis import given, settings
from hypothesis import strategies as st
from release_eval import concurrent_edits
from release_eval.boundary import ProjectCopies
from release_eval.budget import (
    BudgetCounter,
    CellBudget,
    Deadline,
    ExampleSource,
    UncoveredCellError,
    active_profile,
    cap_seconds,
    target_budget,
)
from release_eval.concurrent_edits import (
    SCRIPTED,
    WINDOW_SHARE,
    EditCell,
    EditorSave,
    Ordering,
    TwoSessionCell,
    WriteToolSeed,
    call_window,
    save_problem,
)
from release_eval.coverage import F8_REACHING, uncovered
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, WorkerReply
from release_eval.oracles import CallLimit, CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.results import RETIRED_SKIP
from release_eval.round_plugin import assert_finished
from release_eval.runner import ContainedRun, Lane
from test_f01_tool_arguments import ENTRIES, OFF_FLAGS, STUB_BEADS, V8_PROJECT, seed_arguments, stdio_caller

pytestmark = pytest.mark.fuzz

WRITE_TOOLS = sorted(name for name, entry in ENTRIES.items() if entry["descriptor"]["access"] == "write")
_FLOW_MOVES = (
    "it writes benchhand.toml, and decisions/ for a loop back, of a v8 project, and the F8 seed holds design/, the "
    "prototype's layout, where the call ends in flow.migration.no_project before any write; its editor-save orderings "
    "run on a v8 project in packages/benchhand-core/tests/flow/: an editor's save before the write in "
    "test_advisory_flow.py and an editor's decision while a loop back is interrupted in test_loop_back_kills.py "
    "(bead bhn-ni4ib.38)"
)
_DECISIONS = (
    "it writes decisions/ of a v8 project, and the F8 seed holds design/, the prototype's layout, where the call ends "
    "in decision.no_project before any write; its editor-save orderings run on a v8 project in "
    "packages/benchhand-core/tests/project/: a save before the read in test_decision_write.py, a save or a move "
    "during the write, at plan.synced, classified and displaced, in test_decision_races.py, and a save after the "
    "install and during the next open's recovery in test_decision_kills.py (bead bhn-gp6tx.13)"
)
UNSEEDED = {
    "jobs.cancel": (
        "it writes only the job journal, never a project file an editor saves, and the debug entry runs no job "
        "service, so the call ends in jobs.journal_unavailable before any write; a cancel's own cases are in "
        "packages/benchhand-core/tests/api/test_job_operations.py"
    ),
    "machine.edit": (
        "it writes the user's machine library, outside the project, and the worker's host has no home folder, so the "
        "call ends in machine.library_unavailable before any write; the editor-save orderings run on the library in "
        "packages/benchhand-core/tests/machines"
    ),
    "machine.new": (
        "it writes the user's machine library, outside the project, and the worker's host has no home folder, so the "
        "call ends in machine.library_unavailable before any write; the editor-save orderings run on the library in "
        "packages/benchhand-core/tests/machines"
    ),
    "model.build": (
        "the seeded project is the prototype's layout, which no open records (C-33), so the call ends in "
        "project.old_layout before it starts a job or writes; a build's own cases run on a v8 project in "
        "packages/benchhand-core/tests/api/test_build_tools.py and packages/benchhand/tests/api/test_server_build.py"
    ),
    "model.export": (
        "the seeded project is the prototype's layout, whose sealed versions no tool reads after M5.7 slice (e), so "
        "the call ends in kernel.version_unknown before it writes exports/; an export's own cases are in "
        "packages/benchhand-core/tests/api/test_model_tools.py"
    ),
    "record.edit": (
        "the seeded project is the prototype's layout, which no open records (C-33), so the call ends in "
        "project.old_layout before any write; the editor-save orderings run on a v8 project in "
        "packages/benchhand-core/tests/record/test_record_edit_tool.py"
    ),
    "record.approve_decision": _DECISIONS,
    "record.write_decision": _DECISIONS,
    "record.write_exploration": (
        "it writes explorations/ of a v8 project, and the seeded project is the prototype's layout, so the call ends "
        "in decision.no_project before any write; its editor-save and folder-move orderings run on a v8 project in "
        "packages/benchhand-core/tests/project/test_exploration_write.py and its kills in "
        "test_exploration_write_kills.py (bead bhn-bn3w.9.28)"
    ),
    "flow.advance": _FLOW_MOVES,
    "flow.loop_back": _FLOW_MOVES,
    "version.delete": (
        "it writes only refs in the repository, never a file an editor saves, and the seeded project is the "
        "prototype's layout, which no open records (C-33), so the call ends in project.old_layout before any write; "
        "a delete's own cases, its kills and its race with a release, are in "
        "packages/benchhand-core/tests/project/test_delete.py and tests/release/test_release_delete.py (M5.3)"
    ),
    "release.withdraw": (
        "it deletes only the pending release ref, never a file an editor saves, and the seeded project is the "
        "prototype's layout, so the call ends in release.no_project before any write; its own cases are in "
        "packages/benchhand-core/tests/release/test_release_delete.py (M5.3)"
    ),
    "version.restore": (
        "the seeded project is the prototype's layout, which no open records (C-33), so the call ends in "
        "project.old_layout before any write; the editor-save orderings of a restore run on a v8 project in "
        "packages/benchhand-core/tests/project/test_restore.py"
    ),
    "version.save": (
        "the seeded project is the prototype's layout, which no open records (C-33), so the call ends in "
        "project.old_layout before any write; the editor-save orderings of a save run on a v8 project in "
        "packages/benchhand-core/tests/project/test_named_save.py"
    ),
    "write.replay": (
        "the seeded project is the prototype's layout, which no open records (C-33), so the call ends in "
        "project.old_layout before any write; the editor-save orderings of a replay run on a v8 project in "
        "packages/benchhand-core/tests/project/test_write_plan_editors.py, and over MCP and the CLI in "
        "packages/benchhand/tests/api/test_server_replay.py and test_cli_replay.py"
    ),
}
"""The write tools whose body is built and whose F8 seed is still owed, with why. Each is skipped by name, never
dropped: a write tool in neither this map nor ``SEEDS`` fails."""


def finding_codes(envelope: Mapping[str, Any] | None) -> list[Any] | None:
    """The finding codes of ``envelope``, in order; None when it is missing or its ``findings`` aren't a list of
    findings, which the contract oracle (O3) judges: an intended check gives a mismatch for it, never raises."""
    findings = None if envelope is None else envelope.get("findings")
    if not isinstance(findings, list) or not all(isinstance(finding, dict) for finding in findings):
        return None
    return [finding.get("code") for finding in findings]


OLD_LAYOUT = "project.old_layout"
NO_PROJECT = "release.no_project"


def no_project_error(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """``release.approve`` or ``release.compose`` on a v8 folder that was never opened: it finds no open project, so
    it ends in ``release.no_project`` before it reads a version or writes anything, whatever the ordering."""
    got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
    return (
        None
        if got == ("error", [NO_PROJECT])
        else f"the release tool gave {got}, not an error with {NO_PROJECT}"
    )


REFUSALS = {
    "release.approve": WriteToolSeed(
        tool="release.approve",
        arguments=seed_arguments("release.approve"),
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={ordering: no_project_error for ordering in Ordering},
    ),
    "release.compose": WriteToolSeed(
        tool="release.compose",
        arguments=seed_arguments("release.compose"),
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={ordering: no_project_error for ordering in Ordering},
    ),
}
"""The refusal cases through the debug entry on ``benchhand mcp``'s edge, on a copy of ``V8_PROJECT``, a v8 folder
that was never opened: each reaches its tool, refuses before it writes, in every ordering, and the editor's save of
``requirements.toml`` stays whole. None is a cell, and none spends budget. ``release.approve`` and
``release.compose`` find no open project there, so each ends in ``release.no_project`` before it reads a version or
writes anything. The approval of a saved version and its compose run on a v8 project in
``packages/benchhand-core/tests/release``.

``project.open``'s refusal of the prototype's layout is the CLI edge's now: the edge refuses the folder with
``project.old_layout`` before it binds (``test_the_cli_edge_refuses_the_prototype_s_layout_before_any_call``). The
concurrent-init rule, one id with a winner and a reuser that reads the winner's id, is the two-session cell's, on the
v8 project, and the real-git overlapping-init tests' (``packages/benchhand-core/tests/project/test_open.py``)."""
EDIT_PATH = "requirements.toml"
EDIT_START = (V8_PROJECT / EDIT_PATH).read_bytes()
EDIT_TEXT = EDIT_START + b"# edited by record.edit during the release eval (F8)\n"
EDIT_CONFLICT = "write.conflict"


def edit_result(ordering: Ordering) -> Any:
    """``record.edit``'s intended result in ``ordering``: an editor's save before its read or at its write boundary
    makes the file another than the one the edit started from, so the one-path write refuses with
    ``write.conflict`` and leaves the save; after its write, the edit has landed, ``ok``; a random save is either."""
    allowed = {
        Ordering.before: [("refused", [EDIT_CONFLICT])],
        Ordering.during: [("refused", [EDIT_CONFLICT])],
        Ordering.after: [("ok", [])],
        Ordering.random: [("ok", []), ("refused", [EDIT_CONFLICT])],
    }[ordering]

    def check(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
        got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
        return None if got in allowed else f"record.edit gave {got}, not one of {allowed}"

    return check


SEEDS = {
    "record.edit": WriteToolSeed(
        tool="record.edit",
        arguments={
            "path": EDIT_PATH,
            "start": hashlib.sha256(EDIT_START).hexdigest(),
            "text": EDIT_TEXT.decode(),
        },
        save_path=EDIT_PATH,
        conflict_codes=frozenset({EDIT_CONFLICT}),
        intended={ordering: edit_result(ordering) for ordering in Ordering},
        keeps_save=True,
    ),
}
"""Each write tool's F8 fixture on the v8 seed: its arguments, the file the editor saves, its conflict finding and
the intended result of each ordering. ``record.edit`` edits the file the editor saves, from the seed's bytes of it,
so every ordering races its one-path write: the write's re-check of the file at its boundary refuses a save that
landed first, and an edit that landed first is the earlier version of the save that follows it."""
assert set(SEEDS) == set(F8_REACHING["interleaving"])
TWO_SESSION_SEEDS = {
    "project.open": WriteToolSeed(
        tool="project.open",
        arguments={"init": True},
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={},
    ),
}
"""The two-session fixture, which runs on ``V8_PROJECT``, whose ``benchhand.toml`` has no project id: two sessions
initialising the folder at once while the editor saves its ``requirements.toml``. ``intended`` is empty: the cell
judges the editor's save, that a session wrote, and the oracles, not an ordering's result. Its cell is retired
(``coverage.uncovered``): two inits one after the other meet it as two that overlap."""
assert not F8_REACHING["two_session"]
WRITTEN = {"record.edit": [], "release.approve": [], "release.compose": []}
"""The files each scripted tool writes through ``write_atomic`` on its seed, which the scripted orderings observe.
``record.edit``'s one-path write installs its file by a link, not ``write_atomic``, so none is listed."""
LANDED = {Ordering.before: "before", Ordering.during: "write", Ordering.after: "after"}
"""Where each scripted save lands for a tool that reaches its write: ``during`` at its write boundary."""
STATUS = {
    ("record.edit", Ordering.before): "refused",
    ("record.edit", Ordering.during): "refused",
    ("record.edit", Ordering.after): "ok",
}
"""The envelope status of a credited scripted ordering's call. A refusal case's is ``error``."""
REACHES_WRITE = frozenset(SEEDS)


def landed_at(tool: str, ordering: Ordering) -> str:
    """Where ``ordering``'s save lands for ``tool``: a tool that refuses before its write has no write boundary, so
    ``during`` lands at the call's return."""
    return LANDED[ordering] if tool in REACHES_WRITE or ordering is not Ordering.during else "return"


@pytest.fixture(scope="session")
def f08_offered(v8_worker: DebugWorker, v8_seed_project: Path) -> list[str]:
    """The tools the debug entry offers on ``benchhand mcp``'s edge over the v8 seed, where F8's cells run."""
    offered = v8_worker.offered(v8_seed_project, 60.0)
    assert offered is not None, "the debug worker gave no tool list"
    return offered


def skip_or_fail(tool: str, offered: list[str], kind: str) -> None:
    """Skip the retired cell of ``tool`` and ``kind``, naming why: a stub's bead, an off release flag, an
    ``UNSEEDED`` reason or the coverage registry's; fail a write tool missing for no known reason."""
    if tool in STUB_BEADS:
        pytest.skip(f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}")
    flag = ENTRIES[tool]["descriptor"].get("flag")
    if flag in OFF_FLAGS:
        pytest.skip(f"{tool} is behind the release flag {flag}, off by default")
    if tool not in offered:
        _skip_hidden(tool, kind)
        pytest.fail(f"{tool} isn't offered on surface debug, and no flag or stub bead says why")
    if tool in UNSEEDED:
        pytest.skip(f"{tool}: {UNSEEDED[tool]}")
    case = f"F8/{tool}/{kind}"
    if case in uncovered():
        pytest.skip(f"{RETIRED_SKIP}{case} is not covered: {uncovered()[case]}")
    pytest.fail(f"the write tool {tool} has no F8 {kind} seed and no reason it needs none")


HIDDEN = (
    "the edge F8 runs on, benchhand mcp's over a v8 project, hides it: its descriptor doesn't set v8_layout"
)


def _skip_hidden(tool: str, kind: str) -> None:
    """Skip, by its retired cell's name, the cell of a write tool the v8 edge hides: no call there reaches it."""
    case = f"F8/{tool}/{kind}"
    if ENTRIES[tool]["descriptor"].get("v8_layout") is not True and case in uncovered():
        pytest.skip(f"{RETIRED_SKIP}{case} is not covered: {HIDDEN}")


def require_seed(tool: str, offered: list[str], seeds: Mapping[str, WriteToolSeed] = SEEDS) -> WriteToolSeed:
    """The tool's F8 seed of ``seeds`` when its cell is credited; otherwise skip its retired cell naming why, or
    fail."""
    kind = "two_session" if seeds is TWO_SESSION_SEEDS else "interleaving"
    if tool in seeds and tool in F8_REACHING[kind]:
        return seeds[tool]
    skip_or_fail(tool, offered, kind)
    raise AssertionError("unreachable")


def edit_cell(
    case_id: str, seed: WriteToolSeed, caller: Any, copies: ProjectCopies, deadline: Deadline | None = None
) -> EditCell:
    return EditCell(case_id, seed, caller, copies, declared_limit(seed.tool, None), deadline)


@pytest.fixture
def unopened_copies(tmp_path: Path) -> ProjectCopies:
    """A v8 folder that was never opened, which the release tools reach on ``benchhand mcp``'s edge."""
    return ProjectCopies.plant(tmp_path, V8_PROJECT)


@pytest.fixture
def v8_copies(tmp_path: Path, v8_seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, v8_seed_project)


SAVED_TAIL = b"# saved by the editor during the release eval (F8)\n"


# The scripted orderings (R10)


@pytest.mark.parametrize("ordering", SCRIPTED)
def test_record_edit_s_scripted_ordering_reaches_its_write_and_keeps_the_save(
    ordering: Ordering, v8_worker: DebugWorker, v8_copies: ProjectCopies
) -> None:
    seed = SEEDS["record.edit"]
    cell = edit_cell(f"F8/record.edit/{ordering}", seed, v8_worker, v8_copies)

    example = cell.run_example({"ordering": ordering.value}, 1)

    assert example.judged.failure is None, example.judged.detail
    assert example.envelope is not None
    assert example.envelope["status"] == STATUS["record.edit", ordering], example.envelope
    assert example.landed["at"] == landed_at("record.edit", ordering)
    assert example.final == EDIT_START + SAVED_TAIL


def test_record_edit_with_no_competing_save_commits_its_edit(
    v8_worker: DebugWorker, v8_copies: ProjectCopies
) -> None:
    """The seed reaches its write: with no save, the edit lands whole, so an ordering that refuses was raced."""
    v8_copies.reset()

    _, envelope = v8_worker.call_envelope(
        v8_copies.work, "record.edit", json.dumps(SEEDS["record.edit"].arguments), 60.0
    )

    assert envelope is not None
    assert (envelope["status"], finding_codes(envelope)) == ("ok", [])
    assert (v8_copies.work / EDIT_PATH).read_bytes() == EDIT_TEXT


@pytest.mark.parametrize("ordering", SCRIPTED)
@pytest.mark.parametrize("tool", sorted(REFUSALS))
def test_a_refusal_case_keeps_the_save_whole_and_is_no_cell(
    tool: str,
    ordering: Ordering,
    v8_worker: DebugWorker,
    unopened_copies: ProjectCopies,
) -> None:
    seed = REFUSALS[tool]
    cell = edit_cell(f"F8/{tool}/{ordering}", seed, v8_worker, unopened_copies)

    example = cell.run_example({"ordering": ordering.value}, 1)

    assert example.judged.failure is None, example.judged.detail
    assert example.envelope is not None
    assert example.envelope["status"] == "error", example.envelope
    assert example.landed["at"] == landed_at(tool, ordering)
    assert sorted(example.landed["written"]) == WRITTEN[tool]
    assert example.final == (unopened_copies.seed / seed.save_path).read_bytes() + SAVED_TAIL
    assert f"F8/{tool}/interleaving" in uncovered()


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize("tool", ["project.open", "release.approve", "release.compose"])
def test_the_cli_edge_refuses_the_prototype_s_layout_before_any_call(
    tool: str, debug_worker: DebugWorker, stampable_project: Path, tmp_path: Path
) -> None:
    """The prototype's seed holds design/ and .benchhand/sealed/: the CLI's edge refuses the folder with the
    opener's ``project.old_layout`` before it binds, so no write tool is reached and nothing is written."""
    copies = ProjectCopies.plant(tmp_path, stampable_project)
    copies.reset()
    before = _tree(copies.work)

    reply = debug_worker.call(copies.work, tool, json.dumps(seed_arguments(tool)), 60.0)

    refused = (reply.message or {}).get("edge_failed")
    assert refused is not None, reply
    assert [finding["code"] for finding in refused["findings"]] == [OLD_LAYOUT]
    assert "envelope" not in (reply.message or {})
    assert _tree(copies.work) == before


class DropsTheSave:
    """A fixture write tool: the real call, after which it puts the file's earlier bytes back whole, as a tool that
    writes a stale copy over the editor's completed save, with no conflict finding."""

    def __init__(self, worker: DebugWorker) -> None:
        self._worker = worker

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply:
        target = project / save["path"]
        earlier = target.read_bytes()
        reply = self._worker.call_saving(project, tool, arguments, save, deadline_seconds)
        target.write_bytes(earlier)
        return reply


@pytest.mark.parametrize("ordering", SCRIPTED)
def test_f8_fails_a_fixture_that_drops_a_completed_save_with_no_conflict_finding(
    ordering: Ordering, v8_worker: DebugWorker, v8_copies: ProjectCopies
) -> None:
    seed = replace(SEEDS["record.edit"], conflict_codes=frozenset())
    cell = edit_cell(f"F8/fixture/{ordering}", seed, DropsTheSave(v8_worker), v8_copies)

    judged = cell.check({"ordering": ordering.value}, 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O4", "P0")
    assert judged.detail == f"the completed save of {EDIT_PATH} was lost with no conflict finding"


FIXTURE_CONFLICT = "version.record_changed"
"""The conflict finding the mixing fixture adds, a registered code, and the conflict code of its seed."""


class MixesTheSave:
    """A fixture write tool: the real call, after which the file holds the start of the editor's save over its
    earlier bytes' end, a mix of the two versions, and the call's envelope carries a conflict finding."""

    def __init__(self, worker: DebugWorker) -> None:
        self._worker = worker

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply:
        target = project / save["path"]
        earlier = target.read_bytes()
        reply = self._worker.call_saving(project, tool, arguments, save, deadline_seconds)
        target.write_bytes(earlier + save["text"].encode()[len(earlier) : len(earlier) + 10])
        message = dict(reply.message or {})
        envelope = dict(message["envelope"])
        envelope["findings"] = [
            *envelope.get("findings", []),
            {
                "code": FIXTURE_CONFLICT,
                "severity": "error",
                "message": "the record moved",
                "subject": "record",
            },
        ]
        return WorkerReply(reply.run, {**message, "envelope": envelope})


@pytest.mark.parametrize("ordering", SCRIPTED)
def test_f8_fails_a_mixed_file_even_with_a_conflict_finding(
    ordering: Ordering, v8_worker: DebugWorker, v8_copies: ProjectCopies
) -> None:
    seed = replace(SEEDS["record.edit"], conflict_codes=frozenset({FIXTURE_CONFLICT}))
    cell = edit_cell(f"F8/mixed/{ordering}", seed, MixesTheSave(v8_worker), v8_copies)

    example = cell.run_example({"ordering": ordering.value}, 1)

    assert example.judged.failure is not None
    assert (example.judged.failure.oracle, example.judged.failure.severity) == ("O4", "P0")
    assert example.judged.detail == (
        f"{EDIT_PATH} holds a mix of versions, neither the save nor its earlier bytes"
    )


def test_a_file_that_mixes_the_save_and_its_earlier_bytes_fails() -> None:
    save = EditorSave("design/a.yaml", b"one\ntwo\n", b"one\ntwo\nthree\n")

    assert save_problem(save, b"one\ntwo\nthr", conflict=True) == (
        "design/a.yaml holds a mix of versions, neither the save nor its earlier bytes"
    )
    assert save_problem(save, b"one\ntwo\n", conflict=True) is None


def test_a_random_save_that_lands_after_the_call_returned_leaves_the_example_unobserved(
    v8_worker: DebugWorker, v8_copies: ProjectCopies
) -> None:
    seed = SEEDS["record.edit"]
    cell = edit_cell("F8/record.edit/interleaving", seed, v8_worker, v8_copies)

    example = cell.run_example({"ordering": "random", "delay": 3.0}, 1)

    assert example.landed["at"] == "timer after return"
    assert example.judged.failure is None
    assert example.judged.results[OracleId.O4].outcome is Outcome.incomplete


@pytest.mark.parametrize("check", [no_project_error, edit_result(Ordering.random)])
@pytest.mark.parametrize(
    "envelope",
    [
        {"status": "refused"},
        {"status": "refused", "findings": None},
        {"status": "refused", "findings": ["x"]},
    ],
    ids=["no findings", "findings null", "finding not an object"],
)
def test_an_intended_check_gives_a_mismatch_for_a_malformed_envelope_never_raises(
    check: Any, envelope: dict[str, Any]
) -> None:
    """O3 judges the malformed envelope; an ordering's expectation must still return, so ``first_failure`` records
    the schema violation."""
    assert check(None, envelope) is not None


def test_a_lost_save_with_a_conflict_finding_and_a_kept_save_pass() -> None:
    save = EditorSave("design/a.yaml", b"one\n", b"one\ntwo\n")

    assert save_problem(save, b"one\n", conflict=True) is None
    assert save_problem(save, b"one\n", conflict=True, kept=True) == (
        "the completed save of design/a.yaml was lost, though the call's conflict finding keeps it"
    )
    assert save_problem(save, b"one\ntwo\n", conflict=False) is None
    assert save_problem(save, b"one\n", conflict=False) == (
        "the completed save of design/a.yaml was lost with no conflict finding"
    )


# Random delays within the call, and two sessions


def build_f08_run(
    worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    counter: BudgetCounter,
    seed: int,
) -> FuzzRun:
    """One random-interleaving cell per seeded write tool, under the target's one cap."""
    deadline = Deadline.after(cap_seconds(active_profile(), "F8"))
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F8", "interleaving")

    def make(case: str) -> FuzzCell:
        tool = case.removeprefix("F8/").removesuffix("/interleaving")
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f08-cell"), seed_project)
        cell = edit_cell(case, SEEDS[tool], worker, copies, deadline)
        WINDOWS[case] = call_window(worker, SEEDS[tool], copies, cell.limit.seconds)
        return FuzzCell(
            target="F8",
            cell=case,
            budget=counter.cell(case, budget),
            check=cell.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F8", index),
            seed=seed,
            deadline=deadline,
            skip_unobserved=True,
        )

    return FuzzRun("F8", frozenset(f"F8/{tool}/interleaving" for tool in SEEDS), make)


@pytest.fixture(scope="session")
def f08_run(
    request: pytest.FixtureRequest,
    v8_worker: DebugWorker,
    v8_seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F8 interleaving cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f08_run(
        v8_worker,
        v8_seed_project,
        tmp_path_factory,
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
    )


WINDOWS: dict[str, float] = {}
"""The seconds of each cell's shortest timed call, which its random delays are drawn within."""


def random_saves(window: float) -> st.SearchStrategy[dict[str, Any]]:
    """Random saves whose delay is within ``WINDOW_SHARE`` of the call's ``window``: one that lands after the call
    returned is an unobserved example, which fails the cell, so the delays follow the machine's own speed."""
    return st.fixed_dictionaries(
        {
            "ordering": st.just("random"),
            "delay": st.floats(min_value=0.0, max_value=WINDOW_SHARE * window, allow_nan=False),
        }
    )


TWO_SESSION_DELAYS = st.fixed_dictionaries(
    {"delay": st.floats(min_value=0.0, max_value=0.5, allow_nan=False)}
)


class TimedCaller:
    """A fixture write tool that takes ``seconds`` and reports where a random save's timer would land, as the
    worker does: during the call, or after it returned."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def landing(self, delay: float) -> str:
        return "timer" if delay < self.seconds else "timer after return"

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply:
        time.sleep(self.seconds)
        return WorkerReply(ContainedRun(None, self.seconds, 0, b"", b"", 0, returncode=None), None)


def every_delay_lands(caller: TimedCaller, strategy: st.SearchStrategy[dict[str, Any]]) -> None:
    @settings(max_examples=200, derandomize=True, database=None)
    @given(strategy)
    def check(value: dict[str, Any]) -> None:
        assert caller.landing(value["delay"]) == "timer"

    check()


def test_the_random_delays_follow_a_fast_call_so_no_save_lands_after_it_returned(
    v8_copies: ProjectCopies,
) -> None:
    fast = TimedCaller(0.05)

    window = call_window(fast, SEEDS["record.edit"], v8_copies, 30.0)

    assert window >= 0.05  # the call itself took its 0.05 s
    every_delay_lands(fast, random_saves(window))
    assert WINDOW_SHARE == 0.8


def test_delays_that_ignore_the_call_s_speed_let_saves_land_after_a_fast_call_returned() -> None:
    fixed_range = st.fixed_dictionaries(
        {"ordering": st.just("random"), "delay": st.floats(min_value=0.0, max_value=0.15, allow_nan=False)}
    )

    with pytest.raises(AssertionError):
        every_delay_lands(TimedCaller(0.05), fixed_range)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_f08_interleaving_cell(tool: str, f08_offered: list[str], f08_run: FuzzRun, round_dir: Path) -> None:
    require_seed(tool, f08_offered, SEEDS)
    cell = f08_run.cell(f"F8/{tool}/interleaving")

    cell.generate(random_saves(WINDOWS[cell.cell]))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_f08_two_sessions_on_one_project(
    tool: str,
    f08_offered: list[str],
    tmp_path: Path,
    round_dir: Path,
    request: pytest.FixtureRequest,
) -> None:
    seed = require_seed(tool, f08_offered, TWO_SESSION_SEEDS)
    copies = ProjectCopies.plant(tmp_path, V8_PROJECT)
    lane: Lane = request.getfixturevalue("lane")
    scratch_root: Path = request.getfixturevalue("scratch_root")
    first, second = stdio_caller(lane, scratch_root), stdio_caller(lane, scratch_root)
    case = f"F8/{tool}/two_session"
    counter: BudgetCounter = request.getfixturevalue("fuzz_budget")
    check = TwoSessionCell(
        case,
        seed,
        (first, second),
        copies,
        declared_limit(tool, None),
    )
    cell = FuzzCell(
        target="F8",
        cell=case,
        budget=counter.cell(
            case, target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F8", "two_session")
        ),
        check=check.check,
        applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F8", index),
        seed=request.getfixturevalue("fuzz_seed"),
    )
    try:
        cell.generate(TWO_SESSION_DELAYS)
        written = cell.finish(round_dir)
    finally:
        first.close()
        second.close()

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


def test_two_stdio_sessions_that_init_one_project_at_once_read_one_project_id(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """Each session's first ``init`` is refused as unconfirmed, as a server's is (bead bhn-4qttp), and both are
    refused before either confirms, so the two confirmed calls race on a folder that holds no project yet."""
    copies = ProjectCopies.plant(tmp_path, V8_PROJECT)
    lane: Lane = request.getfixturevalue("lane")
    scratch_root: Path = request.getfixturevalue("scratch_root")
    sessions = [stdio_caller(lane, scratch_root), stdio_caller(lane, scratch_root)]
    arguments = json.dumps(TWO_SESSION_SEEDS["project.open"].arguments)
    refusals: list[dict[str, Any] | None] = [None, None]
    envelopes: list[dict[str, Any] | None] = [None, None]
    both_refused = threading.Barrier(2, timeout=90.0)

    def call(index: int) -> None:
        refusals[index] = refused = sessions[index].call_envelope(
            copies.work, "project.open", arguments, 60.0
        )[1]
        both_refused.wait()
        if refused is None or not refused.get("next_actions"):
            return
        confirmed = json.dumps(refused["next_actions"][0]["arguments"])
        envelopes[index] = sessions[index].call_envelope(copies.work, "project.open", confirmed, 60.0)[1]

    threads = [threading.Thread(target=call, args=(index,)) for index in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120.0)
    finally:
        for session in sessions:
            session.close()

    for refused in refusals:
        assert refused is not None
        # The audit never waits for a lock (FR-068): two refusals at once may add its warning, never an error.
        errors = [finding["code"] for finding in refused["findings"] if finding["severity"] == "error"]
        assert errors == [INIT_UNCONFIRMED], refused
        [action] = refused["next_actions"]
        assert (action["tool"], action["needs_user"]) == ("project.open", True), action
    assert [envelope["status"] if envelope else None for envelope in envelopes] == ["ok", "ok"]
    ids = {envelope["payload"]["project_id"] for envelope in envelopes if envelope}
    assert ids == {
        tomllib.loads((copies.work / "benchhand.toml").read_text(encoding="utf-8"))["project"]["id"]
    }


def test_a_two_session_example_serialises_the_arguments_before_it_reads_the_delay(
    v8_copies: ProjectCopies,
) -> None:
    """The arguments that can't be serialised are the first error, and no session is called."""
    called: list[str] = []

    class Records:
        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any] | None]:
            called.append(tool)
            return ContainedRun(None, 0.0, 0, b"", b"", 0, returncode=0), None

    seed = replace(TWO_SESSION_SEEDS["project.open"], arguments={"probe": {1}})
    cell = TwoSessionCell(
        "F8/project.open/two_session",
        seed,
        (Records(), Records()),
        v8_copies,
        CallLimit("call", 0.2, None),
    )

    with pytest.raises(TypeError, match="not JSON serializable"):
        cell.check({"delay": "not-a-number"}, 1)

    assert called == []


def test_a_session_that_never_returns_fails_the_two_session_example_within_its_bound(
    v8_copies: ProjectCopies, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    class Hangs:
        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any] | None]:
            release.wait(600.0)  # only the test's end releases a session, far past the wait below
            return ContainedRun(None, 0.0, 0, b"", b"", 0, returncode=0), None

    monkeypatch.setattr(concurrent_edits, "JOIN_MARGIN_SECONDS", 0.2)
    cell = TwoSessionCell(
        "F8/project.open/two_session",
        TWO_SESSION_SEEDS["project.open"],
        (Hangs(), Hangs()),
        v8_copies,
        CallLimit("call", 0.2, None),
    )
    try:
        with ThreadPoolExecutor(1) as pool:
            judged = pool.submit(cell.check, {"delay": 0.0}, 1).result(30.0)  # the sessions are still held
            assert not release.is_set()
    finally:
        release.set()

    assert judged.detail == "a session didn't return within its call's bound"
    assert judged.failure is not None
    assert judged.failure.oracle == "O2"


class Refuses:
    """A session whose every call refuses before it writes, as both sessions of a two-session release call on a
    seed with no saved version do."""

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        envelope = {
            "status": "refused",
            "findings": [{"code": "release.version_unknown", "severity": "error", "message": "no version"}],
        }
        return ContainedRun(None, 0.0, 0, b"", b"", 0, returncode=0), envelope


def test_a_two_session_example_in_which_both_calls_refuse_spends_no_write_budget(
    v8_copies: ProjectCopies,
) -> None:
    check = TwoSessionCell(
        "F8/project.open/two_session",
        TWO_SESSION_SEEDS["project.open"],
        (Refuses(), Refuses()),
        v8_copies,
        CallLimit("call", 5.0, None),
    )
    budget = CellBudget("F8/project.open/two_session", 3)  # retired, so no BudgetCounter gives it one

    judged = check.check({"delay": 0.0}, 1)
    budget.record(ExampleSource.generated, applicable_oracles(CaseKind.fuzz, "F8", 1), judged.results)

    assert judged.results[OracleId.O4].outcome is Outcome.incomplete
    assert judged.results[OracleId.O4].detail == "neither session's call wrote, so no write raced the save"
    assert (budget.counted, budget.incomplete) == (0, 1)


def test_the_skip_of_a_retired_f08_cell_starts_with_the_retired_mark_so_the_round_records_it_retired() -> (
    None
):
    tool, kind = "project.open", "interleaving"
    assert f"F8/{tool}/{kind}" in uncovered()

    with pytest.raises(pytest.skip.Exception) as skipped:
        skip_or_fail(tool, [tool], kind)

    assert str(skipped.value).startswith(f"{RETIRED_SKIP}F8/{tool}/{kind} is not covered: ")


@pytest.mark.parametrize(
    "cell", ["F8/release.approve/two_session", "F8/project.open/interleaving", "F8/project.open/two_session"]
)
def test_a_retired_f08_cell_gets_no_budget(cell: str) -> None:
    with pytest.raises(UncoveredCellError, match=f"{cell} is not covered"):
        BudgetCounter().cell(cell, 1)


def test_f8_judges_o1_to_o5_and_o7_without_o6() -> None:
    assert sorted(applicable_oracles(CaseKind.fuzz, "F8", 0)) == [
        OracleId.O1,
        OracleId.O2,
        OracleId.O3,
        OracleId.O4,
        OracleId.O5,
        OracleId.O7,
    ]

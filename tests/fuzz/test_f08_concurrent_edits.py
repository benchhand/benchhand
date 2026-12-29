# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F8 concurrent edits (spec 017 FR-027, FR-034, US6 scenario 2, research R10).

The write tools are those the published registry gives ``write`` access. Each built one, offered on surface
``debug``, runs the three scripted orderings of an editor's save, before its reads, between its reads and its
write, and after its write, each with its expected result; then random delays within the call
(``release_eval.concurrent_edits``); then two stdio sessions on one project. A tool still a stub names its bead,
and a tool behind a release flag that is off by default names the flag (lead ruling on bhn-ma9cz). Any other write tool with no F8 seed fails.

``version.seal`` is the exception: the chain's policy step refuses it on every ordering until spec 001's stage check
ships (bhn-ibwg), so its body never runs and none of F8's seal cases can observe a seal. One smoke test pins that
refusal and that the editor's save stays whole; the seal's own orderings are tracked in bhn-ibwg, and its scripted,
random and two-session cells skip naming it.

``recheck.stamp`` runs on a stampable seed: the record tests' sealed project, the template record staged at
intent with v1 built and its gate decision approved (``recheck_support.make_sealed_project``), so every ordering
reaches its real ``write_atomic``. It stamps the staged tree, so the editor's unstaged save of
``design/requirements.yaml`` is never part of what it stamps, and every ordering must keep the save whole."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import tomllib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.storage import seal
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import SealOutcome, SealRefused
from hypothesis import given, settings
from hypothesis import strategies as st
from release_eval import concurrent_edits
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, target_budget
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
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, WorkerReply
from release_eval.oracles import CallLimit, CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.runner import ContainedRun, Lane
from test_f01_tool_arguments import ENTRIES, OFF_FLAGS, STUB_BEADS, V8_PROJECT, seed_arguments, stdio_caller

pytestmark = pytest.mark.fuzz

WRITE_TOOLS = sorted(name for name, entry in ENTRIES.items() if entry["descriptor"]["access"] == "write")
SNAPSHOT_MOVED = "recheck.snapshot_moved"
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
        "the seeded project is the prototype's layout and holds no sealed version, so the call ends in "
        "version.not_sealed before it writes exports/; an export's own cases are in "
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
    "project.record_profile": (
        "the tool is bound (bhn-6bia) but its F8 fixture isn't written: its scripted orderings need one run of the "
        "fuzz suite to fix the files it writes"
    ),
}
"""The write tools whose body is built and whose F8 seed is still owed, with why. Each is skipped by name, never
dropped: a write tool in neither this map nor ``SEEDS`` fails."""


def stamped(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    if envelope is not None and envelope.get("status") != "ok":
        return f"recheck.stamp gave {envelope.get('status')}, not ok: {envelope.get('findings')}"
    return None


def finding_codes(envelope: Mapping[str, Any] | None) -> list[Any] | None:
    """The finding codes of ``envelope``, in order; None when it is missing or its ``findings`` aren't a list of
    findings, which the contract oracle (O3) judges: an intended check gives a mismatch for it, never raises."""
    findings = None if envelope is None else envelope.get("findings")
    if not isinstance(findings, list) or not all(isinstance(finding, dict) for finding in findings):
        return None
    return [finding.get("code") for finding in findings]


def stamped_or_moved(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    codes = finding_codes(envelope)
    if envelope is not None and envelope.get("status") == "refused" and codes == [SNAPSHOT_MOVED]:
        return None
    return stamped(_value, envelope)


STAGE_UNKNOWN = "chain.policy.stage_unknown"


RECORD_CHANGED = "version.record_changed"
SEAL_BLOCKED = {
    "version.seal": (
        "the chain's policy step refuses every seal (chain.policy.stage_unknown) until spec 001's stage check "
        "ships, so the call never reaches the seal (bhn-ibwg)"
    ),
}
"""The write tools whose scripted, random-interleaving and two-session cells skip, with why. Each is skipped by
name, never dropped."""


def sealed_refusal(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """``version.seal`` is refused by the chain's policy step, which has no stage check yet."""
    got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
    return (
        None
        if got == ("refused", [STAGE_UNKNOWN])
        else f"version.seal gave {got}, not a {STAGE_UNKNOWN} refusal"
    )


def sealed_or_record_changed(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """The result a seal must give with the editor's save at any ordering, once the stage check lets it run: the
    version published, or ``version.record_changed`` first, the record having moved under it. Nothing else keeps the
    published version and the editor's record file apart."""
    got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
    if got is not None and got[0] == "ok":
        return None
    if got is not None and got[0] == "error" and got[1] and got[1][0] == RECORD_CHANGED:
        return None
    return f"version.seal gave {got}, neither ok (published) nor an error with {RECORD_CHANGED} first"


OLD_LAYOUT = "project.old_layout"


NOT_ON_MCP = {
    "recheck.stamp": "the server doesn't offer it on surface mcp (chain.dispatch.unknown_tool), so no session can race it",
}
"""The write tools whose two-session cell skips because the stdio server doesn't offer them."""


def old_layout_refusal(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """``project.open`` on the stampable seed, which holds design/, the prototype's layout (C-33): it refuses before
    it reads git or writes anything, whatever the ordering."""
    got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
    return (
        None if got == ("error", [OLD_LAYOUT]) else f"project.open gave {got}, not an error with {OLD_LAYOUT}"
    )


NO_PROJECT = "release.no_project"


def no_project_error(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """``release.approve`` or ``release.compose`` on the stampable seed, which holds design/, the prototype's layout
    (C-33): it finds no open project, so it ends in ``release.no_project`` before it reads a version or writes
    anything, whatever the ordering."""
    got = None if envelope is None else (envelope.get("status"), finding_codes(envelope))
    return (
        None
        if got == ("error", [NO_PROJECT])
        else f"the release tool gave {got}, not an error with {NO_PROJECT}"
    )


SEEDS = {
    "recheck.stamp": WriteToolSeed(
        tool="recheck.stamp",
        arguments=seed_arguments("recheck.stamp"),
        save_path="design/requirements.yaml",
        conflict_codes=frozenset({SNAPSHOT_MOVED}),
        intended={
            Ordering.before: stamped,
            Ordering.during: stamped_or_moved,
            Ordering.after: stamped,
            Ordering.random: stamped_or_moved,
        },
    ),
    "project.open": WriteToolSeed(
        tool="project.open",
        arguments=seed_arguments("project.open"),
        save_path="design/requirements.yaml",
        conflict_codes=frozenset(),
        intended={ordering: old_layout_refusal for ordering in Ordering},
    ),
    "release.approve": WriteToolSeed(
        tool="release.approve",
        arguments=seed_arguments("release.approve"),
        save_path="design/requirements.yaml",
        conflict_codes=frozenset(),
        intended={ordering: no_project_error for ordering in Ordering},
    ),
    "release.compose": WriteToolSeed(
        tool="release.compose",
        arguments=seed_arguments("release.compose"),
        save_path="design/requirements.yaml",
        conflict_codes=frozenset(),
        intended={ordering: no_project_error for ordering in Ordering},
    ),
    "version.seal": WriteToolSeed(
        tool="version.seal",
        arguments=seed_arguments("version.seal"),
        save_path="design/requirements.yaml",
        conflict_codes=frozenset({RECORD_CHANGED}),
        intended={ordering: sealed_or_record_changed for ordering in Ordering},
    ),
}
"""Each write tool's F8 fixture: its arguments, the file the editor saves, its conflict finding and the intended
result of each ordering. The stamp builds on the staged tree, so it stamps whatever the ordering, or refuses with
its conflict finding when the snapshot moved under it. The seal, run on the
sealable seed once the stage check lets it, publishes the version or reports ``version.record_changed`` first,
whatever the ordering, and the editor's save stays whole. Today the chain's policy step refuses it
(``chain.policy.stage_unknown``), so those expectations don't run (bhn-ibwg), and one smoke test pins the refusal.

``project.open`` opens the session's bound folder, and the debug entry binds a session only to a folder that holds
design/, which is the prototype's layout (C-33): on the stampable seed it refuses with ``project.old_layout`` in
every ordering, before it reads git or writes anything, and the editor's save stays whole. Through the debug entry
no call reaches a first init, so the scripted orderings can't observe the design's concurrent-init rule: one id,
with a winner and a reuser that reads the winner's id. The real-git overlapping-init tests cover it, two threads
on one folder with and without a ``benchhand.toml`` (``packages/benchhand-core/tests/project/test_open.py``), and
the two-session cell, which runs the stdio server.

``release.approve`` and ``release.compose`` find no open project in the prototype's layout, so each ends in
``release.no_project`` in every ordering before it reads a version or writes anything, ``exports/`` included, and the
editor's save stays whole. The approval of a saved version, with the manifest bytes, and its compose, with the zip
and the release tag, run on a v8 project in ``packages/benchhand-core/tests/release``."""
TWO_SESSION_SEEDS = {
    "release.approve": WriteToolSeed(
        tool="release.approve",
        arguments=seed_arguments("release.approve"),
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={},
    ),
    "release.compose": WriteToolSeed(
        tool="release.compose",
        arguments=seed_arguments("release.compose"),
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={},
    ),
    "project.open": WriteToolSeed(
        tool="project.open",
        arguments={"init": True},
        save_path="requirements.toml",
        conflict_codes=frozenset(),
        intended={},
    ),
}
"""The two-session fixtures, which run on ``V8_PROJECT``, whose ``benchhand.toml`` has no project id: two sessions
initialising the folder at once while the editor saves its ``requirements.toml``. ``intended`` is empty: the cell judges the editor's save and the oracles, not an
ordering's result."""
WRITTEN = {
    "recheck.stamp": [".benchhand/recheck.json"],
    "project.open": [],
    "release.approve": [],
    "release.compose": [],
}
"""The files each write tool that runs writes through ``write_atomic`` on its seed, which the scripted orderings
observe. A record transaction creates a new decision file by a link that replaces nothing, so that file is not among
them."""
LANDED = {Ordering.before: "before", Ordering.during: "write", Ordering.after: "after"}
"""Where each scripted save lands for a tool that writes: ``during`` just before the call's write."""
RUNNING_TOOLS = [tool for tool in WRITE_TOOLS if tool not in SEAL_BLOCKED]
"""The write tools whose scripted orderings run to a result today."""
STATUS = {"project.open": "error", "release.approve": "error", "release.compose": "error"}
"""The envelope status of a scripted ordering's call, where it isn't ``ok``: ``project.open`` refuses the old
layout, and ``release.approve`` and ``release.compose`` find no open project."""


def landed_at(tool: str, ordering: Ordering) -> str:
    """Where ``ordering``'s save lands for ``tool``: a tool that writes nothing has no first write, so ``during`` lands
    at the call's return."""
    return LANDED[ordering] if WRITTEN[tool] or ordering is not Ordering.during else "return"


@pytest.fixture(scope="session")
def f08_offered(debug_worker: DebugWorker, stampable_project: Path) -> list[str]:
    offered = debug_worker.offered(stampable_project, 60.0)
    assert offered is not None, "the debug worker gave no tool list"
    return offered


def require_seed(tool: str, offered: list[str]) -> WriteToolSeed:
    """The tool's F8 seed; skip a stub naming its bead, or a tool behind an off release flag naming the flag; fail
    a write tool that runs with no seed."""
    if tool in STUB_BEADS:
        pytest.skip(f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}")
    flag = ENTRIES[tool]["descriptor"].get("flag")
    if flag in OFF_FLAGS:
        pytest.skip(f"{tool} is behind the release flag {flag}, off by default")
    if tool not in offered:
        pytest.fail(f"{tool} isn't offered on surface debug, and no flag or stub bead says why")
    if tool in UNSEEDED:
        pytest.skip(f"{tool}: {UNSEEDED[tool]}")
    if tool not in SEEDS:
        pytest.fail(f"the write tool {tool} has no F8 seed")
    return SEEDS[tool]


def edit_cell(
    case_id: str, seed: WriteToolSeed, caller: Any, copies: ProjectCopies, deadline: Deadline | None = None
) -> EditCell:
    return EditCell(case_id, seed, caller, copies, declared_limit(seed.tool, None), deadline)


@pytest.fixture
def stamp_copies(tmp_path: Path, stampable_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, stampable_project)


@pytest.fixture
def seal_copies(tmp_path: Path, sealable_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, sealable_project)


# The scripted orderings (R10)


@pytest.mark.parametrize("ordering", SCRIPTED)
@pytest.mark.parametrize("tool", RUNNING_TOOLS)
def test_each_write_tool_s_scripted_ordering_gives_its_expected_result(
    tool: str,
    ordering: Ordering,
    debug_worker: DebugWorker,
    f08_offered: list[str],
    stamp_copies: ProjectCopies,
) -> None:
    seed = require_seed(tool, f08_offered)
    cell = edit_cell(f"F8/{tool}/{ordering}", seed, debug_worker, stamp_copies)

    example = cell.run_example({"ordering": ordering.value}, 1)

    assert example.judged.failure is None, example.judged.detail
    assert example.envelope is not None
    assert example.envelope["status"] == STATUS.get(tool, "ok"), example.envelope
    assert example.landed["at"] == landed_at(tool, ordering)
    assert sorted(example.landed["written"]) == WRITTEN[tool]
    assert (
        example.final
        == (stamp_copies.seed / seed.save_path).read_bytes()
        + b"# saved by the editor during the release eval (F8)\n"
    )


def test_the_seal_is_refused_by_the_policy_step_until_the_stage_check_ships(
    debug_worker: DebugWorker, f08_offered: list[str], seal_copies: ProjectCopies
) -> None:
    """A policy smoke test, not seal coverage: the refusal is the policy step's, before the seal's body, so no ordering
    of an editor's save can reach the seal. The save made before the call stays whole. When bhn-ibwg ships, this test
    changes with the seal's ordering cases."""
    seed = replace(
        require_seed("version.seal", f08_offered),
        intended={ordering: sealed_refusal for ordering in Ordering},
    )
    cell = edit_cell("F8/version.seal/policy", seed, debug_worker, seal_copies)

    example = cell.run_example({"ordering": Ordering.before.value}, 1)

    assert example.judged.failure is None, example.judged.detail
    assert example.envelope is not None
    assert (example.envelope["status"], finding_codes(example.envelope)) == ("refused", [STAGE_UNKNOWN])
    assert example.final == (seal_copies.seed / seed.save_path).read_bytes() + EDITED.encode()


def test_the_sealable_seed_s_staged_build_is_eligible_and_a_save_before_the_seal_is_a_record_change(
    seal_copies: ProjectCopies,
) -> None:
    """The seed is a project the seal can publish, so only the stage check keeps it from publishing: the service,
    called with no stage check in front, publishes ``v1`` from the seed, and the editor's save of a record file
    first makes it report ``version.record_changed``."""
    layout = ProjectLayout(seal_copies.work.resolve())
    save = SEEDS["version.seal"].save_path
    saved = layout.root / save
    saved.write_bytes(saved.read_bytes() + EDITED.encode())

    changed = seal.seal(layout)

    assert isinstance(changed, SealRefused), changed
    assert [finding.code for finding in changed.findings][:1] == [RECORD_CHANGED]
    seal_copies.reset()
    published = seal.seal(ProjectLayout(seal_copies.work.resolve()))
    assert isinstance(published, SealOutcome), published
    assert published.version == "v1"


EDITED = "# saved by the editor during the release eval (F8)\n"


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
    ordering: Ordering, debug_worker: DebugWorker, stamp_copies: ProjectCopies
) -> None:
    seed = SEEDS["recheck.stamp"]
    cell = edit_cell(f"F8/fixture/{ordering}", seed, DropsTheSave(debug_worker), stamp_copies)

    judged = cell.check({"ordering": ordering.value}, 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O4", "P0")
    assert judged.detail == "the completed save of design/requirements.yaml was lost with no conflict finding"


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
            {"code": SNAPSHOT_MOVED, "severity": "error", "message": "HEAD moved", "subject": "recheck"},
        ]
        return WorkerReply(reply.run, {**message, "envelope": envelope})


@pytest.mark.parametrize("ordering", SCRIPTED)
def test_f8_fails_a_mixed_file_even_with_a_conflict_finding(
    ordering: Ordering, debug_worker: DebugWorker, stamp_copies: ProjectCopies
) -> None:
    seed = SEEDS["recheck.stamp"]
    cell = edit_cell(f"F8/mixed/{ordering}", seed, MixesTheSave(debug_worker), stamp_copies)

    example = cell.run_example({"ordering": ordering.value}, 1)

    assert example.judged.failure is not None
    assert (example.judged.failure.oracle, example.judged.failure.severity) == ("O4", "P0")
    assert example.judged.detail == (
        "design/requirements.yaml holds a mix of versions, neither the save nor its earlier bytes"
    )


def test_a_file_that_mixes_the_save_and_its_earlier_bytes_fails() -> None:
    save = EditorSave("design/a.yaml", b"one\ntwo\n", b"one\ntwo\nthree\n")

    assert save_problem(save, b"one\ntwo\nthr", conflict=True) == (
        "design/a.yaml holds a mix of versions, neither the save nor its earlier bytes"
    )
    assert save_problem(save, b"one\ntwo\n", conflict=True) is None


def test_a_random_save_that_lands_after_the_call_returned_leaves_the_example_unobserved(
    debug_worker: DebugWorker, stamp_copies: ProjectCopies
) -> None:
    seed = SEEDS["recheck.stamp"]
    cell = edit_cell("F8/recheck.stamp/interleaving", seed, debug_worker, stamp_copies)

    example = cell.run_example({"ordering": "random", "delay": 3.0}, 1)

    assert example.landed["at"] == "timer after return"
    assert example.judged.failure is None
    assert example.judged.results[OracleId.O4].outcome is Outcome.incomplete


STALE = "recheck.stamp_stale"


def verify_codes(worker: DebugWorker, project: Path) -> list[str]:
    """The finding codes of a ``recheck.verify`` of the staged record, straight after the stamp."""
    _, envelope = worker.call_envelope(project, "recheck.verify", "{}", 120.0)
    assert envelope is not None
    assert envelope["status"] == "ok", envelope
    return [finding["code"] for finding in envelope.get("findings", [])]


@pytest.mark.parametrize("ordering", SCRIPTED)
def test_a_save_that_changes_the_stamp_s_input_is_stamped_or_left_alone(
    ordering: Ordering, debug_worker: DebugWorker, f08_offered: list[str], stamp_copies: ProjectCopies
) -> None:
    """The editor saves the record file and stages it. ``before`` the call, the stamp is built on the save. A save
    staged ``during`` the call, after the stamp read its inputs, is not in the stamp: this is an approved exception
    to R10's "built on the save or a conflict" (lead ruling on PR #393, fix round r2), because ``recheck.stamp`` pins
    the index when it reads it and must not pick up a later save. So ``during`` asserts three things: the save
    survives whole, in the file and in the index; the stamp written describes the earlier input; and a
    ``recheck.verify`` straight afterwards reports that stamp stale. ``after`` the call is the same."""
    seed = require_seed("recheck.stamp", f08_offered)
    cell = edit_cell(f"F8/recheck.stamp/staged-{ordering}", seed, debug_worker, stamp_copies)
    earlier = (stamp_copies.seed / seed.save_path).read_bytes()
    saved = earlier + b"# saved by the editor during the release eval (F8)\n"

    example = cell.run_example({"ordering": ordering.value, "stage": True}, 1)

    stamp = json.loads((stamp_copies.work / ".benchhand" / "recheck.json").read_text(encoding="utf-8"))
    stamped = stamp["manifest"][seed.save_path]["sha256"]
    assert example.judged.failure is None, example.judged.detail
    assert example.final == saved
    assert git_staged(stamp_copies.work, seed.save_path) == saved
    assert stamped == hashlib.sha256(saved if ordering is Ordering.before else earlier).hexdigest()
    assert (STALE in verify_codes(debug_worker, stamp_copies.work)) is (ordering is not Ordering.before)


def git_staged(project: Path, path: str) -> bytes:
    return subprocess.run(
        ["git", "show", f":{path}"], cwd=project, capture_output=True, check=True, timeout=30
    ).stdout


@pytest.mark.parametrize("check", [stamped_or_moved, sealed_refusal, sealed_or_record_changed])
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
    deadline = Deadline.after(CAP_SECONDS["F8"])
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

    return FuzzRun(
        "F8", frozenset(f"F8/{tool}/interleaving" for tool in SEEDS if tool not in SEAL_BLOCKED), make
    )


@pytest.fixture(scope="session")
def f08_run(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    stampable_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F8 interleaving cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f08_run(
        debug_worker,
        stampable_project,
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
    stamp_copies: ProjectCopies,
) -> None:
    fast = TimedCaller(0.05)

    window = call_window(fast, SEEDS["recheck.stamp"], stamp_copies, 30.0)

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
    require_seed(tool, f08_offered)
    if tool in SEAL_BLOCKED:
        pytest.skip(f"{tool}: {SEAL_BLOCKED[tool]}")
    cell = f08_run.cell(f"F8/{tool}/interleaving")

    cell.generate(random_saves(WINDOWS[cell.cell]))
    written = cell.finish(round_dir)

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_f08_two_sessions_on_one_project(
    tool: str,
    f08_offered: list[str],
    tmp_path: Path,
    round_dir: Path,
    request: pytest.FixtureRequest,
) -> None:
    require_seed(tool, f08_offered)
    if tool in SEAL_BLOCKED:
        pytest.skip(f"{tool}: {SEAL_BLOCKED[tool]}")
    if tool in NOT_ON_MCP:
        pytest.skip(f"{tool}: {NOT_ON_MCP[tool]}")
    if tool not in TWO_SESSION_SEEDS:
        pytest.fail(f"the write tool {tool} has no two-session seed, and no reason says it needs none")
    seed = TWO_SESSION_SEEDS[tool]
    stamp_copies = ProjectCopies.plant(tmp_path, V8_PROJECT)
    lane: Lane = request.getfixturevalue("lane")
    scratch_root: Path = request.getfixturevalue("scratch_root")
    first, second = stdio_caller(lane, scratch_root), stdio_caller(lane, scratch_root)
    case = f"F8/{tool}/two_session"
    counter: BudgetCounter = request.getfixturevalue("fuzz_budget")
    check = TwoSessionCell(
        case,
        seed,
        (first, second),
        stamp_copies,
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
    copies = ProjectCopies.plant(tmp_path, V8_PROJECT)
    lane: Lane = request.getfixturevalue("lane")
    scratch_root: Path = request.getfixturevalue("scratch_root")
    sessions = [stdio_caller(lane, scratch_root), stdio_caller(lane, scratch_root)]
    arguments = json.dumps(TWO_SESSION_SEEDS["project.open"].arguments)
    envelopes: list[dict[str, Any] | None] = [None, None]

    def call(index: int) -> None:
        envelopes[index] = sessions[index].call_envelope(copies.work, "project.open", arguments, 60.0)[1]

    threads = [threading.Thread(target=call, args=(index,)) for index in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120.0)
    finally:
        for session in sessions:
            session.close()

    assert [envelope["status"] if envelope else None for envelope in envelopes] == ["ok", "ok"]
    ids = {envelope["payload"]["project_id"] for envelope in envelopes if envelope}
    assert ids == {
        tomllib.loads((copies.work / "benchhand.toml").read_text(encoding="utf-8"))["project"]["id"]
    }


def test_a_two_session_example_serialises_the_arguments_before_it_reads_the_delay(
    stamp_copies: ProjectCopies,
) -> None:
    """The arguments that can't be serialised are the first error, and no session is called."""
    called: list[str] = []

    class Records:
        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any] | None]:
            called.append(tool)
            return ContainedRun(None, 0.0, 0, b"", b"", 0, returncode=0), None

    seed = replace(SEEDS["recheck.stamp"], arguments={"probe": {1}})
    cell = TwoSessionCell(
        "F8/recheck.stamp/two_session",
        seed,
        (Records(), Records()),
        stamp_copies,
        CallLimit("call", 0.2, None),
    )

    with pytest.raises(TypeError, match="not JSON serializable"):
        cell.check({"delay": "not-a-number"}, 1)

    assert called == []


def test_a_session_that_never_returns_fails_the_two_session_example_within_its_bound(
    stamp_copies: ProjectCopies, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    class Hangs:
        def call_envelope(
            self, project: Path, tool: str, arguments: str, deadline_seconds: float
        ) -> tuple[ContainedRun, dict[str, Any] | None]:
            release.wait(30.0)
            return ContainedRun(None, 0.0, 0, b"", b"", 0, returncode=0), None

    monkeypatch.setattr(concurrent_edits, "JOIN_MARGIN_SECONDS", 0.2)
    cell = TwoSessionCell(
        "F8/recheck.stamp/two_session",
        SEEDS["recheck.stamp"],
        (Hangs(), Hangs()),
        stamp_copies,
        CallLimit("call", 0.2, None),
    )
    started = time.monotonic()
    try:
        judged = cell.check({"delay": 0.0}, 1)
    finally:
        release.set()

    assert time.monotonic() - started < 5.0
    assert judged.detail == "a session didn't return within its call's bound"
    assert judged.failure is not None
    assert judged.failure.oracle == "O2"


def test_f8_judges_o1_to_o5_and_o7_without_o6() -> None:
    assert sorted(applicable_oracles(CaseKind.fuzz, "F8", 0)) == [
        OracleId.O1,
        OracleId.O2,
        OracleId.O3,
        OracleId.O4,
        OracleId.O5,
        OracleId.O7,
    ]

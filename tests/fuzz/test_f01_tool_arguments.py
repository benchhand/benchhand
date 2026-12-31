# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F1 tool arguments (spec 017 FR-027 to FR-030, US5 scenario 1, research R1 and R2).

Each tool's argument sets come from its published input schema in ``benchhand_contracts/tools/registry.json``
through ``hypothesis-jsonschema``, valid and invalid; no shape is written here (FR-029), but for the tools of
``EXPLICIT_STRATEGIES``, whose conditional unions that library filters too much on. 90% of a cell's budget
goes through the in-process debug entry and 10% over a long-lived stdio session. Each tool's seed is its schema's
first example, on the v8 project ``tests/fixtures/lamp-fdm`` on both halves, because ``benchhand mcp`` serves only a
v8 project (spec 014, FR-026): in process on the session's v8 seed, opened once and committed (``v8_seed_project``),
through ``benchhand mcp``'s edge (``v8_worker``), and over stdio on a fresh copy opened with ``init`` for each server.
Each half has its own expected results, which differ only where the halves' hosts differ.

What a tool gives depends on how far it is built, read from the shipped registry and the chain's ``debug`` view:
an admin tool is refused at dispatch on ``debug``; a tool behind a release flag that is off by default isn't
offered, and neither is a tool of the stub list whose descriptor alone ships; a stub-list tool's body ends in
``tool.not_built``. A non-admin tool whose descriptor sets no ``v8_layout`` isn't offered on either half: its seed
is ``chain.dispatch.unknown_tool``, and it has no cells. Those are the only skips; any other missing tool, seed or
strategy fails. The in-process entry is the chain ``build_edge(..., server=True)`` builds, with surface ``debug``
(lead ruling on bhn-ma9cz).

Every cell of the session is one ``FuzzRun``: the committed corpus replays for every cell, then the open findings'
reproducers, before any cell generates. Each tool's cells share its 30-minute cap (FR-028)."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand.flags import FLAGS, decide, file_provider
from benchhand_core.middleware import findings as codes
from conftest import fallback_strategy, write_exploration_arguments
from jsonschema import Draft202012Validator
from release_eval import debug_worker
from release_eval.boundary import (
    CallCell,
    Intended,
    ProjectCopies,
    TwinCaller,
    intended_or_named_refusal,
    refused_with,
    schema_refusal,
)
from release_eval.budget import (
    BudgetCounter,
    CellBudget,
    Deadline,
    ExampleSource,
    active_profile,
    cap_seconds,
    target_budget,
)
from release_eval.crash_class import CrashClasses, Failure, traceback_frames
from release_eval.fuzz import (
    CORPUS,
    FORGET_SECONDS,
    MEMORY_CAP_BYTES,
    OPEN_REPRODUCERS_VARIABLE,
    STDIO_SHARE,
    ArgumentStrategies,
    Closed,
    DebugWorker,
    FuzzCell,
    FuzzRun,
    StdioCaller,
    argument_strategies,
    counted_budget,
    draft_name,
    gap_report,
    invalid_variants,
    replay_roots,
    replay_targets,
    write_finding_draft,
    write_gap_report,
)
from release_eval.oracles import CaseKind, Sentinel, applicable_oracles, declared_limit
from release_eval.round_plugin import assert_finished
from release_eval.runner import ChildLimits, ContainedRun, Lane, Placement, child_environment

pytestmark = pytest.mark.fuzz

JOB_THREAD_NAME = "benchhand-jobs"
"""The name of the thread a job service runs on (``benchhand.server.job_thread``)."""
TOOLS_FOLDER = files("benchhand_contracts") / "tools"
ENTRIES = {
    entry["descriptor"]["name"]: entry
    for entry in json.loads((TOOLS_FOLDER / "registry.json").read_text(encoding="utf-8"))["tools"]
}
TOOLS = sorted(ENTRIES)
KINDS = ("valid", "invalid")
SCHEMAS = {
    name: json.loads((TOOLS_FOLDER / entry["input_schema"]).read_text()) for name, entry in ENTRIES.items()
}
EXPLICIT_STRATEGIES = {"record.write_exploration": write_exploration_arguments()}
"""The tools whose valid arguments are built by construction: ``hypothesis-jsonschema`` filters nearly every draw
of ``record.write_exploration``'s conditional action union out, which fails the ``filter_too_much`` health check."""
STRATEGIES = {
    name: argument_strategies(schema, fallback_strategy, EXPLICIT_STRATEGIES.get(name))
    for name, schema in SCHEMAS.items()
}
NOT_BUILT = "tool.not_built"
STUB_BEADS = {
    "contracts.describe": "bhn-o6zcf",
    "flow.impact": "bhn-wn9bm",
    "selection.assess": "bhn-299p8",
}
"""The bead that builds each tool body still stubbed in ``benchhand_core.tools.wiring``, for the skip reason."""
OFF_FLAGS = frozenset(flag.key for flag in FLAGS) - decide(file_provider()).enabled
"""The release flags the shipped flags.yaml leaves off: a tool behind one isn't offered (lead ruling)."""
ENVIRONMENT_FINDINGS = {"env.doctor": "doctor."}
"""The tools whose seed also gets findings from the environment it runs in, with the code prefix they have. The
doctor reports each check that isn't ``pass`` or ``skip`` as a finding (spec 009 FR-009), so the sandbox, which has
no FreeCAD, gives it ``doctor.freecad.warn`` or ``doctor.freecad.unknown``, and ``doctor.uv.fail`` (an error) where
its PATH holds no ``uv``. Which ones
depend on the machine, so the seed reaches its intended result when its status is the one in ``BUILT_SEED_RESULTS``
and every finding but the intended ones has the prefix, whatever its severity: the tool's status is ``ok`` for a
failed check too (FR-006 maps it to the exit code, not the status)."""
SURFACES = ("debug", "stdio")
V8_PROJECT = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm"
"""The project the stdio cells serve, a fresh copy opened with ``init``: ``benchhand mcp`` starts only on a folder that
holds ``benchhand.toml`` (spec 014, FR-026)."""


def seed_arguments(tool: str) -> Any:
    """The tool's valid seed: its schema's first example."""
    return SCHEMAS[tool]["examples"][0]


def invalid_seed(tool: str) -> Any:
    """The first variant of the seed that the tool's schema refuses."""
    validator = Draft202012Validator(SCHEMAS[tool])
    return next(v for v in invalid_variants(SCHEMAS[tool], seed_arguments(tool)) if not validator.is_valid(v))


def is_admin(tool: str) -> bool:
    return ENTRIES[tool]["descriptor"]["access"] == "admin"


def case_id(tool: str, kind: str, surface: str = "debug") -> str:
    return f"F1/{tool}/{kind}" + ("/stdio" if surface == "stdio" else "")


CASE_IDS = frozenset(case_id(tool, kind, surface) for tool in TOOLS for kind in KINDS for surface in SURFACES)


def require_offered(tool: str, debug_view: list[str]) -> None:
    """Pass when ``debug`` offers the tool or refuses it as admin; skip a tool behind an off release flag, a
    stub-list tool whose descriptor alone ships, or a tool the v8 edge doesn't dispatch; fail any other missing tool,
    and a tool the v8 edge offers although ``on_mcp`` says ``benchhand mcp`` doesn't dispatch it."""
    if is_admin(tool):
        return
    if tool in debug_view:
        assert on_mcp(tool), f"{tool} is offered on the v8 edge, but its descriptor says it isn't dispatched"
        return
    require_offered_on_mcp(tool)
    pytest.fail(f"{tool} isn't offered on surface debug, and no flag, stub bead or v8_layout says why")


def on_mcp(tool: str) -> bool:
    """Whether ``benchhand mcp`` dispatches the tool: it binds only a v8 project, so a non-admin tool whose
    descriptor sets no ``v8_layout`` is held like a placeholder, neither listed nor dispatched (spec 014, FR-062),
    and a tool behind a release flag that is off by default isn't either."""
    descriptor = ENTRIES[tool]["descriptor"]
    return is_admin(tool) or bool(descriptor.get("v8_layout")) and descriptor.get("flag") not in OFF_FLAGS


def require_offered_on_mcp(tool: str) -> None:
    """``require_offered`` for surface ``mcp``: pass an admin tool or a v8-layout tool, skip one behind an off flag,
    a stub-list tool, or a tool the v8-only server doesn't dispatch."""
    flag = ENTRIES[tool]["descriptor"].get("flag")
    if flag in OFF_FLAGS:
        pytest.skip(f"{tool} is behind the release flag {flag}, off by default")
    if tool in STUB_BEADS:
        pytest.skip(f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}")
    if not on_mcp(tool):
        pytest.skip(f"{tool} has no v8_layout, so benchhand mcp doesn't dispatch it")


def require_available(case: str, debug_view: list[str]) -> None:
    """The rule a cell is generated by: its tool is offered on the surface the cell calls through (``require_offered``
    in process, ``require_offered_on_mcp`` over stdio), else the cell skips or fails."""
    tool = case.split("/")[1]
    if case.endswith("/stdio"):
        require_offered_on_mcp(tool)
    else:
        require_offered(tool, debug_view)


def unavailable_reason(case: str, debug_view: list[str]) -> str | None:
    """Why the cell can't run in this session, None when generation would run it: the replay uses the rule of
    ``require_available``, so a saved input for a cell generation skips is reported unreplayed, not replayed as a
    named refusal."""
    try:
        require_available(case, debug_view)
    except (pytest.skip.Exception, pytest.fail.Exception) as outcome:
        return str(outcome)
    return None


@pytest.fixture
def copies(tmp_path: Path, v8_seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, v8_seed_project)


def envelope_of(worker: DebugWorker, copies: ProjectCopies, tool: str, arguments: Any) -> dict[str, Any]:
    _, envelope = worker.call_envelope(copies.work, tool, json.dumps(arguments), 60.0)
    assert envelope is not None, f"{tool} gave no envelope"
    return envelope


def finding_codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


# The per-tool gap report (R1)


@pytest.fixture(scope="module", autouse=True)
def gap_report_file(round_dir: Path) -> Path:
    """F1 writes its per-tool gap report to the round once, before its cells run."""
    return write_gap_report(round_dir, gap_report(SCHEMAS, STRATEGIES))


def test_the_run_writes_its_gap_report_to_the_round(round_dir: Path, gap_report_file: Path) -> None:
    assert gap_report_file == round_dir / "f01-gaps.json"
    assert json.loads(gap_report_file.read_text()) == {}


# Seeds: each tool's valid seed and invalid variant (FR-029)


def expected_refusal(tool: str, debug_view: list[str]) -> str | None:
    """The dispatch refusal of a tool the debug entry doesn't run, checked against the view: an admin tool's, or
    ``chain.dispatch.unknown_tool`` for a tool the v8 edge doesn't dispatch (``on_mcp``). None for a tool the view
    offers, after ``require_offered``."""
    if is_admin(tool):
        return codes.DISPATCH_ADMIN_REFUSED
    if not on_mcp(tool):
        assert tool not in debug_view, f"{tool} is offered on the v8 edge, but its descriptor says it isn't"
        return codes.DISPATCH_UNKNOWN_TOOL
    require_offered(tool, debug_view)
    return None


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_valid_seed_reaches_its_intended_result(
    tool: str, v8_worker: DebugWorker, debug_view: list[str], copies: ProjectCopies
) -> None:
    refusal = expected_refusal(tool, debug_view)

    envelope = envelope_of(v8_worker, copies, tool, seed_arguments(tool))

    if refusal is not None:
        assert (envelope["status"], finding_codes(envelope)) == ("error", [refusal])
        return
    if finding_codes(envelope) == [NOT_BUILT]:
        if tool not in STUB_BEADS:
            pytest.fail(f"{tool} answered {NOT_BUILT}, but it isn't on the stub list")
        pytest.skip(f"{tool}'s body is a stub until {STUB_BEADS[tool]}")
    assert tool in BUILT_SEED_RESULTS, f"{tool} is built but has no intended seed result"
    status, expected = BUILT_SEED_RESULTS[tool]
    if prefix := ENVIRONMENT_FINDINGS.get(tool):
        assert envelope["status"] == status
        assert [c for c in finding_codes(envelope) if not c.startswith(prefix)] == expected
        return
    assert (envelope["status"], finding_codes(envelope)) == (status, expected)


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_invalid_variant_gets_the_documented_refusal(
    tool: str, v8_worker: DebugWorker, debug_view: list[str], copies: ProjectCopies
) -> None:
    refusal = expected_refusal(tool, debug_view) or codes.VALIDATION_ARGUMENT_INVALID

    envelope = envelope_of(v8_worker, copies, tool, invalid_seed(tool))

    assert envelope["status"] == "error"
    assert refusal in finding_codes(envelope)


@pytest.mark.parametrize("arguments", ["null", "[]", '""', "0", "true", "[{}]"])
def test_arguments_that_are_no_json_object_get_argument_not_json(
    arguments: str, v8_worker: DebugWorker, copies: ProjectCopies
) -> None:
    _, envelope = v8_worker.call_envelope(copies.work, "version.verify", arguments, 60.0)

    assert envelope is not None
    assert (envelope["status"], finding_codes(envelope)) == ("error", [codes.VALIDATION_ARGUMENT_NOT_JSON])


def test_an_integer_past_the_i_json_range_in_an_invalid_argument_set_gets_argument_not_json(
    v8_worker: DebugWorker, copies: ProjectCopies
) -> None:
    """bhn-mzwfr: spec 011 FR-067 checks the I-JSON domain before the schema, so an object that also breaks the
    schema is refused with the one finding ``argument_not_json``, and the invalid cell's oracle expects it."""
    value = {"select": {"to": {"face": 12825670031698526}}}

    envelope = envelope_of(v8_worker, copies, "model.inspect", value)

    assert (envelope["status"], finding_codes(envelope)) == ("error", [codes.VALIDATION_ARGUMENT_NOT_JSON])
    assert intended("model.inspect", "invalid")(value, envelope) is None


@dataclass
class Spying:
    """A worker that notes the status and finding codes it answered each folder with, by the folder's name."""

    worker: DebugWorker
    answers: list[tuple[str, str, list[str]]] = field(default_factory=list)

    def close_project(self, project: Path, deadline_seconds: float = FORGET_SECONDS) -> Closed:
        return self.worker.close_project(project, deadline_seconds)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[Any, dict[str, Any] | None]:
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        assert envelope is not None
        self.answers.append((project.name, envelope["status"], finding_codes(envelope)))
        return run, envelope


def test_a_key_the_work_copy_already_holds_is_held_in_the_twin_too(
    v8_worker: DebugWorker, copies: ProjectCopies, o6_volatile_fields: dict[str, frozenset[str]]
) -> None:
    """bhn-5143w: the twin is the work copy planted again for each sampled example, and the worker kept the
    journal of the twin it served before, so a key an earlier example had claimed in the work copy was missing in
    the twin: the work copy refused with ``jobs.key_conflict`` and the twin started a job, which O6 reported."""
    spy = Spying(v8_worker)
    check = CallCell(
        "F1/model.build/valid",
        "model.build",
        spy,
        copies,
        declared_limit("model.build", None),
        intended("model.build", "valid"),
        o6_volatile_fields["model.build"],
    )
    sampled_first, claims_the_key, sampled_again = 0, 1, 10
    check.check({"version": "1.0.0"}, sampled_first)
    check.check({"version": "1.0.0", "idempotency_key": "0"}, claims_the_key)
    spy.answers.clear()

    judged = check.check({"version": "2.0.0", "idempotency_key": "0"}, sampled_again)

    assert spy.answers == [
        ("work", "refused", ["jobs.key_conflict"]),
        ("twin", "refused", ["jobs.key_conflict"]),
    ]
    assert judged.failure is None


def job_threads() -> int:
    return sum(thread.name == JOB_THREAD_NAME and thread.is_alive() for thread in threading.enumerate())


def test_forgetting_a_project_ends_its_job_service_and_thread_before_the_folder_is_planted_again(
    copies: ProjectCopies, tmp_path: Path
) -> None:
    """bhn-5143w r1: ``forget`` dropped the twin's edge and acknowledged, which left the job service's thread, and
    the SQLite journal it held, open for each sampled example. The worker's own ``_reply`` runs on the real v8 edge
    here: a job call starts the service, and ``forget`` ends it before it answers."""
    copies.twin_from_work()
    edges: dict = {}
    host = debug_worker._cel_host()

    def ask(request: dict[str, Any]) -> dict[str, Any]:
        return debug_worker._reply(
            {**request, "project": str(copies.twin), "v8": True}, edges, tmp_path / "uc", host
        )

    before = job_threads()
    answered = ask({"op": "call", "tool": "model.build", "arguments": json.dumps({"version": "1.0.0"})})
    assert answered["envelope"]["status"] != "error", answered
    assert job_threads() == before + 1, "the job call opened the twin's job service"

    forgotten = ask({"op": "forget"})

    assert job_threads() == before, "the acknowledgement came with the job service still running"
    assert forgotten == {"forgotten": 1, "close_failed": []}


# Seeds over stdio: the same schemas, the v8 project, and results of their own


def init_project(lane: Lane, scratch_root: Path, copies: ProjectCopies) -> None:
    """Open the work copy of the v8 project with ``init``, as F8's two-session cell does: its ``benchhand.toml`` names
    no project id until then, so every tool that needs an open project would answer ``project.not_found`` and the
    cell would exercise only that refusal. The init runs on a server of its own, closed after, so the cell's server
    starts on the opened copy as a user's would: the init rewrites ``benchhand.toml``, and the server that ran it
    then refuses its provider calls as changed settings (``env.doctor``'s ``doctor.provider.manifests.fail``), which
    the cell's twin, a server on a copy of the opened project, wouldn't show. Fails when the open isn't ``ok``, so
    no cell runs unopened."""
    caller = stdio_caller(lane, scratch_root)
    try:
        _, envelope = caller.call_envelope(copies.work, "project.open", json.dumps({"init": True}), 60.0)
    finally:
        caller.close()
    assert envelope is not None, "project.open gave no envelope over stdio"
    assert (envelope["status"], finding_codes(envelope)) == ("ok", []), (
        f"the init of the copy gave {envelope}"
    )


STDIO_SEED_RESULTS: dict[str, tuple[str, list[str]]] = {
    # The copy is opened with ``init`` first (``init_project``), so each tool answers with its own result.
    # The example names a version the copy never saved, so the gate has nothing to view, approve, compose or
    # withdraw.
    "release.approve": ("refused", ["release.version_unknown"]),
    "release.compose": ("refused", ["release.version_unknown"]),
    "release.prepare": ("refused", ["release.version_unknown"]),
    "release.withdraw": ("error", ["release.version_unknown"]),
    "analysis.topopt": (
        "error",
        ["build.version_unknown"],
    ),  # the example names a build job that was never run
    "project.open": ("ok", []),
    "record.edit": ("refused", ["write.conflict"]),  # the example's start digest isn't the file's
    "version.delete": (
        "error",
        ["delete.version_unknown"],
    ),  # the copy saved no version of the example's name
    "version.diff": ("error", ["version.unknown"]),  # the example's versions aren't sealed
    "version.list": ("ok", []),
    "version.verify": (
        "error",
        ["verify.version_unknown"],
    ),  # the example names a version the copy never saved
    "version.restore": ("error", ["op.expired"]),  # the example's operation id is a fixed one from the past
    "version.save": (
        "ok",
        ["machine.not_found"],
    ),  # the saved project names a machine the empty library lacks
    "write.replay": ("error", ["write.not_interrupted"]),  # no write was interrupted on the fresh copy
    "record.approve_decision": ("refused", ["decision.reference"]),  # the example's decision doesn't exist
    "record.write_decision": ("ok", []),
    "record.write_exploration": ("ok", []),
    "flow.advance": ("refused", ["flow.no_transition"]),
    "flow.loop_back": ("refused", ["flow.not_earlier"]),
    "env.doctor": ("ok", []),  # plus the environment's own doctor findings, see ENVIRONMENT_FINDINGS
    "flow.guide": ("ok", []),
    "record.list": ("ok", []),
    "record.read": ("ok", []),  # benchhand.toml, the first example's path, is in the project
    "sdk.describe": ("ok", []),
    # The opened copy serves: serve.start starts its serve inside the server, which ends with it; serve.status and
    # serve.stop answer whether it runs, and stop it.
    "serve.start": ("ok", []),
    "serve.status": ("ok", []),
    "serve.stop": ("ok", []),
    # The server runs no job service, and the example's job doesn't exist.
    "jobs.cancel": ("error", ["jobs.unknown_job"]),
    "jobs.result": ("error", ["jobs.unknown_job"]),
    "jobs.status": ("error", ["jobs.unknown_job"]),
    # The session's machine library is an empty folder of its own: it gives machine.new a place and holds no h2d.
    "machine.edit": ("error", ["machine.not_found"]),
    "machine.list": ("ok", ["machine.not_found"]),
    "machine.new": ("ok", []),
    "machine.show": ("refused", ["machine.not_found"]),
    # The first example's version isn't saved in the copy: model.build starts the job that fails it, and each kernel
    # tool refuses the version, model.section on the evidence its job would hold (build.evidence_missing).
    "model.build": ("pending", []),
    "model.diff": ("error", ["build.version_unknown"]),
    "model.export": ("error", ["build.version_unknown"]),
    "model.inspect": ("error", ["build.version_unknown"]),
    "model.interference": ("error", ["build.version_unknown"]),
    "model.mass_props": ("error", ["build.version_unknown"]),
    "model.measure": ("error", ["build.version_unknown"]),
    "model.section": ("error", ["build.evidence_missing"]),
    "result.retrieve": ("refused", ["envelope.handle_unknown"]),
}
"""The intended status and findings of each tool's first schema example over ``benchhand mcp`` on
``tests/fixtures/lamp-fdm`` once ``project.open`` has initialised the copy (its ``benchhand.toml`` names no
project id before)."""
IN_PROCESS_SEED_RESULTS: dict[str, tuple[str, list[str]]] = {
    # The debug worker's host has no home folder, so the machine library has no place: each machine tool says so
    # before it reads or writes anything (design-v8.7 §7). The tools' own cases are in tests/machines.
    "machine.edit": ("error", ["machine.library_unavailable"]),
    "machine.list": ("error", ["machine.library_unavailable"]),
    "machine.new": ("error", ["machine.library_unavailable"]),
    "machine.show": ("error", ["machine.library_unavailable"]),
    # The v8 seed is a committed git repository, which the stdio copy isn't: the save also leaves its branch, index
    # and worktree as they were, and says so.
    "version.save": ("ok", ["machine.not_found", "git.branch_skipped"]),
}
"""Where the in-process seed's result differs from the stdio one: the debug worker's host, not the tool, differs."""
BUILT_SEED_RESULTS = {**STDIO_SEED_RESULTS, **IN_PROCESS_SEED_RESULTS}
"""The intended status and findings of each built tool's seed in process, on a copy of the session's v8 seed, which is
opened and committed, with no staged decision, no saved result and no saved version, through ``benchhand mcp``'s edge
(``v8_worker``): the stdio seed's result but where the hosts differ (``IN_PROCESS_SEED_RESULTS``)."""


class StdioSeedSessions:
    """The stdio sessions of the seed tests, each on a copy opened with ``init``: one server on one copy of the v8
    project for every read tool, so a test costs a call, not a server start; and a server and copy of its own for
    each write tool, because a write changes what the next tool finds (a saved version, a written decision, the
    machine library), and its result must not depend on which tests ran before it. A write tool's server ends with
    its call, so the seeds never hold more than one server beside the shared one."""

    def __init__(self, lane: Lane, scratch_root: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
        self._lane, self._scratch_root, self._folders = lane, scratch_root, tmp_path_factory
        self._shared = self._start()

    def _start(self) -> tuple[StdioCaller, ProjectCopies]:
        caller = stdio_caller(self._lane, self._scratch_root)
        copies = ProjectCopies.plant(self._folders.mktemp("f01-seed"), V8_PROJECT)
        init_project(self._lane, self._scratch_root, copies)
        return caller, copies

    def envelope(self, tool: str, arguments: Any, *, refused: bool = False) -> dict[str, Any]:
        """The tool's envelope. A write tool runs on a server of its own unless ``refused``: a call the schema or
        the dispatch refuses writes nothing, so it shares the read tools' server."""
        if ENTRIES[tool]["descriptor"]["access"] == "write" and not refused:
            caller, copies = self._start()
            _, envelope = caller.call_envelope_once(copies.work, tool, json.dumps(arguments), 60.0)
        else:
            caller, copies = self._shared
            _, envelope = caller.call_envelope(copies.work, tool, json.dumps(arguments), 60.0)
        assert envelope is not None, f"{tool} gave no envelope over stdio"
        return envelope

    def close(self) -> None:
        self._shared[0].close()


@pytest.fixture(scope="module")
def stdio_seeds(
    lane: Lane, scratch_root: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[StdioSeedSessions]:
    sessions = StdioSeedSessions(lane, scratch_root, tmp_path_factory)
    yield sessions
    sessions.close()


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_valid_seed_over_stdio_reaches_its_intended_result(
    tool: str, stdio_seeds: StdioSeedSessions
) -> None:
    envelope = stdio_seeds.envelope(tool, SCHEMAS[tool]["examples"][0])

    if is_admin(tool):
        expected = ("error", [codes.DISPATCH_ADMIN_REFUSED])
    elif not on_mcp(tool):
        expected = ("error", [codes.DISPATCH_UNKNOWN_TOOL])
    else:
        assert tool in STDIO_SEED_RESULTS, f"{tool} is on mcp but has no intended seed result"
        expected = STDIO_SEED_RESULTS[tool]
    if prefix := ENVIRONMENT_FINDINGS.get(tool):
        assert envelope["status"] == expected[0]
        assert [c for c in finding_codes(envelope) if not c.startswith(prefix)] == expected[1]
        return
    assert (envelope["status"], finding_codes(envelope)) == expected


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_invalid_variant_over_stdio_gets_the_documented_refusal(
    tool: str, stdio_seeds: StdioSeedSessions
) -> None:
    envelope = stdio_seeds.envelope(tool, invalid_seed(tool), refused=True)

    if is_admin(tool):
        refusal = codes.DISPATCH_ADMIN_REFUSED
    elif not on_mcp(tool):
        refusal = codes.DISPATCH_UNKNOWN_TOOL
    else:
        refusal = codes.VALIDATION_ARGUMENT_INVALID
    assert envelope["status"] == "error"
    assert refusal in finding_codes(envelope)


def test_a_stdio_server_selects_no_provider_so_its_start_warms_no_environment(
    stdio_seeds: StdioSeedSessions,
) -> None:
    """FR-054: the warm-up builds the environment of each runnable provider, and a server on a cell's copy would
    start six builds. The doctor of the shared server shows a provider check only as skipped, for each provider it
    finds, so none is runnable."""
    envelope = stdio_seeds.envelope("env.doctor", {})

    checks = {c["id"]: c["status"] for c in envelope["payload"]["checks"] if c["id"].startswith("provider.")}
    assert checks["provider.environment.kernel_cadquery"] == "skip"
    assert sorted(id_ for id_, status in checks.items() if status != "skip") == ["provider.manifests"]


# The fuzz cells


def intended(tool: str, kind: str) -> Intended:
    if is_admin(tool):
        return refused_with(codes.DISPATCH_ADMIN_REFUSED)
    if kind == "invalid":
        return schema_refusal(codes.VALIDATION_ARGUMENT_INVALID, codes.VALIDATION_ARGUMENT_NOT_JSON)
    return intended_or_named_refusal


def strategy_of(built: ArgumentStrategies, kind: str) -> Any:
    strategy = built.valid if kind == "valid" else built.invalid
    if strategy is None:
        pytest.fail(f"no {kind} strategy: {built.gap}")
    return strategy


def cell_budget(kind: str) -> int:
    return target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F1", kind)


def share_of(case: str) -> int:
    """A cell's share of its kind's budget: 10% over stdio, the rest in process (R2)."""
    budget = cell_budget(case.split("/")[2])
    stdio = max(budget // STDIO_SHARE, 1)
    return stdio if case.endswith("/stdio") else budget - budget // STDIO_SHARE


@dataclass(frozen=True)
class CellContext:
    """What every F1 cell of this session shares: O6's dropped fields, the budget counter, the run's seed and the
    round's folder."""

    volatile: dict[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    round_dir: Path
    debug_view: list[str]
    """The tools the v8 edge offers, which decides what a cell can run (``unavailable_reason``)."""

    def budget_of(self, case: str, tool: str, kind: str) -> CellBudget:
        """The cell's budget, no more at the heavy tier than its strategy can supply (``counted_budget``)."""
        if not self.counter.fixed:
            return self.counter.cell(case, share_of(case))
        return counted_budget(self.counter, case, share_of(case), strategy_of(STRATEGIES[tool], kind))

    def cell(
        self, case: str, caller: TwinCaller, copies: ProjectCopies, deadline: Deadline | None
    ) -> FuzzCell:
        """The cell ``case`` through ``caller`` on ``copies``, under the tool's cap ``deadline``."""
        tool, kind = case.split("/")[1:3]
        check = CallCell(
            case,
            tool,
            caller,
            copies,
            declared_limit(tool, None),
            intended(tool, kind),
            self.volatile.get(tool, frozenset()),
            STRATEGIES[tool].refuses,
            deadline,
        )
        return FuzzCell(
            target="F1",
            cell=case,
            budget=self.budget_of(case, tool, kind),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F1", index),
            seed=self.seed,
            deadline=deadline,
        )


@pytest.fixture(scope="session")
def cell_context(
    o6_volatile_fields: dict[str, frozenset[str]],
    fuzz_budget: BudgetCounter,
    fuzz_seed: int,
    round_dir: Path,
    debug_view: list[str],
) -> CellContext:
    return CellContext(o6_volatile_fields, fuzz_budget, fuzz_seed, round_dir, debug_view)


def stdio_caller(lane: Lane, scratch_root: Path) -> StdioCaller:
    benchhand = shutil.which("benchhand")
    assert benchhand is not None, "the candidate's benchhand isn't on PATH"
    # The machine library is $XDG_CONFIG_HOME/benchhand: a folder of this session's own, so no result depends on
    # the user's library and no call writes to it.
    config = tempfile.mkdtemp(prefix="xdg-config-", dir=scratch_root)
    # No provider is selected, so the server's start finds no environment to warm (spec 014, FR-054): a warm-up
    # builds each runnable provider's environment, and every cell's server would do it again.
    library = Path(config) / "benchhand"
    library.mkdir()
    (library / "benchhand.toml").write_text("[providers]\nselect = []\n", encoding="utf-8")
    environment = {**child_environment(), "XDG_CONFIG_HOME": config}
    placement = Placement(scratch_root, scratch_root, environment)
    return StdioCaller(lane, Path(benchhand), placement, ChildLimits(MEMORY_CAP_BYTES))


@dataclass
class StdioHost:
    """The stdio servers the F1 cells share, with what opens a copy of the v8 project for them. The v8 project is
    opened with ``init`` once, and each tool's cells serve a copy of it. A tool's two cells (valid and invalid) run
    on one server and one copy, the server ending when a cell of another tool starts, ``release`` finds it no longer
    clean (``StdioCaller.keep_if_clean``) or the host closes; a sampled example's second call (O6) runs on a server
    of its own, which ends with its cell."""

    lane: Lane
    scratch_root: Path
    caller: StdioCaller
    projects: dict[str, tuple[Path, Path]] = field(default_factory=dict)
    """The copies each cell's servers serve, by case: its working copy, and its twin's."""
    opened: Path | None = None
    """The v8 project opened with ``init``, which each tool's copy is a copy of."""
    shared: tuple[str, ProjectCopies] | None = None
    """The tool whose cells share a server, and the copies of its cells."""

    @classmethod
    def start(cls, lane: Lane, scratch_root: Path) -> StdioHost:
        return cls(lane, scratch_root, stdio_caller(lane, scratch_root))

    def _opened_project(self) -> Path:
        if self.opened is None:
            opened = ProjectCopies.plant(
                Path(tempfile.mkdtemp(prefix="f01-opened-", dir=self.scratch_root)), V8_PROJECT
            )
            init_project(self.lane, self.scratch_root, opened)
            self.opened = opened.work
        return self.opened

    def copies_for(self, case: str, scratch: Path) -> ProjectCopies:
        """The copies the cell ``case`` serves, planted under ``scratch``: those of the tool's first cell, with a
        twin and a sentinel of their own, or, when a cell of another tool ran last, a new copy of the opened project,
        the last tool's server ending."""
        tool = case.split("/")[1]
        if self.shared is not None and self.shared[0] == tool:
            copies = dataclasses.replace(
                self.shared[1], twin=scratch / "twin", sentinel=Sentinel.plant(scratch / "sentinel")
            )
        else:
            if self.shared is not None:
                self.caller.close_project(self.shared[1].work)
            copies = ProjectCopies.plant(scratch, self._opened_project())
        self.shared = (tool, copies)
        self.projects[case] = (copies.work, copies.twin)
        return copies

    def release(self, case: str) -> None:
        """The cell ``case`` is done: end its twin's server, and its working copy's unless that is the shared tool's
        and clean for the tool's next cell. So between cells no server runs but that one. A later call of the cell
        starts new ones, which the next ``release`` judges too."""
        work, twin = self.projects.get(case, (None, None))
        if twin is not None:
            self.caller.close_project(twin)
        if work is None:
            return
        if self.shared is not None and self.shared[1].work == work:
            self.caller.keep_if_clean(work)
        else:
            self.caller.close_project(work)

    def close(self) -> None:
        self.caller.close()


def build_f01_run(
    context: CellContext,
    v8_worker: DebugWorker,
    v8_seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
    stdio: StdioHost,
) -> FuzzRun:
    """Every F1 cell, each made on first use on its own project copies, the cells of one tool under its cap. A
    reproducer for a cell that generation skips (``unavailable_reason``) is left unreplayed. A stdio cell serves a fresh copy of the v8 project, opened with ``init``; a debug cell calls ``v8_worker`` on a copy
    of the session's opened v8 seed."""
    deadlines: dict[str, Deadline] = {}

    def make(case: str) -> FuzzCell:
        tool = case.split("/")[1]
        deadline = deadlines.setdefault(tool, Deadline.after(cap_seconds(active_profile(), "F1")))
        over_stdio = case.endswith("/stdio")
        caller: TwinCaller = stdio.caller if over_stdio else v8_worker
        scratch = tmp_path_factory.mktemp("f01-cell")
        copies = stdio.copies_for(case, scratch) if over_stdio else ProjectCopies.plant(scratch, v8_seed)
        return context.cell(case, caller, copies, deadline)

    return FuzzRun(
        "F1",
        CASE_IDS,
        make,
        unavailable=lambda case: unavailable_reason(case, context.debug_view),
        release=stdio.release,
    )


@pytest.fixture(scope="module")
def stdio_host(lane: Lane, scratch_root: Path) -> Iterator[StdioHost]:
    host = StdioHost.start(lane, scratch_root)
    yield host
    host.close()


@pytest.fixture(scope="module")
def f01_run(
    cell_context: CellContext,
    v8_worker: DebugWorker,
    v8_seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    stdio_host: StdioHost,
) -> FuzzRun:
    """Every F1 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f01_run(cell_context, v8_worker, v8_seed_project, tmp_path_factory, stdio_host)


def spend(run: FuzzRun, case: str, context: CellContext, stdio: StdioHost | None = None) -> None:
    """Generate the cell ``case``, write what failed to the round, and fail on any failure, incomplete example, or
    budget left unspent for a reason other than the tool's cap. A cap that ends the cell is no pytest failure, but
    the round records the case ``incomplete``, and the cell's report carries its count to the round's budget check.
    A stdio cell's twin server ends with the cell, and its working copy's unless it is clean for the tool's next
    cell (``StdioHost.release``), whatever the cell gave."""
    _, tool, kind = case.split("/")[:3]
    require_available(case, context.debug_view)
    try:
        cell = run.cell(case)
        cell.generate(strategy_of(STRATEGIES[tool], kind))
        written = cell.finish(context.round_dir)
    finally:
        if stdio is not None:
            stdio.release(case)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("tool", TOOLS)
def test_f01_in_process_cell(tool: str, kind: str, f01_run: FuzzRun, cell_context: CellContext) -> None:
    spend(f01_run, case_id(tool, kind), cell_context)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("tool", TOOLS)
def test_f01_stdio_cell(
    tool: str, kind: str, f01_run: FuzzRun, cell_context: CellContext, stdio_host: StdioHost
) -> None:
    spend(f01_run, case_id(tool, kind, "stdio"), cell_context, stdio_host)


def servers_under(folder: Path) -> int:
    """How many ``benchhand mcp`` servers run on a project below ``folder``."""
    listed = subprocess.run(["ps", "-A", "-o", "args="], capture_output=True, text=True, check=True).stdout
    return sum(f"mcp --project {folder}/" in line for line in listed.splitlines())


def test_a_cell_that_is_done_ends_its_twin_s_server_and_keeps_the_working_copy_s_for_its_tool(
    own_stdio: OwnStdio, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A sampled example's second call (O6) runs on the twin copy, on a server of its own: a round holds some 250 MB
    for each one that outlives its cell. The working copy's server stays for the tool's next cell, and ends with the
    first cell of another tool."""
    host = own_stdio.host
    case = "F1/version.list/valid/stdio"
    copies = host.copies_for(case, tmp_path_factory.mktemp("f01-release"))
    copies.twin_from_work()
    for project in (copies.work, copies.twin):
        _, envelope = host.caller.call_envelope(project, "version.list", "{}", 60.0)
        assert envelope is not None
    assert servers_under(copies.work.parent) == 2

    host.release(case)

    assert servers_under(copies.work.parent) == 1
    next_copies = host.copies_for("F1/env.doctor/valid/stdio", tmp_path_factory.mktemp("f01-next"))
    assert next_copies.work != copies.work
    assert servers_under(copies.work.parent) == 0


def test_the_two_cells_of_a_tool_serve_one_copy_of_the_opened_project_and_a_twin_and_sentinel_each(
    own_stdio: OwnStdio, tmp_path_factory: pytest.TempPathFactory
) -> None:
    host = own_stdio.host

    valid = host.copies_for(case_id("version.list", "valid", "stdio"), tmp_path_factory.mktemp("f01-valid"))
    invalid = host.copies_for(
        case_id("version.list", "invalid", "stdio"), tmp_path_factory.mktemp("f01-invalid")
    )
    other = host.copies_for(case_id("env.doctor", "valid", "stdio"), tmp_path_factory.mktemp("f01-other"))

    assert invalid.work == valid.work
    assert len({valid.twin, invalid.twin}) == 2
    assert valid.sentinel.root != invalid.sentinel.root
    assert other.work != valid.work
    opened = (other.work / "benchhand.toml").read_text(encoding="utf-8")
    assert opened == (valid.work / "benchhand.toml").read_text(encoding="utf-8")
    assert re.search(r'^id = "', opened, re.MULTILINE)
    assert not re.search(
        r'^id = "', (V8_PROJECT / "benchhand.toml").read_text(encoding="utf-8"), re.MULTILINE
    )


@dataclass
class OwnStdio:
    """An F1 run on a stdio host of its own, so the servers it starts are the only ones on its project copies, and
    ``live``: the servers live on the session's project copies after each call, in order."""

    context: CellContext
    host: StdioHost
    run: FuzzRun
    live: list[int]


@pytest.fixture
def own_stdio(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[OwnStdio]:
    # A folder of this test's own: what a cell finds is written there, never into the round the session runs under.
    round_dir = request.getfixturevalue("tmp_path") / "own-round"
    context = dataclasses.replace(
        request.getfixturevalue("cell_context"), counter=BudgetCounter(), seed=0, round_dir=round_dir
    )
    host = StdioHost.start(request.getfixturevalue("lane"), request.getfixturevalue("scratch_root"))
    run = build_f01_run(
        context,
        request.getfixturevalue("v8_worker"),
        request.getfixturevalue("v8_seed_project"),
        request.getfixturevalue("tmp_path_factory"),
        host,
    )
    live: list[int] = []
    call = host.caller.call_envelope
    base = request.getfixturevalue("tmp_path_factory").getbasetemp()
    others = servers_under(base)

    def counted(project: Path, tool: str, arguments: str, deadline_seconds: float) -> Any:
        result = call(project, tool, arguments, deadline_seconds)
        live.append(servers_under(base) - others)
        return result

    monkeypatch.setattr(host.caller, "call_envelope", counted)
    yield OwnStdio(context, host, run, live)
    host.close()


@pytest.mark.parametrize("fails", [False, True])
def test_spend_leaves_no_server_of_a_stdio_cell_but_its_working_copy_s_whatever_the_cell_gave(
    fails: bool, own_stdio: OwnStdio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``spend`` releases the cell's servers when ``finish`` raises as well as when it returns: the twin's ends, and
    the working copy's stays for the tool's next cell."""
    case = case_id("version.list", "valid", "stdio")
    if fails:

        def broken(*_: Any) -> list[Path]:
            raise RuntimeError("finish failed")

        monkeypatch.setattr(FuzzCell, "finish", broken)

    with pytest.raises(RuntimeError, match="finish failed") if fails else contextlib.nullcontext():
        spend(own_stdio.run, case, own_stdio.context, own_stdio.host)

    assert own_stdio.live, "the cell never started a server, so the test proves nothing"
    assert servers_under(own_stdio.host.projects[case][0].parent) == 1
    own_stdio.host.close()
    assert servers_under(own_stdio.host.projects[case][0].parent) == 0


def write_reproducers(root: Path, twin: bool) -> None:
    """The reproducers of two stdio cells under ``root``, one of them twice, each with the O6 twin call or none."""
    items = [
        {"case_id": case_id(tool, "valid", "stdio"), "input": {}, "twin": twin}
        for tool in ("version.list", "env.doctor", "version.list")
    ]
    (root / "F1").mkdir()
    (root / "F1" / "reproducers.json").write_text(json.dumps({"reproducers": items}), encoding="utf-8")


@pytest.mark.parametrize(("twin", "live"), [(False, [1, 1, 2]), (True, [1, 2, 1, 2, 2, 3])])
def test_a_replay_holds_the_servers_of_one_cell_and_the_shared_one_at_a_time(
    twin: bool, live: list[int], tmp_path: Path, own_stdio: OwnStdio
) -> None:
    """Replay of the reproducers of two cells, one of them twice, keeps no server of a cell once its reproducer has
    replayed but the last tool's, which stays for its next cell, as generation does: a round replays the whole corpus,
    and a server is some 250 MB. A reproducer with the O6 twin call runs a second server, on the twin copy, and the
    next cell finds it ended. The third reproducer is the first cell's again, which isn't the shared tool's, so its
    server ends with it."""
    write_reproducers(tmp_path, twin)

    problems = replay_targets([own_stdio.run], [tmp_path])

    assert problems == {}
    assert own_stdio.live == live
    assert [servers_under(work.parent) for work, _ in own_stdio.host.projects.values()] == [0, 1]


class ReplayBroke(Exception):
    pass


def test_a_replay_that_raises_mid_cell_ends_the_twin_s_server_it_opened(
    tmp_path: Path, own_stdio: OwnStdio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The twin call of a reproducer raises once the work copy's server and the twin's both run: the replay ends the twin's
    before the error leaves, not at the session's teardown, and keeps the shared tool's."""
    write_reproducers(tmp_path, twin=True)
    counted = own_stdio.host.caller.call_envelope

    def raising(project: Path, tool: str, arguments: str, deadline_seconds: float) -> Any:
        result = counted(project, tool, arguments, deadline_seconds)
        if len(own_stdio.live) == 2:
            raise ReplayBroke
        return result

    monkeypatch.setattr(own_stdio.host.caller, "call_envelope", raising)
    with pytest.raises(ReplayBroke):
        replay_targets([own_stdio.run], [tmp_path])

    assert own_stdio.live == [1, 2], "the replay never held both servers, so the test proves nothing"
    assert [servers_under(work.parent) for work, _ in own_stdio.host.projects.values()] == [1]


STDIO_TRACEBACK = (
    b"Traceback (most recent call last):\n"
    b'  File "/candidate/benchhand_core/tools/version_list.py", line 7, in list_versions\n'
    b"KeyError: 'versions'\n"
)
STDIO_CELL = case_id("version.list", "valid", "stdio")


@pytest.fixture
def named_round(tmp_path: Path, cell_context: CellContext) -> Iterator[Path]:
    """The folder the session's round writes to, as ``BENCHHAND_EVAL_ROUND_DIR`` names one, already holding the
    reproducer and the finding draft of one crash of ``STDIO_CELL``, found at seed 123. A test that wants its
    ``own_stdio`` to inherit it asks for this fixture first."""
    crash = Failure(
        "O1",
        STDIO_CELL,
        "F1",
        "P1",
        {"original": True},
        seed=123,
        exception_type="KeyError",
        frames=tuple(traceback_frames(STDIO_TRACEBACK.decode())),
    )
    classes = CrashClasses()
    classes.add(crash)
    folder = tmp_path / "named-round"
    (reproducer,) = classes.write(folder / "corpus")
    write_finding_draft(folder, reproducer, STDIO_CELL, "the round's own detail")
    session_round = cell_context.round_dir
    object.__setattr__(cell_context, "round_dir", folder)  # frozen; put back below
    yield folder
    object.__setattr__(cell_context, "round_dir", session_round)


def test_a_stdio_cell_of_a_test_writes_what_it_finds_to_the_test_s_scratch_not_to_the_round(
    named_round: Path, own_stdio: OwnStdio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same crash class at seed 0 as the round found at seed 123, through the real ``spend``: the round's
    reproducer and draft keep their bytes, and the seed-0 ones land under the test's own folder."""
    original = {path: path.read_bytes() for path in sorted(named_round.rglob("*")) if path.is_file()}
    assert len(original) == 2
    counted = own_stdio.host.caller.call_envelope

    def crashing(project: Path, tool: str, arguments: str, deadline_seconds: float) -> Any:
        run, envelope = counted(project, tool, arguments, deadline_seconds)
        return dataclasses.replace(run, stderr=STDIO_TRACEBACK, returncode=1), envelope

    monkeypatch.setattr(own_stdio.host.caller, "call_envelope", crashing)
    with pytest.raises(AssertionError, match="failures, written to"):
        spend(own_stdio.run, STDIO_CELL, own_stdio.context, own_stdio.host)

    assert {path: path.read_bytes() for path in sorted(named_round.rglob("*")) if path.is_file()} == original
    scratch = own_stdio.context.round_dir
    assert scratch != named_round
    names = {path.relative_to(named_round).as_posix() for path in original}
    written = {
        path.relative_to(scratch).as_posix(): json.loads(path.read_text()) for path in scratch.rglob("*.json")
    }
    assert set(written) == names
    assert {document["reproducers"][0]["seed"] for name, document in written.items() if "corpus" in name} == {
        0
    }


# A planted crash: shrunk into the round's scratch, replayed by the next run, the committed corpus untouched
# (FR-030, SEC-008)


PLANTED_TRACEBACK = (
    b"Traceback (most recent call last):\n"
    b'  File "/candidate/benchhand_core/tools/version_verify.py", line 12, in verify\n'
    b"KeyError: 'recompose'\n"
)
PLANTED_CELL = case_id("version.verify", "valid")


@dataclass
class PlantedCrash:
    """The v8 debug-entry worker with one crash planted: a ``version.verify`` call with ``recompose`` true ends with a
    traceback and exit 1, as a crashing tool body would. It keeps each argument set it was given, in order."""

    worker: DebugWorker
    calls: list[Any] = field(default_factory=list)

    def close_project(self, project: Path, deadline_seconds: float = FORGET_SECONDS) -> Closed:
        return self.worker.close_project(project, deadline_seconds)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        value = json.loads(arguments)
        self.calls.append(value)
        if isinstance(value, dict) and value.get("recompose") is True:
            return dataclasses.replace(run, stderr=PLANTED_TRACEBACK, returncode=1), envelope
        return run, envelope


def committed_corpus_files() -> dict[str, bytes]:
    return {
        path.relative_to(CORPUS).as_posix(): path.read_bytes() for path in CORPUS.rglob("*") if path.is_file()
    }


def planted_run(
    cell_context: CellContext, caller: PlantedCrash, copies: ProjectCopies, roots: list[Path], round_dir: Path
) -> tuple[FuzzCell, list[Path]]:
    """One run of the planted cell, seed 0, with its own budget counter: replay under ``roots``, generate, then
    shrink and write what failed under ``round_dir``."""
    context = dataclasses.replace(cell_context, counter=BudgetCounter(), seed=0, round_dir=round_dir)
    run = FuzzRun("F1", frozenset({PLANTED_CELL}), lambda case: context.cell(case, caller, copies, None))
    run.replay(roots)
    cell = run.cell(PLANTED_CELL)
    cell.generate(strategy_of(STRATEGIES["version.verify"], "valid"))
    return cell, cell.finish(round_dir)


def test_a_planted_crash_is_shrunk_and_written_with_its_seed_to_the_round_scratch(
    tmp_path: Path, v8_worker: DebugWorker, copies: ProjectCopies, cell_context: CellContext
) -> None:
    before = committed_corpus_files()

    _, written = planted_run(
        cell_context, PlantedCrash(v8_worker), copies, [tmp_path / "committed"], tmp_path / "round"
    )

    digest = written[0].stem
    assert [path.relative_to(tmp_path / "round").as_posix() for path in written] == [
        f"corpus/F1/{digest}.json",
        f"findings/{draft_name(digest, PLANTED_CELL)}",
    ]
    reproducer, draft = (json.loads(path.read_text()) for path in written)
    assert reproducer["signature"] == {
        "oracle": "O1",
        "cause": "KeyError",
        "site": "benchhand_core/tools/version_verify.py:verify",
    }
    assert reproducer["reproducers"] == [
        {
            "case_id": "F1/version.verify/valid",
            "input": {"recompose": True},
            "seed": 0,
            "twin": False,
            "reruns": {"count": 1, "reproduced": True},
        }
    ]
    assert (draft["reproducer_file"], draft["reproducers"]) == (
        f"corpus/F1/{digest}.json",
        reproducer["reproducers"],
    )
    assert committed_corpus_files() == before


def test_the_next_run_replays_the_committed_corpus_then_the_round_s_reproducer_before_generating(
    tmp_path: Path, v8_worker: DebugWorker, copies: ProjectCopies, cell_context: CellContext
) -> None:
    planted_run(cell_context, PlantedCrash(v8_worker), copies, [tmp_path / "committed"], tmp_path / "first")
    committed = tmp_path / "committed"
    classes = CrashClasses()
    classes.add(Failure("O4", PLANTED_CELL, "F1", "P1", {"recompose": False}, seed=0))
    classes.write(committed)
    open_findings = tmp_path / "first" / "corpus"
    before = committed_corpus_files(), {path: path.read_bytes() for path in sorted(tmp_path.rglob("*.json"))}
    caller = PlantedCrash(v8_worker)

    cell, _ = planted_run(
        cell_context,
        caller,
        copies,
        replay_roots({OPEN_REPRODUCERS_VARIABLE: str(open_findings)}, corpus=committed),
        tmp_path / "second",
    )

    assert caller.calls[:2] == [{"recompose": False}, {"recompose": True}]
    assert cell.sources[:3] == [
        ExampleSource.corpus_replay,
        ExampleSource.corpus_replay,
        ExampleSource.generated,
    ]
    assert (cell.budget.replayed, cell.budget.replay_failed) == (2, 1)
    assert [failure.input for failure, _ in cell.failures][0] == {"recompose": True}
    assert (committed_corpus_files(), {path: path.read_bytes() for path in sorted(before[1])}) == before


def test_a_saved_input_for_a_tool_the_v8_edge_cannot_dispatch_is_unreplayed_not_clean(
    tmp_path: Path, f01_run: FuzzRun
) -> None:
    """``record.validate`` has no v8 layout, so the edge answers ``chain.dispatch.unknown_tool`` to every call; a
    valid-input oracle takes that named refusal, so replaying ``{}`` would read as a clean pass."""
    cell = "F1/record.validate/valid"
    classes = CrashClasses()
    classes.add(Failure("O1", cell, "F1", "P1", {}, seed=0, exception_type="KeyError"))
    classes.write(tmp_path / "committed")

    problems = replay_targets([f01_run], [tmp_path / "committed"])

    assert set(problems) == {"F1"}
    assert problems["F1"]["unreplayed"] == [cell]
    assert list(problems["F1"]["unavailable"]) == [cell]
    assert cell not in f01_run.cells

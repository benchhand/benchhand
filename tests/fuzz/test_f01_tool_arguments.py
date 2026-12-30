# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F1 tool arguments (spec 017 FR-027 to FR-030, US5 scenario 1, research R1 and R2).

Each tool's argument sets come from its published input schema in ``benchhand_contracts/tools/registry.json``
through ``hypothesis-jsonschema``, valid and invalid; no shape is written here (FR-029), but for the tools of
``EXPLICIT_STRATEGIES``, whose conditional unions that library filters too much on. 90% of a cell's budget
goes through the in-process debug entry and 10% over a long-lived stdio session. Each tool's seed is its schema's
first example, on the seeded lamp-arm project in process and on the v8 project ``tests/fixtures/lamp-fdm`` over stdio,
because ``benchhand mcp`` serves only a v8 project (spec 014, FR-026); the stdio seeds have their own expected results.

What a tool gives depends on how far it is built, read from the shipped registry and the chain's ``debug`` view:
an admin tool is refused at dispatch on ``debug``; a tool behind a release flag that is off by default isn't
offered, and neither is a tool of the stub list whose descriptor alone ships; a stub-list tool's body ends in
``tool.not_built``. Over stdio a non-admin tool whose descriptor sets no ``v8_layout`` isn't offered either. Those
are the only skips; any other missing tool, seed or strategy fails. The debug entry is the chain ``build_chain``
builds, with surface ``debug`` (lead ruling on bhn-ma9cz).

Every cell of the session is one ``FuzzRun``: the committed corpus replays for every cell, then the open findings'
reproducers, before any cell generates. Each tool's cells share its 30-minute cap (FR-028)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import tempfile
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
from release_eval.boundary import (
    CallCell,
    Caller,
    Intended,
    ProjectCopies,
    intended_or_named_refusal,
    refused_with,
    schema_refusal,
)
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, ExampleSource, target_budget
from release_eval.crash_class import CrashClasses, Failure
from release_eval.fuzz import (
    CORPUS,
    MEMORY_CAP_BYTES,
    OPEN_REPRODUCERS_VARIABLE,
    STDIO_SHARE,
    ArgumentStrategies,
    DebugWorker,
    FuzzCell,
    FuzzRun,
    StdioCaller,
    argument_strategies,
    gap_report,
    invalid_variants,
    replay_roots,
    write_gap_report,
)
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit
from release_eval.runner import ChildLimits, ContainedRun, Lane, Placement, child_environment

pytestmark = pytest.mark.fuzz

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
BUILT_SEED_RESULTS = {
    # The seeded project is the prototype's layout (C-33), so the topology run stops at the inspection, before it
    # starts a job. Its own cases run on a built v8 project in packages/benchhand-core/tests/topopt/test_tool.py.
    "analysis.topopt": ("error", ["project.old_layout"]),
    "env.doctor": ("ok", []),  # plus the environment's own doctor findings, see ENVIRONMENT_FINDINGS
    # The debug entry runs no job service, so each jobs tool says so; their own cases are tests/api/test_build_tools.py
    # and test_jobs_tools_restart.py.
    "jobs.cancel": ("error", ["jobs.journal_unavailable"]),
    "jobs.result": ("error", ["jobs.journal_unavailable"]),
    "jobs.status": ("error", ["jobs.journal_unavailable"]),
    # The seeded project doesn't open (C-33), so flow.guide gives the open-project guide, which finds nothing.
    "flow.guide": ("ok", []),
    # the seeded project is the prototype's layout, and the flow moves write a v8 project's benchhand.toml
    "flow.advance": ("error", ["flow.migration.no_project"]),
    "flow.loop_back": ("error", ["flow.migration.no_project"]),
    "project.open": ("error", ["project.old_layout"]),  # the seeded project is the prototype's layout (C-33)
    # The debug worker's host has no home folder, so the machine library has no place: each machine tool says so
    # before it reads or writes anything (design-v8.7 §7). The tools' own cases are in tests/machines.
    "machine.edit": ("error", ["machine.library_unavailable"]),
    "machine.list": ("error", ["machine.library_unavailable"]),
    "machine.new": ("error", ["machine.library_unavailable"]),
    "machine.show": ("error", ["machine.library_unavailable"]),
    # The seeded project is the prototype's layout (C-33): model.build stops at the inspection, and each kernel tool
    # finds no sealed version. Their own cases are tests/api/test_build_tools.py and test_model_tools.py.
    "model.build": ("error", ["project.old_layout"]),
    "model.diff": ("error", ["version.not_sealed"]),
    "model.export": ("error", ["version.not_sealed"]),
    "model.inspect": ("error", ["version.not_sealed"]),
    "model.interference": ("error", ["version.not_sealed"]),
    "model.mass_props": ("error", ["version.not_sealed"]),
    "model.measure": ("error", ["version.not_sealed"]),
    "model.section": ("error", ["kernel.version_unknown"]),
    "evidence.assess": ("error", ["evidence.version_unknown"]),
    "evidence.digest": ("error", ["evidence.version_unknown"]),
    "project.check_profile": (
        "ok",
        ["profile.not_asked", "profile.storage_superseded"],
    ),  # the check's findings, now in the envelope (spec 011 FR-043)
    "project.questions": ("ok", []),
    "project.record_profile": ("error", ["profile.answer_missing"] * 9),
    "provider.cli": ("error", ["infra.provider.environment_failed"]),
    "recheck.verify": ("ok", ["recheck.stamp_missing"]),
    # The debug entry opens no project, so the release tools say so before they read anything. Their own cases run on
    # a v8 project in packages/benchhand-core/tests/release.
    "release.approve": ("error", ["release.no_project"]),
    "release.compose": ("error", ["release.no_project"]),
    "release.prepare": ("error", ["release.no_project"]),
    "release.withdraw": ("error", ["release.no_project"]),
    "recheck.stamp": ("refused", ["recheck.decision_not_staged"]),
    "record.approve_decision": ("error", ["decision.no_project"]),
    # serve.start stops at the inspection of the seeded project, the prototype's layout (C-33), and starts nothing;
    # serve.status and serve.stop find none running. Their own cases run over MCP in
    # packages/benchhand/tests/api/test_serve_tools.py.
    "serve.start": ("error", ["project.old_layout"]),
    "serve.status": ("ok", []),
    "serve.stop": ("ok", []),
    # The seeded project is the prototype's layout, which no open records (C-33), so the edit writes nothing. Its own
    # cases run on a v8 project in packages/benchhand-core/tests/record/test_record_edit_tool.py.
    "record.edit": ("error", ["project.old_layout"]),
    "record.list": ("error", ["project.old_layout"]),  # it lists what a save of an opened v8 project keeps
    "record.read": ("ok", []),
    "record.validate": ("ok", []),
    # the seeded project holds design/, the prototype's layout, and the decision tools write a v8 project's decisions/
    "record.write_decision": ("error", ["decision.no_project"]),
    "record.write_exploration": ("error", ["decision.no_project"]),
    "result.retrieve": ("refused", ["envelope.handle_unknown"]),
    "sdk.describe": ("ok", []),
    # The v8 version tools stop at the inspection of the seeded project, the prototype's layout (C-33), before they
    # read or write. Their own cases run on a v8 project in packages/benchhand-core/tests/api/test_version_store_tools.py.
    "version.delete": ("error", ["project.old_layout"]),
    "version.diff": ("error", ["project.old_layout"]),
    "version.list": ("error", ["project.old_layout"]),
    "version.parts": ("error", ["version.not_sealed"]),
    "version.restore": ("error", ["project.old_layout"]),
    "version.save": ("error", ["project.old_layout"]),
    "version.seal": ("refused", ["chain.policy.stage_unknown"]),  # the seeded project records no stage
    "version.verify": ("error", ["version.not_sealed"]),
    # With no folder, write.replay works on the call's project, the seeded one, and stops at the same inspection as
    # the version tools. Its own cases run over MCP in packages/benchhand/tests/api/test_server_replay.py.
    "write.replay": ("error", ["project.old_layout"]),
}
"""The intended status and findings of each built tool's seed on the seeded project, which has no recheck stamp,
no staged decision, no saved result and no sealed version, and on its edge's provider host, which finds the packaged
``solver-calculix`` as a built-in but has no ``uv``, so no environment
builder: ``provider.cli``'s seed is ``infra.provider.environment_failed``, and nothing starts. The run's edge has the
production package root, so ``record.validate``'s stamp names the packaged flow it reads. The built tool
``flow.migrate`` is behind the release flag ``flow-migration``."""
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
"""The project the stdio cells serve: ``benchhand mcp`` starts only on a folder that holds ``benchhand.toml`` (spec 014,
FR-026), which the prototype-layout seed of the debug cells doesn't."""


SEED_OVERRIDES: dict[str, Any] = {"record.read": {"path": "design/product.yaml"}}
"""The seed of a tool whose first schema example names a file the seeded project doesn't hold. ``record.read`` reads
any file of the project folder (``record/read`` 0.3.0, bead bhn-yxm1r.7), and its examples name v8 files such as
``benchhand.toml``, while the seeded project is still the prototype's lamp-arm under ``design/``."""


def seed_arguments(tool: str) -> Any:
    """The tool's valid seed: its override, else its schema's first example."""
    return SEED_OVERRIDES.get(tool, SCHEMAS[tool]["examples"][0])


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
    """Pass when ``debug`` offers the tool or refuses it as admin; skip a tool behind an off release flag or a
    stub-list tool whose descriptor alone ships; fail any other missing tool."""
    if is_admin(tool) or tool in debug_view:
        return
    flag = ENTRIES[tool]["descriptor"].get("flag")
    if flag in OFF_FLAGS:
        pytest.skip(f"{tool} is behind the release flag {flag}, off by default")
    if tool in STUB_BEADS:
        pytest.skip(f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}")
    pytest.fail(f"{tool} isn't offered on surface debug, and no flag or stub bead says why")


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


@pytest.fixture
def copies(tmp_path: Path, seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, seed_project)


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


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_valid_seed_reaches_its_intended_result(
    tool: str, debug_worker: DebugWorker, debug_view: list[str], copies: ProjectCopies
) -> None:
    require_offered(tool, debug_view)

    envelope = envelope_of(debug_worker, copies, tool, seed_arguments(tool))

    if is_admin(tool):
        assert (envelope["status"], finding_codes(envelope)) == ("error", [codes.DISPATCH_ADMIN_REFUSED])
        return
    if finding_codes(envelope) == [NOT_BUILT]:
        if tool not in STUB_BEADS:
            pytest.fail(f"{tool} answered {NOT_BUILT}, but it isn't on the stub list")
        pytest.skip(f"{tool}'s body is a stub until {STUB_BEADS[tool]}")
    assert tool in BUILT_SEED_RESULTS, f"{tool} is built but has no intended seed result"
    status, expected = BUILT_SEED_RESULTS[tool]
    if prefix := ENVIRONMENT_FINDINGS.get(tool):
        assert envelope["status"] == status
        others = [
            finding["code"]
            for finding in envelope.get("findings", [])
            if not finding["code"].startswith(prefix)
        ]
        assert others == expected
        return
    assert (envelope["status"], finding_codes(envelope)) == (status, expected)


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_s_invalid_variant_gets_the_documented_refusal(
    tool: str, debug_worker: DebugWorker, debug_view: list[str], copies: ProjectCopies
) -> None:
    require_offered(tool, debug_view)

    envelope = envelope_of(debug_worker, copies, tool, invalid_seed(tool))

    refusal = codes.DISPATCH_ADMIN_REFUSED if is_admin(tool) else codes.VALIDATION_ARGUMENT_INVALID
    assert envelope["status"] == "error"
    assert refusal in finding_codes(envelope)


def test_recheck_verify_s_seed_gives_its_verdict_on_the_seeded_project(
    debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    envelope = envelope_of(debug_worker, copies, "recheck.verify", seed_arguments("recheck.verify"))

    payload = envelope["payload"]
    assert (envelope["status"], payload["mode"], payload["status"]) == ("ok", "staged", "fail")
    assert [finding["code"] for finding in payload["findings"]] == ["recheck.stamp_missing"]


@pytest.mark.parametrize("arguments", ["null", "[]", '""', "0", "true", "[{}]"])
def test_arguments_that_are_no_json_object_get_argument_not_json(
    arguments: str, debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    _, envelope = debug_worker.call_envelope(copies.work, "recheck.verify", arguments, 60.0)

    assert envelope is not None
    assert (envelope["status"], finding_codes(envelope)) == ("error", [codes.VALIDATION_ARGUMENT_NOT_JSON])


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


class StdioSeedSessions:
    """The stdio sessions of the seed tests, each on a copy opened with ``init``: one server on one copy of the v8
    project for every read tool, so a test costs a call, not a server start; and a server and copy of its own for
    each write tool, because a write changes what the next tool finds (a saved version, a written decision, the
    machine library), and its result must not depend on which tests ran before it."""

    def __init__(self, lane: Lane, scratch_root: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
        self._lane, self._scratch_root, self._folders = lane, scratch_root, tmp_path_factory
        self._callers: list[StdioCaller] = []
        self._shared = self._start()

    def _start(self) -> tuple[StdioCaller, ProjectCopies]:
        caller = stdio_caller(self._lane, self._scratch_root)
        self._callers.append(caller)
        copies = ProjectCopies.plant(self._folders.mktemp("f01-seed"), V8_PROJECT)
        init_project(self._lane, self._scratch_root, copies)
        return caller, copies

    def envelope(self, tool: str, arguments: Any, *, refused: bool = False) -> dict[str, Any]:
        """The tool's envelope. A write tool runs on a server of its own unless ``refused``: a call the schema or
        the dispatch refuses writes nothing, so it shares the read tools' server."""
        own = ENTRIES[tool]["descriptor"]["access"] == "write" and not refused
        caller, copies = self._start() if own else self._shared
        _, envelope = caller.call_envelope(copies.work, tool, json.dumps(arguments), 60.0)
        assert envelope is not None, f"{tool} gave no envelope over stdio"
        return envelope

    def close(self) -> None:
        for caller in self._callers:
            caller.close()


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

    def cell(self, case: str, caller: Caller, copies: ProjectCopies, deadline: Deadline | None) -> FuzzCell:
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
            budget=self.counter.cell(case, share_of(case)),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F1", index),
            seed=self.seed,
            deadline=deadline,
        )


@pytest.fixture(scope="session")
def cell_context(
    o6_volatile_fields: dict[str, frozenset[str]], fuzz_budget: BudgetCounter, fuzz_seed: int, round_dir: Path
) -> CellContext:
    return CellContext(o6_volatile_fields, fuzz_budget, fuzz_seed, round_dir)


def stdio_caller(lane: Lane, scratch_root: Path) -> StdioCaller:
    benchhand = shutil.which("benchhand")
    assert benchhand is not None, "the candidate's benchhand isn't on PATH"
    # The machine library is $XDG_CONFIG_HOME/benchhand: a folder of this session's own, so no result depends on
    # the user's library and no call writes to it.
    config = tempfile.mkdtemp(prefix="xdg-config-", dir=scratch_root)
    environment = {**child_environment(), "XDG_CONFIG_HOME": config}
    placement = Placement(scratch_root, scratch_root, environment)
    return StdioCaller(lane, Path(benchhand), placement, ChildLimits(MEMORY_CAP_BYTES))


@dataclass
class StdioHost:
    """The stdio server the F1 cells share, with what opens a copy of the v8 project for it."""

    lane: Lane
    scratch_root: Path
    caller: StdioCaller

    @classmethod
    def start(cls, lane: Lane, scratch_root: Path) -> StdioHost:
        return cls(lane, scratch_root, stdio_caller(lane, scratch_root))

    def open(self, copies: ProjectCopies) -> None:
        init_project(self.lane, self.scratch_root, copies)

    def close(self) -> None:
        self.caller.close()


def build_f01_run(
    context: CellContext,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    stdio: StdioHost,
) -> FuzzRun:
    """Every F1 cell, each made on first use on its own project copies, the cells of one tool under its cap. A
    stdio cell serves a copy of the v8 project, a debug cell a copy of the seeded prototype project."""
    deadlines: dict[str, Deadline] = {}

    def make(case: str) -> FuzzCell:
        tool = case.split("/")[1]
        deadline = deadlines.setdefault(tool, Deadline.after(CAP_SECONDS["F1"]))
        over_stdio = case.endswith("/stdio")
        caller: Caller = stdio.caller if over_stdio else debug_worker
        copies = ProjectCopies.plant(
            tmp_path_factory.mktemp("f01-cell"), V8_PROJECT if over_stdio else seed_project
        )
        if over_stdio:
            stdio.open(copies)
        return context.cell(case, caller, copies, deadline)

    return FuzzRun("F1", CASE_IDS, make)


@pytest.fixture(scope="session")
def f01_run(
    request: pytest.FixtureRequest,
    cell_context: CellContext,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[FuzzRun]:
    """Every F1 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    lane: Lane = request.getfixturevalue("lane")
    scratch_root: Path = request.getfixturevalue("scratch_root")
    stdio = StdioHost.start(lane, scratch_root)
    yield build_f01_run(cell_context, debug_worker, seed_project, tmp_path_factory, stdio)
    stdio.close()


def spend(run: FuzzRun, tool: str, case: str, debug_view: list[str], round_dir: Path) -> None:
    """Generate the cell ``case``, write what failed to the round, and fail on any failure, incomplete example, or
    budget left unspent."""
    if case.endswith("/stdio"):
        require_offered_on_mcp(tool)
    else:
        require_offered(tool, debug_view)
    cell = run.cell(case)
    cell.generate(strategy_of(STRATEGIES[tool], case.split("/")[2]))
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("tool", TOOLS)
def test_f01_in_process_cell(
    tool: str, kind: str, debug_view: list[str], f01_run: FuzzRun, cell_context: CellContext
) -> None:
    spend(f01_run, tool, case_id(tool, kind), debug_view, cell_context.round_dir)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("tool", TOOLS)
def test_f01_stdio_cell(
    tool: str, kind: str, debug_view: list[str], f01_run: FuzzRun, cell_context: CellContext
) -> None:
    spend(f01_run, tool, case_id(tool, kind, "stdio"), debug_view, cell_context.round_dir)


# A planted crash: shrunk into the round's scratch, replayed by the next run, the committed corpus untouched
# (FR-030, SEC-008)


PLANTED_TRACEBACK = (
    b"Traceback (most recent call last):\n"
    b'  File "/candidate/benchhand_core/recheck/verify.py", line 12, in verify\n'
    b"KeyError: 'committed'\n"
)
PLANTED_CELL = case_id("recheck.verify", "valid")


@dataclass
class PlantedCrash:
    """The debug-entry worker with one crash planted: a ``recheck.verify`` call with ``committed`` true ends with a
    traceback and exit 1, as a crashing tool body would. It keeps each argument set it was given, in order."""

    worker: DebugWorker
    calls: list[Any] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        value = json.loads(arguments)
        self.calls.append(value)
        if isinstance(value, dict) and value.get("committed") is True:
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
    cell.generate(strategy_of(STRATEGIES["recheck.verify"], "valid"))
    return cell, cell.finish(round_dir)


def test_a_planted_crash_is_shrunk_and_written_with_its_seed_to_the_round_scratch(
    tmp_path: Path, debug_worker: DebugWorker, copies: ProjectCopies, cell_context: CellContext
) -> None:
    before = committed_corpus_files()

    _, written = planted_run(
        cell_context, PlantedCrash(debug_worker), copies, [tmp_path / "committed"], tmp_path / "round"
    )

    digest = written[0].stem
    assert [path.relative_to(tmp_path / "round").as_posix() for path in written] == [
        f"corpus/F1/{digest}.json",
        f"findings/{digest}.json",
    ]
    reproducer, draft = (json.loads(path.read_text()) for path in written)
    assert reproducer["signature"] == {
        "oracle": "O1",
        "cause": "KeyError",
        "site": "benchhand_core/recheck/verify.py:verify",
    }
    assert reproducer["reproducers"] == [
        {
            "case_id": "F1/recheck.verify/valid",
            "input": {"committed": True},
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
    tmp_path: Path, debug_worker: DebugWorker, copies: ProjectCopies, cell_context: CellContext
) -> None:
    planted_run(
        cell_context, PlantedCrash(debug_worker), copies, [tmp_path / "committed"], tmp_path / "first"
    )
    committed = tmp_path / "committed"
    classes = CrashClasses()
    classes.add(Failure("O4", PLANTED_CELL, "F1", "P1", {"committed": False}, seed=0))
    classes.write(committed)
    open_findings = tmp_path / "first" / "corpus"
    before = committed_corpus_files(), {path: path.read_bytes() for path in sorted(tmp_path.rglob("*.json"))}
    caller = PlantedCrash(debug_worker)

    cell, _ = planted_run(
        cell_context,
        caller,
        copies,
        replay_roots({OPEN_REPRODUCERS_VARIABLE: str(open_findings)}, corpus=committed),
        tmp_path / "second",
    )

    assert caller.calls[:2] == [{"committed": False}, {"committed": True}]
    assert cell.sources[:3] == [
        ExampleSource.corpus_replay,
        ExampleSource.corpus_replay,
        ExampleSource.generated,
    ]
    assert (cell.budget.replayed, cell.budget.replay_failed) == (2, 1)
    assert [failure.input for failure, _ in cell.failures][0] == {"committed": True}
    assert (committed_corpus_files(), {path: path.read_bytes() for path in sorted(before[1])}) == before

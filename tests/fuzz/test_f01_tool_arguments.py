# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F1 tool arguments (spec 017 FR-027 to FR-030, US5 scenario 1, research R1 and R2).

Each tool's argument sets come from its published input schema in ``benchhand_contracts/tools/registry.json``
through ``hypothesis-jsonschema``, valid and invalid; no shape is written here (FR-029), but for the tools of
``EXPLICIT_STRATEGIES``, whose conditional unions that library filters too much on. 90% of a cell's budget
goes through the in-process debug entry and 10% over a long-lived stdio session. Each tool's seed is its schema's
first example, on the seeded lamp-arm project.

What a tool gives depends on how far it is built, read from the shipped registry and the chain's ``debug`` view:
an admin tool is refused at dispatch on ``debug``; a tool behind a release flag that is off by default isn't
offered, and neither is a tool of the stub list whose descriptor alone ships; a stub-list tool's body ends in
``tool.not_built``. Those are the only skips besides the stdio share, which waits for spec 014; any other missing
tool, seed or strategy fails. Until spec 014 lands, the debug entry is the chain ``build_chain`` builds, with
surface ``debug`` (lead ruling on bhn-ma9cz).

Every cell of the session is one ``FuzzRun``: the committed corpus replays for every cell, then the open findings'
reproducers, before any cell generates. Each tool's cells share its 30-minute cap (FR-028)."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand.flags import FLAGS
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
from release_eval.runner import ChildLimits, ContainedRun, Lane, Placement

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
    "model.diff": "bhn-ktmb",
    "selection.assess": "bhn-299p8",
}
"""The bead that builds each tool body still stubbed in ``benchhand_core.tools.wiring``, for the skip reason."""
OFF_FLAGS = frozenset(flag.key for flag in FLAGS if not flag.default)
"""The release flags off by default in ``benchhand/flags.py``: a tool behind one isn't offered (lead ruling)."""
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
    "recheck.stamp": ("refused", ["recheck.decision_not_staged"]),
    "record.approve_decision": ("error", ["decision.no_project"]),
    # The seeded project is the prototype's layout, which no open records (C-33), so the edit writes nothing. Its own
    # cases run on a v8 project in packages/benchhand-core/tests/record/test_record_edit_tool.py.
    "record.edit": ("error", ["project.old_layout"]),
    "record.read": ("ok", []),
    "record.validate": ("ok", []),
    # the seeded project holds design/, the prototype's layout, and the decision tools write a v8 project's decisions/
    "record.write_decision": ("error", ["decision.no_project"]),
    "record.write_exploration": ("error", ["decision.no_project"]),
    "result.retrieve": ("refused", ["envelope.handle_unknown"]),
    "sdk.describe": ("ok", []),
    # The v8 version tools stop at the inspection of the seeded project, the prototype's layout (C-33), before they
    # read or write. Their own cases run on a v8 project in packages/benchhand-core/tests/api/test_version_store_tools.py.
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
no FreeCAD, Chromium or viewer cache, gives it ``doctor.freecad.unknown``, ``doctor.chromium.unknown`` and
``doctor.viewer.threejs.unknown``, and ``doctor.uv.fail`` (an error) where its PATH holds no ``uv``. Which ones
depend on the machine, so the seed reaches its intended result when its status is the one in ``BUILT_SEED_RESULTS``
and every finding but the intended ones has the prefix, whatever its severity: the tool's status is ``ok`` for a
failed check too (FR-006 maps it to the exit code, not the status)."""
SPEC_014 = importlib.util.find_spec("benchhand_core.middleware.bound") is not None
SURFACES = ("debug", "stdio") if SPEC_014 else ("debug",)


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
    return StdioCaller(
        lane, Path(benchhand), Placement(scratch_root, scratch_root), ChildLimits(MEMORY_CAP_BYTES)
    )


def build_f01_run(
    context: CellContext,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    stdio: StdioCaller | None,
) -> FuzzRun:
    """Every F1 cell, each made on first use on its own project copies, the cells of one tool under its cap."""
    deadlines: dict[str, Deadline] = {}

    def make(case: str) -> FuzzCell:
        tool = case.split("/")[1]
        deadline = deadlines.setdefault(tool, Deadline.after(CAP_SECONDS["F1"]))
        caller = stdio if stdio is not None and case.endswith("/stdio") else debug_worker
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f01-cell"), seed_project)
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
    stdio = (
        stdio_caller(request.getfixturevalue("lane"), request.getfixturevalue("scratch_root"))
        if SPEC_014
        else None
    )
    yield build_f01_run(cell_context, debug_worker, seed_project, tmp_path_factory, stdio)
    if stdio is not None:
        stdio.close()


def spend(run: FuzzRun, tool: str, case: str, debug_view: list[str], round_dir: Path) -> None:
    """Generate the cell ``case``, write what failed to the round, and fail on any failure, incomplete example, or
    budget left unspent."""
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
@pytest.mark.skipif(
    not SPEC_014, reason="skip until spec 014 lands: no MCP server over stdio on main (bhn-3ca0)"
)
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

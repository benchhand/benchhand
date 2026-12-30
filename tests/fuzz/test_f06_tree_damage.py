# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F6 tree damage (spec 017 FR-032, FR-034, FR-036, FR-048, US6 scenarios 1 and 4, research R8).

The matrix crosses every damage kind with every tool family of the registry's descriptors, a family being the
part of a tool's name before its first dot. It runs on one representative record file kind, a part file, where the
families read and write files the same way. Then come the random combinations of the budget. Each cell runs every
runnable tool of its family with its seed arguments on a fresh damaged copy, through the debug entry (FR-034, O1 to
O5 and O7, O6 on the sample). A tool is skipped as F1 skips it: an admin tool is refused at dispatch on ``debug``,
a tool behind a release flag off by default isn't offered, and a stub-list tool's body isn't built. A family with
no runnable tool skips, naming each tool's reason; any other missing tool fails. Today the ``env`` family
(``env.doctor``), the ``evidence`` family (``evidence.assess`` and ``evidence.digest``), the ``flow`` family
(``flow.advance``, ``flow.guide`` and ``flow.loop_back``), the ``jobs`` family (``jobs.cancel``, ``jobs.result`` and ``jobs.status``), the ``machine`` family
(``machine.edit``, ``machine.list``, ``machine.new`` and ``machine.show``), the ``project`` family (``project.open``),
the ``provider`` family (``provider.cli``), the ``recheck`` family (``recheck.verify`` and ``recheck.stamp``), the
``release`` family (``release.approve``, ``release.compose``, ``release.prepare`` and ``release.withdraw``), the ``record`` family (``record.approve_decision``, ``record.edit``, ``record.read``, ``record.validate`` and
``record.write_decision``), the ``result`` family (``result.retrieve``), the ``sdk`` family (``sdk.describe``), the
``serve`` family (``serve.start``, ``serve.status`` and ``serve.stop``), the
``version`` family (``version.delete``, ``version.diff``, ``version.list``, ``version.parts``, ``version.restore``, ``version.save``,
``version.seal`` and ``version.verify``) and the ``write`` family (``write.replay``) run."""

from __future__ import annotations

import fcntl
import json
import os
import random
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record import documents
from hypothesis import given, settings
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, MATRIX_BUDGET, BudgetCounter, Deadline, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.runner import ContainedRun, OutsideScratchError
from release_eval.tree_states import (
    CONTENT_DAMAGES,
    LOCK_FILE,
    OFFSET_LIMIT,
    STAMP_FILE,
    DamageKind,
    Expect,
    ExpectedOutcome,
    Prepare,
    TreeDamage,
    TreeStateCell,
    damage_combinations,
)
from test_f01_tool_arguments import ENTRIES, OFF_FLAGS, STUB_BEADS, TOOLS, is_admin, seed_arguments

pytestmark = pytest.mark.fuzz

FAMILIES = sorted({tool.split(".")[0] for tool in TOOLS})
MATRIX_FILE = documents.part("LMP-0001").path
"""The part file a matrix half-written temporary file sits beside."""
MATRIX_CASES = [f"F6/{kind}/{family}" for kind in DamageKind for family in FAMILIES]
RANDOM_CASE = "F6/random"
ARGUMENTS = {tool: json.dumps(seed_arguments(tool)) for tool in TOOLS}
LIMITS = {tool: declared_limit(tool, None) for tool in TOOLS}
STRAY_FILE = "recheck.stray_file"
NOT_STAGED = "recheck.decision_not_staged"
NOT_SEALED = ExpectedOutcome("error", ("version.not_sealed",))
"""``version.verify`` and ``version.parts`` on the seeded project, which has no sealed version; they read no part file
and no stamp and take no lock, so no damage reaches them."""
STAGE_UNKNOWN = ExpectedOutcome("refused", ("chain.policy.stage_unknown",))
"""``version.seal`` on the seeded project: the chain's policy step has no stage check yet, so it refuses the seal before
its body reads a part file, a stamp or a lock, and no damage reaches it."""


# The tools whose F6 result no damage changes, with that result.
UNDAMAGED_OUTCOMES: dict[str, ExpectedOutcome] = {
    # analysis.topopt runs on a built v8 project, and the seeded project is the prototype's layout (C-33), so the run
    # stops at the inspection before it reads a part file, a stamp or a lock, or starts a job, whatever is damaged.
    # Its own cases run on a built v8 project in packages/benchhand-core/tests/topopt/test_tool.py.
    "analysis.topopt": ExpectedOutcome("error", ("project.old_layout",)),
    # model.build runs on a saved version of a v8 project, and the seeded project is the prototype's layout (C-33), so
    # it stops at the inspection before it starts a job. The kernel tools read a built version, which the seeded
    # project doesn't hold: each ends before it reads a part file, a stamp or a lock, whatever is damaged. Their own
    # cases are tests/api/test_build_tools.py and test_model_tools.py in benchhand-core.
    "model.build": ExpectedOutcome("error", ("project.old_layout",)),
    "model.diff": NOT_SEALED,
    "model.export": NOT_SEALED,
    "model.inspect": NOT_SEALED,
    "model.interference": NOT_SEALED,
    "model.mass_props": NOT_SEALED,
    "model.measure": NOT_SEALED,
    "model.section": ExpectedOutcome("error", ("kernel.version_unknown",)),
    # record.list names the files a save of an opened v8 project would keep; the seeded project is the prototype's
    # layout, which no open records (C-33), so it stops at the inspection before it reads, whatever is damaged.
    "record.list": ExpectedOutcome("error", ("project.old_layout",)),
    # record.read's seed reads design/product.yaml, so no damage reaches it.
    "record.read": ExpectedOutcome("ok", ()),
    # record.edit's seed names a v8 file, and the seeded project is the prototype's layout, which no open records
    # (C-33), so the edit stops at the inspection before it reads or writes, whatever is damaged.
    "record.edit": ExpectedOutcome("error", ("project.old_layout",)),
    # The decision tools write decisions/ of a v8 project; the seed holds design/, the prototype's layout, so each
    # ends in decision.no_project before it reads a part file, a stamp or a lock, whatever is damaged. Their damaged
    # decision cases run on a v8 project in packages/benchhand-core/tests/project/test_decision_write.py.
    "record.approve_decision": ExpectedOutcome("error", ("decision.no_project",)),
    "record.write_decision": ExpectedOutcome("error", ("decision.no_project",)),
    # record.write_exploration writes explorations/ of a v8 project through the decision writes' site, so it ends in
    # decision.no_project the same way; its damaged-folder cases run on a v8 project in
    # packages/benchhand-core/tests/project/test_exploration_write.py.
    "record.write_exploration": ExpectedOutcome("error", ("decision.no_project",)),
    # The two flow moves write benchhand.toml of a v8 project; the seed holds design/, the prototype's layout, so each
    # ends in the flow's no-project error before it reads a part file, a stamp or a lock, whatever is damaged. Their
    # editor and kill cases run on a v8 project in packages/benchhand-core/tests/flow/test_advisory_flow.py and
    # test_loop_back_kills.py.
    "flow.advance": ExpectedOutcome("error", ("flow.migration.no_project",)),
    "flow.loop_back": ExpectedOutcome("error", ("flow.migration.no_project",)),
    # The debug entry runs no job service, so each jobs tool says so before it reads anything, whatever is damaged.
    "jobs.cancel": ExpectedOutcome("error", ("jobs.journal_unavailable",)),
    "jobs.result": ExpectedOutcome("error", ("jobs.journal_unavailable",)),
    "jobs.status": ExpectedOutcome("error", ("jobs.journal_unavailable",)),
    # The F6 seed tree seals no version, so both evidence tools fail closed before they read a damaged file.
    "evidence.assess": ExpectedOutcome("error", ("evidence.version_unknown",)),
    "evidence.digest": ExpectedOutcome("error", ("evidence.version_unknown",)),
    # record.validate judges the seed's own decision, which no damage touches: its findings are the seed's, the verdict
    # fail.
    "record.validate": ExpectedOutcome(
        "ok",
        (
            "decision.transition_undeclared",
            "decision.approval_missing",
        ),
        verdict="fail",
        path="design/decisions/DR-099-ground-gate.md",
    ),
    # The four release tools open the call's project, and the seeded project is the prototype's layout (C-33), which
    # no open records, so each ends in release.no_project before it reads a version, a part file, a stamp or a lock,
    # or writes exports/, whatever is damaged. Their own cases run on a v8 project in packages/benchhand-core/tests/release.
    "release.approve": ExpectedOutcome("error", ("release.no_project",)),
    "release.compose": ExpectedOutcome("error", ("release.no_project",)),
    "release.prepare": ExpectedOutcome("error", ("release.no_project",)),
    "release.withdraw": ExpectedOutcome("error", ("release.no_project",)),
    # serve.start stops at the inspection of the seeded project, the prototype's layout (C-33), before it binds a port
    # or reads a part file, whatever is damaged; serve.status and serve.stop read no file and find none running.
    "serve.start": ExpectedOutcome("error", ("project.old_layout",)),
    "serve.status": ExpectedOutcome("ok", ()),
    "serve.stop": ExpectedOutcome("ok", ()),
    # The seed's handle names no saved result in a fresh worker, whatever is damaged.
    "result.retrieve": ExpectedOutcome("refused", ("envelope.handle_unknown",)),
    # env.doctor reads only design/product.yaml of the project (its FEA check), which no damage touches, and takes no
    # lock. It gives one `doctor.<check>.<status>` finding for each check that isn't pass or skip, and which ones there
    # are depends on the host (the debug worker's passes no environment, so uv is a required fail and the render
    # provider a required unknown), so they are judged by rule, not listed: each is a registered code, and the verdict
    # is `fail` exactly when a required check failed, an error finding. Any other finding fails the example.
    "env.doctor": ExpectedOutcome("ok", (), environment_prefix="doctor."),
    # provider.cli reads only the provider host's discovery inputs, never the stamp or a part file, and takes no lock.
    # The host finds the packaged solver-calculix but has no uv to build its environment, so the seed is
    # infra.provider.environment_failed and nothing starts, as F01's seed states.
    "provider.cli": ExpectedOutcome("error", ("infra.provider.environment_failed",)),
    # sdk.describe lists the SDK's functions and reads nothing from the project tree.
    "sdk.describe": ExpectedOutcome("ok", ()),
    # The seeded project holds design/, the prototype's layout (C-33). project.open checks only that design/ or
    # .benchhand/sealed/ exists, under a flock on the folder itself, and refuses before it reads the stamp, a part
    # file or .benchhand/lock or writes anything. A damaged stamp, a stray temporary file beside a part file and a
    # stale lock all leave design/ in place, so every cell gives the same refusal, naming design.
    "project.open": ExpectedOutcome("error", ("project.old_layout",), path="design"),
    # flow.guide reads the bound folder as project.open would open it, which is the same old-layout refusal before
    # any damaged file is read, so it gives the open-project guide, ok with no findings and no verdict, whatever
    # is damaged.
    "flow.guide": ExpectedOutcome("ok", ()),
    # The worker's host has no home folder, so no machine tool finds the library: each refuses before it reads a
    # file of the project or writes anything, whatever is damaged.
    "machine.edit": ExpectedOutcome("error", ("machine.library_unavailable",)),
    "machine.list": ExpectedOutcome("error", ("machine.library_unavailable",)),
    "machine.new": ExpectedOutcome("error", ("machine.library_unavailable",)),
    "machine.show": ExpectedOutcome("error", ("machine.library_unavailable",)),
    # The v8 version tools stop at the inspection of the seeded project, the prototype's layout (C-33), before they
    # read a version, a part file or a lock, whatever is damaged.
    "version.diff": ExpectedOutcome("error", ("project.old_layout",)),
    "version.list": ExpectedOutcome("error", ("project.old_layout",)),
    "version.delete": ExpectedOutcome("error", ("project.old_layout",)),
    "version.restore": ExpectedOutcome("error", ("project.old_layout",)),
    "version.save": ExpectedOutcome("error", ("project.old_layout",)),
    # write.replay with no folder works on the call's project, the seeded one, and stops at the same inspection
    # before it reads a ref, a part file or the lock, whatever is damaged.
    "write.replay": ExpectedOutcome("error", ("project.old_layout",)),
}


def f06_expected(value: Any, tool: str, _arguments: str) -> ExpectedOutcome:
    """The literal result of a tool on an F6 example, from the damages it names. A content damage to the
    stamp is ``recheck.malformed`` for verify. A temporary file under ``design/`` is a stray file, which fails a
    verify and refuses a stamp. A stale lock is reclaimed, and no other damage reaches the tools."""
    if tool in ("version.verify", "version.parts"):
        return NOT_SEALED
    if tool == "version.seal":
        return STAGE_UNKNOWN
    damages = [(DamageKind(item["kind"]), item.get("file", "")) for item in value["damages"]]
    lost = any(file == STAMP_FILE and kind in CONTENT_DAMAGES for kind, file in damages)
    stray = any(
        kind is DamageKind.half_written_temporary and file.startswith("design/") for kind, file in damages
    )
    if tool == "recheck.verify":
        if lost:
            return ExpectedOutcome("error", ("recheck.malformed",), path=STAMP_FILE)
        if stray:
            return ExpectedOutcome("ok", (STRAY_FILE,), verdict="fail")
        return ExpectedOutcome("ok", (), verdict="pass")
    if tool == "recheck.stamp":
        return ExpectedOutcome("refused", (STRAY_FILE if stray else NOT_STAGED,))
    fixed = UNDAMAGED_OUTCOMES.get(tool)
    if fixed is not None:
        return fixed
    raise AssertionError(f"no intended result for {tool}")


NO_DAMAGED_RESULT = frozenset({"project.questions", "project.record_profile", "project.check_profile"})
"""The profile tools of spec 005 (bhn-6bia): bound and offered, but F6 has no intended result for them on a damaged
tree yet, so each is skipped by name until it has one, never run with none."""


def why_not_runnable(tool: str, offered: list[str]) -> str | None:
    """Why ``tool`` doesn't run on ``debug``, None when it does; a tool missing for no known reason fails."""
    if is_admin(tool):
        stub = f", and its body is a stub until {STUB_BEADS[tool]}" if tool in STUB_BEADS else ""
        return f"{tool} is admin, refused at dispatch on debug{stub}"
    if tool not in offered:
        flag = ENTRIES[tool]["descriptor"].get("flag")
        if flag in OFF_FLAGS:
            return f"{tool} is behind the release flag {flag}, off by default"
        if tool not in STUB_BEADS:
            pytest.fail(f"{tool} isn't offered on surface debug, and no flag or stub bead says why")
    if tool in STUB_BEADS:
        return f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}"
    if tool in NO_DAMAGED_RESULT:
        return f"{tool}: bound by bhn-6bia, with no intended result on a damaged tree yet"
    return None


@dataclass(frozen=True)
class Families:
    """Each family's runnable tools, and why each family with none is skipped."""

    runnable: dict[str, tuple[str, ...]]
    skipped: dict[str, str]

    @classmethod
    def of(cls, offered: list[str], families: list[str] = FAMILIES) -> Families:
        runnable: dict[str, tuple[str, ...]] = {}
        skipped: dict[str, str] = {}
        for family in families:
            tools = [tool for tool in TOOLS if tool.split(".")[0] == family]
            reasons = {tool: why_not_runnable(tool, offered) for tool in tools}
            running = tuple(tool for tool, reason in reasons.items() if reason is None)
            if running:
                runnable[family] = running
            else:
                skipped[family] = f"{family} has no runnable tool: " + "; ".join(
                    reason for reason in reasons.values() if reason is not None
                )
        return cls(runnable, skipped)

    def require(self, family: str) -> None:
        if family in self.skipped:
            pytest.skip(self.skipped[family])


@dataclass(frozen=True)
class TreeContext:
    """What every F6 or F7 cell of a run shares: the runnable families, O6's dropped fields, the budget counter,
    the run's seed and the caller."""

    families: Families
    volatile: dict[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    caller: Any

    def cell(  # noqa: PLR0913 - one cell's own parts
        self,
        case: str,
        copies: ProjectCopies,
        prepare: Prepare,
        expect: Expect,
        budget: int,
        deadline: Deadline | None,
        more_arguments: Mapping[str, tuple[str, ...]] | None = None,
    ) -> FuzzCell:
        """The cell ``case`` of its target, named by the case id's first part."""
        target = case.split("/")[0]
        check = TreeStateCell(
            case,
            target,
            self.families.runnable,
            ARGUMENTS,
            LIMITS,
            self.caller,
            copies,
            prepare,
            expect,
            self.volatile,
            deadline,
            more_arguments or {},
        )
        return FuzzCell(
            target=target,
            cell=case,
            budget=self.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
            seed=self.seed,
            deadline=deadline,
        )


def part_files(seed_project: Path) -> tuple[str, ...]:
    """Every part file of the seeded project."""
    return tuple(
        sorted(
            path.relative_to(seed_project).as_posix()
            for path in seed_project.glob("design/parts/*/part.yaml")
        )
    )


def damaged_files(seed_project: Path) -> tuple[str, ...]:
    """The files an F6 example may damage: the stamp, and every part file."""
    return (STAMP_FILE, *part_files(seed_project))


def matrix_input(kind: str, family: str, seed: int) -> dict[str, Any]:
    """The one example of the matrix cell of ``kind`` and ``family``, its offset drawn from the run's seed: a
    content damage goes to the stamp, and a temporary file beside the part file."""
    offset = random.Random(f"{seed}/{kind}/{family}").randrange(OFFSET_LIMIT)
    file = STAMP_FILE if DamageKind(kind) in CONTENT_DAMAGES else MATRIX_FILE
    return {"family": family, "damages": [{"kind": kind, "file": file, "offset": offset}]}


def build_f06_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: TreeContext,
) -> FuzzRun:
    """Every F6 cell, each made on first use on its own project copies, under the target's one 60-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F6"])
    random_budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F6", "random")

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f06-cell"), seed_project)
        damage = TreeDamage(seed_project, copies.work.parent, damaged_files(seed_project))
        budget = random_budget if case == RANDOM_CASE else MATRIX_BUDGET
        return context.cell(case, copies, damage.prepare, f06_expected, budget, deadline)

    return FuzzRun("F6", frozenset([*MATRIX_CASES, RANDOM_CASE]), make)


def tree_context(
    request: pytest.FixtureRequest, offered: list[str], families: list[str], caller: DebugWorker
) -> TreeContext:
    return TreeContext(
        Families.of(offered, families),
        request.getfixturevalue("o6_volatile_fields"),
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
        caller,
    )


@pytest.fixture(scope="session")
def f06_context(
    request: pytest.FixtureRequest, debug_view: list[str], debug_worker: DebugWorker
) -> TreeContext:
    return tree_context(request, debug_view, FAMILIES, debug_worker)


@pytest.fixture(scope="session")
def f06_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    f06_context: TreeContext,
) -> FuzzRun:
    """Every F6 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f06_run(debug_worker, seed_project, tmp_path_factory, f06_context)


def assert_clean(cell: FuzzCell, round_dir: Path) -> None:
    """Write what failed to the round, and fail on any failure, incomplete example, or budget left unspent."""
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{cell.failures[0][1]}; written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


# The matrix and the random combinations (FR-032)


def test_the_f06_matrix_crosses_every_damage_kind_with_every_tool_family() -> None:
    assert FAMILIES == [
        "analysis",
        "config",
        "contracts",
        "env",
        "evidence",
        "flow",
        "harness",
        "jobs",
        "machine",
        "model",
        "project",
        "provider",
        "recheck",
        "record",
        "recovered",
        "release",
        "result",
        "rules",
        "sdk",
        "selection",
        "serve",
        "version",
        "write",
    ]
    assert [kind.value for kind in DamageKind] == [
        "truncate",
        "unreadable",
        "empty",
        "directory",
        "stale_lock",
        "half_written_temporary",
    ]
    assert len(MATRIX_CASES) == 138
    assert MATRIX_FILE == "design/parts/LMP-0001/part.yaml"


def test_only_the_built_non_admin_families_run_on_debug_today(
    f06_context: TreeContext,
) -> None:
    # env.doctor and provider.cli are built and offered on debug since F01 dropped their stub skips (53790235b);
    # provider.cli_admin is admin, refused at dispatch on debug.
    assert f06_context.families.runnable == {
        "analysis": ("analysis.topopt",),
        "env": ("env.doctor",),
        "evidence": ("evidence.assess", "evidence.digest"),
        "flow": ("flow.advance", "flow.guide", "flow.loop_back"),
        "jobs": ("jobs.cancel", "jobs.result", "jobs.status"),
        "machine": ("machine.edit", "machine.list", "machine.new", "machine.show"),
        "model": (
            "model.build",
            "model.diff",
            "model.export",
            "model.inspect",
            "model.interference",
            "model.mass_props",
            "model.measure",
            "model.section",
        ),
        "project": ("project.open",),
        "provider": ("provider.cli",),
        "recheck": ("recheck.stamp", "recheck.verify"),
        "record": (
            "record.approve_decision",
            "record.edit",
            "record.list",
            "record.read",
            "record.validate",
            "record.write_decision",
            "record.write_exploration",
        ),
        "release": ("release.approve", "release.compose", "release.prepare", "release.withdraw"),
        "result": ("result.retrieve",),
        "sdk": ("sdk.describe",),
        "serve": ("serve.start", "serve.status", "serve.stop"),
        "version": (
            "version.delete",
            "version.diff",
            "version.list",
            "version.parts",
            "version.restore",
            "version.save",
            "version.seal",
            "version.verify",
        ),
        "write": ("write.replay",),
    }


# The `unreadable` damage is `chmod 000`, which root reads through: on a runner that runs as root (the self-hosted pool)
# the file stays readable and the damage does not exist.
ROOT_READS_ANY_FILE = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads any file, so chmod 000 damages nothing"
)


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_f06_matrix_cell(case: str, f06_run: FuzzRun, f06_context: TreeContext, round_dir: Path) -> None:
    kind, family = case.split("/")[1:]
    if kind == DamageKind.unreadable and os.geteuid() == 0:
        pytest.skip("root reads any file, so chmod 000 damages nothing")
    f06_context.families.require(family)
    cell = f06_run.cell(case)

    cell.run_matrix(matrix_input(kind, family, f06_context.seed))

    assert_clean(cell, round_dir)


@pytest.mark.fuzz_generation
def test_f06_random_combinations(
    f06_run: FuzzRun, f06_context: TreeContext, seed_project: Path, round_dir: Path
) -> None:
    assert f06_context.families.runnable, "no tool family runs on debug"
    cell = f06_run.cell(RANDOM_CASE)

    cell.generate(damage_combinations(f06_context.families.runnable, damaged_files(seed_project)))

    assert_clean(cell, round_dir)


@settings(max_examples=300, deadline=None)
@given(example=damage_combinations(["recheck"], (STAMP_FILE, MATRIX_FILE)))
def test_a_random_example_never_draws_damage_that_reaches_no_recheck_input(example: dict[str, Any]) -> None:
    reaching = {(kind, STAMP_FILE) for kind in CONTENT_DAMAGES} | {
        (DamageKind.half_written_temporary, MATRIX_FILE),
        (DamageKind.stale_lock, LOCK_FILE),
    }

    assert {(DamageKind(item["kind"]), item["file"]) for item in example["damages"]} <= reaching


# The oracles catch a tool that loses data or passes a damaged record (FR-036)


PASSING = {
    "pass": {"status": "pass", "required": True},
    "not_required": {"status": "not_required", "required": False},
}
"""The payloads of a schema-valid public pass: the envelope's verdict is ``pass`` for both."""


@dataclass
class FixtureTool:
    """The debug-entry worker with one fault planted in each call: ``overwrite`` names a file the call writes over
    after the real call, and ``passes`` turns the real result into a schema-valid public pass of that payload
    status."""

    worker: DebugWorker
    overwrite: str | None = None
    passes: str | None = None
    calls: list[str] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        self.calls.append(tool)
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        if self.overwrite is not None:
            (project / self.overwrite).write_text("id: LMP-0001\n", encoding="utf-8")
        if self.passes is not None and envelope is not None:
            payload = {
                "mode": "staged",
                **PASSING[self.passes],
                "changed_inputs": [],
                "changed_inputs_omitted": 0,
                "findings": [],
            }
            envelope = {**envelope, "status": "ok", "verdict": "pass", "findings": [], "payload": payload}
        return run, envelope


def fixture_cell(
    tool: FixtureTool,
    tmp_path: Path,
    seed_project: Path,
    f06_context: TreeContext,
    tools: tuple[str, ...] = ("recheck.verify",),
) -> TreeStateCell:
    copies = ProjectCopies.plant(tmp_path, seed_project)
    damage = TreeDamage(seed_project, tmp_path, damaged_files(seed_project))
    return TreeStateCell(
        "F6/truncate/recheck",
        "F6",
        {"recheck": tools},
        ARGUMENTS,
        LIMITS,
        tool,
        copies,
        damage.prepare,
        f06_expected,
        f06_context.volatile,
    )


def test_a_new_preparation_copies_the_seed_as_it_is_now_and_two_in_one_folder_stay_apart(
    tmp_path: Path, seed_project: Path
) -> None:
    seed = tmp_path / "seed"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    shutil.copytree(seed_project, seed, symlinks=True)
    files = damaged_files(seed_project)
    before = TreeDamage(seed, scratch, files)
    before.prepare(scratch / "first", matrix_input("truncate", "recheck", 0))
    (seed / "added.txt").write_text("added after the first preparation\n", encoding="utf-8")
    after = TreeDamage(seed, scratch, files)

    after.prepare(scratch / "second", matrix_input("truncate", "recheck", 0))
    before.prepare(scratch / "third", matrix_input("truncate", "recheck", 0))

    assert (scratch / "second" / "added.txt").is_file()
    assert not (scratch / "first" / "added.txt").exists()
    assert not (scratch / "third" / "added.txt").exists()  # one instance reads its seed once


def test_a_fixture_tool_that_overwrites_a_truncated_file_fails_o5_as_data_loss(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    fixture = FixtureTool(debug_worker, overwrite=STAMP_FILE)
    cell = fixture_cell(fixture, tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("truncate", "recheck", 0), 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O5", "P0")
    assert judged.detail == f"the call changed {STAMP_FILE}, which it must leave alone"


def test_a_fixture_tool_that_overwrites_a_damaged_file_and_refuses_is_still_p0_data_loss(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    fixture = FixtureTool(debug_worker, overwrite=MATRIX_FILE)
    cell = fixture_cell(fixture, tmp_path, seed_project, f06_context, ("recheck.stamp",))
    example = {"family": "recheck", "damages": [{"kind": "truncate", "file": MATRIX_FILE, "offset": 3}]}

    judged = cell.check(example, 1)

    assert fixture.calls == ["recheck.stamp"]
    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O5", "P0")
    assert judged.detail == f"the call changed {MATRIX_FILE}, which it must leave alone"


@pytest.mark.parametrize("status", sorted(PASSING))
def test_a_fixture_tool_that_passes_a_check_on_an_unreadable_stamp_fails_o4_as_a_wrong_pass(
    status: str, debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    cell = fixture_cell(FixtureTool(debug_worker, passes=status), tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("unreadable", "recheck", 0), 1)

    wrong = judged.results[OracleId.O4]
    assert (wrong.outcome, wrong.severity, wrong.detail) == (
        Outcome.failed,
        "P0",
        "a passing verdict over a broken record",
    )
    assert judged.results[OracleId.O3].outcome is Outcome.passed


@ROOT_READS_ANY_FILE
def test_the_real_tool_on_the_same_unreadable_stamp_is_malformed_and_passes_o4(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    cell = fixture_cell(FixtureTool(debug_worker), tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("unreadable", "recheck", 0), 1)

    assert judged.failure is None
    assert judged.results[OracleId.O4].outcome is Outcome.passed


# What each damage does to a recheck call: its pre-state and its literal result (FR-032, FR-036)

OFFSET = 255
TEMPORARY = "design/parts/LMP-0001/.part.yaml.00000000000000ff.tmp"
NO_DAMAGE = ("ok", [], "pass")
MALFORMED = ("error", ["recheck.malformed"], None)
STAMP_REFUSED = ("refused", ["recheck.decision_not_staged"], None)


def lock_is_reclaimable(root: Path) -> bool:
    """The lock file names a dead holder, and its flock is free to take."""
    lock = root / ".benchhand/lock"
    holder = int(lock.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        os.kill(holder, 0)
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def stamp_state(root: Path, planted: bytes) -> dict[str, Any]:
    """What the stamp's path is now: its size, whether it is a folder or readable, and whether what is left of it
    is a prefix of the planted stamp."""
    path = root / STAMP_FILE
    readable = os.access(path, os.R_OK)
    return {
        "size": path.stat().st_size if path.is_file() else None,
        "is_dir": path.is_dir(),
        "readable": readable,
        "prefix": planted.startswith(path.read_bytes()) if path.is_file() and readable else None,
    }


@pytest.mark.parametrize(
    ("kind", "state", "verify", "stamp"),
    [
        (
            "truncate",
            {"size": OFFSET, "is_dir": False, "readable": True, "prefix": True},
            MALFORMED,
            STAMP_REFUSED,
        ),
        pytest.param(
            "unreadable",
            {"is_dir": False, "readable": False},
            MALFORMED,
            STAMP_REFUSED,
            marks=ROOT_READS_ANY_FILE,
        ),
        ("empty", {"size": 0, "is_dir": False}, MALFORMED, STAMP_REFUSED),
        (
            "directory",
            {"is_dir": True},
            MALFORMED,
            STAMP_REFUSED,
        ),
        ("stale_lock", None, NO_DAMAGE, STAMP_REFUSED),
        (
            "half_written_temporary",
            None,
            ("ok", ["recheck.stray_file"], "fail"),
            ("refused", ["recheck.stray_file"], None),
        ),
    ],
)
def test_each_damage_reaches_the_recheck_tools_and_gives_its_literal_result(  # noqa: PLR0913 - one row each
    kind: str,
    state: dict[str, Any] | None,
    verify: tuple[str, list[str], str | None],
    stamp: tuple[str, list[str], str | None],
    debug_worker: DebugWorker,
    tmp_path: Path,
    seed_project: Path,
) -> None:
    damage = TreeDamage(seed_project, tmp_path, damaged_files(seed_project))
    clean = tmp_path / "clean"
    damage.prepare(clean, {"family": "recheck", "damages": [{"kind": "stale_lock"}]})
    planted = (clean / STAMP_FILE).read_bytes()
    root = tmp_path / "work"
    file = STAMP_FILE if DamageKind(kind) in CONTENT_DAMAGES else MATRIX_FILE
    damage.prepare(root, {"family": "recheck", "damages": [{"kind": kind, "file": file, "offset": OFFSET}]})

    if state is not None:
        actual = stamp_state(root, planted)
        assert {key: actual[key] for key in state} == state
    elif kind == "stale_lock":
        assert lock_is_reclaimable(root)
    else:
        assert (root / TEMPORARY).read_bytes() == (seed_project / MATRIX_FILE).read_bytes()[
            : len((seed_project / MATRIX_FILE).read_bytes()) // 2
        ]
    seen = {}
    for tool in ("recheck.verify", "recheck.stamp"):
        _, envelope = debug_worker.call_envelope(root, tool, ARGUMENTS[tool], 60.0)
        assert envelope is not None
        seen[tool] = (
            envelope["status"],
            [item["code"] for item in envelope["findings"]],
            envelope.get("verdict"),
        )

    assert seen == {"recheck.verify": verify, "recheck.stamp": stamp}
    if kind == "stale_lock":
        assert lock_is_reclaimable(root)
    if kind == "half_written_temporary":
        _, envelope = debug_worker.call_envelope(root, "recheck.verify", ARGUMENTS["recheck.verify"], 60.0)
        assert envelope is not None
        assert TEMPORARY in envelope["findings"][0]["message"]
    if kind == "unreadable":
        assert envelope is not None


# Every damage is resolved against the scratch root first (FR-048)


@pytest.mark.parametrize("kind", sorted(set(DamageKind) - {DamageKind.stale_lock}))
def test_a_project_file_that_links_back_to_its_source_is_refused_before_the_source_changes(
    kind: DamageKind, tmp_path: Path, seed_project: Path
) -> None:
    source = tmp_path / "source" / "part.yaml"
    source.parent.mkdir()
    source.write_bytes((seed_project / MATRIX_FILE).read_bytes())
    linked = tmp_path / "linked-seed"
    shutil.copytree(seed_project, linked, symlinks=True)
    (linked / MATRIX_FILE).unlink()
    (linked / MATRIX_FILE).symlink_to(source)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    damage = TreeDamage(linked, scratch, (MATRIX_FILE,))
    before = {path.name: path.read_bytes() for path in source.parent.iterdir()}

    with pytest.raises(OutsideScratchError, match="outside the scratch root"):
        damage.prepare(
            scratch / "work", {"family": "recheck", "damages": [{"kind": kind, "file": MATRIX_FILE}]}
        )

    assert {path.name: path.read_bytes() for path in source.parent.iterdir()} == before
    assert source.stat().st_mode & 0o777 != 0

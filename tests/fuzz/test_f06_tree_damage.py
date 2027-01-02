# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F6 tree damage (spec 017 FR-032, FR-034, FR-036, FR-048, US6 scenarios 1 and 4, research R8).

The matrix crosses every damage kind with every tool family of the registry's descriptors, a family being the
part of a tool's name before its first dot, on one representative record file kind, a part file. A cell runs only
where a kept tool reads the damage (``release_eval.coverage.F6_REACHING``): on the v8 seed (``v8_seed_project``),
through the debug entry on ``benchhand mcp``'s edge, the content damages go to ``parts/LMP-0001/part.toml``, which
``record.edit`` and ``record.read`` take by path and ``version.save`` reads with the project. Each call is judged on O1 to O5 and O7, O6 on the sample, and on
the literal result the damage gives, which names the damaged file: the damage turns the tool's baseline pass into
a named non-pass. Every other cell of the matrix is retired, named not covered in the round's report and refused
a budget (``coverage.uncovered``), the stale store lock among them: its holder is dead, so a write takes it and gives
the undamaged pass. Then come the random combinations of the budget, over ``version.save``.

The prototype's seed, the recheck stamp it was damaged through and the families that ran on it went with the
recheck tools (design-v8.7 §14, M5.7b and M5.7c): no damage reached a tool there, so none of those cells is
credited."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import random
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from release_eval.boundary import ProjectCopies
from release_eval.budget import (
    MATRIX_BUDGET,
    BudgetCounter,
    Deadline,
    UncoveredCellError,
    active_profile,
    cap_seconds,
    target_budget,
)
from release_eval.coverage import (
    DAMAGE_KINDS,
    F6_RANDOM,
    F6_RANDOM_TOOLS,
    F6_REACHING,
    tool_families,
    uncovered,
)
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.round_plugin import assert_finished
from release_eval.runner import ContainedRun, OutsideScratchError
from release_eval.tree_states import (
    CONTENT_DAMAGES,
    UNREADABLE_DAMAGES,
    DamageKind,
    Expect,
    ExpectedOutcome,
    MalformedStateError,
    NamedNonPass,
    Prepare,
    TreeDamage,
    TreeStateCell,
    damage_combinations,
    parse_damages,
    store_lock_file,
)
from test_f01_tool_arguments import TOOLS, V8_PROJECT, seed_arguments

pytestmark = pytest.mark.fuzz

FAMILIES = sorted({tool.split(".")[0] for tool in TOOLS})
MATRIX_FILE = "parts/LMP-0001/part.toml"
"""The part file the content damages go to."""
CROSSING = [f"F6/{kind}/{family}" for kind in DamageKind for family in FAMILIES]
MATRIX_CASES = sorted(F6_REACHING)
RANDOM_CASE = F6_RANDOM
SEED_PART = (V8_PROJECT / MATRIX_FILE).read_bytes()
EDITED = SEED_PART + b"# edited by record.edit during the release eval (F6)\n"
ARGUMENTS = {
    "record.edit": json.dumps(
        {"path": MATRIX_FILE, "start": hashlib.sha256(SEED_PART).hexdigest(), "text": EDITED.decode()}
    ),
    "record.read": json.dumps({"path": MATRIX_FILE}),
    "version.save": json.dumps(seed_arguments("version.save")),
}
"""Each F6 tool's arguments on the v8 seed: ``record.edit`` and ``record.read`` name the damaged part file, and the
edit starts from the seed's bytes of it."""
LIMITS = {tool: declared_limit(tool, None) for tool in TOOLS}
GIT_WRITERS = frozenset({"version.save", "record.edit"})

SAVED = ExpectedOutcome(
    "ok", ("machine.not_found", "save.check_not_passed", "save.documents_left_out", "git.branch_skipped")
)
"""``version.save`` on the v8 seed: it saves, the seed names a machine the worker's empty library lacks, so a save
check doesn't pass and the envelope names it, its ``README.md`` and ``MAPPING.md`` are in no capture glob (the
warning is right for a project folder's documents, as F1's seed result has it), and the seed's config asks nothing
of the branch, so the version is its tag only."""
BASELINE = {
    "record.edit": ExpectedOutcome("ok", ()),
    "record.read": ExpectedOutcome("ok", ()),
    "version.save": SAVED,
}
"""Each F6 tool's pass on the undamaged v8 seed."""
CONFLICT = ExpectedOutcome("refused", ("write.conflict",), path=MATRIX_FILE)
"""``record.edit`` over a part file whose bytes are no longer the ones it started from: the one-path write refuses,
naming the file, and leaves it as it is."""
NAMED: dict[tuple[str, str], ExpectedOutcome] = {
    ("truncate", "record.edit"): CONFLICT,
    ("truncate", "version.save"): ExpectedOutcome(
        "error", ("save.invalid", "save.documents_left_out"), path=MATRIX_FILE
    ),
    ("unreadable", "record.edit"): ExpectedOutcome("error", ("record.unreadable",), path=MATRIX_FILE),
    ("unreadable", "record.read"): ExpectedOutcome("error", ("record.unreadable",), path=MATRIX_FILE),
    ("unreadable", "version.save"): ExpectedOutcome("error", ("record.unreadable",), path=MATRIX_FILE),
    ("empty", "record.edit"): CONFLICT,
    ("empty", "version.save"): ExpectedOutcome(
        "error", ("record.empty", "save.documents_left_out"), path=MATRIX_FILE
    ),
    ("directory", "record.edit"): CONFLICT,
    ("directory", "record.read"): ExpectedOutcome("error", ("record.path_refused",), path=MATRIX_FILE),
    ("directory", "version.save"): ExpectedOutcome("error", ("record.path_refused",), path=MATRIX_FILE),
}
"""The literal result each damage gives each tool of its cell: a content damage's names the damaged file."""
KNOWN_FAILURES: dict[str, str] = {}
"""The matrix cells the retargeted seed found failing, each expected to fail until its tool is fixed."""
RANDOM_KINDS = frozenset(CONTENT_DAMAGES - {DamageKind.directory})
"""The content damages of the random combinations: a folder in a part file's place is left out, as its finding
(``record.path_refused``) is a path refusal, not a content one; the matrix judges it."""
RANDOM_CODES = frozenset({"save.invalid", "record.empty", "record.unreadable", "record.schema"})
"""The findings ``version.save`` gives on a damaged part file: a prefix that isn't TOML, no bytes, no read, or a
prefix that is TOML but not a part."""


def first_value_offset(data: bytes) -> int:
    """The offset just after the ``=`` of the first line that isn't a comment or blank, so a truncation there
    leaves the file stopping where a value is due: no prefix of it is a file."""
    offset = 0
    for line in data.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith(b"#") and b"=" in line:
            return offset + line.index(b"=") + 1
        offset += len(line)
    raise AssertionError("a valid file has a key")


def f06_expected(value: Any, tool: str, _arguments: str) -> ExpectedOutcome:
    """The literal result of a tool on an F6 matrix example."""
    kind = value["damages"][0]["kind"]
    if (kind, tool) in NAMED:
        return NAMED[kind, tool]
    raise AssertionError(f"no intended result for {tool} on {kind}")


def random_expected(lock: str) -> Expect:
    """The rule of the random combinations, whose stale lock is ``lock``."""

    def expect(value: Any, _tool: str, _arguments: str) -> NamedNonPass:
        return NamedNonPass(tuple(parse_damages(value, PART_FILES, lock)), RANDOM_CODES)

    return expect


PART_FILES = tuple(
    sorted(path.relative_to(V8_PROJECT).as_posix() for path in V8_PROJECT.glob("parts/*/part.toml"))
)
"""Every part file of the v8 seed, which the random combinations damage."""


@dataclass(frozen=True)
class TreeContext:
    """What every F6 or F7 cell of a run shares: the tools and arguments it runs, O6's dropped fields, the budget
    counter, the run's seed and the caller."""

    arguments: Mapping[str, str]
    volatile: Mapping[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    caller: Any

    def cell(  # noqa: PLR0913 - one cell's own parts
        self,
        case: str,
        family_tools: Mapping[str, tuple[str, ...]],
        copies: ProjectCopies,
        prepare: Prepare,
        expect: Expect,
        budget: int,
        deadline: Deadline | None,
    ) -> FuzzCell:
        """The cell ``case`` of its target, named by the case id's first part, running ``family_tools``."""
        target = case.split("/")[0]
        check = self.check(case, family_tools, copies, prepare, expect, deadline)
        return FuzzCell(
            target=target,
            cell=case,
            budget=self.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
            seed=self.seed,
            deadline=deadline,
        )

    def check(  # noqa: PLR0913 - one cell's own parts
        self,
        case: str,
        family_tools: Mapping[str, tuple[str, ...]],
        copies: ProjectCopies,
        prepare: Prepare,
        expect: Expect,
        deadline: Deadline | None = None,
        caller: Any = None,
    ) -> TreeStateCell:
        return TreeStateCell(
            case,
            case.split("/")[0],
            family_tools,
            self.arguments,
            LIMITS,
            caller or self.caller,
            copies,
            prepare,
            expect,
            self.volatile,
            deadline,
            git_writers=GIT_WRITERS,
        )


def matrix_input(kind: str, family: str, seed: int, lock: str) -> dict[str, Any]:
    """The one example of the matrix cell of ``kind`` and ``family``: a truncation just after the part file's
    first ``=``, any other content damage at an offset drawn from the run's seed, or the stale store lock."""
    if kind == DamageKind.stale_lock:
        return {"family": family, "damages": [{"kind": kind, "file": lock}]}
    offset = (
        first_value_offset(SEED_PART)
        if kind == DamageKind.truncate
        else random.Random(f"{seed}/{kind}/{family}").randrange(1 << 16)
    )
    return {"family": family, "damages": [{"kind": kind, "file": MATRIX_FILE, "offset": offset}]}


def cell_tools(case: str) -> dict[str, tuple[str, ...]]:
    family = case.split("/")[2] if case != RANDOM_CASE else "version"
    return {family: F6_REACHING[case] if case != RANDOM_CASE else F6_RANDOM_TOOLS}


def build_f06_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: TreeContext
) -> FuzzRun:
    """Every F6 cell a kept tool reaches, each made on first use on its own copies of the v8 seed, under the
    target's one 60-minute cap."""
    deadline = Deadline.after(cap_seconds(active_profile(), "F6"))
    random_budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F6", "random")
    lock = store_lock_file(seed_project)

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f06-cell"), seed_project)
        damage = TreeDamage(seed_project, copies.work.parent, PART_FILES, lock)
        if case == RANDOM_CASE:
            expect, budget = random_expected(lock), random_budget
        else:
            expect, budget = f06_expected, MATRIX_BUDGET
        return context.cell(case, cell_tools(case), copies, damage.prepare, expect, budget, deadline)

    return FuzzRun("F6", frozenset([*MATRIX_CASES, RANDOM_CASE]), make)


def tree_context(
    request: pytest.FixtureRequest, caller: DebugWorker, arguments: Mapping[str, str]
) -> TreeContext:
    return TreeContext(
        arguments,
        request.getfixturevalue("o6_volatile_fields"),
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
        caller,
    )


@pytest.fixture(scope="session")
def f06_context(request: pytest.FixtureRequest, v8_worker: DebugWorker) -> TreeContext:
    return tree_context(request, v8_worker, ARGUMENTS)


@pytest.fixture(scope="session")
def f06_run(
    v8_seed_project: Path, tmp_path_factory: pytest.TempPathFactory, f06_context: TreeContext
) -> FuzzRun:
    """Every F6 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f06_run(v8_seed_project, tmp_path_factory, f06_context)


@pytest.fixture(scope="session")
def store_lock(v8_seed_project: Path) -> str:
    return store_lock_file(v8_seed_project)


@dataclass(frozen=True)
class Kit:
    """What a fixture-tool test of F6 uses: the run's context, the v8 worker and seed, and the seed's store lock."""

    context: TreeContext
    worker: DebugWorker
    seed: Path
    lock: str

    def cell(self, case: str, tools: Mapping[str, tuple[str, ...]], root: Path, caller: Any) -> TreeStateCell:
        copies = ProjectCopies.plant(root, self.seed)
        damage = TreeDamage(self.seed, copies.work.parent, PART_FILES, self.lock)
        return self.context.check(case, tools, copies, damage.prepare, f06_expected, caller=caller)


@pytest.fixture(scope="session")
def kit(f06_context: TreeContext, v8_worker: DebugWorker, v8_seed_project: Path, store_lock: str) -> Kit:
    return Kit(f06_context, v8_worker, v8_seed_project, store_lock)


def assert_clean(cell: FuzzCell, round_dir: Path) -> None:
    """Write what failed to the round, and fail on any failure, incomplete example, or budget left unspent for a
    reason other than the target's cap. A cap is no pytest failure, but the round records the case ``incomplete``
    and the cell's report carries its shortfall to the round's budget check."""
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{cell.failures[0][1]}; written to {[str(path) for path in written]}"
    assert_finished(cell.budget)


# The matrix and the random combinations (FR-032)


def test_the_f06_matrix_crosses_every_damage_kind_with_every_family_and_each_cell_runs_or_is_retired() -> (
    None
):
    assert [kind.value for kind in DamageKind] == list(DAMAGE_KINDS)
    assert tool_families() == FAMILIES
    retired = {cell for cell in uncovered() if cell.startswith("F6/")}
    assert set(MATRIX_CASES).isdisjoint(retired)
    assert set(MATRIX_CASES) | retired == set(CROSSING)
    for case in MATRIX_CASES:
        family = case.split("/")[2]
        reaching = F6_REACHING[case]
        assert reaching, f"{case} runs no tool"
        assert all(tool.split(".")[0] == family for tool in reaching), case
    # The content damages all go to the one part file, so a kind that runs reaches every family that runs: a cell
    # dropped from the matrix would be retired without a reason of its own.
    kinds = {case.split("/")[1] for case in MATRIX_CASES}
    families = {case.split("/")[2] for case in MATRIX_CASES}
    assert set(MATRIX_CASES) == {f"F6/{kind}/{family}" for kind in kinds for family in families}


def test_every_tool_an_f06_cell_runs_is_offered_on_the_v8_seed_and_has_a_named_result(
    v8_worker: DebugWorker, v8_seed_project: Path
) -> None:
    offered = v8_worker.offered(v8_seed_project, 60.0)
    tools = {tool for tools in F6_REACHING.values() for tool in tools} | set(F6_RANDOM_TOOLS)

    assert offered is not None
    assert tools <= set(offered)
    for case, cell in F6_REACHING.items():
        kind = case.split("/")[1]
        assert all((kind, tool) in NAMED for tool in cell), case


def test_a_retired_cell_gets_no_budget_so_nothing_it_ran_could_count() -> None:
    with pytest.raises(UncoveredCellError, match="F6/truncate/sdk is not covered"):
        BudgetCounter().cell("F6/truncate/sdk", MATRIX_BUDGET)


@pytest.mark.parametrize("case", ["F6/stale_lock/record", "F6/stale_lock/version"])
def test_a_stale_lock_cell_is_retired_as_its_write_gives_the_undamaged_pass(case: str) -> None:
    assert "no result shows the tool took the planted lock" in uncovered()[case]
    with pytest.raises(UncoveredCellError, match=f"{case} is not covered"):
        BudgetCounter().cell(case, MATRIX_BUDGET)


# The `unreadable` damage is `chmod 000`, which root reads through: on a runner that runs as root (the self-hosted pool)
# the file stays readable and the damage does not exist.
ROOT_READS_ANY_FILE = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads any file, so chmod 000 damages nothing"
)


def matrix_param(case: str) -> Any:
    if case in KNOWN_FAILURES:
        return pytest.param(
            case, marks=pytest.mark.xfail(reason=KNOWN_FAILURES[case], raises=AssertionError, strict=True)
        )
    return case


@pytest.mark.parametrize("case", [matrix_param(case) for case in MATRIX_CASES])
def test_f06_matrix_cell(
    case: str, f06_run: FuzzRun, f06_context: TreeContext, store_lock: str, round_dir: Path
) -> None:
    kind, family = case.split("/")[1:]
    if kind == DamageKind.unreadable and os.geteuid() == 0:
        pytest.skip("root reads any file, so chmod 000 damages nothing")
    cell = f06_run.cell(case)

    cell.run_matrix(matrix_input(kind, family, f06_context.seed, store_lock))

    assert_clean(cell, round_dir)


@pytest.mark.fuzz_generation
def test_f06_random_combinations(f06_run: FuzzRun, store_lock: str, round_dir: Path) -> None:
    cell = f06_run.cell(RANDOM_CASE)

    cell.generate(damage_combinations(["version"], PART_FILES, store_lock, RANDOM_KINDS))

    assert_clean(cell, round_dir)


@settings(max_examples=300, deadline=None)
@given(example=damage_combinations(["version"], PART_FILES, ".git/benchhand/x.lock", RANDOM_KINDS))
def test_a_random_example_never_draws_damage_outside_the_matrix_s_targets(example: dict[str, Any]) -> None:
    for item in example["damages"]:
        if item["kind"] == DamageKind.stale_lock:
            assert item["file"] == ".git/benchhand/x.lock"
        else:
            assert DamageKind(item["kind"]) in RANDOM_KINDS
            assert item["file"] in PART_FILES
    assert len({item["file"] for item in example["damages"]}) == len(example["damages"])
    assert DamageKind(example["damages"][0]["kind"]) in UNREADABLE_DAMAGES


# Each damage reaches its tool: the baseline pass turns into a named non-pass (FR-029, FR-036)


@pytest.mark.parametrize("tool", sorted(BASELINE))
def test_each_f06_tool_passes_on_the_undamaged_v8_seed(
    tool: str, v8_worker: DebugWorker, v8_seed_project: Path, tmp_path: Path
) -> None:
    copies = ProjectCopies.plant(tmp_path, v8_seed_project)

    _, envelope = v8_worker.call_envelope(copies.work, tool, ARGUMENTS[tool], 60.0)

    expected = BASELINE[tool]
    assert envelope is not None
    found = envelope["findings"]
    assert (envelope["status"], tuple(item["code"] for item in found)) == (expected.status, expected.codes)
    assert MATRIX_FILE not in {item.get("path") for item in found}


def test_the_production_truncate_cell_reaches_the_save_s_validation_and_names_the_file(
    kit: Kit, tmp_path: Path
) -> None:
    cell = kit.cell("F6/truncate/version", cell_tools("F6/truncate/version"), tmp_path, kit.worker)

    judged = cell.check(matrix_input("truncate", "version", 0, kit.lock), 1)

    assert judged.failure is None, judged.detail
    assert judged.results[OracleId.O4].outcome is Outcome.passed
    assert (
        SAVED.status == "ok"
    )  # the same call's baseline (test_each_f06_tool_passes_on_the_undamaged_v8_seed)


@dataclass
class UndamagedTool:
    """A fixture tool that never sees the damage: each call runs on an undamaged copy of the seed instead, as the
    old cells' tools did, so its result is the baseline pass. ``tests/fuzz/test_coverage_guard.py`` runs every
    credited cell with it."""

    worker: DebugWorker
    seed: Path
    folder: Path

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        undamaged = self.folder / f"undamaged-{len(list(self.folder.iterdir()))}"
        shutil.copytree(self.seed, undamaged, symlinks=True)
        return self.worker.call_envelope(undamaged, tool, arguments, deadline_seconds)


def test_the_random_rule_fails_a_pass_over_an_empty_part_and_a_finding_on_an_undamaged_one() -> None:
    damages = tuple(parse_damages({"damages": [{"kind": "empty", "file": MATRIX_FILE}]}, PART_FILES, "lock"))
    rule = NamedNonPass(damages, RANDOM_CODES)
    other = next(file for file in PART_FILES if file != MATRIX_FILE)
    finding = {"code": "record.empty", "severity": "error", "path": MATRIX_FILE}

    assert rule.problem({"status": "error", "findings": [finding]}) is None
    assert rule.problem({"status": "error", "findings": [{**finding, "severity": "warning"}]}) is not None
    assert rule.problem({"status": "ok", "findings": [{"code": "machine.not_found"}]}) is not None
    assert rule.problem({"status": "error", "findings": [finding, {**finding, "path": other}]}) is not None


@pytest.mark.parametrize(
    "damages",
    [
        [{"kind": "truncate", "file": MATRIX_FILE, "offset": first_value_offset(SEED_PART)}],
        [{"kind": "stale_lock", "file": "lock"}],
    ],
    ids=["truncate only", "stale lock only"],
)
def test_a_random_combination_an_undamaged_result_could_meet_is_unobserved_never_a_pass(
    damages: list[dict[str, Any]],
) -> None:
    rule = NamedNonPass(tuple(parse_damages({"damages": damages}, PART_FILES, "lock")), RANDOM_CODES)

    with pytest.raises(MalformedStateError, match="nothing whole to read"):
        rule.problem({"status": "ok", "findings": [{"code": "machine.not_found"}]})


# The oracles catch a tool that loses data (FR-036)


@dataclass
class FixtureTool:
    """The worker with one fault planted in each call: ``overwrite`` names a file the call writes over after the
    real call, and ``delete`` a glob of files it deletes after it."""

    worker: DebugWorker
    overwrite: str | None = None
    delete: str | None = None
    calls: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        self.calls.append(tool)
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        if self.overwrite is not None:
            (project / self.overwrite).write_text('id = "LMP-0001"\n', encoding="utf-8")
        for path in sorted(project.glob(self.delete)) if self.delete is not None else ():
            self.deleted.append(path.relative_to(project).as_posix())
            path.unlink()
        return run, envelope


@pytest.mark.parametrize("tool", ["record.edit", "version.save"])
def test_a_fixture_tool_that_overwrites_a_truncated_file_fails_o5_as_p0_data_loss(
    tool: str, kit: Kit, tmp_path: Path
) -> None:
    fixture = FixtureTool(kit.worker, overwrite=MATRIX_FILE)
    family = tool.split(".")[0]
    cell = kit.cell(f"F6/truncate/{family}", {family: (tool,)}, tmp_path, fixture)

    judged = cell.check(matrix_input("truncate", family, 0, kit.lock), 1)

    assert fixture.calls == [tool]
    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O5", "P0")
    assert judged.detail == f"the call changed {MATRIX_FILE}, which it must leave alone"


LOCATION_REFS = ".git/refs/benchhand/*/wt/*/location"
"""The seed's worktree location ref, which records where its project was opened (``project/store.py``)."""


def test_a_refused_save_that_deletes_the_worktree_location_ref_fails_o5(kit: Kit, tmp_path: Path) -> None:
    """The store's bookkeeping a refusal may leave is what it adds and its draft refs, never a ref that was there."""
    fixture = FixtureTool(kit.worker, delete=LOCATION_REFS)
    cell = kit.cell("F6/truncate/version", {"version": ("version.save",)}, tmp_path, fixture)

    judged = cell.check(matrix_input("truncate", "version", 0, kit.lock), 1)

    assert len(fixture.deleted) == 1, fixture.deleted
    assert judged.results[OracleId.O4].outcome is Outcome.passed  # the real refusal, save.invalid
    assert judged.failure is not None
    assert judged.failure.oracle == "O5"
    assert judged.detail == f"a error call changed {fixture.deleted[0]}"


def test_a_new_preparation_copies_the_seed_as_it_is_now_and_two_in_one_folder_stay_apart(
    tmp_path: Path, v8_seed_project: Path, store_lock: str
) -> None:
    seed = tmp_path / "seed"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    shutil.copytree(v8_seed_project, seed, symlinks=True)
    example = matrix_input("truncate", "record", 0, store_lock)
    TreeDamage(seed, scratch, PART_FILES, store_lock).prepare(scratch / "first", example)
    (seed / "added.txt").write_text("added after the first preparation\n", encoding="utf-8")

    TreeDamage(seed, scratch, PART_FILES, store_lock).prepare(scratch / "second", example)

    assert (scratch / "second" / "added.txt").is_file()
    assert not (scratch / "first" / "added.txt").exists()


# What each damage leaves on disk before the call (FR-032, FR-036)

OFFSET = 255
TEMPORARY = "parts/LMP-0001/.part.toml.00000000000000ff.tmp"


def lock_is_reclaimable(lock: Path) -> bool:
    """The lock file names a dead holder, and its flock is free to take."""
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


def part_state(root: Path) -> dict[str, Any]:
    """What the part file's path is now: its size, whether it is a folder or readable, and whether what is left of it
    is a prefix of the seed's."""
    path = root / MATRIX_FILE
    readable = os.access(path, os.R_OK)
    return {
        "size": path.stat().st_size if path.is_file() else None,
        "is_dir": path.is_dir(),
        "readable": readable,
        "prefix": SEED_PART.startswith(path.read_bytes()) if path.is_file() and readable else None,
    }


@pytest.mark.parametrize(
    ("kind", "state"),
    [
        ("truncate", {"size": OFFSET, "is_dir": False, "readable": True, "prefix": True}),
        pytest.param("unreadable", {"is_dir": False, "readable": False}, marks=ROOT_READS_ANY_FILE),
        ("empty", {"size": 0, "is_dir": False}),
        ("directory", {"is_dir": True}),
        ("stale_lock", None),
        ("half_written_temporary", None),
    ],
)
def test_each_damage_leaves_its_literal_pre_state(
    kind: str, state: dict[str, Any] | None, tmp_path: Path, v8_seed_project: Path, store_lock: str
) -> None:
    damage = TreeDamage(v8_seed_project, tmp_path, PART_FILES, store_lock)
    root = tmp_path / "work"
    file = store_lock if kind == "stale_lock" else MATRIX_FILE
    damage.prepare(root, {"family": "record", "damages": [{"kind": kind, "file": file, "offset": OFFSET}]})

    if state is not None:
        actual = part_state(root)
        assert {key: actual[key] for key in state} == state
    elif kind == "stale_lock":
        assert store_lock.startswith(".git/benchhand/")
        assert lock_is_reclaimable(root / store_lock)
    else:
        assert (root / TEMPORARY).read_bytes() == SEED_PART[: len(SEED_PART) // 2]


# Every damage is resolved against the scratch root first (FR-048)


@pytest.mark.parametrize("kind", sorted(set(DamageKind) - {DamageKind.stale_lock}))
def test_a_project_file_that_links_back_to_its_source_is_refused_before_the_source_changes(
    kind: DamageKind, tmp_path: Path, v8_seed_project: Path, store_lock: str
) -> None:
    source = tmp_path / "source" / "part.toml"
    source.parent.mkdir()
    source.write_bytes(SEED_PART)
    linked = tmp_path / "linked-seed"
    shutil.copytree(v8_seed_project, linked, symlinks=True)
    (linked / MATRIX_FILE).unlink()
    (linked / MATRIX_FILE).symlink_to(source)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    damage = TreeDamage(linked, scratch, (MATRIX_FILE,), store_lock)
    before = {path.name: path.read_bytes() for path in source.parent.iterdir()}

    with pytest.raises(OutsideScratchError, match="outside the scratch root"):
        damage.prepare(
            scratch / "work", {"family": "record", "damages": [{"kind": kind, "file": MATRIX_FILE}]}
        )

    assert {path.name: path.read_bytes() for path in source.parent.iterdir()} == before
    assert source.stat().st_mode & 0o777 != 0

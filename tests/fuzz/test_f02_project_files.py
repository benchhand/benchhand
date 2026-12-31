# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F2 over the project TOML file kinds, with test_f03's decision cell (bead bhn-yxm1r.4, M1.4, INV-9; ports
``test_f02_record_files.py`` and the decision cell of ``test_f03_decision_policy.py``; spec 017 FR-027 to FR-030).

Each file kind of a project is a cell: a part, requirements, materials, interfaces, machines, the flow, the
assembly, a decision whose TOML front matter sits between ``+++`` lines, and ``benchhand.toml``, read through
the settings loader and its capped read, with the project's rule that an empty file is ``record.empty``. Its valid
files are the M1.3 fixtures, which stand in for ``lamp-fdm``'s until M1.5 lands it. Each generated example changes one place in a valid file,
as a structure-aware mutation of its document or as random bytes at one place in its text, writes it into the
cell's project folder and loads it with the kind's loader. Every changed file loads to a model or gives a named
finding, and none raises (the oracle is ``check_loaded``). The policy cell of test_f03 is the flow cell: ``gates.toml``
became ``flow.toml`` (design-v8.4 §5)."""

from __future__ import annotations

import dataclasses
import os
import time
import traceback
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.load import Loaded
from hypothesis import strategies as st
from project_fuzz_support import (
    BY_NAME,
    KIND_NAMES,
    Kind,
    closure_problems,
    document_of,
    finding_problems,
    invalid_text,
    text_of,
    write,
)
from release_eval.boundary import ProjectCopies
from release_eval.budget import (
    CAP_SECONDS,
    NO_TIME_LEFT,
    BudgetCounter,
    Deadline,
    ExampleSource,
    target_budget,
)
from release_eval.crash_class import CrashClasses, Failure, traceback_frames
from release_eval.fuzz import (
    CaseSite,
    FuzzCell,
    FuzzRun,
    Judged,
    first_failure,
    not_dispatched,
    replay_targets,
)
from release_eval.mutate import mutated_documents
from release_eval.oracles import (
    O6_SAMPLE_EVERY,
    CallLimit,
    CaseKind,
    OracleId,
    OracleResult,
    Outcome,
    applicable_oracles,
    changed_paths,
    declared_limit,
    tree_snapshot,
)
from release_eval.round_plugin import assert_finished

pytestmark = pytest.mark.fuzz


@pytest.fixture
def cell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("f02-cell")


# Seeds: each kind's valid files and its invalid variant


@pytest.mark.parametrize("kind", KIND_NAMES)
def test_each_kind_s_valid_files_load_to_a_model_with_no_finding(kind: str, cell: Path) -> None:
    spec = BY_NAME[kind]
    for index in range(len(spec.fixtures)):
        write(cell, spec, spec.valid_text(index))

        loaded = spec.load(cell)

        assert loaded.findings == ()
        assert loaded.model is not None


@pytest.mark.parametrize("kind", KIND_NAMES)
def test_each_kind_s_invalid_variant_is_a_schema_finding_and_keeps_its_document(
    kind: str, cell: Path
) -> None:
    spec = BY_NAME[kind]
    write(cell, spec, invalid_text(spec))

    loaded = spec.load(cell)

    assert loaded.model is None
    assert loaded.document is not None
    assert {finding.code for finding in loaded.findings} == {spec.invalid_code}
    assert all(finding.pointer is not None for finding in loaded.findings)


# The generated cells: F2/<kind> for each kind but the decision, and F3/decision (spec 017 FR-027 to FR-030)

F2_KINDS = [name for name in KIND_NAMES if name != "decision"]
CASES = {"F2": [f"F2/{kind}" for kind in F2_KINDS], "F3": ["F3/decision"]}
"""The cells of each target: the decision's front matter is F3's, every other project file kind F2's."""
LOAD_LIMIT = declared_limit("project.load", None)
"""What one load is judged at: the loaders have no registered limit, so the registry's 60 s default."""


@st.composite
def damaged_text(draw: st.DrawFn, text: str) -> str:
    """``text`` with one place changed: a span replaced by random bytes, random bytes inserted or a span cut out. The
    bytes travel as Latin-1 text, so the example is JSON and a reproducer holds it."""
    base = text.encode("utf-8")
    start = draw(st.integers(0, len(base)))
    end = draw(st.integers(start, min(len(base), start + 32)))
    junk = draw(st.binary(max_size=16))
    changed = draw(
        st.sampled_from(
            [base[:start] + junk + base[end:], base[:start] + junk + base[start:], base[:start] + base[end:]]
        )
    )
    return changed.decode("latin-1")


def strategy_of(spec: Kind) -> st.SearchStrategy[Any]:
    """A valid file's document with one place changed (a key left out, a value of the wrong type, a huge list, a deep
    nesting, a duplicated list element or a bad unit), or its bytes with one place changed, so the file may not be
    UTF-8, TOML or its contract."""
    bases = [document_of(spec, index) for index in range(len(spec.fixtures))]
    return st.one_of(mutated_documents(bases), damaged_text(spec.valid_text()))


@dataclass(frozen=True)
class ProjectFileCell:
    """One F2 or F3 cell: a project file kind in its cell's copy of the project. Each example is written at the
    kind's place and loaded with the kind's loader: O1 no exception, O2 within the load limit, O3 findings that are
    contract findings with registered codes, O4 a model exactly when there is no finding, O5 nothing in the project
    changed, O6 on a sampled example a second load gives the same, O7 the sentinel beside the project unchanged."""

    case_id: str
    spec: Kind
    copies: ProjectCopies
    limit: CallLimit
    deadline: Deadline | None

    def content(self, value: Any) -> bytes | None:
        """The file an example is: a string carries its bytes as Latin-1 text, a document is dumped as the kind
        writes it; None when TOML can't hold the document, such as one with a null."""
        if isinstance(value, str):
            try:
                return value.encode("latin-1")
            except UnicodeEncodeError:  # a saved input that isn't bytes carried as text names no file
                return None
        try:
            return text_of(self.spec, value).encode("utf-8")
        except Exception:  # noqa: BLE001 - tomlkit refuses a document TOML can't hold, whatever it raises
            return None

    def check(self, value: Any, index: int) -> Judged:
        if self.deadline is not None and self.deadline.passed:
            return not_dispatched(NO_TIME_LEFT)
        content = self.content(value)
        if content is None:
            return not_dispatched("TOML can't hold the document")
        root = self.copies.work
        target = root / self.spec.relative
        original = target.read_bytes()
        write(root, self.spec, content)
        before = tree_snapshot(root)
        try:
            results, error = self.judge(root, before, index % O6_SAMPLE_EVERY == 0)
        finally:
            self.restore(target, original, before)
        judged = first_failure(results, CaseSite(self.case_id, self.case_id.split("/")[0]))
        if error is None or judged.failure is None:
            return judged
        crash = dataclasses.replace(
            judged.failure,
            exception_type=type(error).__name__,
            frames=tuple(traceback_frames("".join(traceback.format_exception(error)))),
        )
        return dataclasses.replace(judged, failure=crash)

    def restore(self, target: Path, original: bytes, before: Mapping[str, str]) -> None:
        """The cell's copy as it was before the example: the file's bytes, or the whole copy when a load changed
        anything else."""
        if changed_paths(before, tree_snapshot(self.copies.work)) - {self.spec.relative}:
            self.copies.reset()
        else:
            target.write_bytes(original)

    def judge(
        self, root: Path, before: Mapping[str, str], sampled: bool
    ) -> tuple[dict[OracleId, OracleResult], Exception | None]:
        """The oracles over one load of the file, and the exception it raised, if any."""
        started = time.monotonic()
        try:
            loaded = self.spec.load(root)
        except Exception as error:  # noqa: BLE001 - a loader that raises is O1's finding, whatever it raises
            detail = f"{type(error).__name__} from the {self.spec.name} loader: {error}"
            lost = {oracle: OracleResult(oracle, Outcome.incomplete, detail) for oracle in OracleId}
            return {**lost, OracleId.O1: OracleResult(OracleId.O1, Outcome.failed, detail)}, error
        elapsed = time.monotonic() - started
        results = {
            OracleId.O1: OracleResult(OracleId.O1, Outcome.passed),
            OracleId.O2: self.in_time(elapsed),
            OracleId.O3: self.problems(OracleId.O3, finding_problems(loaded)),
            OracleId.O4: self.problems(OracleId.O4, closure_problems(loaded), severity="P0"),
            OracleId.O5: self.unchanged(before, tree_snapshot(root)),
            OracleId.O7: self.copies.sentinel.judge([]),
        }
        if sampled:
            results[OracleId.O6] = self.again(loaded, root)
        return results, None

    def in_time(self, elapsed: float) -> OracleResult:
        if elapsed > self.limit.seconds:
            detail = (
                f"the {self.spec.name} loader ran {elapsed:.1f} s, over its {self.limit.seconds:g} s limit"
            )
            return OracleResult(OracleId.O2, Outcome.failed, detail)
        return OracleResult(OracleId.O2, Outcome.passed)

    @staticmethod
    def problems(oracle: OracleId, problems: list[str], severity: str | None = None) -> OracleResult:
        if problems:
            return OracleResult(oracle, Outcome.failed, "; ".join(problems[:5]), severity=severity)
        return OracleResult(oracle, Outcome.passed)

    @staticmethod
    def unchanged(before: Mapping[str, str], after: Mapping[str, str]) -> OracleResult:
        changed = sorted(changed_paths(before, after))
        if changed:
            return OracleResult(OracleId.O5, Outcome.failed, f"loading changed {', '.join(changed)}")
        return OracleResult(OracleId.O5, Outcome.passed)

    def again(self, loaded: Loaded[Any], root: Path) -> OracleResult:
        """O6: a second load of the same file gives the same findings and document."""
        second = self.spec.load(root)
        findings = [finding.model_dump(mode="json") for finding in loaded.findings]
        if findings != [finding.model_dump(mode="json") for finding in second.findings] or (
            loaded.document != second.document
        ):
            return OracleResult(
                OracleId.O6, Outcome.failed, f"the {self.spec.name} loaded twice gave two results"
            )
        return OracleResult(OracleId.O6, Outcome.passed)


@dataclass(frozen=True)
class ProjectFileContext:
    """What the F2 and F3 cells of a run share: the budget counter and the run's seed."""

    counter: BudgetCounter
    seed: int


def build_project_file_run(
    target: str, seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    """Every cell of ``target`` (F2 or F3), each made on first use on its own copy of the project, under the
    target's one cap."""
    deadline = Deadline.after(CAP_SECONDS[target])
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), target, "document")

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp(f"{target.lower()}-cell"), seed_project)
        check = ProjectFileCell(case, BY_NAME[case.split("/")[1]], copies, LOAD_LIMIT, deadline)
        return FuzzCell(
            target=target,
            cell=case,
            budget=context.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
            seed=context.seed,
            deadline=deadline,
            skip_unobserved=True,
        )

    return FuzzRun(target, frozenset(CASES[target]), make)


def build_f02_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    return build_project_file_run("F2", seed_project, tmp_path_factory, context)


def build_f03_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    return build_project_file_run("F3", seed_project, tmp_path_factory, context)


@pytest.fixture(scope="session")
def project_file_context(fuzz_budget: BudgetCounter, fuzz_seed: int) -> ProjectFileContext:
    return ProjectFileContext(fuzz_budget, fuzz_seed)


@pytest.fixture(scope="session")
def f02_run(
    project_seed: Path, tmp_path_factory: pytest.TempPathFactory, project_file_context: ProjectFileContext
) -> FuzzRun:
    """Every F2 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f02_run(project_seed, tmp_path_factory, project_file_context)


@pytest.fixture(scope="session")
def f03_run(
    project_seed: Path, tmp_path_factory: pytest.TempPathFactory, project_file_context: ProjectFileContext
) -> FuzzRun:
    """The F3 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f03_run(project_seed, tmp_path_factory, project_file_context)


def spend(run: FuzzRun, case: str, round_dir: Path) -> None:
    """Generate the cell ``case``, write what failed to the round, and fail on any failure, incomplete example, or
    budget left unspent for a reason other than the target's cap."""
    cell = run.cell(case)
    cell.generate(strategy_of(BY_NAME[case.split("/")[1]]))
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert_finished(cell.budget)


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", F2_KINDS)
def test_f02_cell(kind: str, f02_run: FuzzRun, round_dir: Path) -> None:
    spend(f02_run, f"F2/{kind}", round_dir)


@pytest.mark.fuzz_generation
def test_f03_decision_cell(f03_run: FuzzRun, round_dir: Path) -> None:
    spend(f03_run, "F3/decision", round_dir)


# The cells' own oracles, and the replay of a saved reproducer


def a_cell(tmp_path: Path, spec: Kind, seed: Path, case: str = "F2/part") -> ProjectFileCell:
    return ProjectFileCell(case, spec, ProjectCopies.plant(tmp_path, seed), LOAD_LIMIT, None)


def _raises(_root: Path) -> Loaded[Any]:
    raise KeyError("recompose")


def _neither_a_model_nor_a_finding(root: Path) -> Loaded[Any]:
    return dataclasses.replace(BY_NAME["part"].load(root), model=None)


def _writes_into_the_project(root: Path) -> Loaded[Any]:
    (root / "stray.txt").write_text("written by a load", encoding="utf-8")
    return BY_NAME["part"].load(root)


@pytest.mark.parametrize(
    ("load", "oracle", "cause"),
    [
        (_raises, "O1", "KeyError"),
        (_neither_a_model_nor_a_finding, "O4", None),
        (_writes_into_the_project, "O5", None),
    ],
    ids=["a loader that raises", "no model and no finding", "a load that writes"],
)
def test_a_cell_names_the_oracle_a_misbehaving_loader_breaks(
    tmp_path: Path, project_seed: Path, load: Any, oracle: str, cause: str | None
) -> None:
    spec = dataclasses.replace(BY_NAME["part"], load=load)
    cell = a_cell(tmp_path, spec, project_seed)

    judged = cell.check(document_of(spec), 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.exception_type) == (oracle, cause)
    assert (cell.copies.work / spec.relative).read_text() == spec.valid_text()
    assert not (cell.copies.work / "stray.txt").exists()


def test_a_cell_counts_a_valid_file_and_a_damaged_one_without_a_failure(
    tmp_path: Path, project_seed: Path
) -> None:
    spec = BY_NAME["part"]
    cell = a_cell(tmp_path, spec, project_seed)

    valid = cell.check(document_of(spec), 0)
    damaged = cell.check("title = \xff\xfe", 1)

    assert (valid.failure, damaged.failure) == (None, None)
    assert all(result.outcome is Outcome.passed for result in valid.results.values())
    assert set(valid.results) == set(OracleId)
    assert set(damaged.results) == set(OracleId) - {OracleId.O6}


@pytest.mark.parametrize(
    "value", [{"title": None}, "a title of \u20ac"], ids=["a null", "text beyond Latin-1"]
)
def test_an_example_that_is_no_file_is_not_dispatched_and_counts_for_nothing(
    tmp_path: Path, project_seed: Path, value: Any
) -> None:
    cell = a_cell(tmp_path, BY_NAME["part"], project_seed)

    judged = cell.check(value, 1)

    assert judged.failure is None
    assert {result.outcome for result in judged.results.values()} == {Outcome.incomplete}


def test_a_saved_reproducer_of_f2_replays_through_its_kind_s_loader_instead_of_reading_unreplayed(
    tmp_path: Path, project_seed: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    classes = CrashClasses()
    classes.add(Failure("O1", "F2/part", "F2", "P1", {"title": "a part"}, seed=0, exception_type="KeyError"))
    classes.add(Failure("O1", "F3/decision", "F3", "P1", {"id": "DR-001"}, seed=0, exception_type="KeyError"))
    classes.write(tmp_path / "saved")
    context = ProjectFileContext(BudgetCounter(), 0)
    runs = [
        build_f02_run(project_seed, tmp_path_factory, context),
        build_f03_run(project_seed, tmp_path_factory, context),
    ]

    problems = replay_targets(runs, [tmp_path / "saved"])

    assert problems == {}
    assert [run.cells[case].sources for run, case in zip(runs, ["F2/part", "F3/decision"], strict=True)] == [
        [ExampleSource.corpus_replay],
        [ExampleSource.corpus_replay],
    ]

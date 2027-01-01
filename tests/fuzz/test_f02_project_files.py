# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F2 over the project TOML file kinds, with test_f03's decision cell (bead bhn-yxm1r.4, M1.4, INV-9; ports
``test_f02_record_files.py`` and the decision cell of ``test_f03_decision_policy.py``; spec 017 FR-027 to FR-030).

Each file kind of a project is a cell: a part, requirements, materials, interfaces, machines, the flow, the
assembly, a decision whose TOML front matter sits between ``+++`` lines, and ``benchhand.toml``, read through
the settings loader and its capped read, with the project's rule that an empty file is ``record.empty``. Its valid
files are the M1.3 fixtures, which stand in for ``lamp-fdm``'s until M1.5 lands it. Each generated example changes
one place in a valid file, as a structure-aware mutation of its document or as random bytes at one place in its
text, writes it into the cell's project folder and loads it with the kind's loader in the load worker
(``project_loads.py``), so each load is bounded and judged from outside its process. A file the published rules
refuse gets no model, every other loads to a model or gives a named finding, and none raises. The policy cell of
test_f03 is the flow cell: ``gates.toml`` became ``flow.toml`` (design-v8.4 §5)."""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import project_loader_fakes as fakes
import pytest
from hypothesis import strategies as st
from project_fuzz_support import (
    BY_NAME,
    KIND_NAMES,
    Kind,
    document_of,
    invalid_text,
    refusal_expected,
    text_of,
    write,
)
from project_loads import LoadReply, ProjectLoadWorker
from release_eval import runner
from release_eval.boundary import ProjectCopies, call_bounded, worst
from release_eval.budget import (
    NO_TIME_LEFT,
    BudgetCounter,
    Cap,
    Deadline,
    ExampleSource,
    active_profile,
    cap_seconds,
    dispatch_within,
    target_budget,
)
from release_eval.crash_class import CrashClasses, Failure, traceback_frames
from release_eval.findings import build_findings, findings_document, open_reproducer_files, read_drafts
from release_eval.fuzz import (
    CaseSite,
    Check,
    FuzzCell,
    FuzzRun,
    Halt,
    Judged,
    first_failure,
    load_reproducers,
    not_dispatched,
    replay_targets,
)
from release_eval.mutate import HUGE_LIST, mutated_documents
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
from release_eval.runner import ContainedRun
from wait_support import poll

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
class Loads:
    """The loads of one example, and what they changed in the working copy, in the O6 twin and in the sentinel, each
    looked at after each load, before the next one or any clean-up, so a later load can't erase what an earlier one
    did."""

    replies: list[LoadReply | None]
    """The load on the working copy, then, on a sampled example, the second load on the twin; None for a load left
    undispatched because no time was left of the cap."""
    changed: list[str]
    sampled: bool
    sentinel: OracleResult
    """O7 over every load: a sentinel change after any of them first, as it stops the target."""


@dataclass(frozen=True)
class ProjectFileCell:
    """One F2 or F3 cell: a project file kind in its cell's copy of the project. Each example is written at the
    kind's place and loaded with the kind's loader in the load worker, bounded by the lesser of the load's limit and
    what is left of the target's cap. A sampled example is also loaded on a twin of the copy made before the first
    load. O1 no load raised, O2 each ended within its limit, O3 each result is a ``Loaded`` whose findings are
    contract findings with registered codes, O4 each is a ``Loaded`` that fails closed and holds no model for a file
    the published rules refuse (``refusal_expected``), O5 neither load changed its copy, O6 the two loads gave one
    whole result, its types included, O7 the sentinel beside the project is unchanged after each load and neither
    result holds its bytes."""

    case_id: str
    spec: Kind
    copies: ProjectCopies
    worker: ProjectLoadWorker
    limit: CallLimit
    deadline: Cap | None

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
        work = self.copies.work
        target = work / self.spec.relative
        original = target.read_bytes()
        write(work, self.spec, content)
        before = tree_snapshot(work)
        try:
            loads = self.load(before, index % O6_SAMPLE_EVERY == 0)
        finally:
            self.restore(target, original, before)
        results = self.judge(loads, refusal_expected(self.spec, content))
        first = loads.replies[0]
        site = CaseSite(self.case_id, self.case_id.split("/")[0])
        return self.with_crash(first_failure(results, site, first.run if first else None), loads)

    def call(self, root: Path) -> LoadReply | None:
        return dispatch_within(
            self.limit.seconds, self.deadline, lambda seconds: self.worker.load(self.spec.load, root, seconds)
        )

    def load(self, before: Mapping[str, str], sampled: bool) -> Loads:
        """The example's load on the working copy and, when ``sampled``, its second load on a twin made before the
        first. What each load changed in either copy and in the sentinel is looked at as soon as it returns."""
        twin_before: Mapping[str, str] = {}
        if sampled:
            self.copies.twin_from_work()
            twin_before = tree_snapshot(self.copies.twin)
        replies = [self.call(self.copies.work)]
        changed = changed_paths(before, tree_snapshot(self.copies.work))
        sentinel = [self.copies.sentinel.judge(_runs(replies))]
        in_twin: set[str] = set()
        if sampled:
            replies.append(self.call(self.copies.twin))
            changed |= changed_paths(before, tree_snapshot(self.copies.work))
            in_twin = changed_paths(twin_before, tree_snapshot(self.copies.twin))
            sentinel.append(self.copies.sentinel.judge(_runs(replies)))
        listed = sorted(changed) + [f"the twin's {path}" for path in sorted(in_twin)]
        stop = next((result for result in sentinel if result.stops_target), None)
        return Loads(replies, listed, sampled, stop or worst(*sentinel))

    def restore(self, target: Path, original: bytes, before: Mapping[str, str]) -> None:
        """The cell's copy as it was before the example: the file's bytes, or the whole copy when a load changed
        anything else or left a folder at the file's place. A link or a special file a load left there is removed
        first, never written through, so the bytes land in the working copy and nowhere else."""
        if changed_paths(before, tree_snapshot(self.copies.work)) - {self.spec.relative} or (
            target.is_dir() and not target.is_symlink()
        ):
            self.copies.reset()
            return
        if target.is_symlink() or not target.is_file():
            target.unlink(missing_ok=True)
        target.write_bytes(original)

    def judge(self, loads: Loads, expected: str | None) -> dict[OracleId, OracleResult]:
        """The oracles over every load of one example; ``expected`` is why the file must be refused, if it must."""
        runs = _runs(loads.replies)
        results = {
            OracleId.O1: worst(*(self.no_crash(reply) for reply in loads.replies)),
            OracleId.O2: worst(*(call_bounded(run, self.limit) for run in runs)),
            OracleId.O3: worst(*(self.problems(OracleId.O3, reply) for reply in loads.replies)),
            OracleId.O4: worst(*(self.problems(OracleId.O4, reply, expected) for reply in loads.replies)),
            OracleId.O5: self.unchanged(loads.changed),
            OracleId.O7: loads.sentinel,
        }
        if loads.sampled:
            results[OracleId.O6] = self.same(loads.replies)
        return results

    def no_crash(self, reply: LoadReply | None) -> OracleResult:
        if reply is None:
            return OracleResult(OracleId.O1, Outcome.incomplete, NO_TIME_LEFT)
        if reply.raised is not None:
            detail = f"{reply.raised['type']} from the {self.spec.name} loader: {reply.raised['message']}"
            return OracleResult(OracleId.O1, Outcome.failed, detail)
        if reply.reply is not None:
            return OracleResult(OracleId.O1, Outcome.passed)
        if reply.run.breach is None and reply.run.returncode is not None:
            detail = f"the load worker exited {reply.run.returncode} in the {self.spec.name} load"
            return OracleResult(OracleId.O1, Outcome.failed, detail)
        return OracleResult(OracleId.O1, Outcome.incomplete, "no reply came: the load was stopped at a bound")

    def problems(
        self, oracle: OracleId, reply: LoadReply | None, expected: str | None = None
    ) -> OracleResult:
        """O3 or O4 over one load's result, as the worker judged it; O4 also over ``expected``."""
        returned = reply.returned if reply is not None else None
        if returned is None:
            return OracleResult(oracle, Outcome.incomplete, f"the {self.spec.name} load gave no result")
        problems = list(returned[oracle.value.lower()])
        if expected is not None and returned["model"]:
            problems.insert(0, f"a model for a file the published rules refuse: {expected}")
        if problems:
            severity = "P0" if oracle is OracleId.O4 else None
            return OracleResult(oracle, Outcome.failed, "; ".join(problems[:5]), severity=severity)
        return OracleResult(oracle, Outcome.passed)

    @staticmethod
    def unchanged(changed: list[str]) -> OracleResult:
        if changed:
            return OracleResult(OracleId.O5, Outcome.failed, f"loading changed {', '.join(changed)}")
        return OracleResult(OracleId.O5, Outcome.passed)

    def same(self, replies: list[LoadReply | None]) -> OracleResult:
        """O6: the loads on the working copy and on its twin gave one whole result, the copy's folder aside."""
        outcomes = [self.outcome(reply) for reply in replies]
        if None in outcomes:
            return OracleResult(OracleId.O6, Outcome.incomplete, "a load of the twin pair gave no result")
        if outcomes[0] != outcomes[1]:
            detail = f"the {self.spec.name} loaded on two copies of one project gave two results"
            return OracleResult(OracleId.O6, Outcome.failed, detail)
        return OracleResult(OracleId.O6, Outcome.passed)

    def outcome(self, reply: LoadReply | None) -> tuple[Any, ...] | None:
        """What one load gave, with the twin's folder named as the working copy's: a result that names its folder
        differs between the copies without the loader giving two answers."""
        if reply is None or reply.reply is None:
            return None
        twin, work = str(self.copies.twin), str(self.copies.work)
        if reply.raised is not None:
            return ("raised", reply.raised["type"], str(reply.raised["message"]).replace(twin, work))
        escaped = json.dumps(twin)[1:-1], json.dumps(work)[1:-1]
        return ("returned", reply.reply["loaded"], str(reply.reply["result"]).replace(*escaped))

    @staticmethod
    def with_crash(judged: Judged, loads: Loads) -> Judged:
        """``judged`` with a raised load's exception type and frames on its O1 failure, so the crash class names
        them."""
        raised = next((reply.raised for reply in loads.replies if reply is not None and reply.raised), None)
        if judged.failure is None or raised is None or judged.failure.oracle != OracleId.O1.value:
            return judged
        frames = tuple(traceback_frames(raised["traceback"]))
        crash = dataclasses.replace(judged.failure, exception_type=raised["type"], frames=frames)
        return dataclasses.replace(judged, failure=crash)


@dataclass(frozen=True)
class ProjectFileContext:
    """What the F2 and F3 cells of a run share: the budget counter, the run's seed, the load worker, each target's
    stop switch, which its replay and its generation share, and the file kinds by name."""

    counter: BudgetCounter
    seed: int
    worker: ProjectLoadWorker
    halts: Mapping[str, Halt] = field(default_factory=lambda: defaultdict(Halt))
    kinds: Mapping[str, Kind] = field(default_factory=lambda: BY_NAME)


def _runs(replies: list[LoadReply | None]) -> list[ContainedRun | None]:
    return [reply.run if reply is not None else None for reply in replies]


def build_project_file_run(
    target: str, seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    """Every cell of ``target`` (F2 or F3), each made on first use on its own copy of the project, under the
    target's one cap and its one stop switch: a sentinel change stops every cell of the target at once, and the
    input that caused it is kept as found, never shrunk against the changed sentinel."""
    deadline = Deadline.after(cap_seconds(active_profile(), target))
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), target, "document")
    halt = context.halts[target]

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp(f"{target.lower()}-cell"), seed_project)
        check = ProjectFileCell(
            case, context.kinds[case.split("/")[1]], copies, context.worker, LOAD_LIMIT, deadline
        )
        return FuzzCell(
            target=target,
            cell=case,
            budget=context.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
            seed=context.seed,
            deadline=deadline,
            halt=halt,
            skip_undispatched=True,
        )

    return FuzzRun(target, frozenset(CASES[target]), make, halt=halt)


def build_f02_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    return build_project_file_run("F2", seed_project, tmp_path_factory, context)


def build_f03_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: ProjectFileContext
) -> FuzzRun:
    return build_project_file_run("F3", seed_project, tmp_path_factory, context)


@pytest.fixture(scope="session")
def project_file_context(
    fuzz_budget: BudgetCounter,
    fuzz_seed: int,
    project_load_worker: ProjectLoadWorker,
    target_halts: dict[str, Halt],
) -> ProjectFileContext:
    return ProjectFileContext(fuzz_budget, fuzz_seed, project_load_worker, target_halts)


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


@dataclass(frozen=True)
class Planter:
    """Makes a cell of the tests on a fresh copy of the seed project, loading through the session's load worker."""

    seed: Path
    worker: ProjectLoadWorker
    scratch: Callable[[], Path]

    def cell(self, spec: Kind, case: str = "F2/part") -> ProjectFileCell:
        copies = ProjectCopies.plant(self.scratch(), self.seed)
        return ProjectFileCell(case, spec, copies, self.worker, LOAD_LIMIT, None)


@pytest.fixture
def planter(
    project_seed: Path, project_load_worker: ProjectLoadWorker, tmp_path_factory: pytest.TempPathFactory
) -> Planter:
    return Planter(project_seed, project_load_worker, lambda: tmp_path_factory.mktemp("f02-cell"))


def a_fuzz_cell(cell: ProjectFileCell, budget: int, check: Check | None = None) -> FuzzCell:
    """``cell`` as its run makes it, with a budget of its own."""
    target = cell.case_id.split("/")[0]
    return FuzzCell(
        target=target,
        cell=cell.case_id,
        budget=BudgetCounter().cell(cell.case_id, budget),
        check=check or cell.check,
        applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
        seed=0,
        deadline=cell.deadline,
        skip_undispatched=True,
    )


def misbehaving(load: Callable[[Path], Any]) -> Kind:
    """The part kind, loaded by ``load``, a function of ``project_loader_fakes``."""
    return dataclasses.replace(BY_NAME["part"], load=load)


@pytest.mark.parametrize(
    ("load", "oracle", "cause"),
    [
        (fakes.raises, "O1", "KeyError"),
        (fakes.neither_a_model_nor_a_finding, "O4", None),
        (fakes.writes_into_the_project, "O5", None),
    ],
    ids=["a loader that raises", "no model and no finding", "a load that writes"],
)
def test_a_cell_names_the_oracle_a_misbehaving_loader_breaks(
    planter: Planter, load: Callable[[Path], Any], oracle: str, cause: str | None
) -> None:
    spec = misbehaving(load)
    cell = planter.cell(spec)

    judged = cell.check(document_of(spec), 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.exception_type) == (oracle, cause)
    assert (cell.copies.work / spec.relative).read_text() == spec.valid_text()
    assert not (cell.copies.work / "stray.txt").exists()


def test_a_model_for_a_part_without_its_title_fails_o4_though_it_has_no_finding(planter: Planter) -> None:
    untitled = {key: value for key, value in document_of(BY_NAME["part"]).items() if key != "title"}
    accepting = planter.cell(misbehaving(fakes.accepts_anything))
    shipped = planter.cell(BY_NAME["part"])

    wrong = accepting.check(untitled, 1)
    refused = shipped.check(untitled, 1)

    assert wrong.failure is not None
    assert (wrong.failure.oracle, wrong.failure.severity) == ("O4", "P0")
    assert wrong.results[OracleId.O3].outcome is Outcome.passed
    assert refused.failure is None


def test_a_result_that_only_looks_like_a_loaded_gets_no_contract_credit(planter: Planter) -> None:
    cell = planter.cell(misbehaving(fakes.a_lookalike))

    judged = cell.check(document_of(BY_NAME["part"]), 1)

    assert judged.failure is not None
    assert judged.failure.oracle == "O3"
    assert {judged.results[oracle].outcome for oracle in (OracleId.O3, OracleId.O4)} == {Outcome.failed}


@pytest.mark.parametrize(
    ("load", "oracle"),
    [
        (fakes.changes_the_second_model, "O6"),
        (fakes.writes_on_the_second_call, "O5"),
        (fakes.returns_the_sentinel_on_the_second_load, "O7"),
    ],
    ids=[
        "a second model that differs",
        "a write by the second load",
        "the sentinel's bytes in the second result",
    ],
)
def test_a_sampled_example_s_second_load_on_its_twin_is_judged_whole(
    planter: Planter, load: Callable[[Path], Any], oracle: str
) -> None:
    cell = planter.cell(misbehaving(load))

    judged = cell.check(document_of(BY_NAME["part"]), 0)

    assert judged.failure is not None
    assert judged.results[OracleId(oracle)].outcome is Outcome.failed


def test_a_load_the_target_s_cap_cuts_short_gets_no_budget_credit(planter: Planter) -> None:
    deadline = Deadline.after(1.0)
    slow = dataclasses.replace(planter.cell(misbehaving(fakes.sleeps)), deadline=deadline)
    cell = a_fuzz_cell(slow, budget=1)

    cell.generate(st.just(document_of(BY_NAME["part"])))

    assert (cell.budget.counted, cell.budget.capped, cell.failures) == (0, True, [])
    assert not cell.budget.spent


def test_a_second_load_held_open_ends_at_its_limit_and_the_next_cell_runs(planter: Planter) -> None:
    limit = dataclasses.replace(LOAD_LIMIT, seconds=5.0)
    held = dataclasses.replace(planter.cell(misbehaving(fakes.holds_the_second_load)), limit=limit)
    following = planter.cell(BY_NAME["requirements"])
    following.check(document_of(BY_NAME["requirements"]), 1)  # the worker runs: its start isn't timed below

    # The load holds for HOLD_SECONDS; the cell's limit is 5 s. A cell that waited the hold out would not return within
    # half of it, and the result's timeout fails it there, not on the reading of a clock.
    with ThreadPoolExecutor(1) as pool:
        stalled = pool.submit(held.check, document_of(BY_NAME["part"]), 0).result(fakes.HOLD_SECONDS / 2)
    after = following.check(document_of(BY_NAME["requirements"]), 0)

    assert stalled.failure is not None
    assert stalled.failure.oracle == "O2"
    assert after.failure is None
    assert {result.outcome for result in after.results.values()} == {Outcome.passed}


def test_a_load_reply_past_the_runner_s_default_bound_is_still_observed(planter: Planter) -> None:
    """The flow file's transitions made 2000 copies of themselves reply with 1.4 MB, which the runner's 1 MiB default
    cut, leaving every oracle unobserved whatever the seed."""
    flow = BY_NAME["flow"]
    document = document_of(flow)
    document["transitions"] = [document["transitions"]] * HUGE_LIST

    judged = planter.cell(flow).check(document, 0)

    assert judged.dispatched
    assert {result.outcome for result in judged.results.values()} <= {Outcome.passed, Outcome.failed}


def test_a_draw_left_undispatched_takes_no_o6_sample_slot(planter: Planter) -> None:
    file_cell = planter.cell(BY_NAME["part"])
    twins: list[int] = []
    draws = itertools.count()
    valid = document_of(BY_NAME["part"])

    def counting(value: Any, index: int) -> Judged:
        judged = file_cell.check(value, index)
        if OracleId.O6 in judged.results and judged.results[OracleId.O6].outcome is Outcome.passed:
            twins.append(index)
        return judged

    def drawn(_: int) -> Any:
        return {"title": None} if next(draws) in (0, 10, 20) else valid

    cell = a_fuzz_cell(file_cell, budget=25, check=counting)

    cell.generate(st.integers(0, 1 << 30).map(drawn))

    assert (cell.budget.counted, cell.budget.skipped) == (25, 3)
    assert twins == [0, 10, 20]


def test_one_crash_class_three_cells_reach_keeps_each_input_and_replays_all_three_next_round(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, planter: Planter
) -> None:
    cases = ["F2/part", "F2/requirements", "F3/decision"]
    round_dir = tmp_path / "round"
    for case in cases:
        spec = dataclasses.replace(BY_NAME[case.split("/")[1]], load=fakes.crashes_in_a_shared_frame)
        cell = a_fuzz_cell(planter.cell(spec, case), budget=1)
        cell.generate(st.just({"title": "a file"}))
        cell.finish(round_dir)

    findings = build_findings(read_drafts(round_dir), "rc/v0.3.0-rc.9", "rc9")
    open_reproducer_files(
        [findings_document("rc9", "rc/v0.3.0-rc.9", findings, clean=False)], tmp_path / "open"
    )
    context = ProjectFileContext(BudgetCounter(), 0, planter.worker)
    runs = [
        build_f02_run(planter.seed, tmp_path_factory, context),
        build_f03_run(planter.seed, tmp_path_factory, context),
    ]
    replay_targets(runs, [tmp_path / "open"])

    assert [sorted(item["case_id"] for item in finding["reproducers"]) for finding in findings] == [cases]
    assert {case: cell.sources for run in runs for case, cell in run.cells.items()} == {
        case: [ExampleSource.corpus_replay] for case in cases
    }


def test_a_cell_counts_a_valid_file_and_a_damaged_one_without_a_failure(planter: Planter) -> None:
    cell = planter.cell(BY_NAME["part"])

    valid = cell.check(document_of(BY_NAME["part"]), 0)
    damaged = cell.check("title = \xff\xfe", 1)

    assert (valid.failure, damaged.failure) == (None, None)
    assert all(result.outcome is Outcome.passed for result in valid.results.values())
    assert set(valid.results) == set(OracleId)
    assert set(damaged.results) == set(OracleId) - {OracleId.O6}


@pytest.mark.parametrize(
    "value", [{"title": None}, "a title of \u20ac"], ids=["a null", "text beyond Latin-1"]
)
def test_an_example_that_is_no_file_is_not_dispatched_and_counts_for_nothing(
    planter: Planter, value: Any
) -> None:
    cell = planter.cell(BY_NAME["part"])

    judged = cell.check(value, 1)

    assert judged.failure is None
    assert {result.outcome for result in judged.results.values()} == {Outcome.incomplete}


def test_a_saved_reproducer_of_f2_replays_through_its_kind_s_loader_instead_of_reading_unreplayed(
    tmp_path: Path,
    project_seed: Path,
    tmp_path_factory: pytest.TempPathFactory,
    project_load_worker: ProjectLoadWorker,
) -> None:
    classes = CrashClasses()
    classes.add(Failure("O1", "F2/part", "F2", "P1", {"title": "a part"}, seed=0, exception_type="KeyError"))
    classes.add(Failure("O1", "F3/decision", "F3", "P1", {"id": "DR-001"}, seed=0, exception_type="KeyError"))
    classes.write(tmp_path / "saved")
    context = ProjectFileContext(BudgetCounter(), 0, project_load_worker)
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


# What a dispatched load left unobserved, a reply after the cap, the twin's result and evidence, a sentinel change
# and a load that leaves a link at the input's place (the review of #1671)


def test_a_load_whose_census_failed_counts_incomplete_and_leaves_its_cell_unpassed(
    planter: Planter, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_cell = planter.cell(BY_NAME["part"])
    file_cell.check(
        document_of(BY_NAME["part"]), 1
    )  # the worker runs: no census of its start is missed below
    real, calls = runner.process_table, itertools.count()

    def fails_once(*args: Any, **kwargs: Any) -> list[runner.Process]:
        if next(calls) == 0:
            raise OSError("ps failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(runner, "process_table", fails_once)
    cell = a_fuzz_cell(file_cell, budget=3)

    valid = document_of(BY_NAME["part"])

    cell.generate(st.integers(0, 1 << 30).map(lambda _: valid))

    assert (cell.budget.counted, cell.budget.incomplete, cell.budget.skipped) == (2, 1, 0)
    assert not cell.budget.spent


def test_a_reply_that_comes_while_a_watchdog_sample_holds_past_the_cap_gets_no_budget_credit(
    planter: Planter, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_cell = planter.cell(BY_NAME["part"])
    file_cell.check(document_of(BY_NAME["part"]), 1)  # the worker runs, so it replies at once below
    deadline = Deadline.after(1.0)
    capped = dataclasses.replace(file_cell, deadline=deadline)
    real, held = runner.process_table, [False]

    def held_past_the_cap(*args: Any, **kwargs: Any) -> list[runner.Process]:
        if not held[0]:
            held[0] = True
            assert poll(lambda: deadline.passed, 30), "the cap never passed"
            time.sleep(0.5)  # a deliberate delay: the worker's reply is queued by now
        return real(*args, **kwargs)

    monkeypatch.setattr(runner, "process_table", held_past_the_cap)
    unsampled = a_fuzz_cell(capped, budget=1, check=lambda value, index: capped.check(value, index + 1))
    cell = dataclasses.replace(
        unsampled, applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F2", index + 1)
    )

    cell.generate(st.just(document_of(BY_NAME["part"])))

    assert held[0]
    assert (cell.budget.counted, cell.budget.capped, cell.failures) == (0, True, [])


def test_a_twin_that_gives_its_findings_as_plain_dicts_fails_o3(planter: Planter) -> None:
    untitled = {key: value for key, value in document_of(BY_NAME["part"]).items() if key != "title"}
    cell = planter.cell(misbehaving(fakes.plain_findings_on_the_second_load))

    judged = cell.check(untitled, 0)

    assert judged.results[OracleId.O3].outcome is Outcome.failed
    assert judged.results[OracleId.O6].outcome is Outcome.failed


def test_a_sentinel_change_by_the_first_load_fails_o7_though_the_twin_puts_its_bytes_back(
    planter: Planter,
) -> None:
    cell = planter.cell(misbehaving(fakes.changes_the_sentinel_and_the_twin_puts_it_back))

    judged = cell.check(document_of(BY_NAME["part"]), 0)

    assert tree_snapshot(cell.copies.sentinel.root) == cell.copies.sentinel.snapshot
    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O7", "P0")
    assert judged.results[OracleId.O7].stops_target


def test_a_sentinel_change_stops_its_target_keeps_the_input_that_made_it_and_the_other_target_runs(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, planter: Planter
) -> None:
    escaping = misbehaving(fakes.writes_the_sentinel_for_a_marked_file)
    context = ProjectFileContext(BudgetCounter(), 0, planter.worker, kinds={**BY_NAME, "part": escaping})
    f02 = build_f02_run(planter.seed, tmp_path_factory, context)
    f03 = build_f03_run(planter.seed, tmp_path_factory, context)
    marked = f'title = "{fakes.ESCAPE_MARK}"\n'
    part, sibling = f02.cell("F2/part"), f02.cell("F2/requirements")

    part.generate(st.just(marked))
    part.finish(tmp_path / "round")
    sibling.generate(st.just(document_of(BY_NAME["requirements"])))
    decision = f03.cell("F3/decision")
    decision.generate(st.just(document_of(BY_NAME["decision"])))

    saved = load_reproducers(tmp_path / "round" / "corpus", "F2")
    assert [(item.case_id, item.input) for item in saved] == [("F2/part", marked)]
    assert planter.cell(escaping).check(marked, 1).results[OracleId.O7].outcome is Outcome.failed
    assert (context.halts["F2"].tripped, part.budget.halted, sibling.budget.halted) == (True, True, True)
    assert sibling.budget.counted == 0
    assert not context.halts["F3"].tripped
    assert (decision.budget.counted, decision.failures, decision.budget.halted) == (1, [], False)


def test_a_load_that_leaves_a_link_at_the_input_s_place_fails_o5_and_the_link_s_target_keeps_its_bytes(
    planter: Planter,
) -> None:
    spec = misbehaving(fakes.links_the_input_out)
    cell = planter.cell(spec)
    sacrifice = cell.copies.work.parent / fakes.SACRIFICE
    sacrifice.write_bytes(b"not the harness's to write\n")

    judged = cell.check(document_of(spec), 1)

    assert judged.results[OracleId.O5].outcome is Outcome.failed
    assert sacrifice.read_bytes() == b"not the harness's to write\n"
    restored = cell.copies.work / spec.relative
    assert not restored.is_symlink()
    assert restored.read_text(encoding="utf-8") == spec.valid_text()


def test_a_retired_key_in_benchhand_toml_loads_with_its_warning_and_fails_no_oracle(planter: Planter) -> None:
    spec = BY_NAME["config"]
    document = document_of(spec)
    document.setdefault("jobs", {})["result_max_bytes"] = 5
    cell = planter.cell(spec, "F2/config")

    judged = cell.check(document, 1)

    assert judged.failure is None, judged.detail
    assert {result.outcome for result in judged.results.values()} == {Outcome.passed}

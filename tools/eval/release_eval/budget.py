# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz profiles and the budget counter (spec 017 FR-028, research R1, plan "The CI and nightly split").

``ci`` runs 25 examples per generating cell, derandomized, in the merge queue and on a heavy-tier run (an ordinary PR
replays the corpus only); ``nightly`` runs 200 with a random seed that its run records; ``round`` runs each target's budget from the spec's Fuzz budgets table, which the dry run freezes.
``tests/fuzz/conftest.py`` registers the three and loads the one ``HYPOTHESIS_PROFILE`` names.

A target's budget counts only generated examples checked against every oracle that applies. An example with an
applicable oracle left unobserved is ``incomplete`` and counts nothing. A corpus replay, a shrink step, a skipped
example and the second run of O6 count toward no budget. Each cell, a tool, a path parameter or a matrix cell,
keeps its own count: a failing cell records the failure and goes on."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from release_eval.coverage import not_covered
from release_eval.oracles import OracleId, OracleResult, Outcome

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "ci"
CAP_SECONDS = {
    "F1": 30 * 60,
    "F2": 60 * 60,
    "F3": 30 * 60,
    "F5": 30 * 60,
    "F6": 60 * 60,
    "F7": 30 * 60,
    "F8": 60 * 60,
    "F9": 60 * 60,
    "F10": 30 * 60,
}
"""The wall-clock cap of the spec's Fuzz budgets: F1's per tool, the others' for the whole target, starting values
the dry run freezes (FR-028). F4 has none: each of its cells runs its own example budget."""
MATRIX_BUDGET = 1
"""The examples of one matrix cell of F6 or F7: the full matrix runs once (Fuzz budgets)."""
PROFILE_EXAMPLES = {"ci": 25, "nightly": 200}
ROUND_BUDGETS: dict[tuple[str, str], int] = {
    ("F1", "valid"): 1000,
    ("F1", "invalid"): 1000,
    ("F2", "document"): 2000,
    ("F3", "document"): 1000,
    ("F4", "expression"): 2000,
    ("F4", "rule_list_or_bundle"): 200,
    ("F5", "path"): 500,
    ("F6", "random"): 500,
    ("F7", "matrix"): 0,
    ("F8", "interleaving"): 200,
    ("F8", "two_session"): 50,
    ("F9", "service_kill"): 200,
    ("F9", "child_kill"): 50,
    ("F10", "race"): 200,
}
"""The generated examples per cell at the ``round`` profile, by target and cell kind, from the spec's Fuzz
budgets: F1 valid and invalid argument sets per tool; F2 and F3 documents per file kind; F4 expressions per scope
profile, and mutated rule lists or bundles; F5 per path parameter; F6 its random combinations beyond the full
matrix; F7 its matrix alone; F8 random interleavings per write tool, and two-session runs; F9 service kills and
child kills; F10 start-cancel races. The dry run freezes them before rc.10."""


def register_profiles(settings: Any) -> None:
    """Register ``ci``, ``nightly`` and ``round`` on hypothesis's ``settings``, each on hypothesis's own defaults
    whatever profile is loaded. The harness keeps no example database: a reproducer lives in its round's scratch
    or, once its fix is reviewed, the corpus (FR-030)."""
    base = {"parent": settings.get_profile("default"), "deadline": None, "database": None}
    settings.register_profile("ci", max_examples=PROFILE_EXAMPLES["ci"], derandomize=True, **base)
    settings.register_profile("nightly", max_examples=PROFILE_EXAMPLES["nightly"], derandomize=False, **base)
    settings.register_profile("round", max_examples=max(ROUND_BUDGETS.values()), derandomize=False, **base)


def load_profile(settings: Any, environ: Mapping[str, str]) -> str:
    """Load the profile ``HYPOTHESIS_PROFILE`` names, ``ci`` when unset, and give its name."""
    name = environ.get(PROFILE_VARIABLE, DEFAULT_PROFILE)
    settings.load_profile(name)
    return name


def target_budget(profile: str, target: str, kind: str) -> int:
    """The examples one cell of ``target`` and ``kind`` runs at ``profile``."""
    if (target, kind) not in ROUND_BUDGETS:
        raise KeyError(f"{target} has no {kind} cells")
    if profile == "round":
        return ROUND_BUDGETS[target, kind]
    return PROFILE_EXAMPLES[profile]


class ExampleSource(StrEnum):
    generated = "generated"
    corpus_replay = "corpus_replay"
    shrink = "shrink"
    skipped = "skipped"
    o6_second_run = "o6_second_run"


class ExampleStatus(StrEnum):
    counted = "counted"
    incomplete = "incomplete"
    not_counted = "not_counted"


@dataclass(frozen=True)
class Deadline:
    """A wall-clock cap's end, on the monotonic clock: checked between examples, and each call is bounded by what
    is left of it (FR-028)."""

    at: float

    @classmethod
    def after(cls, seconds: float) -> Deadline:
        return cls(time.monotonic() + seconds)

    def left(self) -> float:
        return max(self.at - time.monotonic(), 0.0)

    @property
    def passed(self) -> bool:
        return self.left() == 0.0

    def bound(self, seconds: float) -> float:
        """A call's deadline: its own ``seconds``, or what is left of the cap when that is less."""
        return min(seconds, self.left())


class Cap(Protocol):
    """A wall-clock cap a cell checks between examples and bounds each call by: a ``Deadline`` or a
    ``TargetCap``."""

    def left(self) -> float: ...

    @property
    def passed(self) -> bool: ...

    def bound(self, seconds: float) -> float: ...


class TargetCap:
    """A target's cap that each phase starts afresh: the replay starts it when the target's first reproducer replays,
    and the generation run holds its own, started when that run is built. The replay charges the cap only for the
    time it spends replaying this target's reproducers, across every root, so an earlier target's replay, or another
    target's between two roots, never comes out of a later target's, and the replay's never out of the generation's
    (FR-028, FR-030)."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._spent = 0.0
        self._since: float | None = time.monotonic()

    def restart(self) -> None:
        """Nothing spent, and the clock running from now."""
        self._spent = 0.0
        self._since = time.monotonic()

    @contextmanager
    def charging(self) -> Iterator[None]:
        """Charge the time spent inside to the cap, and stop the clock on the way out."""
        if self._since is None:
            self._since = time.monotonic()
        try:
            yield
        finally:
            self._spent += time.monotonic() - self._since
            self._since = None

    def left(self) -> float:
        running = 0.0 if self._since is None else time.monotonic() - self._since
        return max(self.seconds - self._spent - running, 0.0)

    @property
    def passed(self) -> bool:
        return self.left() == 0.0

    def bound(self, seconds: float) -> float:
        return min(seconds, self.left())


def call_seconds(limit_seconds: float, cap: Cap | None) -> float:
    """A call's deadline: its own limit, or what is left of ``cap`` when that is less; 0 when no time remains, and
    then the call isn't dispatched."""
    return limit_seconds if cap is None else cap.bound(limit_seconds)


NO_TIME_LEFT = "no time was left of the target's cap, so the call wasn't dispatched"


def dispatch_within[Sent](
    limit_seconds: float, cap: Cap | None, call: Callable[[float], Sent]
) -> Sent | None:
    """``call`` with its deadline, the cap checked immediately before it is dispatched: None, and nothing sent, once
    no time is left. Every call of F3 to F5, a twin's and a second check's too, goes through here, and the example
    marks what a call left out unobserved."""
    seconds = call_seconds(limit_seconds, cap)
    if seconds <= 0:
        return None
    return call(seconds)


def observed_all(applicable: Collection[OracleId], results: Mapping[OracleId, OracleResult]) -> bool:
    observed = {oracle for oracle, result in results.items() if result.outcome is not Outcome.incomplete}
    return set(applicable) <= observed


def _any_failed(applicable: Collection[OracleId], results: Mapping[OracleId, OracleResult]) -> bool:
    return any(oracle in results and results[oracle].outcome is Outcome.failed for oracle in applicable)


@dataclass
class CellBudget:
    """One cell's budget and what it has spent."""

    cell: str
    budget: int
    counted: int = 0
    incomplete: int = 0
    failed: int = 0
    exhausted: bool = False
    """The generator gave every distinct input it can before the budget ran out, so the cell is complete with
    ``counted`` inputs rather than short of its budget (lead ruling on bhn-ma9cz). A cap hit or any other early
    stop leaves it False."""
    capped: bool = False
    """The cell's wall-clock cap, or the target's halt, ended its generation before its count (FR-028)."""
    halted: bool = False
    """The target's halt ended the cell: an oracle result of the target stopped it, here or in a sibling cell. A
    halt isn't a cap, so a halted cell is never ``finished``."""
    replayed: int = 0
    replay_incomplete: int = 0
    """Corpus replays with an applicable oracle left unobserved: each fails the cell, and none counts."""
    replay_failed: int = 0
    skipped: int = 0
    """Generated examples a cell that skips unobserved ones left out: none counts, none is incomplete, and each
    leaves the budget to a later example."""

    def record(
        self,
        source: ExampleSource,
        applicable: Collection[OracleId],
        results: Mapping[OracleId, OracleResult],
    ) -> ExampleStatus:
        if source is ExampleSource.corpus_replay:
            self.replayed += 1
            self.replay_incomplete += not observed_all(applicable, results)
            self.replay_failed += _any_failed(applicable, results)
            return ExampleStatus.not_counted
        if source is not ExampleSource.generated:
            return ExampleStatus.not_counted
        if not observed_all(applicable, results):
            self.incomplete += 1
            return ExampleStatus.incomplete
        self.counted += 1
        if _any_failed(applicable, results):
            self.failed += 1
        return ExampleStatus.counted

    @property
    def unspent(self) -> int:
        """What a cap left of the budget, reported when the target stops short (FR-028)."""
        return max(self.budget - self.counted, 0)

    @property
    def spent(self) -> bool:
        """The cell ran its whole budget, or every distinct input when its input space ran out first; a cell its
        cap stopped is neither."""
        return self.unspent == 0 or (self.exhausted and not self.capped)

    @property
    def finished(self) -> bool:
        """The cell ran as far as it can without a test failing: it spent its budget, or its own wall-clock cap
        ended it. A cap on a loaded host is no failure of the code under test, so pytest doesn't fail on it; the
        round plugin records such a cell ``incomplete`` (``round_plugin.assert_finished``), and the shortfall stays
        in ``report``, which the round's budget check fails. A target halt takes precedence over a cap: a cell
        the halt stopped, or one that stops short for any other reason, isn't finished."""
        return self.spent or (self.capped and not self.halted)

    @property
    def passed(self) -> bool:
        """No generated example and no replay failed, and no replay left an oracle unobserved."""
        return self.failed == 0 and self.replay_failed == 0 and self.replay_incomplete == 0

    def report(self) -> dict[str, Any]:
        """The cell's line in the run's budget report: an exhausted cell names its count of distinct inputs and
        reports nothing unspent."""
        exhausted = self.exhausted and not self.capped
        skipped = {"skipped": self.skipped} if self.skipped else {}
        return {
            **skipped,
            "budget": self.budget,
            "counted": self.counted,
            "incomplete": self.incomplete,
            "failed": self.failed,
            "unspent": 0 if exhausted else self.unspent,
            "exhausted": {"distinct_inputs": self.counted} if exhausted else None,
            "capped": self.capped,
            "replayed": self.replayed,
            "replay_incomplete": self.replay_incomplete,
            "replay_failed": self.replay_failed,
        }


class UncoveredCellError(ValueError):
    """A cell ``coverage.uncovered`` retires was asked for a budget: it reaches no kept tool, so nothing it runs may
    count."""


@dataclass
class BudgetCounter:
    """The cells of one fuzz run, each independent of the others. A retired cell gets no budget: an unobserved check
    is uncovered, never spent."""

    cells: dict[str, CellBudget] = field(default_factory=dict)

    def cell(self, name: str, budget: int) -> CellBudget:
        if (why := not_covered(name)) is not None:
            raise UncoveredCellError(f"{name} is not covered: {why}")
        return self.cells.setdefault(name, CellBudget(name, budget))

    def complete(self) -> bool:
        """Budget completion: every cell spent its budget, or exhausted its input space, with no incomplete
        example. A failure doesn't make a run incomplete."""
        return all(cell.spent and cell.incomplete == 0 for cell in self.cells.values())

    def clean(self) -> bool:
        """The run's verdict (FR-043, item 5, for this run): at least one cell, the budget complete, and no cell
        with a failure or an incomplete replay."""
        return bool(self.cells) and self.complete() and all(cell.passed for cell in self.cells.values())

    def report(self) -> dict[str, dict[str, Any]]:
        """Each cell's line of the budget report, by cell name."""
        return {name: cell.report() for name, cell in sorted(self.cells.items())}

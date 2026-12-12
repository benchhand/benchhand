# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz profiles and the budget counter (spec 017 FR-028, research R1, plan "The CI and nightly split").

``ci`` runs 25 examples per target, derandomized, on every PR; ``nightly`` runs 200 with a random seed that its
run records; ``round`` runs each target's budget from the spec's Fuzz budgets table, which the dry run freezes.
``tests/fuzz/conftest.py`` registers the three and loads the one ``HYPOTHESIS_PROFILE`` names.

A target's budget counts only generated examples checked against every oracle that applies. An example with an
applicable oracle left unobserved is ``incomplete`` and counts nothing. A corpus replay, a shrink step, a skipped
example and the second run of O6 count toward no budget. Each cell, a tool, a path parameter or a matrix cell,
keeps its own count: a failing cell records the failure and goes on."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from release_eval.oracles import OracleId, OracleResult, Outcome

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "ci"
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


@dataclass
class CellBudget:
    """One cell's budget and what it has spent."""

    cell: str
    budget: int
    counted: int = 0
    incomplete: int = 0
    failed: int = 0

    def record(
        self,
        source: ExampleSource,
        applicable: Collection[OracleId],
        results: Mapping[OracleId, OracleResult],
    ) -> ExampleStatus:
        if source is not ExampleSource.generated:
            return ExampleStatus.not_counted
        observed = {oracle for oracle, result in results.items() if result.outcome is not Outcome.incomplete}
        if not set(applicable) <= observed:
            self.incomplete += 1
            return ExampleStatus.incomplete
        self.counted += 1
        if any(results[oracle].outcome is Outcome.failed for oracle in applicable):
            self.failed += 1
        return ExampleStatus.counted

    @property
    def unspent(self) -> int:
        """What a cap left of the budget, reported when the target stops short (FR-028)."""
        return max(self.budget - self.counted, 0)


@dataclass
class BudgetCounter:
    """The cells of one fuzz run, each independent of the others."""

    cells: dict[str, CellBudget] = field(default_factory=dict)

    def cell(self, name: str, budget: int) -> CellBudget:
        return self.cells.setdefault(name, CellBudget(name, budget))

    def clean(self) -> bool:
        """Every cell spent its budget with no incomplete example (FR-043, item 5, for this run)."""
        return all(cell.unspent == 0 and cell.incomplete == 0 for cell in self.cells.values())

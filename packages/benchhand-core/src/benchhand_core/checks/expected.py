# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check registry and the expected set of a build (design-v8.7 §2 Check results, §14 M3.2; C-01).

The registry declares which (check, subject) pairs apply to a version: the core checks, and the checks each made
part's process expects. Every applicable pair is expected, whatever ``flow.toml``'s check lists say, so an
empty list or a missing ``[build]`` drops nothing. A pair its milestone's list leaves out is still expected and is marked
``excluded``: the build doesn't dispatch it, and matching records it as ``unknown`` with ``check.excluded``.

A pair may be declared inapplicable, with the reason. Only such a pair may end ``not_applicable`` (C-09); the
matching in :mod:`benchhand_core.checks.matching` turns any other ``not_applicable`` into ``unknown``.

A check whose implementation is deferred to a later bead is still expected, so it can't drop out of the aggregate in
silence. Each one in :data:`DEFERRED` gives one pair on :data:`PROJECT` when the design declares it applicable to
every build (``cad.document``, §22) or its milestone's list names it; with no result it is ``unknown`` with
``check.not_built``. A made part whose process has no registered plugin gives one pair named after the process, such
as ``fdm`` on the part, which ``fdm.*`` names; with no result it is ``unknown`` with ``process.unsupported`` (§2).

Later beads add their checks to :data:`CORE` (a scene pair, a joint's side), take them out of :data:`DEFERRED`, and
register process plugins in ``processes``; the expected set needs no other change."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from benchhand_contracts.models.process.check_result_schema import CheckResultMilestone
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply

__all__ = [
    "CORE",
    "DEFERRED",
    "OUTPUTS_PRESENT",
    "PROJECT",
    "Parts",
    "CheckRegistry",
    "Deferred",
    "ExpectedPair",
    "Gap",
    "ExpectedSet",
    "expected_set",
    "names",
    "made_parts",
]

# The subject of a check that runs once per build. A part number never looks like it, so the two can't collide.
PROJECT = "project"
OUTPUTS_PRESENT = "outputs_present"

Parts = Mapping[str, PartFile]
# What a process plugin expects of one made part, before dispatch: its check ids (design-v8.7 §6, ``expected``).
ProcessChecks = Callable[[PartFile], Sequence[str]]
# Why a pair can't get a result from this build: its check isn't built yet, or its part's process has no plugin.
Gap = Literal["not_built", "unsupported"]


@dataclass(frozen=True)
class ExpectedPair:
    """One (check, subject) the build expects exactly one result for. ``inapplicable`` is the reason the registry
    declares the check inapplicable to the subject, else None; ``excluded`` is true when the list of its ``milestone``
    leaves it out. A check belongs to the milestone whose list names it: ``outputs_present`` to ``release``, though a
    build computes it. ``gap`` says why no result can come yet: a deferred check, or a process with no plugin."""

    check: str
    subject: str
    inapplicable: str | None = None
    excluded: bool = False
    milestone: CheckResultMilestone = CheckResultMilestone.build
    gap: Gap | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.check, self.subject)


@dataclass(frozen=True)
class ExpectedSet:
    """Every pair the build expects, in the registry's order."""

    pairs: tuple[ExpectedPair, ...]

    @property
    def to_dispatch(self) -> tuple[ExpectedPair, ...]:
        """The pairs a build runs: not left out of its list, not declared inapplicable, and with a check to run."""
        return tuple(
            pair
            for pair in self.pairs
            if not pair.excluded and pair.inapplicable is None and pair.gap is None
        )


def made_parts(parts: Parts) -> list[tuple[str, PartFile]]:
    """The parts the build makes, by part number."""
    return [(pn, part) for pn, part in sorted(parts.items()) if part.supply is PartSupply.make]


def _readback(parts: Parts) -> list[ExpectedPair]:
    return [ExpectedPair("readback", pn) for pn, _ in made_parts(parts)]


def _mass_target(parts: Parts) -> list[ExpectedPair]:
    return [
        ExpectedPair("mass_target", pn) for pn, part in made_parts(parts) if part.mass_target_g is not None
    ]


def _outputs_present(parts: Parts) -> list[ExpectedPair]:
    return [ExpectedPair(OUTPUTS_PRESENT, PROJECT, milestone=CheckResultMilestone.release)]


# The core checks, each giving its applicable pairs for the version's parts.
CORE: tuple[Callable[[Parts], list[ExpectedPair]], ...] = (_readback, _mass_target, _outputs_present)


@dataclass(frozen=True)
class Deferred:
    """A check the design declares and a later bead builds. ``always`` is true when it applies to every build, so
    it is expected whatever the lists say; otherwise it is expected when its ``milestone``'s list names it."""

    check: str
    milestone: CheckResultMilestone = CheckResultMilestone.build
    always: bool = False


_RELEASE = CheckResultMilestone.release

# The checks of design-v8.7 §§2, 5, 6, 10 and 22 that no bead has built yet. Each stands for all its subjects, on
# PROJECT, until its bead expands it per subject and takes it out of this table.
DEFERRED: tuple[Deferred, ...] = (
    Deferred("features_present"),
    Deferred("no_interference"),
    Deferred("joint_sweep"),
    Deferred("mount"),
    Deferred("drawing.sheet"),
    Deferred("drawing.limit_source"),
    Deferred("fea.strength"),
    Deferred("fea.stiffness"),
    Deferred("cad.document", always=True),
    Deferred("save_checks", _RELEASE, always=True),
    Deferred("build_checks", _RELEASE, always=True),
    Deferred("requirements_met", _RELEASE, always=True),
    Deferred("drift_accepted", _RELEASE),
    Deferred("machine_resolved", _RELEASE),
)


@dataclass(frozen=True)
class CheckRegistry:
    """The checks that apply: the ``core`` checks, for each process id the checks its plugin expects, and the
    ``deferred`` checks no bead has built yet."""

    core: tuple[Callable[[Parts], list[ExpectedPair]], ...] = CORE
    processes: Mapping[str, ProcessChecks] = field(default_factory=dict)
    deferred: tuple[Deferred, ...] = DEFERRED

    def pairs(self, parts: Parts) -> tuple[ExpectedPair, ...]:
        """Every applicable pair of ``parts``, a pair declared twice kept once. A made part whose process has no
        plugin gets one pair named after the process, with the gap ``unsupported``."""
        found = [pair for declare in self.core for pair in declare(parts)]
        for pn, part in made_parts(parts):
            expects = self.processes.get(part.process or "")
            if expects is not None:
                found.extend(ExpectedPair(check, pn) for check in expects(part))
            elif part.process is not None:
                found.append(ExpectedPair(part.process, pn, gap="unsupported"))
        return _unique(found)


def _unique(found: Iterable[ExpectedPair]) -> tuple[ExpectedPair, ...]:
    unique: dict[tuple[str, str], ExpectedPair] = {}
    for pair in found:
        unique.setdefault(pair.key, pair)
    return tuple(unique.values())


def names(entry: str, check: str) -> bool:
    """Whether a list entry names ``check``: the id itself, or ``<family>.*`` for the family and any of its checks."""
    if entry.endswith(".*"):
        return check == entry[:-2] or check.startswith(entry[:-1])
    return entry == check


def _entries(flow: FlowFile | None, milestone: CheckResultMilestone) -> list[str]:
    table = getattr(flow, milestone.value, None)
    return list(table.checks) if table is not None else []


def _listed(flow: FlowFile | None, pair: ExpectedPair) -> bool:
    return any(names(entry, pair.check) for entry in _entries(flow, pair.milestone))


def _deferred(registry: CheckRegistry, flow: FlowFile | None) -> list[ExpectedPair]:
    """One pair on PROJECT for each deferred check that applies to every build or that its list names."""
    pairs = [
        ExpectedPair(each.check, PROJECT, milestone=each.milestone, gap="not_built")
        for each in registry.deferred
    ]
    return [
        pair
        for pair, each in zip(pairs, registry.deferred, strict=True)
        if each.always or _listed(flow, pair)
    ]


def expected_set(registry: CheckRegistry, parts: Parts, flow: FlowFile | None) -> ExpectedSet:
    """The pairs the build expects of ``parts``: every applicable pair of the registry, whatever the lists say, and
    each deferred check that applies or that a list names.

    A pair no entry of its milestone's list in ``flow`` names is marked excluded. An entry that names no registry
    check adds nothing here: the flow loader reports it as ``check.unknown_id``."""
    found = _unique([*registry.pairs(parts), *_deferred(registry, flow)])
    return ExpectedSet(tuple(replace(pair, excluded=not _listed(flow, pair)) for pair in found))

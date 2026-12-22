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

Later beads add their checks to :data:`CORE` (a scene pair, a joint's side) and register process plugins in
``processes``; the expected set needs no change for either."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from benchhand_contracts.models.process.check_result_schema import CheckResultMilestone
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply

__all__ = [
    "CORE",
    "OUTPUTS_PRESENT",
    "PROJECT",
    "Parts",
    "CheckRegistry",
    "ExpectedPair",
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


@dataclass(frozen=True)
class ExpectedPair:
    """One (check, subject) the build expects exactly one result for. ``inapplicable`` is the reason the registry
    declares the check inapplicable to the subject, else None; ``excluded`` is true when the list of its ``milestone``
    leaves it out. A check belongs to the milestone whose list names it: ``outputs_present`` to ``release``, though a
    build computes it."""

    check: str
    subject: str
    inapplicable: str | None = None
    excluded: bool = False
    milestone: CheckResultMilestone = CheckResultMilestone.build

    @property
    def key(self) -> tuple[str, str]:
        return (self.check, self.subject)


@dataclass(frozen=True)
class ExpectedSet:
    """Every pair the build expects, in the registry's order."""

    pairs: tuple[ExpectedPair, ...]

    @property
    def to_dispatch(self) -> tuple[ExpectedPair, ...]:
        """The pairs a build runs: not left out of its list, and not declared inapplicable."""
        return tuple(pair for pair in self.pairs if not pair.excluded and pair.inapplicable is None)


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
class CheckRegistry:
    """The checks that apply: the ``core`` checks, and for each process id the checks its plugin expects."""

    core: tuple[Callable[[Parts], list[ExpectedPair]], ...] = CORE
    processes: Mapping[str, ProcessChecks] = field(default_factory=dict)

    def pairs(self, parts: Parts) -> tuple[ExpectedPair, ...]:
        """Every applicable pair of ``parts``, a pair declared twice kept once."""
        found = [pair for declare in self.core for pair in declare(parts)]
        for pn, part in made_parts(parts):
            expects = self.processes.get(part.process or "")
            found.extend(ExpectedPair(check, pn) for check in (expects(part) if expects else ()))
        unique: dict[tuple[str, str], ExpectedPair] = {}
        for pair in found:
            unique.setdefault(pair.key, pair)
        return tuple(unique.values())


def names(entry: str, check: str) -> bool:
    """Whether a list entry names ``check``: the id itself, or ``<family>.*`` for any check of the family."""
    if entry.endswith(".*"):
        return check.startswith(entry[:-1])
    return entry == check


def _entries(flow: FlowFile | None, milestone: CheckResultMilestone) -> list[str]:
    table = getattr(flow, milestone.value, None)
    return list(table.checks) if table is not None else []


def expected_set(registry: CheckRegistry, parts: Parts, flow: FlowFile | None) -> ExpectedSet:
    """The pairs the build expects of ``parts``: every applicable pair of the registry, whatever the lists say.

    A pair no entry of its milestone's list in ``flow`` names is marked excluded. An entry that names no registry
    check adds nothing here: the flow loader reports it as ``check.unknown_id``."""
    return ExpectedSet(
        tuple(
            replace(
                pair, excluded=not any(names(entry, pair.check) for entry in _entries(flow, pair.milestone))
            )
            for pair in registry.pairs(parts)
        )
    )

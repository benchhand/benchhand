# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rule for hw/assembly.yaml's bench units: the `sub_build` key that record version 3 requires of a `bench`
step and carries on the steps of its unit (ADR-0021, decision 4; the kinds design, D3).

The test project's `bench` steps open a unit with no key naming it. The rule walks `operations` in record order,
as the kinds design's membership rule says:

- a `bench` step opens a unit. Its id is the step's id without a trailing `-bench`, and its `part` is the unit's
  base;
- a later step joins an open unit when its `into` is a member, or when it has no `into` and its `part` is a
  member. Its `part` then becomes a member, and the step gets the unit's `sub_build`;
- a `place` or joining step whose `part` is the base of an open unit, and whose `into` is outside it, installs
  the unit: its `part` becomes the unit id, and the unit closes.

A step that already has its `sub_build`, and an install that already names the unit, is left as it is.
"""

from __future__ import annotations

from dataclasses import dataclass

from yaml.nodes import MappingNode, ScalarNode

from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.yaml_edit import ANY, Document, Target, value_of
from benchhand_core.record.rules.assembly_steps import UNIT_INSTALLING

BENCH = "bench"
BENCH_SUFFIX = "-bench"
SUB_BUILD = "sub_build"


@dataclass
class _Unit:
    """An open bench unit: its id, its base, and every part its steps have named."""

    id: str
    base: str
    members: set[str]


@dataclass(frozen=True)
class _Step:
    target: Target
    id: str | None
    kind: str | None
    part: str | None
    into: str | None
    sub_build: str | None

    @classmethod
    def read(cls, target: Target) -> _Step:
        mapping = target.mapping
        return cls(
            target,
            _scalar(mapping, "id"),
            _scalar(mapping, "kind"),
            _scalar(mapping, "part"),
            _scalar(mapping, "into"),
            _scalar(mapping, SUB_BUILD),
        )


def _scalar(mapping: MappingNode, key: str) -> str | None:
    node = value_of(mapping, key)
    return node.value if isinstance(node, ScalarNode) else None


class _Walk:
    """The steps of one assembly.yaml, read in order: the units open and taken so far, and what the rule
    refuses."""

    def __init__(self, path: str, document: Document) -> None:
        self.path = path
        self.document = document
        self.open: dict[str, _Unit] = {}
        self.taken: set[str] = set()
        self.refusals: list[Finding] = []

    def step(self, step: _Step) -> None:
        if step.kind == BENCH:
            self._open(step)
            return
        unit = self._installed(step)
        if unit is None:
            self._join(step)
        else:
            self._install(step, unit)

    def _open(self, step: _Step) -> None:
        unit_id = step.sub_build or (step.id.removesuffix(BENCH_SUFFIX) if step.id else None)
        if unit_id is None or step.part is None:
            return  # a bench step with no id or no base: validation names it
        if unit_id in self.taken:
            self.refusals.append(self._id_taken(step))
            return
        self.taken.add(unit_id)
        self.open[unit_id] = _Unit(unit_id, step.part, {step.part})
        if step.sub_build is None:
            self.document.insert_after(step.target, "kind", SUB_BUILD, unit_id)

    def _installed(self, step: _Step) -> _Unit | None:
        """The open unit that `step` installs: one it already names, or one whose base it places or joins
        into a part outside the unit."""
        for unit in self.open.values():
            if step.part == unit.id:
                return unit
            outside = step.into is not None and step.into not in unit.members
            if step.part == unit.base and step.kind in UNIT_INSTALLING and outside:
                return unit
        return None

    def _install(self, step: _Step, unit: _Unit) -> None:
        inside = [other for other in self.open.values() if other is not unit and step.into in other.members]
        if inside:
            self.refusals.append(self._nested(step))
            return
        if step.part != unit.id:
            self.document.replace_value(step.target, "part", unit.id)
        del self.open[unit.id]

    def _join(self, step: _Step) -> None:
        unit = self._unit_of(step)
        if unit is None:
            return
        if step.part is not None:
            unit.members.add(step.part)
        if step.sub_build is None:
            self.document.insert_after(step.target, "kind", SUB_BUILD, unit.id)

    def _unit_of(self, step: _Step) -> _Unit | None:
        if step.sub_build is not None:
            return self.open.get(step.sub_build)
        for unit in self.open.values():
            if step.into in unit.members or (step.into is None and step.part in unit.members):
                return unit
        return None

    def _id_taken(self, step: _Step) -> Finding:
        return error(
            "migrate.sub_build_id_taken",
            self.path,
            "the unit id of this bench step is the id of another bench step's unit",
            pointer=pointer(*step.target.steps),
            action="Give the two bench steps ids that differ before their -bench ending, then migrate again.",
        )

    def _nested(self, step: _Step) -> Finding:
        return error(
            "migrate.sub_build_nested",
            self.path,
            "this step installs a bench unit into another unit that is still open, which record version 3 "
            "does not state",
            pointer=pointer(*step.target.steps),
            action="Finish the outer unit before this step installs the inner one, or write the sub_build "
            "keys and the unit install by hand, then migrate again.",
        )


def bench_sub_build(path: str, text: str) -> Rewrite:
    """Add `sub_build` to each `bench` step and to the steps of its unit, and name the unit in each step that
    installs it. A unit installed into another open unit, or two units with one id, refuse the file."""
    document = Document.parse(text)
    walk = _Walk(path, document)
    for target in document.mappings_at(("operations", ANY)):
        walk.step(_Step.read(target))
    if walk.refusals:
        return Rewrite(text, tuple(walk.refusals))
    return Rewrite(document.result())

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly steps of a build's report (design-v8.7 §§2, 10, O13; §14 M4.10, bead bhn-hdcaj.10).

:func:`report_steps` gives one ``ReportStep`` per operation of the merged assembly, in its order, which is the
assembly sequence: each ``assembly/<sub>.toml`` in name order, then ``assembly.toml``
(:func:`~benchhand_core.project.assembly.in_sequence`). Each keeps the fields a reader assembles by, as the record
states them: kind, part, into, interface, direction, sub-build, instructions and the hold fields.

Each step also names the part occurrences of the scene it puts in place (``installs``) and takes out (``removes``),
by the instance paths the scene and the product GLB give them (``kernel/scene.py``), so the viewer can show the
scene at each step. The assembly is expanded as the scene expands it (:class:`~benchhand_core.project.checks.
instances.Tree`), and a step's ``part`` is resolved where the step acts, as ``assembly_order`` resolves it
(:class:`~benchhand_core.project.checks.instances.Scope`): a step acts in the main build, or in the instances of its
``sub_build``'s unit. A step's ``part`` names:

- a part number: every instance of the part below where the step acts;
- ``@`` and an occurrence id: every instance of that occurrence below where the step acts;
- a subassembly id or ``unit@placement``: every part instance below the one instance of the unit the step installs
  (``placements.py``). A unit the step's build holds no instance of, or more than one, or a placement the build
  doesn't hold, is installed nowhere: the step stays, and it moves nothing.

A joining, ``close`` or ``place`` step puts its part in place, and a ``bench`` step its base. A ``disassemble`` step
takes its part out. Any other kind (``adjust``, ``inspect``, ``hold``) moves nothing. A reference that names nothing
where the step acts moves nothing either, and so does every step when the steps don't normalize or the walk would
be too large: the ``assembly_order`` save check judges them, and the report never adds a part the record doesn't
place."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectOperation
from benchhand_contracts.models.report.report_schema import ReportStep

from benchhand_core.project.checks.instances import Scope, Tree
from benchhand_core.project.checks.operations import RULES
from benchhand_core.project.checks.placements import Placements
from benchhand_core.record.rules.steps.model import (
    INSTALLING,
    AssemblyOperation,
    Operations,
    OperationsError,
)
from benchhand_core.record.rules.steps.normalize import normalize_step

__all__ = ["report_steps"]

_BENCH = "bench"
_DISASSEMBLE = "disassemble"
_FIELDS = (
    "id",
    "kind",
    "part",
    "into",
    "interface",
    "direction",
    "sub_build",
    "instructions",
    "duration",
    "fixture",
    "orientation",
    "cure",
)


def report_steps(
    assembly: AssemblyFile | None, reaches: Mapping[str, CheckResult] | None = None
) -> list[ReportStep]:
    """The report's steps of ``assembly``, in the assembly sequence; none when it has no operations. ``reaches`` is the
    build's matched ``assembly.tool_reach`` result of each step, by its id: a step has its own beside it. The scene has
    accepted ``assembly``, so its expansion ends within the scene's bounds."""
    if assembly is None or not assembly.operation:
        return []
    documents = [
        each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in assembly.operation
    ]
    paths = _Paths.of(assembly, documents)
    return [
        _step(each, document, (paths.named(number), (reaches or {}).get(each.id)))
        for number, (each, document) in enumerate(zip(assembly.operation, documents, strict=True))
    ]


class _Paths:
    """The instance paths each step of an assembly names where it acts; none for any step when the steps can't be
    resolved as ``assembly_order`` resolves them."""

    def __init__(self, tree: Tree, scope: Scope | None, items: list[AssemblyOperation]) -> None:
        self._tree = tree
        self._scope = scope
        self._items = items

    @classmethod
    def of(cls, assembly: AssemblyFile, documents: list[dict[str, Any]]) -> _Paths:
        tree = Tree.expand(assembly)
        try:
            items = [
                normalize_step(document, number, str(document["id"]), RULES, intervals=True)
                for number, document in enumerate(documents)
            ]
        except OperationsError:
            return cls(tree, None, [])
        merged = assembly.model_dump(mode="json", by_alias=True, exclude_none=True)
        placements = Placements.index(merged, {op.sub_build for op in items})
        return cls(tree, Scope.of(Operations("operations", tuple(items)), tree, placements), items)

    def named(self, number: int) -> list[str]:
        scope = self._scope
        if scope is None:
            return []
        op = self._items[number]
        found: set[str] = set()
        for frame in scope.frames(op):
            if not scope.names_unit(op):
                found.update(self._below(frame, op.part))
            elif (unit := scope.installed(op, frame)) is not None:
                found.update(self._below(unit, None))
        return sorted(found)

    def _below(self, frame: int, ref: str | None) -> list[str]:
        """The instance paths below ``frame`` that ``ref`` names, a part number or ``@`` and an occurrence id; all of
        them when ``ref`` is ``None``."""
        tree = self._tree
        return [
            leaf.path
            for leaf in tree.leaves
            if frame in tree.ancestors(leaf.frame)
            and (ref is None or (leaf.occurrence == ref[1:] if ref.startswith("@") else leaf.pn == ref))
        ]


def _step(
    operation: ProjectOperation, document: Mapping[str, Any], moved: tuple[list[str], CheckResult | None]
) -> ReportStep:
    named, reach = moved
    kind = operation.kind.value
    moves = kind in INSTALLING or kind == _BENCH
    return ReportStep.model_validate(
        {
            **{key: document[key] for key in _FIELDS if key in document},
            "installs": named if moves else [],
            "removes": named if kind == _DISASSEMBLE else [],
            **({} if reach is None else {"tool_reach": reach}),
        }
    )

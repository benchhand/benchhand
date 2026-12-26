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
instances.Tree`). A step's ``part`` names:

- a part number: every instance of the part;
- ``@`` and an occurrence id: every instance of that occurrence;
- a subassembly id: every part instance below each instance of that subassembly, the unit;
- ``unit@placement``: every part instance below the instance of the unit that the occurrence ``placement`` places.

A joining, ``close`` or ``place`` step puts its part in place, and a ``bench`` step its base. A ``disassemble`` step
takes its part out. Any other kind (``adjust``, ``inspect``, ``hold``) moves nothing. A reference that names nothing
in the scene moves nothing either: the ``assembly_order`` save check judges it, and the report never adds a part
the record doesn't place."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectOperation
from benchhand_contracts.models.report.report_schema import ReportStep

from benchhand_core.project.checks.instances import Tree
from benchhand_core.record.rules.steps.model import INSTALLING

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


def report_steps(assembly: AssemblyFile | None) -> list[ReportStep]:
    """The report's steps of ``assembly``, in the assembly sequence; none when it has no operations. The scene has
    accepted ``assembly``, so its expansion ends within the scene's bounds."""
    if assembly is None or not assembly.operation:
        return []
    paths = _Paths(Tree.expand(assembly), set(assembly.subassembly or {}))
    return [_step(each, paths) for each in assembly.operation]


class _Paths:
    """The instance paths each part reference of a step names in the expanded assembly."""

    def __init__(self, tree: Tree, subassemblies: set[str]) -> None:
        self._tree = tree
        self._subassemblies = subassemblies
        self._under = [frozenset(tree.ancestors(leaf.frame)) for leaf in tree.leaves]

    def named(self, ref: str) -> list[str]:
        tree = self._tree
        if ref.startswith("@"):
            return _sorted(leaf.path for leaf in tree.leaves if leaf.occurrence == ref[1:])
        unit, at, placement = ref.partition("@")
        if at or unit in self._subassemblies:
            frames = {
                index
                for index, frame in enumerate(tree.frames)
                if frame.sub == unit and (not at or frame.prefix.rpartition("/")[2] == placement)
            }
            return _sorted(
                leaf.path for leaf, under in zip(tree.leaves, self._under, strict=True) if under & frames
            )
        return _sorted(leaf.path for leaf in tree.leaves if leaf.pn == ref)


def _sorted(paths: Iterable[str]) -> list[str]:
    return sorted(set(paths))


def _step(operation: ProjectOperation, paths: _Paths) -> ReportStep:
    document: Mapping[str, Any] = operation.model_dump(mode="json", by_alias=True, exclude_none=True)
    kind = operation.kind.value
    named = paths.named(str(document["part"]))
    moves = kind in INSTALLING or kind == _BENCH
    return ReportStep.model_validate(
        {
            **{key: document[key] for key in _FIELDS if key in document},
            "installs": named if moves else [],
            "removes": named if kind == _DISASSEMBLE else [],
        }
    )

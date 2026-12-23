# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a version's occurrences sit and what they are to the product, read from its entity documents, for the
suggester's regroup rule (design-v4 §4, a regroup is classified by world transforms; design-v8.7 §§2, 4; bead
bhn-gp6tx.7, M2.6).

:func:`placements` rebuilds the assembly and the part records from the ``subassembly``, ``occurrence``,
``kit_line`` and ``part`` documents and expands them with :func:`benchhand_core.kernel.scene.build_scene`, the one
expansion the product tree, the scene tree and the BOM share. It gives, per occurrence id, the multiset of its
instances' world poses, each with its effective role, and per interface the multiset of the parts and world
poses of the instances each end names. No instance of one version is matched to one of the other: two multisets that differ
read as a change, which the suggester asks about, and only equal ones read as none.

An end names an occurrence id, which is every instance whose path holds that id, so an occurrence that places a
subassembly names every instance below it, or a PN, every instance of that part. When each end names one instance
in both versions, the pose of one relative to the other, with their parts, decides instead, so moving both ends
together isn't a move of the fit.

A document kept ``raw``, one its contract refuses, or an assembly the expansion refuses gives ``None``: the
placements are unknown, and the suggester takes the larger bump. So does an interface whose end names no instance,
for that interface, and fits that name more than ``ENDPOINT_BUDGET`` instance poses in all, for every interface."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile
from pydantic import ValidationError

from benchhand_core.kernel.scene import Instance, Matrix, SceneRefusedError, build_scene

__all__ = ["ENDPOINT_BUDGET", "Fit", "Placements", "placements"]

ENDPOINT_BUDGET = 100_000
"""The most instance poses the interface ends of one version name in all, counted before any is gathered: past
it, every fit is unknown and the suggester asks about each."""
_ENVELOPE = frozenset({"schema", "key"})
_TABLES = {"subassembly": "subassembly", "occurrence": "occurrence", "kit_line": "kit"}
_DIGITS = 6
"""A pose is compared rounded to 10⁻⁶ of a millimetre; two poses that straddle a rounding edge read as moved, which
asks for a confirmation and never hides one."""

type Pose = tuple[float, ...]
type Placed = tuple[str, Pose]
"""A PN and the world pose of an instance of it."""


@dataclass(frozen=True)
class Fit:
    """The PN and world pose of each instance each end of an interface names, as sorted multisets, and, when each
    end names exactly one instance, their PNs and the pose of the ``b`` end relative to the ``a`` end."""

    a: tuple[Placed, ...]
    b: tuple[Placed, ...]
    relative: tuple[str, str, Pose] | None

    def moved(self, other: Fit) -> bool:
        """Whether the ends sit otherwise in ``other``: by their relative pose when both fits have one instance
        at each end, else by the multiset of each end's world poses."""
        if self.relative is not None and other.relative is not None:
            return self.relative != other.relative
        return (self.a, self.b) != (other.a, other.b)


@dataclass(frozen=True)
class Placements:
    """``roles`` holds, per occurrence id, how many of its instances sit at each world pose with each effective
    role. ``fits`` holds each interface's :class:`Fit` by its key, ``None`` for one whose end names no instance;
    it is ``None`` itself past ``ENDPOINT_BUDGET``."""

    roles: Mapping[str, Counter[tuple[Pose, str]]]
    fits: Mapping[str, Fit | None] | None


def placements(documents: Mapping[str, dict[str, Any]]) -> Placements | None:
    """The placements of the version whose entity documents, by their path below ``entities/``, are
    ``documents``, or ``None`` when its assembly can't be expanded."""
    assembly = _assembly(documents)
    parts = _parts(documents)
    if assembly is None or parts is None:
        return None
    try:
        built = build_scene("suggest", assembly, parts)
    except SceneRefusedError:
        return None
    index = _Index(built.instances, parts.keys())
    interfaces = {_key(path, doc): doc for path, doc in documents.items() if path.startswith("interface/")}
    return Placements(index.roles, index.fits(interfaces))


class _Index:
    """Each instance's rounded world pose, with the instances by each id of their paths and by PN, built once."""

    def __init__(self, instances: Sequence[Instance], parts: Iterable[str]) -> None:
        self._parts = set(parts)
        self._poses = [_pose(each.placement) for each in instances]
        self._pns = [each.pn for each in instances]
        self._by_id: dict[str, list[int]] = {}
        self._by_pn: dict[str, list[int]] = {}
        self.roles: dict[str, Counter[tuple[Pose, str]]] = {}
        for number, each in enumerate(instances):
            for ident in each.path.split("/"):
                self._by_id.setdefault(ident, []).append(number)
            self._by_pn.setdefault(each.pn, []).append(number)
            leaf = each.path.rsplit("/", 1)[-1]
            self.roles.setdefault(leaf, Counter())[(self._poses[number], each.role.value)] += 1

    def fits(self, interfaces: Mapping[str, dict[str, Any]]) -> dict[str, Fit | None] | None:
        ends = {
            key: (self._named(doc.get("a")), self._named(doc.get("b"))) for key, doc in interfaces.items()
        }
        if sum(len(a or ()) + len(b or ()) for a, b in ends.values()) > ENDPOINT_BUDGET:
            return None
        return {key: self._fit(a, b) for key, (a, b) in ends.items()}

    def _named(self, end: Any) -> list[int] | None:
        """The instances an end names, or none when it names none."""
        occ = end.get("occ") if isinstance(end, dict) else None
        if not isinstance(occ, str):
            return None
        found = self._by_pn.get(occ) if occ in self._parts else self._by_id.get(occ)
        return found or None

    def _fit(self, a: list[int] | None, b: list[int] | None) -> Fit | None:
        if a is None or b is None:
            return None
        relative = None
        if len(a) == 1 and len(b) == 1:
            one, other = a[0], b[0]
            relative = (self._pns[one], self._pns[other], _relative(self._poses[one], self._poses[other]))
        return Fit(self._sorted(a), self._sorted(b), relative)

    def _sorted(self, numbers: list[int]) -> tuple[Placed, ...]:
        return tuple(sorted((self._pns[number], self._poses[number]) for number in numbers))


def _fields(document: dict[str, Any]) -> dict[str, Any] | None:
    """The authored fields of an entity document; none for a document kept ``raw``."""
    if "raw" in document:
        return None
    return {name: value for name, value in document.items() if name not in _ENVELOPE}


def _assembly(documents: Mapping[str, dict[str, Any]]) -> AssemblyFile | None:
    tables: dict[str, dict[str, Any]] = {}
    for path, doc in documents.items():
        kind = path.split("/", 1)[0]
        if kind not in _TABLES:
            continue
        fields = _fields(doc)
        if fields is None:
            return None
        tables.setdefault(_TABLES[kind], {})[_key(path, doc)] = fields
    try:
        return AssemblyFile.model_validate(tables)
    except ValidationError:
        return None


def _parts(documents: Mapping[str, dict[str, Any]]) -> dict[str, PartFile] | None:
    parts: dict[str, PartFile] = {}
    for path, doc in documents.items():
        if not path.startswith("part/"):
            continue
        fields = _fields(doc)
        if fields is None:
            return None
        try:
            parts[_key(path, doc)] = PartFile.model_validate(fields)
        except ValidationError:
            return None
    return parts


def _key(path: str, document: dict[str, Any]) -> str:
    key = document.get("key")
    return key if isinstance(key, str) and key else path.split("/", 1)[-1].removesuffix(".json")


def _pose(placement: Matrix) -> Pose:
    """The rotation and offset rows of a 4×4 row-major placement, rounded."""
    return tuple(round(value, _DIGITS) + 0.0 for value in placement[:12])


def _relative(a: Pose, b: Pose) -> Pose:
    """``inverse(a) · b`` for the rigid poses ``a`` and ``b`` (the top three rows of a 4×4 row-major matrix),
    rounded."""
    rotation = [[a[4 * col + row] for col in range(3)] for row in range(3)]
    offset = [b[4 * row + 3] - a[4 * row + 3] for row in range(3)]
    pose: list[float] = []
    for row in range(3):
        pose.extend(sum(rotation[row][k] * b[4 * k + col] for k in range(3)) for col in range(3))
        pose.append(sum(rotation[row][k] * offset[k] for k in range(3)))
    return tuple(round(value, _DIGITS) + 0.0 for value in pose)

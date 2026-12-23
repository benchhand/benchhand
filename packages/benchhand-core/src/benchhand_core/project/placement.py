# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a version's occurrences sit and what they are to the product, read from its entity documents, for the
suggester's regroup rule (design-v4 §4, a regroup is classified by world transforms; design-v8.7 §§2, 4; bead
bhn-gp6tx.7, M2.6).

:func:`placements` rebuilds the assembly and the part records from the ``subassembly``, ``occurrence``,
``kit_line`` and ``part`` documents and expands them with :func:`benchhand_core.kernel.scene.build_scene`, the one
expansion the product tree, the scene tree and the BOM share. It gives, per occurrence id, the effective role of
each instance it expands to, and per interface the poses of one end relative to the other, over every pair of the
instances its ends name. A document kept ``raw``, one its contract refuses, or an assembly the expansion refuses
gives ``None``: the placements are unknown, and the suggester takes the larger bump."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile
from pydantic import ValidationError

from benchhand_core.kernel.scene import Instance, Matrix, SceneRefusedError, build_scene

__all__ = ["Placements", "placements"]

_ENVELOPE = frozenset({"schema", "key"})
_TABLES = {"subassembly": "subassembly", "occurrence": "occurrence", "kit_line": "kit"}
_DIGITS = 6
"""A pose is compared rounded to 10⁻⁶ of a millimetre; two poses that straddle a rounding edge read as moved, which
asks for a confirmation and never hides one."""

type Pose = tuple[float, ...]


@dataclass(frozen=True)
class Placements:
    """``roles`` holds, per occurrence id, how many of its instances take each effective role; ``fits`` holds,
    per interface key, the poses of its ``b`` end relative to its ``a`` end, one per pair of their instances."""

    roles: Mapping[str, Counter[str]]
    fits: Mapping[str, frozenset[Pose]]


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
    roles: dict[str, Counter[str]] = {}
    for each in built.instances:
        roles.setdefault(_ident(each), Counter())[each.role.value] += 1
    fits = {
        _key(path, doc): _fit(doc, built.instances, parts.keys())
        for path, doc in documents.items()
        if path.startswith("interface/")
    }
    return Placements(roles, fits)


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


def _ident(instance: Instance) -> str:
    """The occurrence id of an instance: the last id of its path."""
    return instance.path.rsplit("/", 1)[-1]


def _fit(interface: dict[str, Any], instances: Iterable[Instance], parts: Iterable[str]) -> frozenset[Pose]:
    """The poses of the ``b`` end relative to the ``a`` end, over every pair of the instances they name: an end's
    ``occ`` is an occurrence id or a PN. An end that names nothing gives no pose."""
    known = set(parts)
    found = list(instances)
    a, b = (_named(interface.get(end), found, known) for end in ("a", "b"))
    return frozenset(_relative(one, other) for one in a for other in b)


def _named(end: Any, instances: list[Instance], parts: set[str]) -> list[Matrix]:
    occ = end.get("occ") if isinstance(end, dict) else None
    if not isinstance(occ, str):
        return []
    if occ in parts:
        return [each.placement for each in instances if each.pn == occ]
    return [each.placement for each in instances if _ident(each) == occ]


def _relative(a: Matrix, b: Matrix) -> Pose:
    """``inverse(a) · b`` for the rigid 4×4 row-major placements ``a`` and ``b``, rounded."""
    rotation = [[a[4 * col + row] for col in range(3)] for row in range(3)]
    offset = [b[4 * row + 3] - a[4 * row + 3] for row in range(3)]
    pose: list[float] = []
    for row in range(3):
        pose.extend(sum(rotation[row][k] * b[4 * k + col] for k in range(3)) for col in range(3))
        pose.append(sum(rotation[row][k] * offset[k] for k in range(3)))
    return tuple(round(value, _DIGITS) + 0.0 for value in pose)

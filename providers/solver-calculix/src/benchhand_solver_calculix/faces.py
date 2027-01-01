# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Feature ids to faces: a part's ``features.json`` resolved against the faces of its STEP (design-v8.7 §6 Static
analysis, §2 Features; M3.15).

``features.json`` names each face of a feature by a witness point on it (``store/features``). The kernel wrote it
beside the part's STEP and checked that each witness lies within ``WITNESS_TOLERANCE_MM`` of exactly one face of
that STEP. The provider proves it again, on the STEP it meshes and before any mesh, with gmsh's own CAD model of
that STEP: gmsh reads it into OpenCASCADE, and for each witness its ``Closest`` ranks the STEP's surfaces by their
distance from the point to the trimmed face, boundary included (``BRepExtrema_DistShapeShape``), with a reference
point ``WITNESS_TOLERANCE_MM`` from the witness ranked among them. The surfaces ranked before the reference are those
strictly within the tolerance of the witness. A witness with exactly one is on that face. A witness with none, off
the STEP, or with two or more, on an edge or a corner that the faces share, proves no face, and its feature is
unknown: a ``features.json`` of another STEP, or a feature the request names that the part doesn't have, gives
``fea.feature_unknown`` and never a group on the wrong faces. A mesh near a point is no proof, so no mesh is read
here.

The witness's patch also gives the face's outward normal there, and the one face a witness is on must have that
normal, within ``NORMAL_COSINE``. gmsh gives the normal of that face at the witness (its ``Normal Surface`` at the
witness's parameters on the face), oriented as the face is in the solid, so outward. A face with another normal is
no face of the feature: a ``features.json`` written for an earlier revision of the STEP, whose witness now lies on a
side the feature never named, is ``fea.feature_unknown``. The normal only refuses: it never picks one face among
several a witness is on.

The faces are gmsh's surface tags. gmsh gives a STEP's faces the same tags each time it reads the same bytes in the
same way, so the volume run, which reads the same staged copy with the same ``Merge``, marks the faces resolved here
(``meshing``).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id

from benchhand_solver_calculix.inputs import InputError, read_regular

FEATURES_SCHEMA = contract_id("store/features.schema.json")
MAX_FEATURES_BYTES = 16 * 1024**2
"""The largest ``features.json`` the provider reads: one part holds at most 1,024 features of 4,096 patches."""
WITNESS_TOLERANCE_MM = 1e-6
"""How far a witness may be from the face it names: the kernel's bound (``benchhand_kernel.features``)."""
NORMAL_COSINE = 1 - 1e-6
"""How near the face's outward normal at a witness must be to the patch's normal: the cosine of the angle between
the two, each normalised first, so within about 0.081 degrees. It is the part sheet's bound for the same check
(``benchhand_kernel.drawing.resolve``)."""
ANSWER_FILE = "faces.txt"
"""The file in the scratch folder where gmsh writes what each witness's query found."""
MAX_ANSWER_BYTES = 16 * 1024**2
"""The largest answer read: a few lines a witness."""

type Vec = tuple[float, float, float]


@dataclass(frozen=True)
class Patch:
    """One witness of a feature: a point on the face, and the face's outward normal there."""

    point: Vec
    normal: Vec


@dataclass(frozen=True)
class Found:
    """What the face query found for one witness: the faces within the tolerance of it and, when there is any, the
    outward normal at the witness of the nearest."""

    faces: frozenset[int]
    normal: Vec | None


class FeaturesError(InputError):
    """The ``features.json`` can't be read or breaks its contract: the message says why."""


class AnswerError(ValueError):
    """What gmsh wrote for the face query isn't the answer the query asks for: the message says why."""


def read_features(path: str) -> dict[str, tuple[Patch, ...]]:
    """The witness points and normals of each feature of the one part ``path`` holds. Raises
    :class:`InputError`."""
    document = _decoded(read_regular(path, MAX_FEATURES_BYTES, "the features file"))
    found = violations(FEATURES_SCHEMA, document)
    if found:
        first = found[0]
        raise FeaturesError(
            f"the features file breaks FeaturesDocument at {first.pointer or '/'}: {first.message}"
        )
    parts = document["parts"]
    if len(parts) != 1:
        raise FeaturesError(
            f"the features file holds {len(parts)} parts, and a mesh request takes one part's"
        )
    [part] = parts.values()
    return {
        name: tuple(
            Patch(
                _vector(name, "a witness point", patch["point_mm"]),
                _vector(name, "a normal", patch["normal"]),
            )
            for patch in feature["locator"]["patches"]
        )
        for name, feature in part["features"].items()
    }


def _vector(name: str, what: str, values: list[float]) -> Vec:
    if not all(math.isfinite(value) for value in values):
        raise FeaturesError(f"the features file gives feature {name} {what} that is not finite")
    x, y, z = (float(value) for value in values)
    return x, y, z


def cosine(first: Vec, second: Vec) -> float:
    """The cosine of the angle between two vectors, or -1 when either has no direction."""
    lengths = math.hypot(*first) * math.hypot(*second)
    if not lengths > 0:
        return -1.0
    return math.fsum(a * b for a, b in zip(first, second, strict=True)) / lengths


def _decoded(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise FeaturesError("the features file is not JSON") from None


def _xyz(point: Vec) -> str:
    return ", ".join(repr(value) for value in point)


def reference(point: Vec) -> Vec:
    """A point ``WITNESS_TOLERANCE_MM`` from ``point``, along the axis of its smallest coordinate, where adding the
    tolerance rounds least."""
    axis = min(range(3), key=lambda i: abs(point[i]))
    x, y, z = (value + WITNESS_TOLERANCE_MM if i == axis else value for i, value in enumerate(point))
    return x, y, z


def query_script(step: str, points: Sequence[Vec]) -> str:
    """The gmsh script that reads the STEP named ``step`` into OpenCASCADE and writes, to ``ANSWER_FILE``, the
    surfaces of each of ``points`` ranked by distance up to its reference point and, when a surface comes first, its
    outward normal at the point. The reference points take tags above every surface's, so a tag of the answer names
    one entity; the points themselves take the tags after them, to find their parameters on that surface."""
    lines = [
        'SetFactory("OpenCASCADE");',
        f'Merge "{step}";',
        "s() = Surface{:};",
        "r = newp;",
        "For k In {0:#s()-1}",
        "  If (s(k) >= r)",
        "    r = s(k) + 1;",
        "  EndIf",
        "EndFor",
        f'Printf("surfaces %.0f", #s()) > "{ANSWER_FILE}";',
    ]
    count = len(points)
    for index, point in enumerate(points):
        lines += [
            f"Point(r + {index}) = {{{_xyz(reference(point))}}};",
            f"Point(r + {count + index}) = {{{_xyz(point)}}};",
            f"c() = Closest {{{_xyz(point)}}} {{ Surface{{s()}}; Point{{r + {index}}}; }};",
            f'Printf("reference {index} %.0f", r + {index}) >> "{ANSWER_FILE}";',
            "o = 1;",
            "For k In {0:#c()-1}",
            "  If (o)",
            f'    Printf("witness {index} %.0f", c(k)) >> "{ANSWER_FILE}";',
            f"    If (c(k) == r + {index})",
            "      o = 0;",
            "    EndIf",
            "  EndIf",
            "EndFor",
            f"If (c(0) != r + {index})",
            f"  uv() = Parametric Point{{r + {count + index}}} In Surface{{c(0)}};",
            "  n() = Normal Surface{c(0)} Parametric{uv(0), uv(1)};",
            f'  Printf("normal {index} %.17g %.17g %.17g", n(0), n(1), n(2)) >> "{ANSWER_FILE}";',
            "EndIf",
        ]
    return "\n".join([*lines, ""])


@dataclass
class _Lines:
    """The lines of an answer, by witness: its reference tag, the tags ranked for it and its normal."""

    references: dict[int, int] = field(default_factory=dict)
    ranked: dict[int, list[int]] = field(default_factory=dict)
    normals: dict[int, Vec] = field(default_factory=dict)


def _normal(line: str, words: list[str]) -> Vec:
    try:
        x, y, z = (float(word) for word in words)
    except ValueError:
        raise AnswerError(f"gmsh's face query wrote {line[:80]!r}") from None
    if not all(math.isfinite(value) for value in (x, y, z)):
        raise AnswerError(f"gmsh's face query wrote {line[:80]!r}")
    return x, y, z


def _answer_lines(text: str) -> _Lines:
    """Each witness's reference tag, the tags ranked for it and its normal, from the lines of the answer."""
    found = _Lines()
    for line in text.splitlines()[1:]:
        words = line.split()
        kind = words[0] if words else ""
        if (kind, len(words)) not in {("reference", 3), ("witness", 3), ("normal", 5)}:
            raise AnswerError(f"gmsh's face query wrote {line[:80]!r}")
        try:
            index = int(words[1])
            tag = int(words[2]) if kind != "normal" else 0
        except ValueError:
            raise AnswerError(f"gmsh's face query wrote {line[:80]!r}") from None
        if kind == "reference":
            found.references[index] = tag
        elif kind == "witness":
            found.ranked.setdefault(index, []).append(tag)
        elif index in found.normals:
            raise AnswerError(f"gmsh's face query gave witness {index} two normals")
        else:
            found.normals[index] = _normal(line, words[2:])
    return found


def faces_of(text: str, count: int) -> list[Found]:
    """The surfaces within ``WITNESS_TOLERANCE_MM`` of each of the ``count`` witnesses, and the normal of the
    nearest, from gmsh's answer to :func:`query_script`. Raises :class:`AnswerError` for an answer that isn't one:
    among others, a normal for a witness on no surface, or none for one on a surface."""
    if not text.startswith("surfaces "):
        raise AnswerError("gmsh's face query wrote no answer")
    lines = _answer_lines(text)
    found = []
    for index in range(count):
        tags, mark = lines.ranked.get(index, []), lines.references.get(index)
        if mark is None or tags.count(mark) != 1 or tags[-1] != mark or len(set(tags)) != len(tags):
            raise AnswerError(
                f"gmsh's face query gave no ranking of witness {index} up to its reference point"
            )
        normal = lines.normals.get(index)
        if (normal is None) != (len(tags) == 1):
            raise AnswerError(
                f"gmsh's face query gave witness {index} a normal that doesn't match its ranking"
            )
        found.append(Found(frozenset(tags[:-1]), normal))
    if set(lines.references) != set(range(count)) or not set(lines.normals) <= set(range(count)):
        raise AnswerError("gmsh's face query answered for another set of witnesses")
    return found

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

The faces are gmsh's surface tags. gmsh gives a STEP's faces the same tags each time it reads the same bytes in the
same way, so the volume run, which reads the same staged copy with the same ``Merge``, marks the faces resolved here
(``meshing``).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

from benchhand_contracts import violations

from benchhand_solver_calculix.inputs import InputError, read_regular

FEATURES_SCHEMA = "https://benchhand.dev/contracts/store/features.schema.json"
MAX_FEATURES_BYTES = 16 * 1024**2
"""The largest ``features.json`` the provider reads: one part holds at most 1,024 features of 4,096 patches."""
WITNESS_TOLERANCE_MM = 1e-6
"""How far a witness may be from the face it names: the kernel's bound (``benchhand_kernel.features``)."""
ANSWER_FILE = "faces.txt"
"""The file in the scratch folder where gmsh writes what each witness's query found."""
MAX_ANSWER_BYTES = 16 * 1024**2
"""The largest answer read: a few lines a witness."""

type Vec = tuple[float, float, float]


class FeaturesError(InputError):
    """The ``features.json`` can't be read or breaks its contract: the message says why."""


class AnswerError(ValueError):
    """What gmsh wrote for the face query isn't the answer the query asks for: the message says why."""


def read_features(path: str) -> dict[str, tuple[Vec, ...]]:
    """The witness points of each feature of the one part ``path`` holds. Raises :class:`InputError`."""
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
        name: tuple(_point(name, patch["point_mm"]) for patch in feature["locator"]["patches"])
        for name, feature in part["features"].items()
    }


def _point(name: str, values: list[float]) -> Vec:
    if not all(math.isfinite(value) for value in values):
        raise FeaturesError(f"the features file gives feature {name} a witness point that is not finite")
    x, y, z = (float(value) for value in values)
    return x, y, z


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
    surfaces of each of ``points`` ranked by distance up to its reference point. The reference points take tags above
    every surface's, so a tag of the answer names one entity."""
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
    for index, point in enumerate(points):
        lines += [
            f"Point(r + {index}) = {{{_xyz(reference(point))}}};",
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
        ]
    return "\n".join([*lines, ""])


def _answer_lines(text: str) -> tuple[dict[int, int], dict[int, list[int]]]:
    """Each witness's reference tag, and the tags ranked for it, from the lines of the answer."""
    references: dict[int, int] = {}
    ranked: dict[int, list[int]] = {}
    for line in text.splitlines()[1:]:
        words = line.split()
        if len(words) != 3 or words[0] not in {"reference", "witness"}:
            raise AnswerError(f"gmsh's face query wrote {line[:80]!r}")
        try:
            index, tag = int(words[1]), int(words[2])
        except ValueError:
            raise AnswerError(f"gmsh's face query wrote {line[:80]!r}") from None
        if words[0] == "reference":
            references[index] = tag
        else:
            ranked.setdefault(index, []).append(tag)
    return references, ranked


def faces_of(text: str, count: int) -> list[frozenset[int]]:
    """The surfaces within ``WITNESS_TOLERANCE_MM`` of each of the ``count`` witnesses, from gmsh's answer to
    :func:`query_script`. Raises :class:`AnswerError` for an answer that isn't one."""
    if not text.startswith("surfaces "):
        raise AnswerError("gmsh's face query wrote no answer")
    references, ranked = _answer_lines(text)
    found = []
    for index in range(count):
        tags, mark = ranked.get(index, []), references.get(index)
        if mark is None or tags.count(mark) != 1 or tags[-1] != mark or len(set(tags)) != len(tags):
            raise AnswerError(
                f"gmsh's face query gave no ranking of witness {index} up to its reference point"
            )
        found.append(frozenset(tags[:-1]))
    if set(references) != set(range(count)):
        raise AnswerError("gmsh's face query answered for another set of witnesses")
    return found

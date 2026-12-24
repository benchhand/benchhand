# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in gmsh 4.15.0 for ``test_mesh.py``: what it "meshes" is the test's own, and what it "reads" of a STEP is
a box (design-v8.7 §6 Static analysis; M3.15).

``conftest.gmsh_stand_in`` writes an executable that calls :func:`main` with the test's settings. The stand-in's
model of any STEP is the box ``[0, L] x [-5, 5] x [-5, 5]``, with ``L`` the number after ``beam length`` in the STEP's
bytes and 100 without one, the fea-beam's. Its surfaces are 1 at x = 0, 2 at x = L, 3 and 4 at y = -5 and 5, 5 and 6
at z = -5 and 5. It answers:

- ``--version`` with 4.15.0;
- the face query (``-parse_and_exit`` on a script): for each ``Closest`` the script asks, the surfaces in order of
  their distance from the point, up to the reference point the script places ``faces.WITNESS_TOLERANCE_MM`` from it,
  and the outward normal of the first when it is a surface, as the face query's ``Printf`` lines write them;
- a surface run (``-2``) with ``surface``, a mesh of length ``L``;
- any other run with ``volume``, a mesh of length ``L``.

The STEP is the one the run reads: the file a script's ``Merge`` names beside the script, or the first argument.
Each run's arguments are added to ``log``, one JSON line each. With ``replace`` set to two paths, the first run ends
by moving the first onto the second, as a save of the caller's STEP between two runs does. With ``refuse`` set, a
run writes an ``Error`` line and exits 1.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

TOLERANCE_MM = 1e-6
HALF = 5.0


def _length(step: Path) -> float:
    found = re.search(rb"beam length (\d+(?:\.\d+)?)", step.read_bytes())
    return float(found.group(1)) if found else 100.0


def _step(argv: list[str]) -> Path:
    first = Path(argv[0])
    if first.suffix != ".geo":
        return first
    merged = re.search(r'Merge "([^"]+)"', first.read_text(encoding="utf-8"))
    assert merged is not None
    return first.parent / merged.group(1)


def _distance(point: list[float], tag: int, length: float) -> float:
    """The distance from ``point`` to surface ``tag`` of the box."""
    low, high = (0.0, -HALF, -HALF), (length, HALF, HALF)
    axis, side = (tag - 1) // 2, (tag - 1) % 2
    plane = (low, high)[side][axis]
    gaps = [
        abs(value - plane) if i == axis else max(low[i] - value, value - high[i], 0.0)
        for i, value in enumerate(point)
    ]
    return math.sqrt(sum(gap * gap for gap in gaps))


def _normal(tag: int) -> str:
    """The outward normal of surface ``tag`` of the box, as the face query's ``Printf`` writes it."""
    axis, side = (tag - 1) // 2, (tag - 1) % 2
    return " ".join(str((1 if side else -1) if i == axis else 0) for i in range(3))


def _answer(script: Path, length: float) -> None:
    asked = re.findall(r"Closest \{([^}]*)\}", script.read_text(encoding="utf-8"))
    lines = ["surfaces 6"]
    for index, text in enumerate(asked):
        point = [float(word) for word in text.split(",")]
        reference = 1000 + index
        ranked = sorted(
            [(TOLERANCE_MM, 0, reference)] + [(_distance(point, tag, length), 2, tag) for tag in range(1, 7)]
        )
        lines.append(f"reference {index} {reference}")
        for _, _, tag in ranked:
            lines.append(f"witness {index} {tag}")
            if tag == reference:
                break
        if ranked[0][2] != reference:
            lines.append(f"normal {index} {_normal(ranked[0][2])}")
    (script.parent / "faces.txt").write_text("\n".join([*lines, ""]), encoding="ascii")


def _write_mesh(argv: list[str], meshes: dict[str, str], length: float) -> None:
    body = meshes["surface" if "-2" in argv else "volume"].replace("{L}", repr(length))
    Path(argv[argv.index("-o") + 1]).write_text(body, encoding="ascii")


def main(settings: dict[str, Any]) -> int:
    argv = sys.argv[1:]
    if "--version" in argv:
        sys.stdout.write("4.15.0\n")
        return 0
    with Path(settings["log"]).open("a", encoding="utf-8") as log:
        log.write(json.dumps(argv) + "\n")
    if settings.get("refuse"):
        sys.stdout.write("Error   : Could not read file 'part.step'\n")
        return 1
    length = _length(_step(argv))
    if "-parse_and_exit" in argv:
        _answer(Path(argv[0]), length)
    else:
        _write_mesh(argv, settings["meshes"], length)
    replace = settings.get("replace")
    if replace and os.path.exists(replace[0]):
        os.replace(replace[0], replace[1])
    return 0

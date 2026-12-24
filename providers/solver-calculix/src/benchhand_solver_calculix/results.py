# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ccx wrote for one ``solver/solve`` deck, read back (design-v8.7 §6 Static analysis; M3.16).

Two files, each read once within ``MAX_RESULT_BYTES``:

- ``job.frd``, the ASCII result file: the ``DISP`` block (three displacements per node, in mm) and the ``STRESS`` block
  (six stress components per node, in MPa, which ccx extrapolates from the integration points and averages over the
  elements at the node). A data line is `` -1``, the node in 10 columns and each value in 12; the other blocks and
  the mesh's own sections are skipped. A block given twice, a line that breaks the columns, or a node of the deck
  missing from a block is a :class:`ResultError`.
- ``job.dat``, the printed totals: for each set the deck asks for, the line ``total force (fx,fy,fz) for set NAME``
  and the three totals on the next line with a value. A set printed twice or not at all is a :class:`ResultError`.

The von Mises stress at a node is the square root of half the sum of the squared differences of the normal stresses
plus three times the sum of the squared shear stresses.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

MAX_RESULT_BYTES = 1024**3
"""The most of a result file that is read: a ``.frd`` of the finest mesh of a part is a few hundred bytes a node."""
NODE_COLUMNS = (3, 13)
VALUE_WIDTH = 12
TOTALS = re.compile(r"total force \(fx,fy,fz\) for set (\S+) and time")

Vec = tuple[float, float, float]


class ResultError(ValueError):
    """ccx's results can't be read, or lack what the deck asked for: the message says why."""


@dataclass(frozen=True)
class Fields:
    """The displacement and the stress at each node."""

    displacement: dict[int, tuple[float, ...]]
    stress: dict[int, tuple[float, ...]]


def _values(line: str, width: int) -> tuple[int, tuple[float, ...]]:
    start, end = NODE_COLUMNS
    if len(line.rstrip()) != end + width * VALUE_WIDTH:
        raise ResultError("ccx's .frd file has a data line that breaks its columns")
    try:
        node = int(line[start:end])
        values = tuple(float(line[end + i * VALUE_WIDTH : end + (i + 1) * VALUE_WIDTH]) for i in range(width))
    except ValueError:
        raise ResultError("ccx's .frd file has a data line that breaks its columns") from None
    return node, values


WIDTHS = {"DISP": 3, "STRESS": 6}


def _opened(line: str, blocks: dict[str, dict[int, tuple[float, ...]]]) -> str | None:
    """The name of the block the `` -4`` line ``line`` opens, when it is one ``WIDTHS`` reads, added to ``blocks``."""
    words = line[3:].split()
    name = words[0] if words else ""
    if name in blocks:
        raise ResultError(f"ccx's .frd file gives the {name} block twice")
    if name not in WIDTHS:
        return None
    blocks[name] = {}
    return name


def _blocks(text: str) -> dict[str, dict[int, tuple[float, ...]]]:
    blocks: dict[str, dict[int, tuple[float, ...]]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith(" -4"):
            current = _opened(line, blocks)
        elif line.startswith(" -3"):
            current = None
        elif current is not None and line.startswith(" -1"):
            node, values = _values(line, WIDTHS[current])
            blocks[current][node] = values
    return blocks


def fields(body: bytes, nodes: Iterable[int]) -> Fields:
    """The displacement and the stress of each of ``nodes`` in the ``.frd`` file's bytes. Raises
    :class:`ResultError`."""
    try:
        blocks = _blocks(body.decode("ascii"))
    except UnicodeDecodeError:
        raise ResultError("ccx's .frd file is not an ASCII file") from None
    for name in WIDTHS:
        if name not in blocks:
            raise ResultError(f"ccx's .frd file has no {name} block")
        missing = next((node for node in nodes if node not in blocks[name]), None)
        if missing is not None:
            raise ResultError(f"ccx's .frd file gives no {name} for node {missing}")
    return Fields(blocks["DISP"], blocks["STRESS"])


def totals(body: bytes, sets: Iterable[str]) -> dict[str, Vec]:
    """The total force ccx printed for each of ``sets``, by name, in the ``.dat`` file's bytes. Raises
    :class:`ResultError`."""
    wanted = set(sets)
    found: dict[str, Vec] = {}
    lines = iter(body.decode("ascii", "replace").splitlines())
    for line in lines:
        matched = TOTALS.search(line)
        if matched is None or matched.group(1) not in wanted:
            continue
        name = matched.group(1)
        if name in found:
            raise ResultError(f"ccx's .dat file prints the total of set {name} twice")
        found[name] = _total(lines, name)
    missing = sorted(wanted - found.keys())
    if missing:
        raise ResultError(f"ccx's .dat file prints no total of set {missing[0]}")
    return found


def _total(lines: Iterable[str], name: str) -> Vec:
    line = next((line for line in lines if line.strip()), "")
    try:
        x, y, z = (float(word) for word in line.split())
    except ValueError:
        raise ResultError(f"ccx's .dat file prints a total of set {name} that isn't three numbers") from None
    return x, y, z


def von_mises(stress: tuple[float, ...]) -> float:
    """The von Mises stress of the six components ``xx, yy, zz, xy, yz, zx``."""
    xx, yy, zz, xy, yz, zx = stress
    normal = (xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2
    return math.sqrt(normal / 2 + 3 * (xy**2 + yz**2 + zx**2))


def magnitude(vector: Iterable[float]) -> float:
    return math.sqrt(math.fsum(value * value for value in vector))

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ccx wrote for one ``solver/solve`` deck, read back and tied to that deck (design-v8.7 §6 Static analysis;
M3.16).

Two files, each read line by line, never whole, within a cap that grows with the deck's nodes and elements, and each
line within ``MAX_LINE``:

- ``job.frd``, the ASCII result file. Its header must name the deck's one material, whose name carries the deck's
  mark (``deck.Names``). Its node block (``2C``) must hold each node of the deck once, with the deck's coordinates to
  the six digits it prints, and its element block (``3C``) each element once, of the deck's type and with its nodes
  in ccx's order. Then the result blocks: each a ``1PSTEP`` record of its block number, increment and step, a
  ``100CL`` record of its time, node count and step, a ``-4`` record of its name and component count, that many
  ``-5`` records, and one ``-1`` row per node, closed by ``-3``. Every block must be of one and the same increment,
  of the deck's one step, at its end (time 1), and each given once, so a block of a later increment or another step,
  even one the provider doesn't use, refuses the file. The ``DISP`` block (three displacements per node, in mm),
  the ``FORC`` block (the three components of the force ccx gives at each node, in N: the reaction at a held node,
  the load at a loaded one and nearly nothing elsewhere) and the ``STRESS`` block (six stress components per node,
  in MPa, which ccx extrapolates from the integration points and averages over the elements at the node) must hold
  one finite row for each node of the deck and no other.
  Another block, such as ``ERROR``, must hold the rows its ``100CL`` record counts, each of a node of the deck once,
  with as many finite values in each row, no more than its ``-5`` records declare. The file must end with its
  ``9999`` record. A row is `` -1``, the node in 10 columns and each value in 12.
- ``job.dat``, the printed totals: one ``S T E P`` header, of step 1, and one ``INCREMENT`` header, that of the
  ``.frd`` blocks, then, for each set the deck asks for and no other, once, the line ``total force (fx,fy,fz) for
  set NAME and time T``, at the ``.frd`` blocks' time, and the three totals on the next line with a value. The sets'
  names carry the deck's mark too.

Anything else is a :class:`ResultError`: a file cut short, a block of another step, increment or time, a node or an
element twice, one the deck lacks, a value that isn't a finite number, or a mark of another deck, such as results of
the same mesh solved with another material.

The von Mises stress at a node is the square root of half the sum of the squared differences of the normal stresses
plus three times the sum of the squared shear stresses.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import BinaryIO

MAX_RESULT_BYTES = 1024**3
"""The most of a result file that is read, whatever the deck: a ``.frd`` of the finest mesh of a part is a few
hundred bytes a node."""
FIXED_BYTES = 64 * 1024
BYTES_PER_RECORD = 512
"""A result file's cap: ``FIXED_BYTES`` and ``BYTES_PER_RECORD`` for each node and element of the deck (a ``.frd``),
or for each set it totals (a ``.dat``). A node takes about 210 bytes of a ``.frd`` and an element about 135."""
MAX_LINE = 256
"""The longest line of a result file: a ``.frd`` row of six stresses is 85 characters."""
NODE_COLUMNS = (3, 13)
VALUE_WIDTH = 12
COORDINATE_SHARE = 1e-5
"""How far a node's coordinate in the ``.frd`` file may lie from the deck's: ccx prints six significant digits, so
within half a unit of the sixth."""
WIDTHS = {"DISP": 3, "STRESS": 6, "FORC": 3}
COMPONENTS = {"DISP": 4, "STRESS": 6, "FORC": 4}
"""The components each block declares: the displacement's three and their magnitude, the six stresses, and the
force's three and their magnitude."""
END_TIME = 1.0
"""The time at the end of the deck's one static step."""
TOTALS = re.compile(r"total force \(fx,fy,fz\) for set (\S+) and time\s+(\S+)")

Vec = tuple[float, float, float]


class ResultError(ValueError):
    """ccx's results can't be read, or aren't those of the deck: the message says why."""


@dataclass(frozen=True)
class Expected:
    """What the ``.frd`` file of a deck must give: its nodes and their coordinates, its elements of the ``.frd``
    type ``kind`` with their nodes in ccx's order, and its material's name."""

    nodes: Mapping[int, Vec]
    elements: Mapping[int, tuple[int, ...]]
    kind: int
    material: str

    @property
    def cap(self) -> int:
        return min(MAX_RESULT_BYTES, FIXED_BYTES + BYTES_PER_RECORD * (len(self.nodes) + len(self.elements)))


@dataclass(frozen=True)
class Increment:
    """When a result was written: its step, its increment and its time."""

    step: int
    increment: int
    time: float


@dataclass(frozen=True)
class Fields:
    """The displacement and the stress at each node, when ccx wrote them, and the force ccx gives at each node."""

    displacement: dict[int, tuple[float, ...]]
    stress: dict[int, tuple[float, ...]]
    at: Increment
    force: dict[int, tuple[float, ...]] = field(default_factory=dict)


class _Lines:
    """The lines of a result file, read one at a time within ``cap`` bytes in all and ``MAX_LINE`` each."""

    def __init__(self, stream: BinaryIO, cap: int, what: str) -> None:
        self._stream, self._left, self.what = stream, cap, what

    def fail(self, why: str) -> ResultError:
        return ResultError(f"{self.what} {why}")

    def next(self) -> str | None:
        raw = self._stream.readline(min(MAX_LINE + 2, self._left + 1))
        if not raw:
            return None
        self._left -= len(raw)
        if self._left < 0:
            raise self.fail("is over its limit for the deck")
        if not raw.endswith(b"\n") and len(raw) > MAX_LINE:
            raise self.fail(f"has a line of more than {MAX_LINE} characters")
        try:
            return raw.decode("ascii").rstrip("\r\n")
        except UnicodeDecodeError:
            raise self.fail("is not an ASCII file") from None

    def must(self, why: str) -> str:
        line = self.next()
        if line is None:
            raise self.fail(f"ends {why}")
        return line

    def __iter__(self) -> Iterator[str]:
        while (line := self.next()) is not None:
            yield line


def _number(text: str, lines: _Lines) -> float:
    try:
        value = float(text)
    except ValueError:
        raise lines.fail("has a data line that breaks its columns") from None
    if not math.isfinite(value):
        raise lines.fail("gives a value that isn't a finite number")
    return value


def _row(line: str, width: int, lines: _Lines) -> tuple[int, tuple[float, ...]]:
    start, end = NODE_COLUMNS
    if not line.startswith(" -1") or len(line.rstrip()) != end + width * VALUE_WIDTH:
        raise lines.fail("has a data line that breaks its columns")
    try:
        node = int(line[start:end])
    except ValueError:
        raise lines.fail("has a data line that breaks its columns") from None
    values = tuple(
        _number(line[end + i * VALUE_WIDTH : end + (i + 1) * VALUE_WIDTH], lines) for i in range(width)
    )
    return node, values


def _ints(words: list[str], lines: _Lines, what: str) -> list[int]:
    try:
        return [int(word) for word in words]
    except ValueError:
        raise lines.fail(f"has a {what} record that breaks its columns") from None


def _closed(lines: _Lines, what: str) -> str:
    """The next line of a block of ``what``."""
    return lines.must(f"inside its {what} block")


class _Frd:
    """The records of one ``.frd`` file, checked against the deck as they are read."""

    def __init__(self, lines: _Lines, expected: Expected) -> None:
        self.lines, self.expected = lines, expected
        self.material: list[str] = []
        self.meshes: set[str] = set()
        self.blocks: dict[str, dict[int, tuple[float, ...]]] = {}
        self.at: dict[str, Increment] = {}
        self.ended = False

    def read(self) -> None:
        first = self.lines.next()
        if first is None or first.rstrip() != "    1C":
            raise self.lines.fail("doesn't begin with its 1C header")
        for line in self.lines:
            if self.ended:
                if line.strip():
                    raise self.lines.fail("goes on after its 9999 record")
                continue
            self._record(line)

    def _record(self, line: str) -> None:
        if line.startswith("    1UMAT"):
            self.material.append(line[14:].strip())
        elif line.startswith("    1U"):
            return
        elif line.startswith("    2C"):
            self._mesh("nodes", line, self._nodes)
        elif line.startswith("    3C"):
            self._mesh("elements", line, self._elements)
        elif line.startswith("    1PSTEP"):
            self._result(line)
        elif line.rstrip() == " 9999":
            self.ended = True
        elif line.strip():
            raise self.lines.fail(f"has a record it can't read: {line[:40]!r}")

    def _mesh(self, what: str, line: str, reader: Callable[[], None]) -> None:
        if what in self.meshes:
            raise self.lines.fail(f"gives its {what} twice")
        self.meshes.add(what)
        count = _ints(line.split()[1:2], self.lines, what)
        wanted = len(self.expected.nodes if what == "nodes" else self.expected.elements)
        if count != [wanted]:
            raise self.lines.fail(f"doesn't give the deck's {wanted} {what}")
        reader()

    def _nodes(self) -> None:
        seen: set[int] = set()
        while (line := _closed(self.lines, "node")).rstrip() != " -3":
            node, point = _row(line, 3, self.lines)
            wanted = self.expected.nodes.get(node)
            if wanted is None or node in seen:
                raise self.lines.fail(f"gives node {node}, which the deck lacks or it gave before")
            seen.add(node)
            if any(abs(point[i] - wanted[i]) > COORDINATE_SHARE * abs(wanted[i]) for i in range(3)):
                raise self.lines.fail(f"gives node {node} at another place than the deck's mesh does")
        if len(seen) != len(self.expected.nodes):
            raise self.lines.fail("lacks a node of the deck")

    def _elements(self) -> None:
        seen: set[int] = set()
        while (line := _closed(self.lines, "element")).rstrip() != " -3":
            words = line.split()
            head = _ints(words[1:], self.lines, "element")
            if words[:1] != ["-1"] or len(head) != 4:
                raise self.lines.fail("has an element record that breaks its columns")
            element, kind = head[0], head[1]
            wanted = self.expected.elements.get(element)
            if wanted is None or element in seen or kind != self.expected.kind:
                raise self.lines.fail(
                    f"gives element {element}, which the deck lacks, gave before or is another type"
                )
            seen.add(element)
            if self._element_nodes(element, len(wanted)) != wanted:
                raise self.lines.fail(f"gives element {element} with other nodes than the deck's")
        if len(seen) != len(self.expected.elements):
            raise self.lines.fail("lacks an element of the deck")

    def _element_nodes(self, element: int, count: int) -> tuple[int, ...]:
        """The nodes of ``element`` from its ``-2`` records, ten to a record."""
        nodes: list[int] = []
        while len(nodes) < count:
            words = _closed(self.lines, "element").split()
            if words[:1] != ["-2"]:
                raise self.lines.fail(f"gives element {element} with too few nodes")
            nodes.extend(_ints(words[1:], self.lines, "element"))
        return tuple(nodes)

    def _when(self, line: str) -> tuple[Increment, int]:
        """When the block that ``line``, its ``1PSTEP`` record, opens was written, and its node count."""
        numbers = _ints(line.split()[1:], self.lines, "1PSTEP")
        if len(numbers) != 3:
            raise self.lines.fail("has a 1PSTEP record that breaks its columns")
        _, increment, step = numbers
        words = _closed(self.lines, "result").split()
        if words[:1] != ["100CL"] or len(words) < 6:
            raise self.lines.fail("has a result block without its 100CL record")
        count, numbered = _ints([words[3], words[5]], self.lines, "100CL")
        if numbered != step:
            raise self.lines.fail("has a result block whose 100CL record is of another step")
        return Increment(step, increment, _number(words[2], self.lines)), count

    def _result(self, line: str) -> None:
        at, count = self._when(line)
        words = _closed(self.lines, "result").split()
        if words[:1] != ["-4"] or len(words) < 3:
            raise self.lines.fail("has a result block without its -4 record")
        name, [declared] = words[1], _ints(words[2:3], self.lines, "-4")
        for _ in range(declared):
            if not _closed(self.lines, name).startswith(" -5"):
                raise self.lines.fail(f"has a {name} block without the -5 records it declares")
        if name in self.at:
            raise self.lines.fail(f"gives the {name} block twice")
        self.at[name] = at
        if name not in WIDTHS:
            self._other(name, declared, count)
            return
        if declared != COMPONENTS[name] or count != len(self.expected.nodes):
            raise self.lines.fail(f"has a {name} block of {declared} components and {count} nodes")
        self.blocks[name] = self._rows(name)

    def _other(self, name: str, declared: int, count: int) -> None:
        """Read a block the provider doesn't use, such as ``ERROR``: its ``count`` rows, each of a node of the deck
        once and of one to ``declared`` finite values, as many in each row."""
        seen: set[int] = set()
        widths: set[int] = set()
        while (line := _closed(self.lines, name)).rstrip() != " -3":
            width = (len(line.rstrip()) - NODE_COLUMNS[1]) // VALUE_WIDTH
            node, _ = _row(line, width, self.lines)
            if not 1 <= width <= declared or node not in self.expected.nodes or node in seen:
                raise self.lines.fail(f"has a {name} block whose rows aren't the ones it declares")
            seen.add(node)
            widths.add(width)
        if len(seen) != count or len(widths) > 1:
            raise self.lines.fail(f"has a {name} block whose rows aren't the ones it declares")

    def _rows(self, name: str) -> dict[int, tuple[float, ...]]:
        rows: dict[int, tuple[float, ...]] = {}
        while (line := _closed(self.lines, name)).rstrip() != " -3":
            node, values = _row(line, WIDTHS[name], self.lines)
            if node not in self.expected.nodes or node in rows:
                raise self.lines.fail(
                    f"gives the {name} of node {node}, which the deck lacks or it gave before"
                )
            rows[node] = values
        if len(rows) != len(self.expected.nodes):
            missing = next(node for node in self.expected.nodes if node not in rows)
            raise self.lines.fail(f"gives no {name} for node {missing}")
        return rows

    def fields(self) -> Fields:
        if not self.ended:
            raise self.lines.fail("has no 9999 record: it was cut short")
        if self.material != [self.expected.material]:
            raise self.lines.fail("is not of this deck: its material is not the deck's")
        if self.meshes != {"nodes", "elements"}:
            raise self.lines.fail("lacks the deck's nodes or elements")
        for name in WIDTHS:
            if name not in self.blocks:
                raise self.lines.fail(f"has no {name} block")
        at = self.at["DISP"]
        if any(other != at for other in self.at.values()) or at.step != 1 or abs(at.time - END_TIME) > 1e-9:
            raise self.lines.fail(
                "doesn't give every result block of one increment at the end of the deck's one step"
            )
        return Fields(self.blocks["DISP"], self.blocks["STRESS"], at, self.blocks["FORC"])


def fields(stream: BinaryIO, expected: Expected) -> Fields:
    """The displacement and the stress of each node of the deck ``expected`` describes, from its ``.frd`` file.
    Raises :class:`ResultError`."""
    frd = _Frd(_Lines(stream, expected.cap, "ccx's .frd file"), expected)
    frd.read()
    return frd.fields()


def dat_cap(sets: int) -> int:
    return FIXED_BYTES + BYTES_PER_RECORD * sets


class _Dat:
    def __init__(self, lines: _Lines, wanted: set[str]) -> None:
        self.lines, self.wanted = lines, wanted
        self.steps: list[int] = []
        self.increments: list[int] = []
        self.found: dict[str, Vec] = {}
        self.times: list[float] = []

    def read(self) -> None:
        for line in self.lines:
            text = line.strip()
            if not text:
                continue
            if text.startswith("S T E P"):
                self.steps.extend(_ints(text.split()[-1:], self.lines, "step"))
            elif text.startswith("INCREMENT"):
                self.increments.extend(_ints(text.split()[-1:], self.lines, "increment"))
            else:
                self._total(text)

    def _total(self, text: str) -> None:
        matched = TOTALS.fullmatch(text)
        if matched is None:
            raise self.lines.fail(f"prints a line it can't read: {text[:40]!r}")
        name = matched.group(1)
        if name not in self.wanted:
            raise self.lines.fail(f"prints the total of set {name[:40]}, which the deck doesn't ask for")
        if name in self.found:
            raise self.lines.fail(f"prints the total of set {name} twice")
        if len(self.steps) != 1 or len(self.increments) != 1:
            raise self.lines.fail(f"prints the total of set {name} outside one step's one increment")
        self.times.append(_number(matched.group(2), self.lines))
        line = ""
        while not line.strip():
            line = self.lines.must(f"before the total of set {name}")
        words = line.split()
        if len(words) != 3:
            raise self.lines.fail(f"prints a total of set {name} that isn't three numbers")
        self.found[name] = (
            _number(words[0], self.lines),
            _number(words[1], self.lines),
            _number(words[2], self.lines),
        )


def totals(stream: BinaryIO, sets: Iterable[str], at: Increment) -> dict[str, Vec]:
    """The total force ccx printed for each of ``sets``, by name, from the ``.dat`` file, at the increment ``at``
    of the ``.frd`` file's blocks. Raises :class:`ResultError`."""
    wanted = set(sets)
    dat = _Dat(_Lines(stream, dat_cap(len(wanted)), "ccx's .dat file"), wanted)
    dat.read()
    missing = sorted(wanted - dat.found.keys())
    if missing:
        raise dat.lines.fail(f"prints no total of set {missing[0]}")
    if dat.steps != [at.step] or dat.increments != [at.increment]:
        raise dat.lines.fail("prints its totals for another step or increment than the .frd file's")
    if any(abs(time - at.time) > 1e-6 * max(1.0, abs(at.time)) for time in dat.times):
        raise dat.lines.fail("prints a total at another time than the .frd file's")
    return dat.found


def von_mises(stress: tuple[float, ...]) -> float:
    """The von Mises stress of the six components ``xx, yy, zz, xy, yz, zx``."""
    xx, yy, zz, xy, yz, zx = stress
    normal = (xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2
    return math.sqrt(normal / 2 + 3 * (xy**2 + yz**2 + zx**2))


def magnitude(vector: Iterable[float]) -> float:
    return math.sqrt(math.fsum(value * value for value in vector))

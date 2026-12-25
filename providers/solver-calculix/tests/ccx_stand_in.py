# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in ccx 2.23 for ``test_solve.py``: what it "solves" is the test's own, written as ccx 2.23 writes it
(design-v8.7 §6 Static analysis; M3.16).

``test_solve.ccx_stand_in`` writes an executable that calls :func:`main` with the test's settings. It answers ``-v``
with CalculiX's banner and exit code 201, as ccx does. Asked to solve (``-i job``), it copies ``job.inp`` to the
settings' ``deck``, adds its arguments to ``log`` as one JSON line, and writes ``job.frd`` and ``job.dat`` for the
deck it was given (:func:`results`): the deck's material, nodes and elements, the ``DISP``, ``STRESS`` and ``FORC``
blocks of ``displacement``, ``stress`` and ``force`` by node, each of step 1 and increment 1 at time 1, the ``ERROR``
block, the ``9999`` record, and ``totals`` by set, each under the deck's own set name that is the key or begins with the key and ``_``,
or, when ``totals`` is ``balanced``, what ccx gives for the deck's own loads (:func:`balanced`), but for the
``*CLOAD`` lines in the directions listed in ``drop``, which it leaves out, as a ccx that dropped them would.
Without ``force`` at a node, the force there is zero.
The records' columns are those of a ccx 2.23 run. A block named in ``omit`` isn't written. With ``replay`` set it
writes those two texts instead, and with ``refuse`` set it prints an ``*ERROR`` line and exits 201.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FRD_TYPE = {"C3D4": 3, "C3D10": 6}
DEFAULT_DISPLACEMENT = [0.0, 0.0, -1.0]
DEFAULT_STRESS = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]


@dataclass
class Deck:
    """What a ccx run echoes of its deck: the material, the nodes, the elements and the sets it totals."""

    material: str = ""
    kind: str = ""
    nodes: dict[int, list[float]] = field(default_factory=dict)
    elements: dict[int, list[int]] = field(default_factory=dict)
    printed: list[str] = field(default_factory=list)
    sets: dict[str, list[int]] = field(default_factory=dict)
    held: list[str] = field(default_factory=list)
    loads: dict[int, list[float]] = field(default_factory=dict)


def _option(deck: Deck, section: str, options: dict[str, str]) -> str:
    if section == "*MATERIAL":
        deck.material = options["NAME"].upper()
    elif section == "*ELEMENT":
        deck.kind = options["TYPE"]
    elif section == "*NODE PRINT":
        deck.printed.append(options["NSET"].upper())
    elif section == "*NSET":
        deck.sets[options["NSET"].upper()] = []
        return options["NSET"].upper()
    return ""


def _data(deck: Deck, section: str, named: str, words: list[str], dropped: tuple[int, ...] = ()) -> None:
    if section == "*NODE":
        deck.nodes[int(words[0])] = [float(value) for value in words[1:]]
    elif section == "*ELEMENT":
        deck.elements[int(words[0])] = [int(value) for value in words[1:]]
    elif section == "*NSET":
        deck.sets[named].append(int(words[0]))
    elif section == "*BOUNDARY":
        deck.held.append(words[0].upper())
    elif section == "*CLOAD" and int(words[1]) not in dropped:
        deck.loads.setdefault(int(words[0]), [0.0, 0.0, 0.0])[int(words[1]) - 1] += float(words[2])


def read_deck(text: str, dropped: tuple[int, ...] = ()) -> Deck:
    """What a run of ``text`` echoes, its ``*CLOAD`` lines in the directions ``dropped`` left out."""
    found, section, named = Deck(), "", ""
    for line in text.splitlines():
        words = [word.strip() for word in line.split(",")]
        if line.startswith("**") or not line.strip():
            continue
        if line.startswith("*"):
            section = words[0].upper()
            named = _option(found, section, dict(word.split("=", 1) for word in words[1:] if "=" in word))
        else:
            _data(found, section, named, words, dropped)
    return found


def balanced(deck: Deck) -> dict[str, list[float]]:
    """The totals a ccx run of ``deck`` prints: at a set, the deck's loads at its nodes that aren't held, and at the
    held set the balance of the loads at every node that isn't held."""
    held = _held(deck)

    def free(nodes: list[int]) -> list[float]:
        return [
            sum(deck.loads.get(node, [0.0] * 3)[i] for node in nodes if node not in held) for i in range(3)
        ]

    totals = {name: free(deck.sets[name]) for name in deck.printed if not set(deck.sets[name]) <= held}
    reaction = [-value for value in free(list(deck.loads))]
    return {name: totals.get(name, reaction) for name in deck.printed}


def _held(deck: Deck) -> set[int]:
    return {node for name in deck.held for node in deck.sets.get(name, [int(name)] if name.isdigit() else [])}


def _values(values: list[float]) -> str:
    return "".join(f"{value:12.5E}" for value in values)


def _head(deck: Deck) -> list[str]:
    lines = ["    1C", *(f"    1U{name:<20}" for name in ("USER", "DATE", "TIME", "HOST"))]
    lines += ["    1UPGM               CalculiX", "    1UVERSION           Version 2.23"]
    lines += [f"    1UMAT    1{deck.material:<58}", f"    2C{len(deck.nodes):>30}{1:>38}"]
    lines += [f" -1{node:>10}{_values(point)}" for node, point in deck.nodes.items()]
    lines += [" -3", f"    3C{len(deck.elements):>30}{1:>38}"]
    for element, nodes in deck.elements.items():
        lines.append(f" -1{element:>10}{FRD_TYPE[deck.kind]:>5}{0:>5}{1:>5}")
        for start in range(0, len(nodes), 10):
            lines.append(" -2" + "".join(f"{node:>10}" for node in nodes[start : start + 10]))
    return [*lines, " -3"]


COMPONENTS = {
    "DISP": ["D1", "D2", "D3", "ALL"],
    "STRESS": ["SXX", "SYY", "SZZ", "SXY", "SYZ", "SZX"],
    "FORC": ["F1", "F2", "F3", "ALL"],
    "ERROR": ["STR(%)"],
}


def _block(number: int, name: str, deck: Deck, values: dict[int, list[float]]) -> list[str]:
    lines = [
        f"    1PSTEP{number:>25}{1:>12}{1:>12}",
        f"  100CL{101:>5}{1.0:12.9f}{len(values):>12}{0:>22}{1:>5}{1:>12}",
        f" -4  {name:<8}{len(COMPONENTS[name]):>5}{1:>5}",
        *(f" -5  {component:<8}{1:>5}{2:>5}{i + 1:>5}{0:>5}" for i, component in enumerate(COMPONENTS[name])),
    ]
    lines += [f" -1{node:>10}{_values(row)}" for node, row in values.items()]
    return [*lines, " -3"]


def _filled(deck: Deck, given: dict[str, list[float]], default: list[float]) -> dict[int, list[float]]:
    return {node: list(given.get(str(node), default)) for node in deck.nodes}


def frd(deck: Deck, settings: dict[str, Any]) -> str:
    lines = _head(deck)
    blocks = [
        ("DISP", _filled(deck, settings.get("displacement", {}), DEFAULT_DISPLACEMENT)),
        ("STRESS", _filled(deck, settings.get("stress", {}), DEFAULT_STRESS)),
        ("FORC", _filled(deck, settings.get("force", {}), [0.0, 0.0, 0.0])),
        ("ERROR", {node: [0.0] for node in deck.nodes}),
    ]
    for number, (name, values) in enumerate(blocks, start=1):
        if name not in settings.get("omit", ()):
            lines += _block(number, name, deck, values)
    return "\n".join([*lines, " 9999", ""])


def _set_name(deck: Deck, key: str) -> str:
    return next((name for name in deck.printed if name == key or name.startswith(f"{key}_")), key)


def dat(deck: Deck, totals: dict[str, list[float]]) -> str:
    lines = [
        "",
        "                        S T E P       1",
        "",
        "",
        "                                INCREMENT     1",
        "",
    ]
    for key, (x, y, z) in totals.items():
        lines += [
            "",
            f" total force (fx,fy,fz) for set {_set_name(deck, key)} and time  0.1000000E+01",
            "",
            f"      {x:14.6E}{y:14.6E}{z:14.6E}",
        ]
    return "\n".join([*lines, ""])


def results(text: str, settings: dict[str, Any]) -> tuple[str, str]:
    """The ``.frd`` and ``.dat`` texts the stand-in writes for the deck ``text`` with ``settings``."""
    deck = read_deck(text, tuple(settings.get("drop", ())))
    given = settings["totals"]
    return frd(deck, settings), dat(deck, balanced(deck) if given == "balanced" else given)


def main(settings: dict[str, Any]) -> int:
    argv = sys.argv[1:]
    if argv == ["-v"]:
        sys.stdout.write("\nThis is Version 2.23\n\n")
        return 201
    with Path(settings["log"]).open("a", encoding="utf-8") as log:
        log.write(json.dumps(argv) + "\n")
    shutil.copyfile("job.inp", settings["deck"])
    if settings.get("refuse"):
        sys.stdout.write(
            " *ERROR in calinput: at least one fatal\n        error message while reading the input deck\n"
        )
        return 201
    if "replay" in settings:
        frd_text, dat_text = settings["replay"]
    else:
        frd_text, dat_text = results(Path("job.inp").read_text(encoding="ascii"), settings)
    Path("job.frd").write_text(frd_text, encoding="ascii")
    Path("job.dat").write_text(dat_text, encoding="ascii")
    return 0

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in ccx 2.23 for ``test_solve.py``: what it "solves" is the test's own (design-v8.7 §6 Static analysis;
M3.16).

``test_solve.ccx_stand_in`` writes an executable that calls :func:`main` with the test's settings. It answers ``-v``
with CalculiX's banner and exit code 201, as ccx does. Asked to solve (``-i job``), it copies ``job.inp`` to the
settings' ``deck``, adds its arguments to ``log`` as one JSON line, and writes ``job.frd`` and ``job.dat`` from the
settings: ``displacement`` and ``stress`` by node, written in ccx's columns, and ``totals`` by set name, as ccx
prints them. A block named in ``omit`` isn't written. With ``refuse`` set it prints an ``*ERROR`` line and exits 201.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any


def _block(name: str, values: dict[str, list[float]]) -> list[str]:
    lines = [
        "    1PSTEP                         1           1           1",
        f" -4  {name:<8}    {len(next(iter(values.values())))}    1",
    ]
    for node in sorted(values, key=int):
        lines.append(f" -1{int(node):10d}" + "".join(f"{value:12.5E}" for value in values[node]))
    return [*lines, " -3"]


def _frd(settings: dict[str, Any]) -> str:
    lines = ["    1C", "    2C                             1                                     1", " -3"]
    for name, key in (("DISP", "displacement"), ("STRESS", "stress")):
        if name not in settings.get("omit", ()):
            lines += _block(name, settings[key])
    return "\n".join([*lines, " 9999", ""])


def _dat(totals: dict[str, list[float]]) -> str:
    lines = ["", "                        S T E P       1", ""]
    for name, (x, y, z) in totals.items():
        lines += [
            f" total force (fx,fy,fz) for set {name} and time  0.1000000E+01",
            "",
            f"  {x:14.6E} {y:14.6E} {z:14.6E}",
            "",
        ]
    return "\n".join(lines)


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
    Path("job.frd").write_text(_frd(settings), encoding="ascii")
    Path("job.dat").write_text(_dat(settings["totals"]), encoding="ascii")
    return 0

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "build123d==0.13.0",
#   "benchhand-sdk==0.0.0",
# ]
# ///
"""A synthetic released part, run standalone (spec 016, FR-050, SC-009): a plate with a row of through holes.

    uv run model.py [parameters.json [part.step]]

It needs build123d and the exact benchhand-sdk its header pins, and nothing a runner supplies: no benchhand package,
no environment variable, no font. ``parameters.json`` beside it holds each design parameter as spec 005 states it, its
value, its range and whether it must be whole. A value outside its range, or not whole when it must be, stops the run
with a message that names the parameter, before any geometry is made.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from benchhand_sdk import safe_cut
from build123d import Align, Box, Cylinder, Pos, export_step

KERNEL = "build123d"
HERE = Path(__file__).resolve().parent


def load_parameters(path: Path) -> dict[str, float]:
    """The values of the parameters file, each checked against its own range."""
    specs: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    values: dict[str, float] = {}
    for name, spec in specs.items():
        value = spec["value"]
        if not spec["min"] <= value <= spec["max"]:
            raise SystemExit(f"parameter {name} is {value}, outside its range {spec['min']} to {spec['max']}")
        if spec.get("integer") and value != int(value):
            raise SystemExit(f"parameter {name} is {value}, but it must be a whole number")
        values[name] = value
    return values


def build(params: dict[str, float]) -> Any:
    """A ``length_mm`` by ``width_mm`` by ``thickness_mm`` plate with ``holes`` through holes of
    ``hole_diameter_mm`` in a row along its length."""
    length, width, thickness = params["length_mm"], params["width_mm"], params["thickness_mm"]
    plate = Box(length, width, thickness, align=(Align.MIN, Align.MIN, Align.MIN))
    count = int(params["holes"])
    pitch = length / count
    drills = [
        Pos(pitch * (index + 0.5), width / 2, -1)
        * Cylinder(
            params["hole_diameter_mm"] / 2, thickness + 2, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        for index in range(count)
    ]
    return safe_cut(plate, *drills)


def main(argv: list[str]) -> int:
    parameters = Path(argv[1]) if len(argv) > 1 else HERE / "parameters.json"
    out = Path(argv[2]) if len(argv) > 2 else HERE / "part.step"
    part = build(load_parameters(parameters))
    export_step(part, str(out))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

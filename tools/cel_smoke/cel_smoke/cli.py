# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m cel_smoke <dir>``: run the CEL rules smoke in a fresh folder and print what it found.

The compile tool is the one ``BENCHHAND_CELCHECK`` selects; ``task cel-smoke -- <dir>`` builds it first."""

from __future__ import annotations

import argparse
from pathlib import Path

from .run import Report, run

REAL_RECORD = Path("/Users/sjors/personal/dev/benchhand-test-project/hw")
EXAMPLE_RECORD = Path(__file__).resolve().parents[3] / "reference" / "examples" / "lamp-arm" / "hw"


def render(report: Report) -> str:
    lines = list(report.lines)
    lines += [f"time: {name}: {ms:.1f} ms" for name, ms in report.timings.items()]
    lines += [
        f"measure: {found.name}: {found.value} ({found.where}), bound {found.bound}"
        for found in report.measures
    ]
    lines += [f"PROBLEM: {problem}" for problem in report.problems]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cel_smoke", description=__doc__)
    parser.add_argument("folder", type=Path, help="a fresh folder, such as one from mktemp -d")
    parser.add_argument("--record", type=Path, default=REAL_RECORD, help="the prototype record's hw/ to copy")
    parser.add_argument(
        "--example", type=Path, default=EXAMPLE_RECORD, help="a record that migrates and reads"
    )
    arguments = parser.parse_args(argv)
    report = run(arguments.folder.resolve(), arguments.record.resolve(), arguments.example.resolve())
    print(render(report))
    return 0 if not report.problems else 1

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`python -m cel_spec <celcheck binary>`: run the gate and exit 1 on any problem."""

from __future__ import annotations

import sys
from pathlib import Path

from .gate import run

SHOWN = 25


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: python -m cel_spec <path of the built benchhand-celcheck>", file=sys.stderr)
        return 2
    summary, problems = run(Path(arguments[0]))
    print("\n".join(summary))
    for problem in problems[:SHOWN]:
        print(f"FAIL {problem}", file=sys.stderr)
    if len(problems) > SHOWN:
        print(f"FAIL ... and {len(problems) - SHOWN} more", file=sys.stderr)
    return 1 if problems else 0

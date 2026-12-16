# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""python -m drawing_layer OUT [--decisions FILE] [--version V] [--draft-date YYYY-MM-DD]

Renders the study bracket into the new folder OUT and prints the sha256 of each file. With no decisions the sheet
is a DRAFT. fixtures/bracket/issue-decisions.yaml approves the issue of v1, but the record names no legal owner, so
that APPROVED sheet is refused. A refusal prints its findings and exits 1.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from drawing_layer.compose import Inputs
from drawing_layer.findings import DrawingRefused
from drawing_layer.render import fixture_basis, load_decisions, load_record, render


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drawing_layer")
    parser.add_argument("out", type=Path)
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--version", default="v1")
    parser.add_argument("--draft-date", default="2026-12-16")
    args = parser.parse_args(argv)
    inputs = Inputs(
        load_record(), load_decisions(args.decisions), args.version, fixture_basis(), args.draft_date
    )
    try:
        files = render(args.out, inputs)
    except DrawingRefused as refused:
        for finding in refused.findings:
            print(f"REFUSED {finding.code}: {finding.message}", file=sys.stderr)
        return 1
    for path, digest in files.items():
        print(f"{digest}  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

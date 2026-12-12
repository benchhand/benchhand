# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m chain_run --record-copy <folder>``: run the chain on a copy of a project record and check it."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from .run import OVERHEAD_GOAL_MS, Report, run


def render(report: Report, out: Path) -> str:
    lines = [
        f"record copy: {report.record_files} files, tree sha256 {report.record_digest}",
        f"unchanged after the read tool: {report.unchanged_after_read}; after the write tool too: "
        f"{report.unchanged_after_write}",
        f"envelopes: {report.envelope_count}; audit lines: {report.audit_lines}; written under {out}",
    ]
    lines += [
        f"overhead {item.tool}, {item.argument_bytes}-byte arguments, {item.calls} calls: "
        f"median {item.median_ms:.2f} ms, p95 {item.p95_ms:.2f} ms (goal under {OVERHEAD_GOAL_MS} ms, an estimate)"
        for item in report.overheads
    ]
    lines += [f"PROBLEM: {problem}" for problem in report.problems]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chain_run", description=__doc__)
    parser.add_argument(
        "--record-copy", type=Path, required=True, help="a copy of a project folder with an hw/ record"
    )
    parser.add_argument(
        "--out", type=Path, help="where the envelopes and audit lines go (default: a new temp folder)"
    )
    arguments = parser.parse_args(argv)
    out = arguments.out or Path(tempfile.mkdtemp(prefix="chain-run-"))
    report = run(arguments.record_copy, out)
    print(render(report, out))
    unchanged = report.unchanged_after_read and report.unchanged_after_write
    return 0 if unchanged and not report.problems else 1

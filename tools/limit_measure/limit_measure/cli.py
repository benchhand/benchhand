# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m limit_measure --record-copy <folder>``: print the limit measurements."""

from __future__ import annotations

import argparse
from pathlib import Path

from .measure import (
    chain_arguments,
    flow_bounds,
    journal_holds,
    recheck_set,
    scan_record,
    shipped_flows,
    summary,
)
from .registry import fixed_table, registry_table

RECORD_FOLDERS = ("design", "hw")
"""The record folders a copy may hold: `design/` is the record, `hw/` the legacy one."""


def render(record_copy: Path) -> str:
    scan = scan_record(record_copy, RECORD_FOLDERS)
    recheck = recheck_set(record_copy)
    holds = journal_holds()
    recheck_line = (
        f"- recheck's file set (`design/` in HEAD's tree): {recheck.note}"
        if recheck.note
        else f"- recheck's file set (`design/` in HEAD's tree): {recheck.files:,} files, {recheck.total_bytes:,} bytes, "
        f"largest {recheck.largest_file_bytes:,}; `RecheckGit.capture_committed` took {recheck.capture_ms:.1f} ms"
    )
    lines = [
        "## Registry entries",
        registry_table(),
        "",
        "## Fixed constants",
        fixed_table(),
        "",
        f"## Record copy ({record_copy.name}), read from {' and '.join(f'{name}/' for name in RECORD_FOLDERS)}",
        f"- files: {scan.files:,}; total bytes: {scan.total_bytes:,}; largest file: {scan.largest_file_bytes:,}",
        f"- YAML composition (no duplicate-key check): {scan.yaml_files:,} files, of which refused: {scan.unparsed_yaml_files:,}",
        f"- deepest YAML nesting: {scan.max_yaml_depth}; most aliases in one file: {scan.max_aliases}",
        f"- longest line: {scan.max_line_chars:,}; most CSV data rows in one file: {scan.max_csv_rows:,} "
        f"(production refuses past 100,000); CSV files the reader refused: {scan.refused_csv_files:,}",
        f"- most entries in one folder: {scan.max_folder_entries:,}",
        recheck_line,
        "",
        "## Bounds met on synthetic input",
        *(f"- {name}: {text}" for name, text in {**flow_bounds(), **chain_arguments()}.items()),
        "",
        "## Shipped flows",
        *(f"- {name}: {text}" for name, text in shipped_flows().items()),
        "",
        "## Job start, the instrumented `_Hold` interval (handler install to removal)",
        f"- {summary(holds.holds_ms)}",
        f"- holds that began inside the transaction: {sum(holds.began_in_transaction)} of {len(holds.holds_ms)}; "
        f"ended after the commit: {sum(holds.ended_outside_transaction)}; rows read back committed: {holds.committed_rows}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="limit_measure", description=__doc__)
    parser.add_argument(
        "--record-copy",
        type=Path,
        required=True,
        help="a copy of a project folder with a design/ or hw/ record",
    )
    arguments = parser.parse_args(argv)
    if not any((arguments.record_copy / name).is_dir() for name in RECORD_FOLDERS):
        raise SystemExit("the record copy has no design/ or hw/ folder")
    print(render(arguments.record_copy))
    return 0

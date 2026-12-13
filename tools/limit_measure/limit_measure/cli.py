# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m limit_measure --record-copy <folder>``: print the limit measurements."""

from __future__ import annotations

import argparse
from pathlib import Path

from .measure import chain_arguments, flow_bounds, journal_start_ms, scan_record, summary
from .registry import fixed_table, registry_table


def render(record_copy: Path) -> str:
    scan = scan_record(record_copy)
    lines = [
        "## Registry entries",
        registry_table(),
        "",
        "## Fixed constants",
        fixed_table(),
        "",
        f"## Record copy ({record_copy.name})",
        f"- files: {scan.files:,}; total bytes: {scan.total_bytes:,}; largest file: {scan.largest_file_bytes:,}",
        f"- YAML files: {scan.yaml_files:,}, of which don't parse: {scan.unparsed_yaml_files:,}",
        f"- deepest YAML nesting: {scan.max_yaml_depth}; most aliases in one file: {scan.max_aliases}",
        f"- longest line: {scan.max_line_chars:,}; most CSV lines: {scan.max_csv_lines:,}",
        f"- most entries in one folder: {scan.max_folder_entries:,}",
        "",
        "## Bounds met at their limit",
        *(f"- {name}: {ms:.2f} ms" for name, ms in {**flow_bounds(), **chain_arguments()}.items()),
        "",
        "## Job start, the journal writer's hold",
        f"- {summary(journal_start_ms())}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="limit_measure", description=__doc__)
    parser.add_argument(
        "--record-copy", type=Path, required=True, help="a copy of a project folder with an hw/ record"
    )
    arguments = parser.parse_args(argv)
    if not (arguments.record_copy / "hw").is_dir():
        raise SystemExit("the record copy has no hw/ folder")
    print(render(arguments.record_copy))
    return 0

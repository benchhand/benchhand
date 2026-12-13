# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limit measurement (tools/limit_measure, bead bhn-3muc.1): the registry's entries and the fixed constants it
prints, the scan of a record copy, and the page that records the values (docs/phases/limits-remeasure.md)."""

from __future__ import annotations

from pathlib import Path

import limit_measure.cli as cli
import pytest
from limit_measure.measure import journal_start_ms, scan_record, summary
from limit_measure.registry import FIXED, fixed_table, registry_table

PAGE = Path(__file__).resolve().parents[1] / "docs" / "phases" / "limits-remeasure.md"


def test_the_registry_table_names_each_entry_with_its_default_minimum_and_ceiling() -> None:
    rows = registry_table().splitlines()

    assert len(rows) - 2 == 18
    assert "| jobs.writer_hold_ms | 004 | 2,000 | 1 | 32,000 | milliseconds |" in rows
    assert "| flow.max_issues | 001 | 100 | 1 | 1,600 | entries |" in rows
    assert "| flow.excerpt_max_chars | 001 | 200 | 1 | 3,200 | chars |" in rows
    assert "| chain.max_arguments_bytes | 011 | 1,048,576 | 1 | 16,777,216 | bytes |" in rows
    assert "| providers.long_hook_timeout_s | 010 | 3,600 | 1 | 57,600 | seconds |" in rows


def test_the_fixed_table_holds_the_bounds_that_are_constants_with_their_values() -> None:
    rows = fixed_table().splitlines()

    assert "| record.MAX_TEXT_BYTES | 007 | 4,194,304 | bytes |" in rows
    assert "| record.MAX_YAML_ALIASES | 007 | 1,000 | aliases |" in rows
    assert "| jobs.RESULT_MAX_BYTES | 004 | 8,388,608 | bytes |" in rows
    assert "| recheck.MAX_MANIFEST_ENTRIES | 013 | 20,000 | entries |" in rows
    assert "| env.EXTRACT_MAX_ENTRIES | 009 | 200,000 | entries |" in rows
    assert len(FIXED) == len(rows) - 2


def test_the_page_quotes_the_registry_and_the_fixed_constants_as_the_code_has_them() -> None:
    page = PAGE.read_text(encoding="utf-8")

    assert registry_table() in page
    assert fixed_table() in page


def test_the_scan_measures_a_record_copy_against_the_record_bounds(tmp_path: Path) -> None:
    hw = tmp_path / "hw"
    (hw / "parts").mkdir(parents=True)
    (hw / "product.yaml").write_text("a:\n  b:\n    c: [1, 2]\nd: &x 1\ne: *x\nf: *x\n", encoding="utf-8")
    (hw / "parts" / "bad.yaml").write_text("a: [unclosed\n", encoding="utf-8")
    (hw / "parts" / "bom.csv").write_text("id,qty\n" + "p,1\n" * 4, encoding="utf-8")
    (hw / "notes.md").write_text("x" * 150 + "\n", encoding="utf-8")
    (hw / "link.yaml").symlink_to(hw / "product.yaml")

    scan = scan_record(tmp_path)

    assert (scan.files, scan.yaml_files, scan.unparsed_yaml_files) == (4, 2, 1)
    assert (scan.max_yaml_depth, scan.max_aliases) == (4, 2)
    assert (scan.max_line_chars, scan.max_csv_lines) == (150, 5)
    assert scan.largest_file_bytes == 151
    assert scan.max_folder_entries == 4


def test_a_journal_measurement_times_each_start_it_commits() -> None:
    held = journal_start_ms(3)

    assert len(held) == 3
    assert all(0 < value < 2000 for value in held)


def test_the_summary_gives_the_median_the_95th_percentile_and_the_largest() -> None:
    assert summary([1.0, 2.0, 3.0, 4.0, 100.0]) == "median 3.00 ms, p95 100.00 ms, max 100.00 ms over 5"


def test_a_record_copy_without_an_hw_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no hw/ folder"):
        cli.main(["--record-copy", str(tmp_path)])


def test_the_report_lists_the_record_scan_in_its_own_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "hw").mkdir()
    (tmp_path / "hw" / "product.yaml").write_text("a: [1]\n", encoding="utf-8")
    monkeypatch.setattr(cli, "flow_bounds", dict)
    monkeypatch.setattr(cli, "journal_start_ms", lambda: [1.0, 2.0, 3.0])

    report = cli.render(tmp_path)

    assert "- files: 1; total bytes: 7; largest file: 7" in report
    assert "- deepest YAML nesting: 2; most aliases in one file: 0" in report
    assert report.endswith("- median 2.00 ms, p95 3.00 ms, max 3.00 ms over 3")

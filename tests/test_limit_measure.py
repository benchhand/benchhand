# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limit measurement (tools/limit_measure, bead bhn-3muc.1): the registry's entries and the fixed constants it
prints, the scan of a record copy, and the page that records the values (docs/phases/limits-remeasure.md)."""

from __future__ import annotations

import importlib
import re
import subprocess
import time
from importlib.resources import files
from pathlib import Path

import limit_measure.cli as cli
import pytest
from benchhand_core.env import limits as env_limits
from benchhand_core.envelope import builder as envelope_builder
from benchhand_core.recheck import limits as recheck_limits
from benchhand_core.record.impact import limits as impact_limits
from benchhand_core.record.rules import assembly
from benchhand_core.storage import state
from limit_measure import measure
from limit_measure.measure import (
    JournalRun,
    csv_data_rows,
    journal_holds,
    recheck_set,
    scan_record,
    shipped_flows,
    summary,
)
from limit_measure.registry import FIXED, fixed_table, registry_table

PAGE = Path(__file__).resolve().parents[1] / "docs" / "phases" / "limits-remeasure.md"


def test_the_registry_table_names_each_entry_with_its_default_minimum_and_ceiling() -> None:
    rows = registry_table().splitlines()

    assert len(rows) - 2 == 44
    assert "| jobs.writer_hold_ms | 004 | 2,000 | 1 | 32,000 | milliseconds |" in rows
    assert "| flow.max_issues | 001 | 100 | 1 | 1,600 | entries |" in rows
    assert "| flow.excerpt_max_chars | 001 | 200 | 1 | 3,200 | chars |" in rows
    assert "| chain.max_arguments_bytes | 011 | 1,048,576 | 1 | 16,777,216 | bytes |" in rows
    assert "| providers.long_hook_timeout_s | 010 | 3,600 | 1 | 57,600 | seconds |" in rows
    assert "| providers.stderr_ring_bytes | 010 | 65,536 | 65,536 | 1,048,576 | bytes |" in rows
    assert "| server.max_in_flight_calls | 014 | 8 | 1 | 64 | entries |" in rows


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
    assert (scan.max_line_chars, scan.max_csv_rows) == (150, 4)
    assert scan.largest_file_bytes == 151
    assert scan.max_folder_entries == 4
    assert scan.refused_csv_files == 0


def test_a_csv_the_reader_refuses_is_reported_apart_and_is_not_zero_rows(tmp_path: Path) -> None:
    (tmp_path / "good.csv").write_text("id\na\nb\n", encoding="utf-8")
    (tmp_path / "bad.csv").write_text('a,"unterminated\n', encoding="utf-8")

    scan = scan_record(tmp_path)

    assert (scan.refused_csv_files, scan.max_csv_rows) == (1, 2)


def test_the_scan_counts_aliases_and_depth_as_the_production_loader_expands_them(tmp_path: Path) -> None:
    # `inner` is two levels deep and holds 2 aliases; `outer` names it twice, so the aliases expand.
    text = "base: &b [1]\ninner: &i [*b, *b]\nouter: [*i, *i]\n"
    (tmp_path / "nested.yaml").write_text(text, encoding="utf-8")
    (tmp_path / "undefined.yaml").write_text("a: *missing\n", encoding="utf-8")

    scan = scan_record(tmp_path)

    # inner: 2 aliases of `b` (1 each) = 2; outer: 2 aliases of `i` (1 + 2 each) = 6; the file's total is 8.
    assert scan.max_aliases == 8
    assert (
        scan.max_yaml_depth == 4
    )  # top mapping, `outer`, the `i` it names, and `b` inside that: an event count says 2
    assert scan.unparsed_yaml_files == 1  # the undefined alias is refused, as production refuses it


def test_a_multiline_csv_cell_is_one_row_and_the_header_is_no_row() -> None:
    text = 'id,note\na,"line one\nline two\nline three"\nb,plain\n\nc,"x"\n'

    assert csv_data_rows(text) == 3
    assert len(text.splitlines()) == 7  # the physical lines the earlier scan counted
    assert csv_data_rows('a,"unterminated\n') is None


def test_the_recheck_set_is_design_in_the_head_tree_and_a_design_only_project_is_measured(
    tmp_path: Path,
) -> None:
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "product.yaml").write_text("a: 1\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("x" * 1000, encoding="utf-8")
    assert recheck_set(tmp_path).note.startswith("not a Git repository")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "design/product.yaml"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)

    found = recheck_set(tmp_path)

    assert (found.files, found.total_bytes, found.note) == (1, 5, "")
    assert scan_record(tmp_path, ("design", "hw")).files == 1


def test_a_design_only_project_is_not_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "product.yaml").write_text("a: 1\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli, "render", lambda folder: "ok")
        assert cli.main(["--record-copy", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == "ok"


def test_the_shipped_flows_are_timed_by_their_own_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, bytes]] = []
    monkeypatch.setattr(measure, "file_bound", lambda name, raw: seen.append((name, raw)))
    folder = files("benchhand_core") / "flow" / "data"
    names = ["flow.yaml", "hybrid.yaml", "hybrid-2.yaml"]

    timed = shipped_flows()

    assert [name.split(",")[1].strip() for name in timed] == [f"shipped {name}" for name in names]
    expected = [(name, (folder / name).read_bytes()) for name in names for _ in range(3)]
    assert seen == expected  # each shipped file's exact bytes, on all three repeats
    assert all(raw for _, raw in seen)
    assert all(re.search(r"\d\.\d\d to \d+\.\d\d ms over 3 runs", text) for text in timed.values())


def test_the_journal_hold_runs_from_after_begin_to_after_commit_and_the_rows_are_committed() -> None:
    pause = 0.02

    run = journal_holds(3, inside=lambda: time.sleep(pause))

    assert len(run.holds_ms) == 3
    assert run.began_in_transaction == [True, True, True]  # the hold begins after BEGIN IMMEDIATE
    assert run.ended_outside_transaction == [True, True, True]  # and ends after the commit
    assert run.committed_rows == 3
    assert all(hold >= pause * 1000 for hold in run.holds_ms)  # work inside the block is held


def test_the_journal_run_restores_the_production_hold() -> None:
    from benchhand_core.jobs import journal

    before = journal._Hold  # noqa: SLF001
    journal_holds(1)

    assert journal._Hold is before  # noqa: SLF001


def test_the_fixed_table_has_the_bounds_adr_0024_names() -> None:
    rows = fixed_table().splitlines()

    assert f"| storage.MARKER_MAX_BYTES | 003 | {state._MARKER_MAX_BYTES:,} | bytes |" in rows  # noqa: SLF001
    assert "| storage.MARKER_MAX_BYTES | 003 | 4,097 | bytes |" in rows
    for name, value in (
        ("MAX_OCCURRENCES", assembly.MAX_OCCURRENCES),
        ("MAX_SUBASSEMBLIES", assembly.MAX_SUBASSEMBLIES),
        ("MAX_STEPS", assembly.MAX_STEPS),
        ("MAX_RETAINED_BY_IDS", assembly.MAX_RETAINED_BY_IDS),
    ):
        assert f"| assembly.{name} | 006 | {value:,} | entries |" in rows
    assert f"| impact.IMPACT_MAX_ENTRIES | 013 | {impact_limits.IMPACT_MAX_ENTRIES:,} | entries |" in rows
    assert (
        f"| recheck.MAX_CHANGED_INPUTS | 013 | {recheck_limits.RECHECK_MAX_CHANGED_INPUTS:,} | paths |"
        in rows
    )
    assert f"| recheck.DEADLINE_S | 013 | {recheck_limits.RECHECK_DEADLINE_S:,} | seconds |" in rows
    assert f"| envelope.QUOTE_MAX_CHARS | 008 | {envelope_builder.QUOTE_MAX_CHARS:,} | chars |" in rows
    assert envelope_builder.QUOTE_MAX_CHARS == 200  # ADR-0024 §Amendment
    assert f"| env.PROBE_TIMEOUT_S | 009 | {int(env_limits.PROBE_TIMEOUT_S):,} | seconds |" in rows


@pytest.mark.parametrize(
    ("module", "pattern"),
    [
        ("recheck.limits", r"RECHECK_[A-Z_]+"),
        ("record.impact.limits", r"IMPACT_[A-Z_]+"),
        ("record.rules.assembly", r"MAX_[A-Z_]+"),
        ("record.formats", r"MAX_[A-Z_]+"),
        ("jobs.limits", r"(RESULT|JOB_HANDLE)_MAX_BYTES"),
        ("cel.limits", r"[A-Z_]+"),
        ("env.limits", r"[A-Z_]+"),
        ("envelope.builder", r"QUOTE_MAX_CHARS"),
        ("freecad.limits", r"[A-Z_]+_MAX_BYTES"),
    ],
)
def test_every_numeric_limit_constant_of_a_limits_module_is_in_the_fixed_table(
    module: str, pattern: str
) -> None:
    held = importlib.import_module(f"benchhand_core.{module}")
    constants = {
        name
        for name, value in vars(held).items()
        if re.fullmatch(pattern, name) and isinstance(value, int | float) and not isinstance(value, bool)
    }
    tabled = {item.source.partition(":")[2] for item in FIXED if item.source.startswith(f"{module}:")}

    assert constants - tabled == set()


def test_the_cross_check_sees_the_float_constant_and_the_envelope_cap() -> None:
    assert isinstance(env_limits.PROBE_TIMEOUT_S, float)
    tabled = {item.source for item in FIXED}
    assert {"env.limits:PROBE_TIMEOUT_S", "envelope.builder:QUOTE_MAX_CHARS"} <= tabled


def test_the_summary_gives_the_median_the_95th_percentile_and_the_largest() -> None:
    assert summary([1.0, 2.0, 3.0, 4.0, 100.0]) == "median 3.00 ms, p95 100.00 ms, max 100.00 ms over 5"


def test_a_record_copy_without_an_hw_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no design/ or hw/ folder"):
        cli.main(["--record-copy", str(tmp_path)])


def test_the_report_lists_the_record_scan_in_its_own_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "hw").mkdir()
    (tmp_path / "hw" / "product.yaml").write_text("a: [1]\n", encoding="utf-8")
    monkeypatch.setattr(cli, "flow_bounds", dict)
    monkeypatch.setattr(cli, "shipped_flows", dict)
    monkeypatch.setattr(cli, "chain_arguments", dict)
    monkeypatch.setattr(cli, "journal_holds", lambda: JournalRun([1.0, 2.0, 3.0], [True] * 3, [True] * 3, 3))

    report = cli.render(tmp_path)

    assert "- files: 1; total bytes: 7; largest file: 7" in report
    assert "- deepest YAML nesting: 2; most aliases in one file: 0" in report
    assert "- median 2.00 ms, p95 3.00 ms, max 3.00 ms over 3" in report
    assert "rows read back committed: 3" in report

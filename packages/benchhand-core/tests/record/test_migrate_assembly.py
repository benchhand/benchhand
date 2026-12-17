# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The `assembly-bench-sub-build` row: the `sub_build` key that record version 3 requires of a `bench` step.

The test project's bench steps carry no key (spec 010 review gate). Each test runs the row through the
production path: `rules.rewrite` for one file, `migrate` for a project.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from benchhand_core.record.migrate import MigrationStatus, migrate
from benchhand_core.record.migrate.rules import rewrite

from .conftest import LAMP_ARM_HW

FIXTURE = Path(__file__).parent / "migrate_fixtures" / "assembly-bench-sub-build"
PATH = "hw/assembly.yaml"
ROW = "assembly-bench-sub-build"


def _steps(*lines: str) -> str:
    return "operations:\n" + "\n".join(lines) + "\n"


def test_a_bench_step_gets_the_sub_build_named_by_its_id_without_the_bench_ending() -> None:
    text = _steps("- id: s-collar-bench", "  kind: bench", "  part: GHA-0001")
    result = rewrite(PATH, text)
    assert result.applied == (ROW,)
    assert result.text == _steps(
        "- id: s-collar-bench", "  kind: bench", "  sub_build: s-collar", "  part: GHA-0001"
    )


def test_the_steps_of_the_unit_get_the_key_and_the_install_names_the_unit_as_its_part() -> None:
    text = _steps(
        "- id: s-ring-bench",
        "  kind: bench",
        "  part: GHA-0002",
        "- id: s-bearing",
        "  kind: place",
        "  part: GHA-0101",
        "  into: GHA-0002",
        "- id: s-ring",
        "  kind: place",
        "  part: GHA-0002",
        "  into: GHA-0001",
        "- id: s-ring-check",
        "  kind: inspect",
        "  part: GHA-0002",
    )
    assert rewrite(PATH, text).text == _steps(
        "- id: s-ring-bench",
        "  kind: bench",
        "  sub_build: s-ring",
        "  part: GHA-0002",
        "- id: s-bearing",
        "  kind: place",
        "  sub_build: s-ring",
        "  part: GHA-0101",
        "  into: GHA-0002",
        "- id: s-ring",
        "  kind: place",
        "  part: s-ring",
        "  into: GHA-0001",
        "- id: s-ring-check",  # after the install, the part is in the main build
        "  kind: inspect",
        "  part: GHA-0002",
    )


def test_a_step_written_as_a_flow_mapping_gets_the_key_inside_its_braces() -> None:
    text = _steps(
        "- {id: s-tab-bench, kind: bench, part: '@tab-s'}",
        "- {id: s-mag, kind: join, part: m, into: '@tab-s'}",
    )
    assert rewrite(PATH, text).text == _steps(
        "- {id: s-tab-bench, kind: bench, sub_build: s-tab, part: '@tab-s'}",
        "- {id: s-mag, kind: join, sub_build: s-tab, part: m, into: '@tab-s'}",
    )


def test_crlf_line_endings_and_a_missing_final_newline_are_kept() -> None:
    text = "operations:\r\n- id: s-collar-bench\r\n  kind: bench\r\n  part: GHA-0001"
    assert rewrite(PATH, text).text == (
        "operations:\r\n- id: s-collar-bench\r\n  kind: bench\r\n  sub_build: s-collar\r\n  part: GHA-0001"
    )


def test_a_bench_step_that_already_has_its_key_keeps_it() -> None:
    text = _steps("- id: s-collar-bench", "  kind: bench", "  sub_build: collar-unit", "  part: GHA-0001")
    assert rewrite(PATH, text).applied == ()


def test_a_unit_installed_into_another_open_unit_refuses_the_file() -> None:
    text = _steps(
        "- id: a-bench",
        "  kind: bench",
        "  part: A",
        "- id: b-bench",
        "  kind: bench",
        "  part: B",
        "- id: b-into-a",
        "  kind: place",
        "  part: B",
        "  into: A",
    )
    result = rewrite(PATH, text)
    assert result.text == text
    assert [(f.severity.value, f.code, f.pointer) for f in result.findings] == [
        ("error", "migrate.sub_build_nested", "/operations/2")
    ]


def test_two_bench_steps_with_one_unit_id_refuse_the_file() -> None:
    text = _steps(
        "- id: s-collar-bench",
        "  kind: bench",
        "  part: A",
        "- id: s-collar",
        "  kind: bench",
        "  part: B",
    )
    result = rewrite(PATH, text)
    assert result.text == text
    assert [(f.severity.value, f.code, f.pointer) for f in result.findings] == [
        ("error", "migrate.sub_build_id_taken", "/operations/1")
    ]


def test_the_test_projects_bench_steps_no_longer_leave_the_dry_run_with_a_missing_sub_build(
    tmp_path: Path,
) -> None:
    """The copy's refusal was one `record.schema` error: 'sub_build' is a required property."""
    shutil.copytree(LAMP_ARM_HW, tmp_path / "hw")
    shutil.copy(FIXTURE / "before" / PATH, tmp_path / PATH)
    plan = migrate(tmp_path)
    [change] = [change for change in plan.changes if change.path == PATH]
    assert change.rules == (ROW,)
    assert change.after == (FIXTURE / "after" / PATH).read_text(encoding="utf-8")
    assert plan.status == MigrationStatus.refused
    assert not [
        finding for finding in plan.remaining if "'sub_build' is a required property" in finding.message
    ]

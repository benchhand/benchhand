# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the record service on the lamp-arm record: the read and its contract checks, the validation of the
whole record, the assembly walk, and the impact comparison of two states of the record."""

from __future__ import annotations

from pathlib import Path

import pytest
from bench_support import edit_yaml
from benchhand_core.record.impact.compare import compare
from benchhand_core.record.impact.sides import Side, current_side
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record, read_record
from benchhand_core.record.validate import validate
from pytest_codspeed import BenchmarkFixture


def test_read_the_record(lamp_arm: Path, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    read = benchmark(read_record, lamp_arm)
    assert len(read.parts) == 11


def test_read_the_record_of_50_parts(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    read = benchmark(read_record, lamp_arm_50_parts)
    assert len(read.parts) == 50


def test_validate_the_record(lamp_arm: Path, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    findings = benchmark(validate, lamp_arm)
    assert not any(finding.code == "record.schema" for finding in findings)


def test_the_assembly_walk_of_50_parts(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    record = load_record(lamp_arm_50_parts)
    placed, problems = benchmark(inventory, record.assembly, record.parts)
    assert not problems
    assert len(placed.occurrences) >= 50


@pytest.fixture
def sides(lamp_arm_50_parts: Path) -> tuple[Side, Side]:
    """The record before and after a material change of the last part."""
    before = current_side(lamp_arm_50_parts, load_record(lamp_arm_50_parts))
    edit_yaml(
        lamp_arm_50_parts / "design/parts/LMP-0050/part.yaml",
        lambda data: data.update(material="petg-cf"),
    )
    after = current_side(lamp_arm_50_parts, load_record(lamp_arm_50_parts))
    assert isinstance(before, Side), before
    assert isinstance(after, Side), after
    return before, after


def test_compare_two_states_of_a_50_part_record(
    sides: tuple[Side, Side], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    before, after = sides
    impact = benchmark(compare, before, after)
    assert impact.changed["LMP-0050"] == ("material",)


def test_read_the_current_side_of_a_50_part_record(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    record = load_record(lamp_arm_50_parts)
    side = benchmark(current_side, lamp_arm_50_parts, record)
    assert isinstance(side, Side)

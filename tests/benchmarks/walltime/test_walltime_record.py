# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the record service on the lamp-arm record: the read and its contract checks, the
validation of the whole record and the read of the current side. Each reads the record's files, so they run on the
macro runners, not in simulation."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.impact.sides import Side, current_side
from benchhand_core.record.store import load_record, read_record
from benchhand_core.record.validate import validate
from pytest_codspeed import BenchmarkFixture


# walltime-justified: reads the record tree from disk: many small file reads and the YAML parse of each, system time the CPU simulation leaves out
def test_read_the_record(lamp_arm: Path, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    read = benchmark(read_record, lamp_arm)
    assert len(read.parts) == 11


# walltime-justified: reads the record tree from disk: many small file reads and the YAML parse of each, system time the CPU simulation leaves out
def test_read_the_record_of_50_parts(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    read = benchmark(read_record, lamp_arm_50_parts)
    assert len(read.parts) == 50


# walltime-justified: reads the record tree from disk: many small file reads and the YAML parse of each, system time the CPU simulation leaves out
def test_validate_the_record(lamp_arm: Path, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    findings = benchmark(validate, lamp_arm)
    assert not any(finding.code == "record.schema" for finding in findings)


# walltime-justified: reads the record tree from disk: many small file reads and the YAML parse of each, system time the CPU simulation leaves out
def test_read_the_current_side_of_a_50_part_record(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    record = load_record(lamp_arm_50_parts)
    side = benchmark(current_side, lamp_arm_50_parts, record)
    assert isinstance(side, Side)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the record service on the lamp-arm record: the read and its contract checks and the read
of the current side; the validation of the whole record went with record.validate (M5.7 slice (f2)). Each reads the record's files, so they run on the
macro runners, not in simulation."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.store import read_record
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

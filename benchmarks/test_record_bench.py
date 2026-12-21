# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record: its read, its validation and the assembly-order walk, on the converted lamp-arm record."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.model import as_json
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.rules.assembly_steps import check_order, normalize
from benchhand_core.record.store import load_record, read_record
from benchhand_core.record.validate import validate
from pytest_codspeed import BenchmarkFixture


def test_record_read_record(benchmark: BenchmarkFixture, lamp_arm: Path) -> None:
    benchmark(read_record, lamp_arm)


def test_record_validate(benchmark: BenchmarkFixture, lamp_arm: Path) -> None:
    benchmark(validate, lamp_arm)


def test_record_assembly_order_walk(benchmark: BenchmarkFixture, lamp_arm_long_order: Path) -> None:
    record = load_record(lamp_arm_long_order)
    placed, _ = inventory(record.assembly, record.parts)
    assembly = as_json(record.assembly)

    def walk() -> None:
        check_order(normalize(assembly), placed)

    benchmark(walk)

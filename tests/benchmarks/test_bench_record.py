# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the record rules on the lamp-arm record grown to 50 parts: the assembly walk, the part contract and
the rules that judge a record already read. The record is read outside the measured call, so each measured call does
CPU work only."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.rules import bom
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.store import RecordRead, check_document, read_record
from pytest_codspeed import BenchmarkFixture


@pytest.fixture
def read(lamp_arm_50_parts: Path) -> RecordRead:
    """The 50-part record, read once."""
    found = read_record(lamp_arm_50_parts)
    assert not found.errors, found.errors
    assert len(found.parts) == 50
    return found


@pytest.fixture
def placed(read: RecordRead) -> Inventory:
    """The assembly's inventory of the 50-part record."""
    record = read.record()
    inventory_of, problems = inventory(record.assembly, record.parts)
    assert not problems
    return inventory_of


def test_the_assembly_walk_of_50_parts(
    read: RecordRead, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    record = read.record()
    placed, problems = benchmark(inventory, record.assembly, record.parts)
    assert not problems
    assert len(placed.occurrences) >= 50


def test_check_the_50_part_documents_against_the_part_contract(
    lamp_arm_50_parts: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    documents_by_pn = {
        folder.name: yaml.safe_load((folder / "part.yaml").read_text(encoding="utf-8"))
        for folder in sorted((lamp_arm_50_parts / "design/parts").iterdir())
    }
    assert len(documents_by_pn) == 50

    def check_all() -> int:
        for pn, data in documents_by_pn.items():
            check_document(documents.part(pn), data)
        return len(documents_by_pn)

    assert benchmark(check_all) == 50


PRINT_SETTINGS = {
    "infill": {"pattern": "gyroid", "percentage": {"value": 20, "units": "percent"}},
    "walls": 3,
    "top_layers": 4,
    "bottom_layers": 3,
    "basis": "recommended",
    "rationale": {"loads": ["arm_weight"], "text": "the plate carries the arm"},
    "modifiers": [
        {
            "id": "boss_solid",
            "target": {"feature": "boss"},
            "reason": "the boss carries the pivot",
            "walls": 5,
        },
        {"id": "rim_dense", "target": {"feature": "rim"}, "reason": "the rim takes the clamp", "walls": 4},
    ],
}




def test_check_the_bom_of_50_parts(
    read: RecordRead, placed: Inventory, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    assert read.bom is not None
    assert benchmark(bom.check, read.bom, read.parts, placed) == []

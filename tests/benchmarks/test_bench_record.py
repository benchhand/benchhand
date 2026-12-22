# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the record rules on the lamp-arm record grown to 50 parts: the assembly walk, the impact
comparison of two states of the record, the part contract and the rules that judge a record already read. The
record is read and its sides are built outside the measured call, so each measured call does CPU work only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from bench_support import edit_yaml, grow_parts
from benchhand_core.record import documents
from benchhand_core.record.impact.compare import compare
from benchhand_core.record.impact.sides import Side, current_side
from benchhand_core.record.rules import bom, completeness, decisions, drawing, print_settings
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.store import RecordRead, check_document, load_record, read_record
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


def _sides_of(root: Path, last: str) -> tuple[Side, Side]:
    """The record at `root` before and after a material change of the part `last`."""
    before = current_side(root, load_record(root))
    edit_yaml(
        root / f"design/parts/{last}/part.yaml",
        lambda data: data.update(material="petg-cf"),
    )
    after = current_side(root, load_record(root))
    assert isinstance(before, Side), before
    assert isinstance(after, Side), after
    return before, after


@pytest.fixture
def sides(lamp_arm_50_parts: Path) -> tuple[Side, Side]:
    """The 50-part record before and after a material change of the last part."""
    return _sides_of(lamp_arm_50_parts, "LMP-0050")


@pytest.fixture
def sides_of_the_lamp_arm(lamp_arm: Path) -> tuple[Side, Side]:
    """The 11-part lamp arm before and after a material change of its last part."""
    return _sides_of(lamp_arm, "LMP-0011")


def test_compare_two_states_of_the_lamp_arm(
    sides_of_the_lamp_arm: tuple[Side, Side], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    """The cheap comparison that a pull request runs: it walks the same rules as the 50-part case on 11 parts."""
    before, after = sides_of_the_lamp_arm
    impact = benchmark(compare, before, after)
    assert impact.changed["LMP-0011"] == ("material",)


@pytest.mark.not_on_pr
def test_compare_two_states_of_a_50_part_record(
    sides: tuple[Side, Side], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    """Left out of a pull request run (its command passes `-m "not not_on_pr"`): the comparison costs about 289 ms
    per call on arm64 wall time, and no hosted run has shown that the shared five-minute PR target holds with it."""
    before, after = sides
    impact = benchmark(compare, before, after)
    assert impact.changed["LMP-0050"] == ("material",)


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


@pytest.fixture
def printed_parts(lamp_arm: Path) -> RecordRead:
    """The 50-part record whose 40 parts (LMP-0001 and its copies) print with settings and two modifiers, and
    whose last part asks for an infill of 120 percent, so the rule has one finding to give."""
    folder = lamp_arm / "design" / "parts"
    edit_yaml(
        folder / "LMP-0001" / "part.yaml",
        lambda data: data["intent"]["route"][0].update(print_settings=PRINT_SETTINGS),
    )
    grow_parts(lamp_arm, 50)

    def too_dense(data: dict[str, Any]) -> None:
        data["intent"]["route"][0]["print_settings"]["infill"]["percentage"]["value"] = 120

    edit_yaml(folder / "LMP-0050" / "part.yaml", too_dense)
    found = read_record(lamp_arm)
    assert not found.errors, found.errors
    assert len(found.parts) == 50
    return found


def test_check_the_print_settings_of_50_parts(
    printed_parts: RecordRead, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    findings = benchmark(print_settings.check, printed_parts.parts)
    assert [(item.code, item.subject) for item in findings] == [
        ("part.print_setting_out_of_range", "LMP-0050")
    ]


def test_check_the_drawing_rules_of_50_parts(
    read: RecordRead, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    assert read.product is not None
    assert benchmark(drawing.check, read.product, read.parts) == []


def test_check_the_decision_references(
    read: RecordRead, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    findings = benchmark(decisions.check, read)
    assert isinstance(findings, list)


def test_check_the_bom_of_50_parts(
    read: RecordRead, placed: Inventory, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    assert read.bom is not None
    assert benchmark(bom.check, read.bom, read.parts, placed) == []


def test_check_the_completeness_of_the_50_part_record(
    read: RecordRead, placed: Inventory, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    findings = benchmark(completeness.check, read, placed)
    assert isinstance(findings, list)

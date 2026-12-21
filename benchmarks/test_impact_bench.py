# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The impact comparison of a sealed 50-part record against the current one (record/impact/)."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.impact.compare import compare, payload
from benchhand_core.record.impact.reopen import reopen, shipped_table
from benchhand_core.record.impact.sides import Side, current_side, version_side
from benchhand_core.record.store import load_record
from pytest_codspeed import BenchmarkFixture


def test_impact_compare_50_parts(benchmark: BenchmarkFixture, lamp_arm_50_parts: Path) -> None:
    current = load_record(lamp_arm_50_parts)
    sealed = version_side(lamp_arm_50_parts, current, "v1", legacy_record=True)
    after = current_side(lamp_arm_50_parts, current)
    assert isinstance(sealed, Side)
    assert isinstance(after, Side)
    table = shipped_table()

    def one_comparison() -> None:
        result = compare(sealed, after)
        payload(result, reopen(result, sealed, after, table))

    assert compare(sealed, after).changed["LMP-0050"] == ("material",)
    benchmark(one_comparison)

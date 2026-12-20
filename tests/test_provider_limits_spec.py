# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 010's limits (bead bhn-mol-psm3.7; research R9; ADR-0024): the spec's limits table names each registered
entry of owner 010 with the registry's default and ceiling, and no host constant still stands in for one."""

from __future__ import annotations

import re
from pathlib import Path

from benchhand_core.config.limits import REGISTRY

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "specs" / "010-provider-runtime" / "research.md"
STUB = "STUB(bhn-mol-psm3.7)"
_ROW = re.compile(r"^\| `(providers\.[a-z_]+)` \| ([^|]+) \| ([^|]+) \|")
_NUMBER = re.compile(r"([\d,]+)(?: (KiB|MiB|GiB)\b)?")
_UNITS = {None: 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3}


def _number(cell: str) -> int:
    """The first number of a table cell, in its unit: ``3,600, for ...`` is 3600, ``2 GiB`` is 2147483648."""
    found = _NUMBER.match(cell.strip())
    assert found, cell
    return int(found.group(1).rstrip(",").replace(",", "")) * _UNITS[found.group(2)]


def _r9_table() -> dict[str, tuple[int, int]]:
    text = RESEARCH.read_text(encoding="utf-8")
    section = text[text.index("## R9.") : text.index("## R10.")]
    rows = (_ROW.match(line.strip()) for line in section.splitlines())
    return {row.group(1): (_number(row.group(2)), _number(row.group(3))) for row in rows if row}


def test_the_r9_limits_table_lists_each_010_entry_with_its_default_and_ceiling() -> None:
    registered = {
        entry.name: (entry.default, entry.ceiling) for entry in REGISTRY.entries() if entry.owner == "010"
    }

    assert _r9_table() == registered
    assert registered["providers.stderr_ring_bytes"] == (65_536, 1_048_576)
    assert registered["providers.download_max_bytes"] == (2_147_483_648, 34_359_738_368)
    assert len(registered) == 13


def test_no_host_constant_is_left_standing_in_for_a_registry_entry() -> None:
    left = [
        f"{path.relative_to(ROOT)}:{number}"
        for folder in (ROOT / "packages", ROOT / "tools")
        for path in sorted(folder.rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if STUB in line
    ]

    assert left == []

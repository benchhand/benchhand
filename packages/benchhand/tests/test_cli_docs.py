# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``docs/cli.md`` states what the code does (spec 009, FR-005, FR-006, FR-071, FR-075; bead bhn-dgsa).

The page has two tables that the code can contradict: the exit table, and the limit registry. Each is read from the
page and compared with the production function and registry, so a change to either fails here until the page says
the same."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from benchhand.cli.exit_codes import exit_code
from benchhand_core.config.limits import REGISTRY
from test_cli_exit_codes import _envelope

CLI_DOC = Path(__file__).resolve().parents[3] / "docs" / "cli.md"
INFRA_CODE = "infra.fixture.down"
OTHER_CODE = "tool.failed"
VERDICTS = ("pass", "fail", "unknown", "not_assessed")


def _first_table(text: str) -> list[list[str]]:
    """The cell rows of the first table in ``text``, without its header and rule lines."""
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("|"))
    block = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        block.append([cell.strip() for cell in line.strip("|").split("|")])
    return block[2:]


def _section(heading: str) -> list[list[str]]:
    """The rows of the first table under ``## heading``."""
    return _first_table(CLI_DOC.read_text(encoding="utf-8").split(f"\n## {heading}\n", 1)[1])


def _documented_exit_cases() -> list[tuple[str, str | None, tuple[str, ...], int]]:
    """Each (status, verdict, codes, exit) that a row of the page's exit table stands for."""
    cases: list[tuple[str, str | None, tuple[str, ...], int]] = []
    for status, verdict, first, code in _section("Exit codes"):
        verdicts = [*re.findall(r"`(\w+)`", verdict), *([None] if "none" in verdict else [])]
        codes = {"any": [OTHER_CODE, INFRA_CODE], "any other code": [OTHER_CODE]}.get(first, [INFRA_CODE])
        cases += [(status.strip("`"), v, (c,), int(code)) for v in verdicts for c in codes]
    return cases


def test_the_exit_table_covers_every_status_and_verdict() -> None:
    documented = {(status, verdict) for status, verdict, _codes, _exit in _documented_exit_cases()}
    assert {status for status, _ in documented} == {"ok", "pending", "refused", "error"}
    assert {verdict for status, verdict in documented if status == "ok"} == {None, *VERDICTS}


@pytest.mark.parametrize(("status", "verdict", "codes", "expected"), _documented_exit_cases())
def test_each_documented_exit_row_is_what_the_mapping_gives(
    status: str, verdict: str | None, codes: tuple[str, ...], expected: int
) -> None:
    envelope = _envelope(status, verdict=verdict, codes=codes, job=status == "pending")
    assert exit_code(envelope) == expected


def test_the_limit_table_is_the_registry() -> None:
    documented = {
        name.strip("`"): (owner, default, minimum, ceiling, unit)
        for name, owner, default, minimum, ceiling, unit in _section_after(
            "`benchhand_core.config.limits` holds"
        )
    }
    registered = {
        entry.name: (
            entry.owner,
            f"{entry.default:,}",
            f"{entry.minimum:,}",
            f"{entry.ceiling:,}",
            entry.unit.value,
        )
        for entry in REGISTRY.entries()
    }
    assert documented == registered


def _section_after(marker: str) -> list[list[str]]:
    return _first_table(CLI_DOC.read_text(encoding="utf-8").split(marker, 1)[1])

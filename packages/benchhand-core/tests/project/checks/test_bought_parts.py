# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bought-part rule of the ``references`` check (design-v8.7 §2; INV-3): a bought part needs a manufacturer with
its mpn, or a designation that names a commodity item. ``supplier`` is optional and independent (lead decision
2026-12-22), so it sources nothing on its own. Ports the cases of ``KT/record/test_record_bom_commodity.py``
that survive, over a designation's text in place of its structured fields."""

from __future__ import annotations

from pathlib import Path

import pytest

from .support import edit, findings, save_checks, unsourced_lamp

PART = "parts/LMP-0010/part.toml"
DESCRIPTION = 'designation = "Heat-set insert, brass, thread M10x1-6H, L 12.7, OD 12.6 (no catalogue part identified)"\n'


def sourced_as(tmp_path: Path, lines: str) -> list[tuple[str, str, str | None]]:
    """The references findings of LMP-0010 once its sourcing is ``lines``."""
    root = unsourced_lamp(tmp_path)
    edit(root, PART, DESCRIPTION, lines)
    return findings(save_checks(root)["references"])


def test_a_bought_part_with_only_a_supplier_is_sourcing_missing(tmp_path: Path) -> None:
    assert sourced_as(tmp_path, 'supplier = "Acme Fasteners"\n') == [
        ("fail", "part.sourcing_missing", "LMP-0010")
    ]


def test_a_manufacturer_and_mpn_make_a_part_orderable_with_no_supplier(tmp_path: Path) -> None:
    assert sourced_as(tmp_path, 'manufacturer = "Acme"\nmpn = "HS-M10-12"\n') == []


@pytest.mark.parametrize(
    "lines",
    ['manufacturer = "Acme"\n', 'manufacturer = "Acme"\nsupplier = "Acme Fasteners"\n'],
    ids=["manufacturer", "manufacturer-and-supplier"],
)
def test_a_manufacturer_without_an_mpn_is_sourcing_missing(tmp_path: Path, lines: str) -> None:
    assert sourced_as(tmp_path, lines) == [("fail", "part.sourcing_missing", "LMP-0010")]


@pytest.mark.parametrize(
    "designation",
    [
        "DIN 471 5x0.6",
        "ISO 4762 M4x20, 8.8, A2",
        "ISO 4032 M4",  # a nut has no length
        "ISO 8734 6x20",  # a dowel with its length
        "ISO 7089 M4",  # a washer has none either
    ],
)
def test_an_eligible_designation_passes(tmp_path: Path, designation: str) -> None:
    assert sourced_as(tmp_path, f'designation = "{designation}"\n') == []


@pytest.mark.parametrize(
    "designation",
    [
        "ISO 965-1 M6",  # a feature standard names no part
        "DIN EN ISO 965-1 M6",
        "ISO 286-2",
        "ISO 8734 6",  # a dowel needs its length
        "ISO 8734 6x0",  # and a length that is positive
        "ISO 4762 M4",  # so does a screw
        "ISO 4762 8.8",  # a property class is no thread size
        "Heat-set insert, brass",  # names no standard
    ],
)
def test_an_ineligible_designation_is_designation_ineligible(tmp_path: Path, designation: str) -> None:
    assert ("fail", "part.designation_ineligible", "LMP-0010") in sourced_as(
        tmp_path, f'designation = "{designation}"\n'
    )


def test_din_965_is_a_screw_and_not_the_iso_965_thread(tmp_path: Path) -> None:
    assert sourced_as(tmp_path, 'designation = "DIN 965 M4x12"\n') == []


def test_an_ineligible_designation_with_no_mpn_gives_both_findings(tmp_path: Path) -> None:
    assert sourced_as(tmp_path, 'designation = "ISO 8734 6"\n') == [
        ("fail", "part.designation_ineligible", "LMP-0010"),
        ("fail", "part.sourcing_missing", "LMP-0010"),
    ]


def test_an_mpn_makes_a_descriptive_designation_no_matter(tmp_path: Path) -> None:
    lines = DESCRIPTION + 'manufacturer = "Acme"\nmpn = "HS-M10-12"\n'
    assert sourced_as(tmp_path, lines) == []

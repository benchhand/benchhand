# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assertion of the mixed-process journey (``tests/_mixed_checks.py``) rejects each way a build can look checked
without its own process's rules and machine having judged the part, fed with synthetic build results. The journey
itself (``tests/test_acceptance_journey.py``) feeds it the real ones."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from _mixed_checks import SHEET_VERDICTS, SHEET_WAIVED, assert_checked_by_own_process

PRINTED = ["LMP-0001", "LMP-0004"]
SHEET = ["LMP-0002", "LMP-0003"]

Rows = list[dict[str, Any]]
Offered = list[dict[str, Any]]


def _row(subject: str, check: str, status: str = "pass", reason: str | None = None) -> dict[str, Any]:
    return {"subject": subject, "check": check, "status": status, "reason": reason}


def _build() -> tuple[Rows, Offered]:
    """A build as the journey's should be: each printed part judged by ``fdm.*`` on the H2D, each sheet part by its
    seven ``sheet.*`` checks on the press brake, and the waiver offered for the one unproven bend order of each."""
    rows: Rows = []
    for pn in PRINTED:
        rows += [
            _row(pn, "fdm.fits_build_volume"),
            _row(pn, "fdm.material_supported", "warn"),
            _row(pn, "drawing.sheet", "unknown", "drawing.texture_open"),
            _row(pn, "mass_target"),
            _row(pn, "readback"),
        ]
    for pn in SHEET:
        rows += [_row(pn, name, status, reason) for name, (status, reason) in SHEET_VERDICTS.items()]
        rows.append(_row(pn, "readback"))
    rows.append(_row("project", "cad.document", "unknown", "fcstd.freecad_missing"))
    offered = [{"check": name, "subject": pn} for pn in SHEET for name in sorted(SHEET_WAIVED)]
    offered += [{"check": "drawing.sheet", "subject": pn} for pn in PRINTED]
    offered.append({"check": "readback", "subject": "LMP-0004"})
    offered.append({"check": "cad.document", "subject": "project"})
    return rows, offered


def _without(pn: str, check: str) -> Callable[[Rows, Offered], None]:
    def variant(rows: Rows, offered: Offered) -> None:
        rows[:] = [row for row in rows if (row["subject"], row["check"]) != (pn, check)]
        offered[:] = [pair for pair in offered if (pair["subject"], pair["check"]) != (pn, check)]

    return variant


def _verdict(pn: str, check: str, status: str, reason: str | None) -> Callable[[Rows, Offered], None]:
    def variant(rows: Rows, offered: Offered) -> None:
        (row,) = [row for row in rows if (row["subject"], row["check"]) == (pn, check)]
        row["status"], row["reason"] = status, reason

    return variant


def _added(pn: str, check: str) -> Callable[[Rows, Offered], None]:
    def variant(rows: Rows, offered: Offered) -> None:
        rows.append(_row(pn, check))

    return variant


def _waived(pn: str, check: str) -> Callable[[Rows, Offered], None]:
    def variant(rows: Rows, offered: Offered) -> None:
        offered.append({"check": check, "subject": pn})

    return variant


def _unwaived(pn: str, check: str) -> Callable[[Rows, Offered], None]:
    def variant(rows: Rows, offered: Offered) -> None:
        offered[:] = [pair for pair in offered if (pair["subject"], pair["check"]) != (pn, check)]

    return variant


VARIANTS: dict[str, Callable[[Rows, Offered], None]] = {
    "the volume check of the first printed part is dropped": _without("LMP-0001", "fdm.fits_build_volume"),
    "the volume check of the second printed part is dropped": _without("LMP-0004", "fdm.fits_build_volume"),
    "the volume check of a printed part is unknown, the machine missing": _verdict(
        "LMP-0001", "fdm.fits_build_volume", "unknown", "machine.missing"
    ),
    "the volume check of a printed part fails": _verdict("LMP-0004", "fdm.fits_build_volume", "fail", None),
    "the volume check of a printed part is offered for a waiver": _waived(
        "LMP-0001", "fdm.fits_build_volume"
    ),
    "a printed part has a sheet check": _added("LMP-0001", "sheet.unfold"),
    "a sheet check is offered for a waiver on a printed part": _waived("LMP-0004", "sheet.bend_sequence"),
    "a sheet part has a printing check": _added("LMP-0002", "fdm.fits_build_volume"),
    "a printing check is offered for a waiver on a sheet part": _waived("LMP-0003", "fdm.fits_build_volume"),
    "a sheet part lacks one of its checks": _without("LMP-0003", "sheet.k_factor"),
    "a sheet part's check is unknown for want of the tools": _verdict(
        "LMP-0002", "sheet.min_flange", "unknown", "bend.tooling_missing"
    ),
    "a sheet part's check fails": _verdict("LMP-0003", "sheet.hole_to_bend", "fail", None),
    "a sheet part's tooling waiver is a missing machine's": _verdict(
        "LMP-0002", "sheet.bend_sequence", "unknown", "machine.missing"
    ),
    "a sheet part's unproven bend order passes": _verdict("LMP-0003", "sheet.bend_sequence", "pass", None),
    "a sheet part's waiver is not offered": _unwaived("LMP-0002", "sheet.bend_sequence"),
    "a sheet part's passing check is offered for a waiver": _waived("LMP-0003", "sheet.other_rules"),
}


def test_the_build_as_it_should_be_passes() -> None:
    rows, offered = _build()

    assert_checked_by_own_process(rows, offered, printed=PRINTED, sheet=SHEET)


@pytest.mark.parametrize("variant", VARIANTS.values(), ids=list(VARIANTS))
def test_each_way_a_part_goes_unchecked_by_its_own_process_is_rejected(
    variant: Callable[[Rows, Offered], None],
) -> None:
    rows, offered = copy.deepcopy(_build())
    variant(rows, offered)

    with pytest.raises(AssertionError):
        assert_checked_by_own_process(rows, offered, printed=PRINTED, sheet=SHEET)

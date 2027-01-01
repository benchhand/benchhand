# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a mixed-process build must show for each part, for ``tests/test_acceptance_journey.py`` (bead bhn-4lbpl).

A project of two processes, printed and sheet-metal parts, is checked part by part by the rules and the machine of the
part's own process. :func:`assert_checked_by_own_process` reads the rows of a build's ``checks.json`` and the pairs the
release view offers for a waiver, and holds each part to a named outcome:

- a printed part has ``fdm.fits_build_volume`` at ``pass`` (the H2D's plate volume, judged), no such pair offered for
  a waiver, and no ``sheet.*`` row or pair;
- a sheet part has each of the seven ``sheet.*`` checks at the status and reason of :data:`SHEET_VERDICTS` (the press
  brake's tools, coupon and bed, judged), exactly the pairs of :data:`SHEET_WAIVED` offered for a waiver, and no
  ``fdm.*`` row or pair.

A result that names no machine (``bend.tooling_missing``, ``machine.missing``), a check of the other process, or a
missing one gives no credit: the status and reason of each row is compared, never only its presence.
``tests/test_mixed_checks.py`` feeds it synthetic results."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

__all__ = [
    "FITS_BUILD_VOLUME",
    "SHEET_VERDICTS",
    "SHEET_WAIVED",
    "assert_checked_by_own_process",
]

Row = Mapping[str, Any]

FITS_BUILD_VOLUME = "fdm.fits_build_volume"
PRINTED_PREFIXES = ("fdm.", "drawing.", "mass_target")
"""The checks a printed part's own rows may start with; ``readback``, judged for every process, may also be offered."""
SHEET_VERDICTS: dict[str, tuple[str, str | None]] = {
    "sheet.unfold": ("pass", None),
    "sheet.k_factor": ("pass", None),
    "sheet.min_flange": ("pass", None),
    "sheet.hole_to_bend": ("pass", None),
    "sheet.bend_relief": ("pass", None),
    "sheet.bend_sequence": ("unknown", "bend.sequence_unproven"),
    "sheet.other_rules": ("pass", None),
}
"""Each sheet link's seven checks on the press brake ``brake-a`` with a flatmat catalogue die: status and reason.
flatmat proposes a bend order and proves nothing, so ``sheet.bend_sequence`` stays ``unknown``."""
SHEET_WAIVED = frozenset({"sheet.bend_sequence"})
"""The checks of each sheet link the release view offers for a waiver: the ``unknown`` ones."""


def _own(rows: Iterable[Row], pn: str) -> dict[str, Row]:
    """The rows of part ``pn`` other than ``readback``, by check. A check twice is an error."""
    found: dict[str, Row] = {}
    for row in rows:
        if row["subject"] != pn or row["check"] == "readback":
            continue
        assert row["check"] not in found, (pn, row["check"], "judged twice")
        found[row["check"]] = row
    return found


def _printed(rows: dict[str, Row], offered: set[str], pn: str) -> None:
    assert rows, (pn, "no check of the printed part")
    foreign = sorted(
        name for name in (*rows, *offered) if name != "readback" and not name.startswith(PRINTED_PREFIXES)
    )
    assert not foreign, (pn, "checks of no printing process", foreign)
    volume = rows.get(FITS_BUILD_VOLUME)
    assert volume is not None, (pn, f"{FITS_BUILD_VOLUME} is missing", sorted(rows))
    assert (volume["status"], volume.get("reason")) == ("pass", None), (pn, volume)
    assert FITS_BUILD_VOLUME not in offered, (pn, f"{FITS_BUILD_VOLUME} is offered for a waiver")


def _sheet(rows: dict[str, Row], offered: set[str], pn: str) -> None:
    sheet = {name for name in (*rows, *offered) if name.startswith("sheet.")}
    assert sheet == set(SHEET_VERDICTS), (pn, "the sheet checks", sorted(sheet))
    printing = sorted(name for name in (*rows, *offered) if name.startswith("fdm."))
    assert not printing, (pn, "printing checks of a sheet part", printing)
    found = {name: (rows[name]["status"], rows[name].get("reason")) for name in SHEET_VERDICTS}
    assert found == SHEET_VERDICTS, (pn, found)
    assert {name for name in offered if name.startswith("sheet.")} == SHEET_WAIVED, (pn, sorted(offered))


def assert_checked_by_own_process(
    rows: Sequence[Row], waivable: Sequence[Row], *, printed: Sequence[str], sheet: Sequence[str]
) -> None:
    """Hold each ``printed`` and ``sheet`` part to the outcomes named above. ``rows`` are a build's ``checks.json``
    rows (``check``, ``subject``, ``status`` and ``reason``), ``waivable`` the release view's offered pairs (``check``
    and ``subject``)."""
    for pn in printed:
        _printed(_own(rows, pn), {pair["check"] for pair in waivable if pair["subject"] == pn}, pn)
    for pn in sheet:
        _sheet(_own(rows, pn), {pair["check"] for pair in waivable if pair["subject"] == pn}, pn)

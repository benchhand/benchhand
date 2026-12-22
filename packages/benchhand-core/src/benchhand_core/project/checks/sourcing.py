# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a bought part is sourced, under the ``references`` save check (design-v8.7 §2, The bought-part rule [INV-3]
and Unresolved sourcing [C-10])."""

from __future__ import annotations

from benchhand_contracts.models.project.part_schema import PartFile, PartSourcingStatus, PartSupply

from benchhand_core.project.checks.designation import designation_problem
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue
from benchhand_core.project.load import part_file


def sourcing_issues(pn: str, part: PartFile) -> list[Issue]:
    """What the sourcing of the bought part ``pn`` lacks. A made or existing part has none to check.

    A part is orderable by its ``manufacturer`` with that manufacturer's ``mpn``, which any distributor sells, or by
    a ``designation`` that names a commodity item. ``supplier`` is optional and independent of both, so it sources
    nothing on its own, and a ``manufacturer`` without an ``mpn`` names no item (design-v8.7 §2, lead decision
    2026-12-22). A part that states ``sourcing`` says it is not orderable yet (``unresolved``) or is ordered against
    its own drawing (``to_drawing``), and its designation text is then no more than a description."""
    if part.supply is not PartSupply.buy:
        return []
    path = part_file(pn)
    if part.sourcing is not None:
        return _stated(pn, part, path)
    if part.manufacturer and part.mpn:
        return []
    found: list[Issue] = []
    if part.designation:
        problem = designation_problem(part.designation)
        if problem is None:
            return []
        found.append(
            issue(
                FAIL,
                "part.designation_ineligible",
                path,
                f"{pn}: designation {part.designation!r}: {problem}",
                subject=pn,
            )
        )
    message = f"{pn} is a bought part with no manufacturer and mpn and no eligible designation"
    found.append(issue(FAIL, "part.sourcing_missing", path, message, subject=pn))
    return found


def _stated(pn: str, part: PartFile, path: str) -> list[Issue]:
    sourcing = part.sourcing
    if sourcing is None:
        return []
    if sourcing.status is PartSourcingStatus.to_drawing:
        if part.drawing is not None:
            return []
        message = f"{pn} is ordered to its drawing, and has no [drawing] table"
        return [issue(UNKNOWN, "part.sourcing_unresolved", path, message, subject=pn)]
    message = f"{pn} is not orderable yet: {sourcing.reason}"
    return [issue(UNKNOWN, "part.sourcing_unresolved", path, message, subject=pn)]

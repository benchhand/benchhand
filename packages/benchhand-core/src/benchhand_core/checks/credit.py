# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-time credit policy of a kept build's check results (beads bhn-1n1pz, bhn-s25t2, bhn-b8h6v).

A build an older benchhand published may hold a ``pass`` the current checks no longer give: a whole-part
``fea.strength`` pass, a ``fea.stiffness`` pass with no displacement limit, or a ``mass_target`` pass on the nominal
solid mass of an FDM part that doesn't print solid, or of a part whose pinned record can't be read to tell (bead
bhn-aal4t). Every consumer that credits a kept build's ``checks.json`` reads
its rows through :func:`credited_rows`, so ``release.prepare``, the saved preview and the build facts credit the
same passes. The receipted bytes aren't touched: each withheld row is a copy."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.checks.fea import withheld_fea
from benchhand_core.checks.mass import withheld_mass

__all__ = ["credited_rows"]


def credited_rows(rows: Sequence[Mapping[str, Any]], parts: Mapping[str, PartFile]) -> list[dict[str, Any]]:
    """The ``checks.json`` rows ``rows`` of a kept build as they count, each legacy ``pass`` turned ``unknown``;
    ``parts`` is the pinned ``part.toml`` of each part of the version the build built, by part number, which judges
    whether a ``mass_target`` pass was a bound."""
    return [_credited(row, parts) for row in rows]


def _credited(row: Mapping[str, Any], parts: Mapping[str, PartFile]) -> dict[str, Any]:
    subject = row.get("subject")
    part = parts.get(subject) if isinstance(subject, str) else None
    withheld = withheld_fea(row) or withheld_mass(row, part)
    return withheld if withheld is not None else dict(row)

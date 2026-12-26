# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The STEP files of a build and the host's half of the geometry diff (design-v8.7 §8, §11; spec 016, FR-039 to
FR-042; M4.4, bead bhn-hdcaj.4).

A part's STEP in a build is the receipt's output of that part at ``step/<PN>.step``, the delivered copy of a made
part, else at ``kernel/<kernel>/parts/<PN>/part.step``, the kernel's own (:func:`step_role`). The build's receipt
gives its sha256, so the bytes a reader takes can be held to it.

The fast path settles what needs no kernel: a part only one side has is ``added`` or ``removed``, and a part whose
STEP files are the same bytes, or whose data sections are (the lines after ``DATA;`` to the first ``ENDSEC;``, so a
header's name or date never reads as a geometry change), is ``unchanged`` by ``hash``. Every other part is left to
the kernel's exact partition (:func:`merged_rows`): its row is the one the kernel gave for it, and a part the kernel
gave no row, two rows, a row of another state, or an ``unchanged`` row by any method but ``exact`` is ``unknown``
with ``provider_failed``, never unchanged. With no
budget left, each is ``unknown`` with ``budget`` and nothing is sent."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "PartStep",
    "data_sha256",
    "fast_rows",
    "merged_rows",
    "step_role",
    "unknown_rows",
]

_DATA = re.compile(rb"^DATA;[ \t]*\r?\n(.*?)^ENDSEC;", re.DOTALL | re.MULTILINE)
_KERNEL_STEP = re.compile(r"^kernel/[a-z0-9]+/parts/(?P<pn>[^/]+)/part\.step$")
_DECIDED = frozenset({"unchanged", "changed", "error", "unknown"})


@dataclass(frozen=True)
class PartStep:
    """One part's STEP file as a side of a comparison: the file at ``path``, the sha256 of its bytes and the sha256
    of its data section, None for a file with none."""

    pn: str
    path: Path
    sha256: str
    data_sha256: str | None


def data_sha256(data: bytes) -> str | None:
    """The sha256 of the data section of the STEP bytes ``data``, from the line after ``DATA;`` to the first
    ``ENDSEC;`` after it, as the kernel's part record keeps it; None when there is none."""
    found = _DATA.search(data)
    return None if found is None else hashlib.sha256(found.group(1)).hexdigest()


def step_role(outputs: Iterable[Mapping[str, Any]], pn: str) -> str | None:
    """The role of ``pn``'s STEP among a receipt's ``outputs``: ``step/<PN>.step`` when the receipt lists it, else
    the kernel's ``kernel/<kernel>/parts/<PN>/part.step`` when it lists exactly one. None when it lists neither."""
    roles = [row["role"] for row in outputs if row.get("subject") == pn]
    if f"step/{pn}.step" in roles:
        return f"step/{pn}.step"
    kernel = [role for role in roles if (found := _KERNEL_STEP.match(role)) and found["pn"] == pn]
    return kernel[0] if len(kernel) == 1 else None


def _same(a: PartStep, b: PartStep) -> bool:
    return a.sha256 == b.sha256 or (a.data_sha256 is not None and a.data_sha256 == b.data_sha256)


def fast_rows(
    a: Mapping[str, PartStep], b: Mapping[str, PartStep]
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The rows the fast path settles, by part number, and the part numbers, in order, left for the kernel: those
    both sides have with STEP files that differ in their data sections."""
    rows: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    for pn in sorted({*a, *b}):
        if pn not in a:
            rows[pn] = {"pn": pn, "state": "added"}
        elif pn not in b:
            rows[pn] = {"pn": pn, "state": "removed"}
        elif _same(a[pn], b[pn]):
            rows[pn] = {"pn": pn, "state": "unchanged", "method": "hash"}
        else:
            pending.append(pn)
    return rows, pending


def unknown_rows(pns: Iterable[str], reason: str) -> dict[str, dict[str, Any]]:
    """An ``unknown`` row for each of ``pns``, with ``reason``: ``budget`` or ``provider_failed``."""
    return {pn: {"pn": pn, "state": "unknown", "method": "unknown", "reason": reason} for pn in pns}


def merged_rows(
    settled: Mapping[str, dict[str, Any]],
    pending: Sequence[str],
    answered: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Every row in part-number order: the fast path's ``settled`` rows, and for each ``pending`` part the one row
    the kernel ``answered`` for it. A pending part with no such row, two of them, or a presence row, as for a part
    both sides have, is ``unknown`` with ``provider_failed``, and so is an ``unchanged`` row by any method but
    ``exact``: the part was sent because its hashes differ. A row for a part that wasn't sent is dropped."""
    given: dict[str, list[Mapping[str, Any]]] = {}
    for row in answered or ():
        given.setdefault(str(row.get("pn")), []).append(row)
    rows = dict(settled)
    for pn in pending:
        found = given.get(pn, [])
        if len(found) == 1 and _usable(found[0]):
            rows[pn] = dict(found[0])
        else:
            rows |= unknown_rows([pn], "provider_failed")
    return [rows[pn] for pn in sorted(rows)]


def _usable(row: Mapping[str, Any]) -> bool:
    state = row.get("state")
    return state in _DECIDED and (state != "unchanged" or row.get("method") == "exact")

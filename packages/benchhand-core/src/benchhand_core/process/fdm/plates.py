# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print-bed layouts (design-v8.8 §14 M6.6a): the plates a build prints its FDM parts on, and their readback in
``fdm.print_readback``.

:func:`layout` packs the parts of one machine, each lying in its hinted orientation, onto that machine's bed less a
:data:`MARGIN_MM` margin, :data:`GAP_MM` apart, onto as many plates as it needs. The parts are grouped by material,
the groups in the order of their material's name, and each group starts a plate of its own, as one plate prints in
one material. Each part is placed as many times as its ``quantity``, the BOM's count of it (bead bhn-tbmso), its
copies one after another, until the machine's plates reach :data:`MAX_PLATES`, the most a request holds: the copies
past them are on no plate, so the plates hold fewer than the BOM counts (:func:`short_of`), and however large a
quantity, the layout places at most :data:`MAX_PLATES` times :data:`MAX_ITEMS` copies. In a group the parts go in
part-number order, along X from the bed's near corner, in rows along Y:
a part that doesn't fit the row starts the next one, :data:`GAP_MM` past the row's deepest part, and one that
doesn't fit the plate starts the next plate, as does the 65th part, past the 64 build items a readback reads. Each
part takes the extent its orientation gives it (:func:`~benchhand_core.process.fdm.orientation.oriented_extent`):
exact for quarter turns about an axis, else an upper bound, so a part never meets its neighbour. A part larger than
the bed less its margin, or taller than the machine, or whose extent is unknown, is on no plate (``unplaced``):
``fdm.fits_build_volume`` judges it. The plates are numbered from 1 for the machine, ``<machine>-<n>``, and each
has the roles ``print/plates/<machine>-<n>.3mf`` and ``.step``.

:func:`on_plate` folds a plate's readback into the ``fdm.print_readback`` result of each part on it: a failure found
on the plate, the part's own or the plate's whole, fails the part, and a pass stays a pass only when its plate read
back as a pass. A part on no plate, or on one that wasn't read back, keeps no pass. :func:`plate_failure` gives a
part with no ``fdm.print_readback`` result of its own, one reused from the part cache, the failure its plate found,
so a known failure is never lost; a clean plate gives it nothing, as it is no proof of the part's own print files.
:func:`short_of` fails a part's ``fdm.print_readback`` when the plates delivered, those verified and published, hold
fewer copies of it than its quantity, none included, so plates that print too few parts never read as a pass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.project.shared_schema import ProjectRotation

from benchhand_core.process.fdm.orientation import oriented_extent
from benchhand_core.process.fdm.readback import (
    PRINT_READBACK,
    READBACK_MISSING,
    READBACK_NOT_COMPARED,
    READBACK_ORACLE_MISSING,
)
from benchhand_core.process.outcome import Step, finish, unknown

__all__ = [
    "GAP_MM",
    "MARGIN_MM",
    "MAX_ITEMS",
    "MAX_PLATES",
    "PLATE_FORMATS",
    "Footprint",
    "Layout",
    "PlateItem",
    "PlateLayout",
    "layout",
    "on_plate",
    "plate_failure",
    "plate_roles",
    "short_of",
    "shortfall",
]

MARGIN_MM = 5.0
"""The margin left free round the bed's edge."""
GAP_MM = 5.0
"""The free gap between two parts on a plate."""
MAX_ITEMS = 64
"""The most parts on one plate: the build items a readback reads (``KernelExportPlate.items``)."""
MAX_PLATES = 1000
"""The most plates of one machine: the plates one ``kernel/export`` request holds (``KernelExportInput.plates``)."""
PLATE_FORMATS = ("3mf", "step")
"""The files of a plate, in the order of its roles."""

Box = tuple[tuple[float, float, float], tuple[float, float, float]]


@dataclass(frozen=True)
class Footprint:
    """A part to lay out: its number, material, its axis-aligned ``box`` in its modelled frame and its hinted
    ``orientation``, ``as-modelled`` or a rotation."""

    pn: str
    material: str | None
    box: Box
    orientation: str | ProjectRotation | None
    quantity: int = 1
    """How many of the part the plates print: the BOM's count of it, one for a part the BOM doesn't count."""


@dataclass(frozen=True)
class PlateItem:
    """A part on a plate: its number and the X and Y of the low corner of its turned bounding box."""

    pn: str
    at_mm: tuple[float, float]


@dataclass(frozen=True)
class PlateLayout:
    """One plate: its ``name``, ``<machine>-<n>``, the material its parts are printed in and its items in order."""

    name: str
    material: str | None
    items: tuple[PlateItem, ...]


@dataclass(frozen=True)
class Layout:
    """The plates of one machine, in order, and the parts on none of them."""

    plates: tuple[PlateLayout, ...] = ()
    unplaced: tuple[str, ...] = ()


def plate_roles(name: str) -> tuple[str, ...]:
    """The roles of plate ``name``'s files, in :data:`PLATE_FORMATS`' order."""
    return tuple(f"print/plates/{name}.{each}" for each in PLATE_FORMATS)


@dataclass
class _Packer:
    """The state of packing one material's parts: the plates filled and the next free point of the open one."""

    width: float
    depth: float
    room: int
    """How many plates the packer may open."""
    plates: list[list[PlateItem]] = field(default_factory=list)
    x: float = MARGIN_MM
    y: float = MARGIN_MM
    row: float = 0.0

    def _new_plate(self) -> bool:
        """Open the next plate; False, opening none, when the packer has opened ``room`` already."""
        if len(self.plates) >= self.room:
            return False
        self.plates.append([])
        self.x, self.y, self.row = MARGIN_MM, MARGIN_MM, 0.0
        return True

    def place(self, pn: str, along: float, across: float) -> bool:
        """Place a copy of ``pn``; False, placing nothing, when it needs a plate past ``room``."""
        if not self.plates and not self._new_plate():
            return False
        if self.x + along > self.width - MARGIN_MM:
            self.x, self.y, self.row = MARGIN_MM, self.y + self.row + GAP_MM, 0.0
        if (
            self.y + across > self.depth - MARGIN_MM or len(self.plates[-1]) == MAX_ITEMS
        ) and not self._new_plate():
            return False
        self.plates[-1].append(PlateItem(pn, (round(self.x, 6) + 0.0, round(self.y, 6) + 0.0)))
        self.x += along + GAP_MM
        self.row = max(self.row, across)
        return True


def _fits(size: tuple[float, float, float], bed: tuple[float, float, float]) -> bool:
    return size[0] <= bed[0] - 2 * MARGIN_MM and size[1] <= bed[1] - 2 * MARGIN_MM and size[2] <= bed[2]


def _place_copies(packer: _Packer, part: Footprint, mm: tuple[float, float, float]) -> None:
    """Place ``part``'s copies, each pass one copy or the end: the plates bound the work, not the quantity."""
    for _ in range(max(part.quantity, 1)):
        if not packer.place(part.pn, mm[0], mm[1]):
            return


def layout(
    machine: str, bed_mm: Sequence[float], parts: Sequence[Footprint], max_plates: int = MAX_PLATES
) -> Layout:
    """The plates of ``parts`` on the bed of ``machine``, ``bed_mm`` its build volume ``[x, y, z]``, at most
    ``max_plates`` of them."""
    bed = (float(bed_mm[0]), float(bed_mm[1]), float(bed_mm[2]))
    plates: list[PlateLayout] = []
    unplaced: list[str] = []
    ordered = sorted(parts, key=lambda each: (each.material or "", each.pn))
    for material, group in groupby(ordered, key=lambda each: each.material):
        packer = _Packer(bed[0], bed[1], max_plates - len(plates))
        for part in group:
            extent = oriented_extent(part.box, part.orientation)
            if extent is None or not _fits(extent.mm, bed):
                unplaced.append(part.pn)
                continue
            _place_copies(packer, part, extent.mm)
        for items in packer.plates:
            plates.append(PlateLayout(f"{machine}-{len(plates) + 1}", material, tuple(items)))
    return Layout(tuple(plates), tuple(sorted(unplaced)))


def _plate_step(pn: str, plate: str, readback: Mapping[str, Any] | None) -> Step:
    """What plate ``plate``'s ``readback`` row says of part ``pn``'s item."""
    if readback is None:
        return unknown(
            f"the print plate {plate} wasn't read back, so its layout isn't confirmed. Build again",
            READBACK_MISSING,
        )
    if readback.get("status") == "unknown" and readback.get("failures"):
        # the items it couldn't judge, each named: never a failure, and the whole plate's pass is withheld
        named = "; ".join(f"{each['field']}: {each['message']}" for each in readback["failures"])
        why = f"the print plate {plate} was read back, but its layout couldn't be confirmed: {named}"
        if readback.get("reason") == READBACK_NOT_COMPARED:
            return unknown(why, READBACK_NOT_COMPARED)
        return unknown(why, READBACK_MISSING)
    failures = [each for each in readback.get("failures") or () if each.get("pn") in (None, pn)]
    if failures:
        named = "; ".join(f"{each['field']}: {each['message']}" for each in failures)
        return Step(
            CheckResultStatus.fail,
            f"the print plate {plate} was read back and doesn't match its layout: {named}",
        )
    if readback.get("status") == "pass" and not readback.get("failures") and readback.get("reason") is None:
        return Step(CheckResultStatus.pass_, f"the print plate {plate} reads back and matches its layout")
    if readback.get("reason") == READBACK_ORACLE_MISSING:
        return unknown(
            f"the print plate {plate} couldn't be read back to confirm it: the kernel environment is "
            "missing lib3mf, the library that reads 3MF files. Run `benchhand doctor` to see what is missing, then "
            "`benchhand setup` to install it",
            READBACK_ORACLE_MISSING,
        )
    return unknown(
        f"the print plate {plate} reads back {readback.get('status')} with no reason given, so it isn't confirmed. "
        "Build again",
        READBACK_MISSING,
    )


def on_plate(
    found: CheckResult, plate: str | None, readback: Mapping[str, Any] | None, files: Mapping[str, str]
) -> CheckResult:
    """``found``, a part's ``fdm.print_readback`` result, with its plate's readback: ``plate`` is the name of the
    plate the part is on, None for none, ``readback`` that plate's row, and ``files`` the sha256 of each of the
    plate's files the build published, by format, which join the report."""
    if found.check != PRINT_READBACK:
        return found
    if plate is None:
        step = unknown("the part is on no print plate, so no plate confirms it", READBACK_MISSING)
    else:
        step = _plate_step(found.subject, plate, readback)
    report: dict[str, object] = dict(found.report or {})
    if plate is not None and "plate" not in report:  # the first of the part's plates names it
        report["plate"] = {"name": plate, "files": dict(files)}
    own = Step(found.status, found.message or "", found.basis)
    worse = finish(found.subject, PRINT_READBACK, [own, step], report)
    if worse.status is found.status:  # the part's own finding stands, its reason with it
        return found.model_copy(update={"message": worse.message, "report": report})
    return worse


def plate_failure(
    pn: str, plate: str, readback: Mapping[str, Any] | None, files: Mapping[str, str]
) -> CheckResult | None:
    """Part ``pn``'s ``fdm.print_readback`` failure from its plate ``plate``'s ``readback``, a failure found on its
    item or on the plate's whole, with ``files`` as :func:`on_plate` reports them; None when the plate found none."""
    step = _plate_step(pn, plate, readback)
    if step.status is not CheckResultStatus.fail:
        return None
    return finish(pn, PRINT_READBACK, [step], {"plate": {"name": plate, "files": dict(files)}})


def short_of(found: CheckResult, placed: int, wanted: int) -> CheckResult:
    """``found``, a part's ``fdm.print_readback`` result, failed when the plates delivered hold ``placed`` copies of
    it, fewer than the ``wanted`` its BOM counts: printing them gives too few parts (bead bhn-tbmso)."""
    if found.check != PRINT_READBACK or placed >= wanted:
        return found
    own = Step(found.status, found.message or "", found.basis)
    return finish(
        found.subject,
        PRINT_READBACK,
        [own, shortfall(found.subject, placed, wanted)],
        dict(found.report or {}),
    )


def shortfall(pn: str, placed: int, wanted: int) -> Step:
    """The failing step of part ``pn`` whose delivered plates hold ``placed`` of the ``wanted`` copies."""
    message = f"the print plates delivered hold {placed} of the {wanted} copies of {pn} that the BOM counts"
    return Step(CheckResultStatus.fail, message)

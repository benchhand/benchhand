# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the rc.10 acceptance (tests/test_acceptance_rc10.py) knows about the lamp's two reference sheets: which items
of `lamp-fdm-sheets`' drawing blocks the layer can't draw yet, with the bead that owns each, how a sheet's findings
name an item, how the acceptance takes items out of a block, and what a drawn sheet must paint for each item left in
it (bead bhn-hdcaj.36, batch K).

Bead bhn-hdcaj.36 is done when both sheets draw with no `drawing.unsupported`. Until then `KNOWN_UNSUPPORTED` lists
what still can't be drawn, and the acceptance holds the list to the truth both ways:

- **Nothing else is unsupported.** A sheet refused with an item the list doesn't hold fails, and so does a sheet
  whose block, with every listed item taken out (`strip`), doesn't draw, or draws without painting an item left in
  it (`unpainted`). An item no check here knows how to find on a painted list counts as unpainted, never as drawn.
- **No entry is stale.** For each entry, the block with every other entry taken out must still be refused, naming it
  (`stale`). An entry hidden behind one it `requires`, which the layer refuses first, holds while that one is named.

So the list only shrinks: a batch that makes an item draw takes its entry out in the same change, and the list is
empty at the rc.10 cut. An item an entry names is never counted as drawn.

This module reads only TOML and JSON, so the kernel suite's probes can import it too.
"""

from __future__ import annotations

import copy
import json
import re
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SHEETS = ("LMP-0001", "LMP-0004")
"""The lamp's made parts whose `part.toml` holds the reference's drawing block."""

MODEL_NOTE_PREFIX = "Undimensioned features"
"""How the general note starts that the layer draws for the sizes the model defines (lead's D1(a), batch H(a);
`benchhand_kernel.drawing.general.MODEL_NOTE`)."""


@dataclass(frozen=True)
class Known:
    """One item of a sheet's block the layer can't draw yet: its part, the item as a finding names it (`item_of`),
    the bead or batch that owns it, and the entries it is hidden behind while they are refused."""

    pn: str
    item: str
    owner: str
    requires: tuple[str, ...] = ()


_B4 = "bhn-hdcaj.36.2 (batch B4: an axis datum carried by an across diameter in a section view)"
_C = "bhn-hdcaj.36 batch C (perpendicularity and coaxiality frames)"
_D2 = "bhn-hdcaj.36 batch D2 (#1595: a length on a stated full-diameter basis)"
_G = "bhn-hdcaj.36 batch G (feature profiles and a profile_surface frame, D6)"
_I = "bhn-hdcaj.36 batch I (a clocking datum, D3)"
_J = "bhn-hdcaj.36 batch J (a note's reference, D4)"
_IF_006 = (
    "bhn-hdcaj.36, no batch yet (found by batch K): a fit that states only its clearance on a sized plane"
)

KNOWN_UNSUPPORTED: tuple[Known, ...] = (
    Known("LMP-0001", "datum C", _I),
    Known("LMP-0001", "note 3", _J),
    Known("LMP-0001", "tolerance seat_perpendicularity", _C),
    Known("LMP-0004", "interface IF-006 knuckle_seating_face", _IF_006),
    Known("LMP-0004", "feature neck_transition", _G),
    Known("LMP-0004", "feature shade_profile", _G),
    Known(
        "LMP-0004",
        "tolerance form_profile",
        _G,
        ("feature neck_transition", "feature shade_profile", "datum C"),
    ),
    Known("LMP-0004", "tolerance seat_perpendicularity", _C),
    Known("LMP-0004", "tolerance insert_hole_coaxiality", _C, ("datum C",)),
    Known("LMP-0004", "dimension cable_entry_depth", _D2),
    Known("LMP-0004", "datum C", _B4),
)
"""What each reference sheet can't draw on main, found by drawing its block and taking out the item the refusal named,
until it drew (the strip ladder of the bhn-hdcaj.36 plan). The core's plan refuses `interface IF-006` before the kernel
is asked; the kernel refuses every other one."""


def known(pn: str) -> list[Known]:
    return [entry for entry in KNOWN_UNSUPPORTED if entry.pn == pn]


# --- the items a sheet's findings name ----------------------------------------------------------------------------

_ITEM = re.compile(r"(feature|datum|note|tolerance|dimension|view) ([A-Za-z0-9_]+)\b")


def item_of(message: str) -> str | None:
    """The item a kernel finding's message names, as `<kind> <id>`, such as `datum C` or `note 3`; None when it
    names none."""
    found = _ITEM.match(message)
    return None if found is None else f"{found.group(1)} {found.group(2)}"


def refused_items(result: Mapping[str, Any]) -> list[str | None]:
    """The items a `drawing.sheet` result that reads `drawing.unsupported` names: each kernel finding's
    (`report.findings`), or the fit interface and feature the plan held the sheet back for (`report.interface`,
    `report.feature`). None for a finding that names no item, which no entry can match."""
    report = result.get("report") or {}
    if "findings" in report:
        return [item_of(str(each.get("message", ""))) for each in report["findings"]]
    if "interface" in report and "feature" in report:
        return [f"interface {report['interface']} {report['feature']}"]
    return [None]


# --- taking items out of a block --------------------------------------------------------------------------------


class StripError(AssertionError):
    """Taking an item out would take out another one that isn't being taken out too: the acceptance would then credit
    the sheet without it."""


def _swap(value: Any, old: str, new: str) -> Any:
    if isinstance(value, dict):
        return {key: _swap(each, old, new) for key, each in value.items()}
    if isinstance(value, list):
        return [_swap(each, old, new) for each in value]
    return new if value == old else value


def _drop(table: dict[str, Any], kind: str, gone: set[str], why: str) -> None:
    """Take out each entry of `table[kind]` that names an item of `gone`'s, which must itself be taken out."""
    key = "dimensions" if kind == "dimension" else "geometric_tolerances"
    kept = []
    for entry in table.get(key, []):
        if f"{kind} {entry['id']}" in gone:
            continue
        cited = set(entry.get("features", [])) | set(entry.get("datum_frame", []))
        if why in cited:
            raise StripError(f"taking out {why} would take out {kind} {entry['id']} too")
        kept.append(entry)
    table[key] = kept


def _strip_one(table: dict[str, Any], item: str, gone: set[str]) -> None:
    kind, _, name = item.partition(" ")
    if kind == "datum":
        feature = table["datum_features"].pop(name)["feature"]
        for key in ("coordinate_frame", "views"):
            if key in table:
                table[key] = _swap(table[key], name, feature)
        _drop(table, "tolerance", gone, name)
        _drop(table, "dimension", gone, name)
    elif kind == "note":
        table["notes"][int(name) - 1].pop("reference")
    elif kind in ("tolerance", "dimension"):
        key = "dimensions" if kind == "dimension" else "geometric_tolerances"
        before = len(table.get(key, []))
        table[key] = [entry for entry in table.get(key, []) if entry["id"] != name]
        assert len(table[key]) == before - 1, f"the block has no {item}"
    elif kind == "feature":
        table["features"].pop(name)
        _drop(table, "tolerance", gone, name)
        _drop(table, "dimension", gone, name)
    elif kind == "interface":
        table["features"].pop(name.split(" ")[-1])
    else:
        raise StripError(f"no rule takes out {item}")


def strip(table: Mapping[str, Any], items: Iterable[str]) -> dict[str, Any]:
    """`table`, a `[drawing]` block, with each of `items` taken out: a datum by its label, with the frame and views
    naming its feature instead; a note's reference; a tolerance or dimension; a feature's intent, with what cites it;
    and for `interface IF-nnn <feature>` that feature's size intent. Taking out anything not in `items` is a
    `StripError`."""
    gone = set(items)
    done = copy.deepcopy(dict(table))
    order = {"tolerance": 0, "dimension": 0, "note": 1, "feature": 2, "interface": 2, "datum": 3}
    for item in sorted(gone, key=lambda each: order.get(each.split(" ")[0], 9)):
        _strip_one(done, item, gone)
    return {key: value for key, value in done.items() if value not in ([], {})}


_EMBEDDED = re.compile(rb"/Length (\d+)/Type/EmbeddedFile/Filter/FlateDecode[^>]*>>>>\nstream\n")


def attached_sheet(pdf: bytes) -> dict[str, Any]:
    """The painted list a sheet's PDF attaches as ``sheet.json``: its one embedded file, inflated."""
    found = _EMBEDDED.findall(pdf)
    assert len(found) == 1, f"the PDF embeds {len(found)} files, not one"
    start = _EMBEDDED.search(pdf)
    assert start is not None
    return json.loads(zlib.decompress(pdf[start.end() : start.end() + int(found[0])]))


# --- what a drawn sheet must paint --------------------------------------------------------------------------------


def _owned(sheet: Mapping[str, Any], owner: str, roles: tuple[str, ...]) -> bool:
    return any(each.get("owner") == owner and each.get("role") in roles for each in sheet.get("items", []))


def _texts(sheet: Mapping[str, Any], role: str) -> list[str]:
    return [
        str(each["text"])
        for each in sheet.get("items", [])
        if each.get("kind") == "text" and each.get("role") == role
    ]


def _feature_painted(sheet: Mapping[str, Any], name: str, intent: Mapping[str, Any]) -> bool:
    """A size is painted as the dimension the layer adds (`<feature>_diameter`) or, for a general size the model
    defines, as the general note; a profile intent has no check yet, so it never counts as painted."""
    if "size" not in intent:
        return False
    if _owned(sheet, f"{name}_diameter", ("value",)):
        return True
    return intent["size"] == "general" and any(MODEL_NOTE_PREFIX in text for text in _texts(sheet, "note"))


def unpainted(table: Mapping[str, Any], sheet: Mapping[str, Any]) -> list[str]:
    """Each item of `table` that the painted list `sheet` (`drawing/sheet`, as `sheet.json` holds it) doesn't paint:
    a view by its id, a dimension's value and a tolerance's frame by their owners, a datum's indicator
    (`datum_<label>`), a note's text, a note's reference (no check yet, so always), a feature's size
    (`_feature_painted`), the edges' note and an open texture's note."""
    views = {str(each.get("id")) for each in sheet.get("views", [])}
    missing = [f"view {each['id']}" for each in table.get("views", []) if each["id"] not in views]
    missing += [
        f"dimension {each['id']}"
        for each in table.get("dimensions", [])
        if not _owned(sheet, each["id"], ("value",))
    ]
    missing += [
        f"tolerance {each['id']}"
        for each in table.get("geometric_tolerances", [])
        if not _owned(sheet, each["id"], ("frame",))
    ]
    missing += [
        f"datum {label}"
        for label in table.get("datum_features", {})
        if not _owned(sheet, f"datum_{label}", ("datum",))
    ]
    notes = _texts(sheet, "note")
    for number, note in enumerate(table.get("notes", []), start=1):
        if not any(text.endswith(note["text"]) for text in notes) or "reference" in note:
            missing.append(f"note {number}")
    missing += [
        f"feature {name}"
        for name, intent in table.get("features", {}).items()
        if not _feature_painted(sheet, name, intent)
    ]
    if "edges" in table and not _owned(sheet, "edges", ("note",)):
        missing.append("edges")
    if "open" in table.get("surface_texture", {}) and not _owned(sheet, "texture", ("note",)):
        missing.append("surface_texture")
    return missing


# --- the verdicts ---------------------------------------------------------------------------------------------------


def unlisted(pn: str, named: Iterable[str | None], listed: Iterable[str]) -> list[str]:
    """The items a refusal of `pn`'s sheet names that `listed` doesn't hold, each as `<pn>: <item>`; a finding that
    names no item is always one."""
    held = set(listed)
    return [
        f"{pn}: {item or 'a finding that names no item'}"
        for item in named
        if item is None or item not in held
    ]


def stale(entry: Known, named: Iterable[str | None]) -> str | None:
    """Why `entry` is stale, given what its sheet's refusal named with only `entry` and what it requires left in its
    block, or None: the refusal must name `entry`, or one it requires, and nothing it didn't keep."""
    found = list(named)
    kept = {entry.item, *entry.requires}
    if not found:
        return f"{entry.pn}: {entry.item} ({entry.owner}) draws: take it out of KNOWN_UNSUPPORTED"
    others = [item for item in found if item not in kept]
    if others:
        return f"{entry.pn}: with {entry.item} kept, the sheet is refused for {others}, not for it"
    if entry.item not in found and not set(entry.requires) & set(found):
        return f"{entry.pn}: {entry.item} ({entry.owner}) isn't named: take it out of KNOWN_UNSUPPORTED"
    return None

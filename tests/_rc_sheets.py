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
  (`stale`). An entry that `requires` others the layer refuses first is probed with them made drawable where a rule
  can (`drawable`); a round whose refusal still names only those is reported unassessed (`hidden`), never verified.
- **A refusal is evidence only when it names an item.** One whose findings are empty names nothing an entry can match
  (`refused_items`), so it is never read as "nothing unlisted".

So the list only shrinks: a batch that makes an item draw takes its entry out in the same change, and the list is
empty at the rc.10 cut. An item an entry names is never counted as drawn.

This module reads only TOML, JSON and the PDFs a build wrote, so the kernel suite's probes can import it too.
"""

from __future__ import annotations

import copy
import json
import math
import re
import zlib
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

SHEETS = ("LMP-0001", "LMP-0004")
"""The lamp's made parts whose `part.toml` holds the reference's drawing block."""

MODEL_NOTE_PREFIX = "Undimensioned features"
"""How the general note starts that the layer draws for the sizes the model defines (lead's D1(a), batch H(a);
`benchhand_kernel.drawing.general.MODEL_NOTE`)."""
PROFILE_NOTE = "Shape per 3D model: it is the true profile of each surface a profile tolerance controls."
"""The general note the layer draws once on a sheet with a profile frame (ruling D6, batch G;
`benchhand_kernel.drawing.profile.PROFILE_NOTE`)."""
PROFILE = "profile_surface"
EDGE_NOTES = ("Rounded edges where flagged: R", "Broken edges where flagged: ")
"""How the general note's lines start that size the rounds and chamfers of `presentation = "general_note"` (bead
bhn-xpml3; `benchhand_kernel.drawing.edgenote.ROUND_NOTE` and `CHAMFER_NOTE`)."""
EDGE_FLAG_REACH_MM = 16.0
"""The farthest an edge line's flag may stand from a witness of its feature (`annotations.FLAG_REACH_MM`)."""


def frame_owners(tolerance: Mapping[str, Any]) -> list[str]:
    """The owners of the frames a tolerance of a block paints: its id, or for a profile of a surface one frame on
    each surface it controls, `<id>_on_<feature>` (ruling D6; `benchhand_kernel.drawing.annotations.profile_frame_id`)."""
    if tolerance.get("characteristic") != PROFILE:
        return [tolerance["id"]]
    return [f"{tolerance['id']}_on_{name}" for name in tolerance["features"]]


DIAMETERS: dict[str, frozenset[str]] = {
    "LMP-0001": frozenset({"cavity_inner_wall", "clip_pocket"}),
    "LMP-0004": frozenset({"seat_counterbore", "socket_boss"}),
}
"""The general sizes of each sheet that the layer draws as the diameter it adds, `<feature>_diameter`: the whole bores
and shafts that no dimension of the block sizes (providers/kernel/tests/kernel/test_drawing_frame.py,
`test_the_general_sizes_of_the_lamp_s_whole_bores_and_shafts_are_drawn_as_their_diameters`). The model note stands in
for none of them, and for no interface size: only for a general size the model defines."""


@dataclass(frozen=True)
class Known:
    """One item of a sheet's block the layer can't draw yet: its part, the item as a finding names it (`item_of`),
    the bead or batch that owns it, and the entries it is hidden behind while they are refused."""

    pn: str
    item: str
    owner: str
    requires: tuple[str, ...] = ()


_SHADE_UNSEEN = (
    "bhn-hdcaj.36, PR #1776 review r1: shade_profile's cones, which no view of the verbatim block sees"
)
KNOWN_UNSUPPORTED: tuple[Known, ...] = (
    Known("LMP-0004", "feature neck_transition", _SHADE_UNSEEN),
    Known("LMP-0004", "feature shade_profile", _SHADE_UNSEEN),
    Known(
        "LMP-0004",
        "tolerance form_profile",
        _SHADE_UNSEEN,
        ("feature neck_transition", "feature shade_profile"),
    ),
)
"""What each reference sheet can't draw on main, found by drawing its block and taking out the item the refusal named,
until it drew (the strip ladder of the bhn-hdcaj.36 plan). The kernel refuses each one. LMP-0004's `form_profile`
frames each edge-connected surface of its features apart (PR #1776 review r1), and `shade_profile`'s cones face none
of the block's views, so the verbatim block is refused for it; taking it out leaves both profiles with no tolerance
that controls them, so they are refused too. `lamp-fdm-full` adds a view that sees the cones (its MAPPING.md). The core's plan refuses a fit
interface it can't send, which a refusal names as `interface IF-nnn <feature>`; LMP-0004's IF-006, a fit that states
only its clearance, is drawn as a note with its flag (bhn-hdcaj.36.3, ruling D14)."""


def known(pn: str) -> list[Known]:
    return [entry for entry in KNOWN_UNSUPPORTED if entry.pn == pn]


# --- the items a sheet's findings name ----------------------------------------------------------------------------

_ITEM = re.compile(
    r"(feature|datum|note|tolerance|dimension|view) ([A-Za-z0-9_]+)\b|(interface) (IF-\d+ [A-Za-z0-9_]+)\b"
)


def item_of(message: str) -> str | None:
    """The item a kernel finding's message names, as `<kind> <id>`, such as `datum C`, `note 3` or, for the note the
    core sends a clearance-only fit as, `interface IF-006 knuckle_seating_face`; None when it names none."""
    found = _ITEM.match(message)
    if found is None:
        return None
    kind, name = (found.group(1), found.group(2)) if found.group(1) else (found.group(3), found.group(4))
    return f"{kind} {name}"


def refused_items(result: Mapping[str, Any]) -> list[str | None]:
    """The items a `drawing.sheet` result that reads `drawing.unsupported` names: each kernel finding's
    (`report.findings`), or the fit interface and feature the plan held the sheet back for (`report.interface`,
    `report.feature`). None for a finding that names no item, and one None for a refusal with no finding, which no
    entry can match: an empty refusal is no evidence."""
    report = result.get("report") or {}
    if "findings" in report:
        return [item_of(str(each.get("message", ""))) for each in report["findings"]] or [None]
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


def drawable(table: Mapping[str, Any], entry: Known) -> tuple[dict[str, Any], list[str]]:
    """`table` with what `entry` requires made drawable where a rule can, so that its round asks about `entry` itself,
    and the prerequisites the round must then take out (`strip`). The one rule: a datum leaves `entry`'s own frame when
    the frame keeps another one, so the datum goes. What no rule makes drawable is kept, and a round whose
    refusal names only that is `hidden`."""
    done = copy.deepcopy(dict(table))
    kind, _, name = entry.item.partition(" ")
    own = next(
        (each for each in done.get("geometric_tolerances", []) if kind == "tolerance" and each["id"] == name),
        None,
    )
    gone: list[str] = []
    for item in entry.requires:
        required, _, label = item.partition(" ")
        if required == "datum" and own is not None and len(own.get("datum_frame", [])) > 1:
            own["datum_frame"] = [each for each in own["datum_frame"] if each != label]
            gone.append(item)
    return done, gone


Tables = dict[str, dict[str, Any] | None]
"""Each sheet's `[drawing]` block for one version, by part number; None leaves the part without one."""


def versions(reference: Mapping[str, Mapping[str, Any]]) -> dict[str, Tables]:
    """The blocks of every version the acceptance builds, by its name: `verbatim`, `stripped` while the list holds an
    entry, and `round-<n>`, each
    sheet's block with every entry but its n-th, and what that one requires, taken out, its prerequisites made
    drawable where a rule can (`drawable`)."""
    every = {pn: [entry.item for entry in known(pn)] for pn in SHEETS}
    planned: dict[str, Tables] = {"verbatim": {pn: dict(reference[pn]) for pn in SHEETS}}
    if any(
        every.values()
    ):  # with nothing listed the stripped blocks are the verbatim ones, which a save refuses
        planned["stripped"] = {pn: strip(reference[pn], every[pn]) for pn in SHEETS}
    for n in range(max(len(known(pn)) for pn in SHEETS)):
        tables: Tables = {}
        for pn in SHEETS:
            entries = known(pn)
            if n >= len(entries):
                tables[pn] = None
                continue
            table, gone = drawable(reference[pn], entries[n])
            kept = {entries[n].item, *entries[n].requires} - set(gone)
            tables[pn] = strip(table, [item for item in every[pn] if item not in kept] + gone)
        planned[f"round-{n}"] = tables
    return planned


_EMBEDDED = re.compile(rb"/Length (\d+)/Type/EmbeddedFile/Filter/FlateDecode[^>]*>>>>\nstream\n")


def attached_sheet(pdf: bytes) -> dict[str, Any]:
    """The painted list a sheet's PDF attaches as ``sheet.json``: its one embedded file, inflated."""
    found = _EMBEDDED.findall(pdf)
    assert len(found) == 1, f"the PDF embeds {len(found)} files, not one"
    start = _EMBEDDED.search(pdf)
    assert start is not None
    return json.loads(zlib.decompress(pdf[start.end() : start.end() + int(found[0])]))


# --- what a drawn sheet must paint --------------------------------------------------------------------------------


def pages(sheet: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each page of the drawing, sheet 1 first (`drawing/sheet` 0.5.0 `sheets`), as its own views and items at the
    drawing's one scale: a view or an item is held to the page it stands on (PR #1780 review r1)."""
    further = [each for each in sheet.get("sheets", []) if isinstance(each, Mapping)]
    return [
        {"scale": sheet.get("scale"), "views": page.get("views", []), "items": page.get("items", [])}
        for page in (sheet, *further)
    ]


def _items(sheet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Every item the drawing paints, on any of its pages."""
    return [each for page in pages(sheet) for each in page["items"]]


def _owned(sheet: Mapping[str, Any], owner: str, roles: tuple[str, ...]) -> bool:
    """Whether ``owner`` paints an item of ``roles`` on exactly one page: one painted on two is drawn twice."""
    held = [
        page
        for page in pages(sheet)
        if any(each.get("owner") == owner and each.get("role") in roles for each in page["items"])
    ]
    return len(held) == 1


ON_POINT_MM = 0.01
"""How far a painted point may be from the point it stands on: the kernel's ``extension.ON_GEOMETRY_MM``. The painted
list rounds lengths to 0.1 µm."""
DOT_MM = 0.75
"""The radius of the dot that ends a profile frame's leader on its surface (``layout.DOT_MM``)."""
DOT_AREA_MIN_MM2 = 0.5 * math.pi * DOT_MM**2
"""The least area that dot encloses: half the nominal disc, as the kernel's reconciliation holds it
(``checks.DOT_AREA_MIN_MM2``)."""

Point = tuple[float, float]


def exact(value: float) -> str:
    """A value of the record as the sheet prints it: the shortest decimal that reads back as the same float, with no
    exponent and no trailing zero (``annotations.exact``)."""
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + text


def _inside(outer: Mapping[str, float], inner: Mapping[str, float]) -> bool:
    return (
        outer["x0"] - ON_POINT_MM <= inner["x0"]
        and inner["x1"] <= outer["x1"] + ON_POINT_MM
        and outer["y0"] - ON_POINT_MM <= inner["y0"]
        and inner["y1"] <= outer["y1"] + ON_POINT_MM
    )


def _on_outline(point: Point, box: Mapping[str, float]) -> bool:
    x, y = point
    within_x = box["x0"] - ON_POINT_MM <= x <= box["x1"] + ON_POINT_MM
    within_y = box["y0"] - ON_POINT_MM <= y <= box["y1"] + ON_POINT_MM
    on_side = min(abs(x - box["x0"]), abs(x - box["x1"])) <= ON_POINT_MM and within_y
    on_edge = min(abs(y - box["y0"]), abs(y - box["y1"])) <= ON_POINT_MM and within_x
    return on_side or on_edge


def _near(a: Point, b: Point) -> bool:
    return math.dist(a, b) <= ON_POINT_MM


def _half_circle(points: list[Point]) -> bool:
    """Whether ``points`` are a half circle above its chord, which a polygon closes into the profile-of-a-surface
    symbol (ISO 1101; ``layout.symbol``): its ends level, every point as far from their midpoint, none below them."""
    if len(points) < 5:
        return False
    (x0, y0), (x1, y1) = points[0], points[-1]
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    radius = math.dist(points[0], centre)
    return (
        radius > ON_POINT_MM
        and abs(y0 - y1) <= ON_POINT_MM
        and all(abs(math.dist(p, centre) - radius) <= 2 * ON_POINT_MM for p in points)
        and all(p[1] <= centre[1] + ON_POINT_MM for p in points)
    )


def _frame_reads(own: list[Mapping[str, Any]], box: Mapping[str, float], expected: list[str]) -> bool:
    """Whether the frame's compartments read ``expected`` left to right, and its first holds the profile symbol."""
    texts = sorted(
        (each for each in own if each.get("kind") == "text" and each.get("role") == "value"),
        key=lambda each: each["box"]["x0"],
    )
    if [str(each["text"]) for each in texts if _inside(box, each["box"])] != expected:
        return False
    side = box["y1"] - box["y0"]
    cell = {"x0": box["x0"], "x1": box["x0"] + side, "y0": box["y0"], "y1": box["y1"]}
    symbols = [each for each in own if each.get("role") == "symbol"]
    if len(symbols) != 1 or symbols[0].get("kind") != "polygon" or symbols[0].get("filled"):
        return False
    points = [(float(x), float(y)) for x, y in symbols[0]["points"]]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    shape = {"x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys)}
    return _inside(cell, shape) and _half_circle(points)


def _leader_tip(own: list[Mapping[str, Any]], box: Mapping[str, float]) -> Point | None:
    """The end of the frame's one leader that isn't on its outline, or None unless it has exactly one leader and one
    end on the outline."""
    leaders = [each for each in own if each.get("kind") == "line" and each.get("role") == "leader"]
    if len(leaders) != 1:
        return None
    line = leaders[0]
    a: Point = (float(line["a"][0]), float(line["a"][1]))
    b: Point = (float(line["b"][0]), float(line["b"][1]))
    ends = [tip for start, tip in ((a, b), (b, a)) if _on_outline(start, box)]
    return ends[0] if len(ends) == 1 else None


def _area(points: list[Point]) -> float:
    pairs = zip(points, [*points[1:], points[0]], strict=True)
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in pairs)) / 2


def _dotted(own: list[Mapping[str, Any]], tip: Point) -> bool:
    """Whether the frame paints one filled dot, centred on ``tip``, that encloses ``DOT_AREA_MIN_MM2`` and is no wider
    than the nominal dot."""
    dots = [each for each in own if each.get("kind") == "polygon" and each.get("role") == "arrow"]
    if len(dots) != 1 or not dots[0].get("filled"):
        return False
    points = [(float(x), float(y)) for x, y in dots[0]["points"]]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    centre = (sum(xs) / len(xs), sum(ys) / len(ys))
    return (
        _near(centre, tip)
        and _area(points) >= DOT_AREA_MIN_MM2
        and max(xs) - min(xs) <= 2 * DOT_MM + ON_POINT_MM
    )


def _scale(sheet: Mapping[str, Any]) -> float:
    n, _, d = str(sheet["scale"]).partition(":")
    return float(n) / float(d)


def witnesses(sheet: Mapping[str, Any], features: Mapping[str, Any], name: str) -> list[Point]:
    """Each witness point of feature ``name`` (``features``, the part's entry of ``features.json``) as each
    orthographic view of the sheet projects it: ``origin + scale * (p . right, -p . up)``, with ``right`` the view's
    ``up`` crossed into its ``direction`` (``plan.View.to_sheet``). A detail or section view is not one a profile
    frame's leader ends in (``compose.seen_profiles``)."""
    patches = ((features.get(name) or {}).get("locator") or {}).get("patches", [])
    scale = _scale(sheet)
    out = []
    for view in sheet.get("views", []):
        if view.get("beside") in ("detail", "section") or "direction" not in view:
            continue
        (dx, dy, dz), (ux, uy, uz) = view["direction"], view["up"]
        right = (-dy * uz + dz * uy, -dz * ux + dx * uz, -dx * uy + dy * ux)
        ox, oy = view["origin_mm"]
        for patch in patches:
            p = patch["point_mm"]
            across = sum(a * b for a, b in zip(p, right, strict=True))
            upward = sum(a * b for a, b in zip(p, (ux, uy, uz), strict=True))
            out.append((ox + scale * across, oy - scale * upward))
    return out


def own_profiles(table: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The `profile_surface` tolerance each feature's own `profile_tolerance_mm` states, as the layer adds it: id
    `<feature>_profile`, that zone, no datum (bead bhn-3w8cg; `benchhand_kernel.drawing.profile.with_feature_profiles`)."""
    return [
        {
            "id": f"{name}_profile",
            "characteristic": PROFILE,
            "features": [name],
            "zone_mm": intent["profile_tolerance_mm"],
        }
        for name, intent in sorted(table.get("features", {}).items())
        if intent.get("profile") == "controlled_model" and "profile_tolerance_mm" in intent
    ]


def _surface_owners(sheet: Mapping[str, Any], tolerance: Mapping[str, Any], name: str) -> list[str]:
    """The owners of the frames a profile tolerance paints on feature `name`: `<id>_on_<name>` on its first
    edge-connected surface and `_2`, `_3` after it on any others (`annotations.profile_frame_id`)."""
    base = f"{tolerance['id']}_on_{name}"
    later = re.compile(re.escape(base) + r"_[2-9][0-9]*")
    owners = {str(each.get("owner")) for each in _items(sheet)}
    return [base, *sorted(owner for owner in owners if later.fullmatch(owner))]


def profile_frame_painted(
    sheet: Mapping[str, Any], features: Mapping[str, Any], tolerance: Mapping[str, Any], name: str
) -> bool:
    """Whether the sheet paints a profile tolerance's frame on its feature `name`, on each of its surfaces the sheet
    paints one on (`_surface_owners`): each as `surface_frame_painted` holds it, the first always, and no two of their
    leaders end on one point. How many surfaces the feature has only the part's geometry says, so the kernel's
    reconciliation holds a frame to each (PR #1776 review r1)."""
    tips = [
        surface_frame_painted(sheet, features, tolerance, name, owner)
        for owner in _surface_owners(sheet, tolerance, name)
    ]
    ends = [tip for tip in tips if tip is not None]
    distinct = all(not _near(a, b) for i, a in enumerate(ends) for b in ends[i + 1 :])
    return len(ends) == len(tips) and distinct


def surface_frame_painted(
    sheet: Mapping[str, Any], features: Mapping[str, Any], tolerance: Mapping[str, Any], name: str, owner: str
) -> Point | None:
    """Whether the sheet paints the frame ``owner`` of a profile tolerance on its surface ``name`` (ruling D6): one outline, reading
    the record's zone and datums (``0.4 | A | B | C``) with the profile symbol in its first compartment, and its one
    leader from that outline to a witness point of ``name`` that an orthographic view projects (``witnesses``), where
    it ends with one dot, all on one page and that page's views; the tip it ends on, or None. What only the kernel
    knows, whether a view sees that point, its reconciliation holds."""
    held = [page for page in pages(sheet) if any(each.get("owner") == owner for each in page["items"])]
    if len(held) != 1:
        return None
    (page,) = held
    own = [each for each in page["items"] if each.get("owner") == owner]
    outlines = [each for each in own if each.get("kind") == "rect" and each.get("role") == "frame"]
    if len(outlines) != 1:
        return None
    box = outlines[0]["box"]
    expected = [exact(float(tolerance["zone_mm"])), *tolerance.get("datum_frame", [])]
    if not _frame_reads(own, box, expected):
        return None
    tip = _leader_tip(own, box)
    if tip is None or not any(_near(tip, point) for point in witnesses(page, features, name)):
        return None
    return tip if _dotted(own, tip) else None


def _tolerance_painted(
    sheet: Mapping[str, Any], features: Mapping[str, Any], tolerance: Mapping[str, Any]
) -> bool:
    """A profile tolerance is painted by its frame on each surface it controls (``profile_frame_painted``), any
    other by its frame's owner."""
    if tolerance.get("characteristic") != PROFILE:
        return _owned(sheet, tolerance["id"], ("frame",))
    return all(profile_frame_painted(sheet, features, tolerance, name) for name in tolerance["features"])


def _texts(sheet: Mapping[str, Any], role: str) -> list[str]:
    return [
        str(each["text"]) for each in _items(sheet) if each.get("kind") == "text" and each.get("role") == role
    ]


def _profile_painted(
    table: Mapping[str, Any], sheet: Mapping[str, Any], features: Mapping[str, Any], name: str
) -> bool:
    """A profile the model defines is painted by each profile tolerance's frame on it, as
    ``profile_frame_painted`` holds it, and the note `PROFILE_NOTE`, once (ruling D6)."""
    controlling = [
        each
        for each in [*table.get("geometric_tolerances", []), *own_profiles(table)]
        if each.get("characteristic") == PROFILE and name in each["features"]
    ]
    noted = [text for text in _texts(sheet, "note") if text.endswith(f". {PROFILE_NOTE}")]
    return (
        len(noted) == 1
        and bool(controlling)
        and all(profile_frame_painted(sheet, features, each, name) for each in controlling)
    )


def _feature_painted(
    pn: str, table: Mapping[str, Any], sheet: Mapping[str, Any], features: Mapping[str, Any], name: str
) -> bool:
    """A size is painted as the dimension the layer adds (`<feature>_diameter`) or, for a general size the model
    defines, as the general note: one `DIAMETERS` names needs its diameter. A profile the model defines is painted by
    its frame and the profile note (`_profile_painted`)."""
    intent = table["features"][name]
    if intent.get("profile") == "controlled_model" and "size" not in intent:
        return _profile_painted(table, sheet, features, name)
    if intent.get("presentation") == "general_note":
        return _edge_painted(sheet, features, name)
    if "size" not in intent:
        return False
    if _owned(sheet, f"{name}_diameter", ("value",)):
        return True
    model_defined = intent["size"] == "general" and name not in DIAMETERS.get(pn, frozenset())
    return model_defined and any(MODEL_NOTE_PREFIX in text for text in _texts(sheet, "note"))


def _centre(box: Mapping[str, float]) -> Point:
    return ((box["x0"] + box["x1"]) / 2, (box["y0"] + box["y1"]) / 2)


def _edge_painted(sheet: Mapping[str, Any], features: Mapping[str, Any], name: str) -> bool:
    """A round or chamfer of `presentation = "general_note"` is painted by a line of the general note that sizes
    rounds or edge breaks (`EDGE_NOTES`), never by the model note, and a flag of that line's number by it: a frame
    owned by `edge_flag_<n>_<k>` holding `<n>` alone, centred within `EDGE_FLAG_REACH_MM` of a witness of the feature a
    view projects, so the line's size is bound to it (PR #1776 review r1)."""
    numbers = {
        text.partition(". ")[0]
        for text in _texts(sheet, "note")
        if text.partition(". ")[2].startswith(EDGE_NOTES)
    }
    points = witnesses(sheet, features, name)
    owners = sorted({str(each.get("owner")) for each in sheet.get("items", [])})
    return any(
        _edge_flag_by(sheet, owner, number, points)
        for number in numbers
        for owner in owners
        if re.fullmatch(rf"edge_flag_{re.escape(number)}_[1-9][0-9]*", owner)
    )


def _edge_flag_by(sheet: Mapping[str, Any], owner: str, number: str, points: list[Point]) -> bool:
    """Whether `owner` paints one frame holding `number` alone, centred within `EDGE_FLAG_REACH_MM` of one of
    `points`."""
    own = [each for each in sheet["items"] if each.get("owner") == owner]
    frames = [each for each in own if each.get("kind") == "rect" and each.get("role") == "frame"]
    texts = [str(each.get("text")) for each in own if each.get("kind") == "text"]
    if len(frames) != 1 or texts != [number]:
        return False
    return any(math.dist(_centre(frames[0]["box"]), point) <= EDGE_FLAG_REACH_MM for point in points)


def _flagged(sheet: Mapping[str, Any], number: int, text: str) -> bool:
    """Whether the sheet paints record note `number` (1-based) of `text` with its flag (ruling D4): the notes list
    paints it as `<n>. <text>`, and `note_flag_<number>` paints a frame and the note text `<n>` alone."""
    listed = [each for each in _texts(sheet, "note") if each.endswith(f". {text}")]
    flag = f"note_flag_{number}"
    numbers = [
        str(each.get("text"))
        for each in _items(sheet)
        if each.get("owner") == flag and each.get("kind") == "text" and each.get("role") == "note"
    ]
    return len(listed) == 1 and numbers == [listed[0].partition(". ")[0]] and _owned(sheet, flag, ("frame",))


def _datum_painted(sheet: Mapping[str, Any], label: str, datum: Mapping[str, Any]) -> bool:
    """A datum's indicator (`datum_<label>`). A clocking feature has none: it is the frame's x `toward` reference
    only (ruling D3 (b)), which the kernel refuses anywhere else, so a sheet that draws with it holds it."""
    return datum.get("role") == "clocking_feature" or _owned(sheet, f"datum_{label}", ("datum",))


def unpainted(
    pn: str, table: Mapping[str, Any], sheet: Mapping[str, Any], features: Mapping[str, Any] | None = None
) -> list[str]:
    """Each item of `pn`'s `table` that the painted list `sheet` (`drawing/sheet`, as `sheet.json` holds it) doesn't
    paint: a view by its id, once on any of its pages, a dimension's value and a tolerance's frame by their owners, on
    one page, a datum's indicator
    (`_datum_painted`), a note's text, a note's reference by its flag (`_flagged`), a feature's size or profile
    (`_feature_painted`), the edges' note and an open texture's note. A profile tolerance's frame is painted on each
    surface it controls, held to the record and to a witness of that surface in `features`, the part's entry of the
    `features.json` the sheet was drawn from (`profile_frame_painted`); without it no profile is painted."""
    features = features or {}
    views = Counter(str(each.get("id")) for page in pages(sheet) for each in page["views"])
    missing = [f"view {each['id']}" for each in table.get("views", []) if views[each["id"]] != 1]
    missing += [
        f"dimension {each['id']}"
        for each in table.get("dimensions", [])
        if not _owned(sheet, each["id"], ("value",))
    ]
    missing += [
        f"tolerance {each['id']}"
        for each in table.get("geometric_tolerances", [])
        if not _tolerance_painted(sheet, features, each)
    ]
    missing += [
        f"datum {label}"
        for label, datum in table.get("datum_features", {}).items()
        if not _datum_painted(sheet, label, datum)
    ]
    notes = _texts(sheet, "note")
    for number, note in enumerate(table.get("notes", []), start=1):
        if not any(text.endswith(note["text"]) for text in notes) or (
            "reference" in note and not _flagged(sheet, number, note["text"])
        ):
            missing.append(f"note {number}")
    missing += [
        f"feature {name}"
        for name in table.get("features", {})
        if not _feature_painted(pn, table, sheet, features, name)
    ]
    if "edges" in table and not _owned(sheet, "edges", ("note",)):
        missing.append("edges")
    if "open" in table.get("surface_texture", {}) and not _owned(sheet, "texture", ("note",)):
        missing.append("surface_texture")
    return missing


# --- the verdicts ---------------------------------------------------------------------------------------------------


CLEARANCE_NOTES: dict[str, tuple[str, ...]] = {
    "LMP-0004": ("IF-006: 0.2 mm clearance to LMP-0003 head_clevis",),
}
"""The notes the build adds after each sheet's own, one for each fit that states only its clearance (ruling D14):
no block holds them, so `unpainted` never looks for them (PR #1627 review r1)."""


def clearance_unpainted(pn: str, table: Mapping[str, Any], sheet: Mapping[str, Any]) -> list[str]:
    """Each note of `CLEARANCE_NOTES` that the sheet doesn't paint after `table`'s own: the notes list paints one row
    at its number, the note itself, and its flag paints that number (`_flagged`). The lamp head's verbatim block holds
    three notes, so IF-006 is record note 4, printed as 5 and flagged by `note_flag_4`."""
    missing = []
    for number, text in enumerate(CLEARANCE_NOTES.get(pn, ()), start=len(table.get("notes", [])) + 1):
        printed = f"{number + 1}. "
        rows = [each for each in _texts(sheet, "note") if each.startswith(printed)]
        if rows != [printed + text] or not _flagged(sheet, number, text):
            missing.append(f"clearance note {number + 1}. {text}")
    return missing


def unlisted(pn: str, named: Iterable[str | None], listed: Iterable[str]) -> list[str]:
    """The items a refusal of `pn`'s sheet names that `listed` doesn't hold, each as `<pn>: <item>`; a finding that
    names no item is always one."""
    held = set(listed)
    return [
        f"{pn}: {item or 'a refusal or finding that names no item'}"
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


def hidden(entry: Known, named: Iterable[str | None]) -> str | None:
    """Why `entry` is unassessed, given what its round's refusal named, or None: a refusal that names only what it
    requires, never `entry` itself, says nothing about it, so it is neither verified nor stale (`stale`)."""
    found = list(named)
    if found and entry.item not in found and set(found) <= set(entry.requires):
        return (
            f"{entry.pn}: {entry.item} ({entry.owner}) is unassessed: its round was refused for {found} only"
        )
    return None


# --- a build's sheets against them --------------------------------------------------------------------------------

DRAWN = {("pass", None), ("unknown", "drawing.texture_open")}
"""What a drawn sheet of the lamp reads: its blocks state an open texture, which reads `unknown` and is waivable."""


class Built(Protocol):
    """What the verdicts read of a build (tests/_rc_m3.py's `Build`): its job directory and its check results."""

    @property
    def folder(self) -> Path: ...

    def results(self, check: str) -> dict[str, dict[str, Any]]: ...


def _sheet(build: Built, pn: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """`pn`'s `drawing.sheet` result in `build`, and its painted list, `sheet.json` as its PDF attaches it, when the
    result reads drawn and the PDF is there."""
    result = build.results("drawing.sheet").get(pn)
    pdf = build.folder / "drawings" / f"{pn}.pdf"
    if result is None or (result["status"], result.get("reason")) not in DRAWN or not pdf.is_file():
        return result, None
    return result, attached_sheet(pdf.read_bytes())


def _reads(result: Mapping[str, Any] | None) -> str:
    return (
        "no result"
        if result is None
        else f"{result['status']} {result.get('reason')}: {result.get('message')}"
    )


def part_features(build: Built, pn: str) -> dict[str, Any]:
    """`pn`'s features, as the copy of its verified `features.json` the job drew its sheet from holds them
    (`sheets/<PN>/features.json`; `benchhand_core.kernel.sheet_stage`), or none when the job has none: then no
    profile frame is painted (`unpainted`)."""
    path = build.folder / "sheets" / pn / "features.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_bytes()).get("parts", {}).get(pn, {}).get("features", {})


def check_verbatim(build: Built, reference: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The problems of the verbatim build: a sheet with no entry must draw and paint its block; one with entries must
    be refused for items the list holds, and only those."""
    problems = []
    for pn in SHEETS:
        result, sheet = _sheet(build, pn)
        listed = [entry.item for entry in known(pn)]
        if not listed:
            if sheet is None:
                problems.append(
                    f"verbatim {pn}: KNOWN_UNSUPPORTED lists nothing, but the sheet {_reads(result)}"
                )
            else:
                problems += [
                    f"verbatim {pn}: not painted: {item}"
                    for item in unpainted(pn, reference[pn], sheet, part_features(build, pn))
                    + clearance_unpainted(pn, reference[pn], sheet)
                ]
        elif result is None or result.get("reason") != "drawing.unsupported":
            problems.append(f"verbatim {pn}: the list holds {listed}, but the sheet {_reads(result)}")
        else:
            problems += [f"verbatim {each}" for each in unlisted(pn, refused_items(result), listed)]
    return problems


def check_stripped(build: Built, tables: Tables) -> list[str]:
    """The problems of the stripped build: each sheet must draw and paint every item left in its block, and the
    clearance notes the build adds after it (`clearance_unpainted`)."""
    problems = []
    for pn, table in tables.items():
        assert table is not None
        result, sheet = _sheet(build, pn)
        if sheet is None:
            problems.append(f"stripped {pn}: with every listed item taken out, the sheet {_reads(result)}")
            continue
        problems += [
            f"stripped {pn}: not painted: {item}"
            for item in unpainted(pn, table, sheet, part_features(build, pn))
            + clearance_unpainted(pn, table, sheet)
        ]
    return problems


def check_round(build: Built, n: int) -> tuple[list[str], list[str]]:
    """The problems of round `n`, each sheet's n-th entry kept: its sheet must be refused naming it (`stale`); and the
    entries it leaves unassessed, refused only for what they require (`hidden`), which are never verified."""
    problems, unassessed = [], []
    for pn in SHEETS:
        entries = known(pn)
        if n >= len(entries):
            assert pn not in build.results("drawing.sheet"), (pn, n)
            continue
        result, sheet = _sheet(build, pn)
        if sheet is not None:
            named: list[str | None] = []
        elif result is None or result.get("reason") != "drawing.unsupported":
            problems.append(f"round {n} {pn}: with {entries[n].item} kept, the sheet {_reads(result)}")
            continue
        else:
            named = refused_items(result)
        why = stale(entries[n], named)
        if why is not None:
            problems.append(f"round {n} {why}")
        elif (blocked := hidden(entries[n], named)) is not None:
            unassessed.append(f"round {n} {blocked}")
    return problems, unassessed

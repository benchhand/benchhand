# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Auto scale, the open texture and fit text in the build (design-v8.7 §10 Part sheets, Auto scale, open texture
and fit text [O24]; §14 M4.15; C-10, C-20; bead bhn-hdcaj.15).

Each case builds a saved copy of ``tests/fixtures/bracket-sheet``, or of ``bracket-sheet-fit`` over it, with the real
``build_version`` and the in-process kernel of ``kernel/test_build_sheets.py``, whose ``draw_sheet`` records each
request and answers with the painted list the real provider drew for BRK-0001. The painter is the real one. What the
kernel draws from a request's ``fits`` is ``providers/kernel/tests/kernel/test_drawing.py``'s."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelDrawSheetInput
from benchhand_contracts.models.release.view_schema import ReleaseWaiver
from benchhand_core.checks import fits
from benchhand_core.kernel.attach import ATTACHED
from benchhand_core.kernel.build_job import BuildDone
from benchhand_core.kernel.sheet_stage import KernelSheet
from benchhand_core.record.finding import error
from benchhand_core.release.approve import Approval, Approved, approve
from benchhand_core.release.view import Prepared, prepare
from project.save_support import World

from kernel.test_build_sheets import (
    ADVANCE_EM,
    FIT,
    Drawing,
    _attach,
    _blob,
    _build,
    _project,
    _sheets,
    _tree,
    _version,
    drawn,
)

_OPEN = "no standard or vendor specification gives an as-printed PETG roughness"
_TEXTURE = '[drawing.surface_texture]\nparameter = "Ra"\nlimit_um = 3.2\nprocess = "removal_required"'
_UNKNOWN = "derived from another insert's datasheet, not confirmed for this one"


def _edit(project: World, path: str, old: str, new: str) -> None:
    file = project.folder / path
    text = file.read_text(encoding="utf-8")
    assert old in text, (path, old)
    file.write_text(text.replace(old, new), encoding="utf-8")


def _fit(project: World, fit: str) -> None:
    """IF-001's ``clearance_mm`` replaced with ``fit``."""
    _edit(project, "interfaces.toml", "clearance_mm = 1.0", fit)


def _limits(source: str | None) -> str:
    stated = "size_mm = 6.0, lower_mm = 0.0, upper_mm = 0.012" + (f", source = {source}" if source else "")
    return f'fit = {{ hole = "a", limits = {{ a = {{ {stated} }} }} }}'


def _checks(done: BuildDone, check: str) -> dict[str, dict[str, Any]]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == check}


def _fits(kernel: Drawing) -> dict[str, list[dict[str, Any]]]:
    """The fits of each sheet the kernel was asked for, by part number, as the request sent them."""
    return {
        request.pn: [
            each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in request.fits or ()
        ]
        for _, request in kernel.drawings
    }


def _painting(suffix: str | None, *others: str, measures: str = "hole") -> Drawing:
    """The in-process kernel, its sheet's hole diameter painted with ``suffix`` after it, as a provider that draws
    the request's fit does; None paints none. Each of ``others`` paints another value of the hole diameter, with
    that text after the size. Its annotation model has ``hole_diameter`` measure the feature ``measures``, read as
    the painted text."""

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request)
        extra = []
        text = None
        for item in sheet["items"]:
            if item["kind"] == "text" and item["owner"] == "hole_diameter" and item["role"] == "value":
                size = item["text"]
                if suffix:
                    _paint(item, f"{size} {suffix}")
                text = item["text"]
                extra = [_paint(copy.deepcopy(item), f"{size} {other}") for other in others]
        sheet["items"].extend(extra)
        return KernelSheet("kernel-build123d", sheet=sheet, annotations=_model(measures, text))

    return Drawing(answer=answer)


def _model(feature: str, text: str | None) -> dict[str, Any]:
    """An annotation model whose one dimension, ``hole_diameter``, is a diameter of ``feature`` read as ``text``."""
    entry = {"id": "hole_diameter", "operation": "diameter", "features": [feature], "value_mm": 6.0}
    return {"dimensions": [entry | {"basic": False, "text": text or "\u23006"}]}


def _paint(item: dict[str, Any], text: str) -> dict[str, Any]:
    item["text"] = text
    box = item["box"]
    box["x1"] = round(box["x0"] + len(text) * ADVANCE_EM * item["size_mm"], 4)
    return item


def _built(project: World, kernel: Drawing | None = None) -> tuple[BuildDone, Drawing]:
    version, _ = _version(project)
    return _build(project, version, kernel)


def test_a_designation_sends_the_hole_its_own_class_and_no_limit_values(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, 'fit = { hole = "a", designation = "6 H7/g6" }')

    done, kernel = _built(project, _painting("H7"))

    assert _fits(kernel) == {
        "BRK-0001": [{"feature": "hole", "interface": "IF-001", "class": "H7", "size_mm": 6.0}],
        "BRK-0002": [],
    }
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}
    limits = {
        subject: (each["status"], each["reason"])
        for subject, each in _checks(done, "drawing.limit_source").items()
    }
    assert limits == {"project": ("not_applicable", "drawing.no_stated_limit")}  # a class is no stated limit


_SWAPPED = (
    'a = { occ = "bracket", feature = "hole" }\nb = { occ = "pin", feature = "shank" }',
    'a = { occ = "pin", feature = "shank" }\nb = { occ = "bracket", feature = "hole" }',
)


def test_swapping_the_ends_keeps_the_h7_on_the_hole(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _edit(project, "interfaces.toml", *_SWAPPED)
    _fit(project, 'fit = { hole = "b", designation = "6 H7/g6" }')

    _, kernel = _built(project, _painting("H7"))

    assert _fits(kernel)["BRK-0001"] == [
        {"feature": "hole", "interface": "IF-001", "class": "H7", "size_mm": 6.0}
    ]


def test_a_designation_that_states_only_the_shaft_s_class_holds_back_the_hole_s_sheet(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, 'fit = { hole = "a", designation = "6 g6" }')

    done, kernel = _built(project)

    assert kernel.drawn_parts == ["BRK-0002"]
    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"], sheet["report"]["interface"]) == (
        "unknown",
        "drawing.unsupported",
        "IF-001",
    )


_LIMIT_SOURCES = {
    "known": (
        '"ISO 286-2, table 2"',
        {"unconfirmed": None},
        ("pass", None, "source", "ISO 286-2, table 2"),
        "+0.012/0",
    ),
    "unknown": (
        f'{{ status = "unknown", reason = "{_UNKNOWN}" }}',
        {"unconfirmed": True},
        ("unknown", "drawing.limit_unconfirmed", "reason", _UNKNOWN),
        "+0.012/0 unconfirmed",
    ),
    "omitted": (
        None,
        {"unconfirmed": True},
        ("unknown", "drawing.limit_unconfirmed", "reason", "the fit's limits state no source"),
        "+0.012/0 unconfirmed",
    ),
}


@pytest.mark.parametrize(
    ("source", "sent", "expected", "painted"), _LIMIT_SOURCES.values(), ids=_LIMIT_SOURCES.keys()
)
def test_stated_limits_are_sent_with_their_source_and_each_gets_its_limit_source_result(
    tmp_path: Path,
    source: str | None,
    sent: dict[str, Any],
    expected: tuple[str, str | None, str, str],
    painted: str,
) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, _limits(source))

    done, kernel = _built(project, _painting(painted))

    stated = {"feature": "hole", "interface": "IF-001", "size_mm": 6.0, "lower_mm": 0.0, "upper_mm": 0.012}
    assert _fits(kernel)["BRK-0001"] == [stated | {k: v for k, v in sent.items() if v is not None}]
    assert set(_checks(done, "drawing.limit_source")) == {"BRK-0001/IF-001"}
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    status, reason, key, value = expected
    assert (result["status"], result.get("reason"), result["report"][key]) == (status, reason, value)
    assert _sheets(done)["BRK-0001"] == ("pass", None)


@pytest.mark.parametrize(
    ("fit", "painted"),
    [('fit = { hole = "a", designation = "6 H7/g6" }', None), (_limits(None), "+0.012/0")],
    ids=["class-not-painted", "unconfirmed-not-painted"],
)
def test_a_sheet_that_doesn_t_paint_the_fit_it_was_sent_is_never_credited(
    tmp_path: Path, fit: str, painted: str | None
) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, fit)

    done, _ = _built(project, _painting(painted))

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert "paints no fit IF-001 after its size hole_diameter" in sheet["message"]
    assert [each["status"] for each in _checks(done, "drawing.limit_source").values()] in (
        [],
        ["unknown"],
        ["not_applicable"],
    )
    assert all(
        each["reason"] != "drawing.limit_unconfirmed"
        for each in _checks(done, "drawing.limit_source").values()
    )


_KNOWN = '"ISO 286-2, table 2"'
_MISPAINTED = {
    "other-limits": (_limits(_KNOWN), ("+0.013/0",)),
    "other-limits-unconfirmed": (_limits(None), ("+0.013/0 unconfirmed",)),
    "known-limits-as-unconfirmed": (_limits(_KNOWN), ("+0.012/0 unconfirmed",)),
    "class-with-limits": ('fit = { hole = "a", designation = "6 H7/g6" }', ("+0.1/0 H7",)),
    "class-off-its-nominal": ('fit = { hole = "a", designation = "8 H7/g6" }', ("H7",)),
    "duplicate-values": (_limits(_KNOWN), ("+0.012/0", "+0.1/0")),
}


@pytest.mark.parametrize(("fit", "painted"), _MISPAINTED.values(), ids=_MISPAINTED.keys())
def test_a_sheet_that_paints_any_other_fit_than_the_one_it_was_sent_is_never_credited(
    tmp_path: Path, fit: str, painted: tuple[str, ...]
) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, fit)

    done, _ = _built(project, _painting(*painted))

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert "paints no fit IF-00" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    limits = _checks(done, "drawing.limit_source").values()
    assert all(
        each["status"] != "pass" and each.get("reason") != "drawing.limit_unconfirmed" for each in limits
    )


def test_a_sheet_drawn_for_a_fit_on_a_radius_is_never_credited(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, _limits(_KNOWN))
    _edit(
        project,
        "interfaces.toml",
        *(f'a = {{ occ = "bracket", feature = "{f}" }}' for f in ("hole", "bend_inner")),
    )

    done, kernel = _built(project)  # an ordinary radius, R2, as if no fit were sent

    assert _fits(kernel)["BRK-0001"][0]["feature"] == "bend_inner"
    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert "the fit IF-001 on its radius bend_inner_radius" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["reason"]) == ("unknown", "check.not_run")


@pytest.mark.parametrize(
    "designation", ["H99/g6", "6 H99", "6 G7/h6", "6 H7/x6", "0 H7/g6", "6.0000000000000001 H7/g6"]
)
def test_a_designation_of_no_supported_iso_286_class_holds_back_the_sheet(
    tmp_path: Path, designation: str
) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, f'fit = {{ hole = "a", designation = "{designation}" }}')

    done, kernel = _built(project, _painting("H99"))

    assert kernel.drawn_parts == ["BRK-0002"]
    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.unsupported")
    assert f"its designation {designation!r} gives this part's side no ISO 286 class" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()


def _painting_each(texts: dict[str, str]) -> Drawing:
    """The in-process kernel, each value owner of ``texts`` painted as its text."""

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request)
        for item in sheet["items"]:
            if item["kind"] == "text" and item["role"] == "value" and item["owner"] in texts:
                _paint(item, texts[item["owner"]])
        return KernelSheet("kernel-build123d", sheet=sheet)

    return Drawing(answer=answer)


def test_each_end_of_a_fit_on_one_part_is_credited_from_its_own_painted_text(tmp_path: Path) -> None:
    """Two occurrences of BRK-0001 are the ends of IF-001: the hole with sourced limits, the shaft drawn last on the
    length with a class. The hole's result cites the hole's callout, never the shaft's."""
    project = _project(tmp_path, FIT)
    _edit(project, "assembly.toml", 'pn = "BRK-0003"', 'pn = "BRK-0001"')
    _edit(project, "interfaces.toml", 'feature = "shank"', 'feature = "base_end_face"')
    _fit(
        project,
        f'fit = {{ hole = "a", designation = "g6", limits = {{ a = {{ size_mm = 6.0, lower_mm = 0.0, upper_mm = 0.012, source = {_KNOWN} }} }} }}',
    )
    line = '  { id = "length", operation = "plane_separation", features = ["upright_outer_face", "base_end_face"] },\n'
    _edit(project, "parts/BRK-0001/part.toml", line, "")
    _edit(
        project,
        "parts/BRK-0001/part.toml",
        '  { id = "bend_inner_radius"',
        line + '  { id = "bend_inner_radius"',
    )

    done, _ = _built(project, _painting_each({"hole_diameter": "\u23006 +0.012/0", "length": "40 g6"}))

    assert _sheets(done)["BRK-0001"] == ("pass", None)
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["report"]["painted"]) == ("pass", "\u23006 +0.012/0")


def test_two_fitted_sizes_of_one_dimension_id_never_share_one_painted_callout(tmp_path: Path) -> None:
    """Two bores under the id ``hole_diameter``, each with the same stated limits, and a sheet that paints one
    callout under that id: it paints one of the two fits, so neither is credited."""
    project = _project(tmp_path, FIT)
    stated = _limits(_KNOWN)
    _fit(project, stated)
    interfaces = project.folder / "interfaces.toml"
    second = '\n[IF-002]\nkind = "fit"\na = { occ = "bracket", feature = "bend_outer" }\nb = { occ = "pin", feature = "shank" }\n'
    interfaces.write_text(interfaces.read_text(encoding="utf-8") + second + stated + "\n", encoding="utf-8")
    bore = '  { id = "hole_diameter", operation = "diameter", features = ["bend_outer"] },\n'
    _edit(
        project,
        "parts/BRK-0001/part.toml",
        '  { id = "bend_inner_radius"',
        bore + '  { id = "bend_inner_radius"',
    )

    done, _ = _built(project, _painting("+0.012/0"))

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert "2 dimensions with the id hole_diameter" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    assert all(each["status"] != "pass" for each in _checks(done, "drawing.limit_source").values())


_HOLE_DIAMETER = '  { id = "hole_diameter", operation = "diameter", features = ["hole"] },\n'


def _unsized_hole(project: World, size: str) -> None:
    """BRK-0001's table without its ``hole_diameter`` row, the hole's intent ``size = <size>``: no size dimension of
    the table gives the hole's size, so the kernel adds ``hole_diameter`` itself (bead bhn-hdcaj.36, D2)."""
    part = "parts/BRK-0001/part.toml"
    _edit(project, part, _HOLE_DIAMETER, "")
    _edit(project, part, 'hole = { size = "general" }', f'hole = {{ size = "{size}" }}')


def test_a_fit_on_a_bore_whose_only_size_is_its_length_is_credited_on_the_diameter_the_kernel_adds(
    tmp_path: Path,
) -> None:
    """PR #1537 review r1, P0: the table gives the hole only a ``length`` between its ends, whose fit follows its
    diameter, so it gives the hole no size: the kernel adds ``hole_diameter`` with the fit and paints the length
    bare, and the build credits the fit on the added diameter, not on the length."""
    project = _project(tmp_path, FIT)
    length = '  { id = "hole_length", operation = "length", features = ["hole"] },\n'
    _edit(project, "parts/BRK-0001/part.toml", _HOLE_DIAMETER, length)
    _edit(project, "parts/BRK-0001/part.toml", 'hole = { size = "general" }', 'hole = { size = "interface" }')
    _fit(project, _limits(_KNOWN))

    done, _ = _built(project, _painting("+0.012/0"))

    assert _sheets(done)["BRK-0001"] == ("pass", None)
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert result["report"]["painted"] == "\u23006 +0.012/0"


def test_a_bare_length_of_a_fitted_bore_with_no_size_intent_is_never_credited(tmp_path: Path) -> None:
    """PR #1537 delta review, P0: the table names the hole only by its length between its ends and states no size
    intent for it, so neither a table dimension nor a diameter the kernel adds carries its fit. A reply that paints
    the length bare is a reply that lost the request's fit: ``kernel.reply_invalid``, never ``drawing.sheet: pass``."""
    project = _project(tmp_path, FIT)
    length = '  { id = "hole_length", operation = "length", features = ["hole"] },\n'
    _edit(project, "parts/BRK-0001/part.toml", _HOLE_DIAMETER, length)
    _edit(project, "parts/BRK-0001/part.toml", 'hole = { size = "general" }\n', "")
    _fit(project, _limits(_KNOWN))

    done, _ = _built(project, _painting(None))

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert "names only by its length hole_length, and no diameter carries the fit" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()


def test_a_thickness_from_a_bore_s_floor_gives_the_bore_no_size_and_the_plane_its_own() -> None:
    """PR #1537 review r1, P0: the hole is an axis by its features.json cylinder patch, so a thickness from its
    floor to the base's bottom face gives the hole no size, as the provider measures it from the floor, and its fit
    follows the diameter the provider adds; the plane keeps the thickness's size. Before the build, with no
    features.json read, the thickness sizes both: the hole is fitted either way."""
    patch = {"support_type": "cylinder", "point_mm": [1.0, 0.0, 1.0], "normal": [-1.0, 0.0, 0.0]}
    plane = {"support_type": "plane", "point_mm": [1.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0]}
    document = {
        "format": "benchhand.features/1",
        "parts": {
            "BRK-0001": {
                "features": {
                    "hole": {"kind": "bore", "locator": {"patches": [patch]}},
                    "base_bottom_face": {"kind": "plane_face", "locator": {"patches": [plane]}},
                }
            }
        },
    }
    axes = fits.axis_features(json.dumps(document).encode(), "BRK-0001")
    thickness = SimpleNamespace(operation="thickness", features=["hole", "base_bottom_face"])
    assert axes == {"hole"}
    assert fits.sized_by(thickness, axes) == ("base_bottom_face",)
    assert fits.sized_by(thickness) == ("hole", "base_bottom_face")
    assert fits.axis_features(b'{"of": "BRK-0001"}', "BRK-0001") == frozenset()


@pytest.mark.parametrize("size", ["general", "interface"])
@pytest.mark.parametrize("case", sorted(_LIMIT_SOURCES))
def test_a_fit_on_a_size_no_dimension_gives_is_checked_and_credited_on_the_diameter_the_kernel_adds(
    tmp_path: Path, size: str, case: str
) -> None:
    """The hole's fit is sent with a table that has no size dimension of the hole, and the sheet's
    ``hole_diameter``, which the kernel adds, paints it: the sheet passes and the limits get their
    ``drawing.limit_source``, ``unknown`` and waivable when their source isn't known (M4.15)."""
    source, sent, expected, painted = _LIMIT_SOURCES[case]
    project = _project(tmp_path, FIT)
    _unsized_hole(project, size)
    _fit(project, _limits(source))

    done, kernel = _built(project, _painting(painted))

    (request,) = [each for _, each in kernel.drawings if each.pn == "BRK-0001"]
    assert "hole_diameter" not in {each.id for each in request.drawing.dimensions or ()}
    stated = {"feature": "hole", "interface": "IF-001", "size_mm": 6.0, "lower_mm": 0.0, "upper_mm": 0.012}
    assert _fits(kernel)["BRK-0001"] == [stated | {k: v for k, v in sent.items() if v is not None}]
    assert _sheets(done)["BRK-0001"] == ("pass", None)
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    status, reason, key, value = expected
    assert (result["status"], result.get("reason"), result["report"][key]) == (status, reason, value)
    assert result["report"]["painted"] == f"\u23006 {painted}"


_UNBOUND = {
    "another-bore": ("other_bore", "0 diameters of hole and 1 dimensions hole_diameter"),
    "no-model": (None, "0 diameters of hole and 0 dimensions hole_diameter"),
}


@pytest.mark.parametrize("size", ["general", "interface"])
@pytest.mark.parametrize(("measures", "why"), _UNBOUND.values(), ids=_UNBOUND.keys())
def test_a_fit_painted_on_an_added_diameter_of_another_feature_is_never_credited(
    tmp_path: Path, size: str, measures: str | None, why: str
) -> None:
    """PR #1527 review r1, P0: the sheet paints the hole's sourced fit exactly under ``hole_diameter``, but its
    annotation model says that diameter measures ``other_bore``, or holds none: nothing binds the callout to the
    hole, so the reply is invalid, no PDF is written, and the limits stay unknown."""
    project = _project(tmp_path, FIT)
    _unsized_hole(project, size)
    _fit(project, _limits(_KNOWN))
    kernel = _painting("+0.012/0", measures=measures or "hole")
    if measures is None:
        painting = kernel.answer
        assert painting is not None
        kernel = Drawing(answer=lambda request: replace(painting(request), annotations=None))

    done, _ = _built(project, kernel)

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert why in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["reason"]) == ("unknown", "check.not_run")


@pytest.mark.parametrize("size", ["general", "interface"])
def test_a_diameter_added_for_a_fit_by_a_provider_without_fit_diameter_is_never_credited(
    tmp_path: Path, size: str
) -> None:
    """PR #1527 delta review, P2: the sheet paints the hole's sourced fit exactly under ``hole_diameter`` and its
    annotation model binds it to the hole, but the provider negotiated no ``fit-diameter``: the reply is invalid,
    no PDF is written, and the limits stay unknown."""
    project = _project(tmp_path, FIT)
    _unsized_hole(project, size)
    _fit(project, _limits(_KNOWN))
    kernel = replace(_painting("+0.012/0"), negotiated=frozenset({"progress"}))

    done, _ = _built(project, kernel)

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert (
        "adds the diameter hole_diameter for a fit, from a provider that didn't negotiate fit-diameter"
        in (sheet["message"])
    )
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["reason"]) == ("unknown", "check.not_run")


def test_a_fit_on_a_size_the_table_gives_needs_no_fit_diameter(tmp_path: Path) -> None:
    """The hole's fit follows the table's own ``hole_diameter``, so the kernel adds no diameter and a provider
    without ``fit-diameter`` is credited as before."""
    project = _project(tmp_path, FIT)
    _fit(project, _limits(_KNOWN))

    done, _ = _built(project, replace(_painting("+0.012/0"), negotiated=frozenset()))

    assert _sheets(done)["BRK-0001"] == ("pass", None)


def _no_hole_diameter(request: KernelDrawSheetInput) -> KernelSheet:
    """The fixture's sheet with nothing painted for ``hole_diameter``, as a provider that added no diameter."""
    sheet = drawn(request)
    sheet["items"] = [each for each in sheet["items"] if each.get("owner") != "hole_diameter"]
    return KernelSheet("kernel-build123d", sheet=sheet)


_ADDED_UNPAINTED = {
    "no-fit-text": (_painting(None), "after its size hole_diameter: '\u23006'"),
    "no-unconfirmed": (_painting("+0.012/0"), "after its size hole_diameter: '\u23006 +0.012/0'"),
    "no-diameter": (Drawing(answer=_no_hole_diameter), "after its size hole_diameter: 0 values"),
}


@pytest.mark.parametrize("size", ["general", "interface"])
@pytest.mark.parametrize(("kernel", "why"), _ADDED_UNPAINTED.values(), ids=_ADDED_UNPAINTED.keys())
def test_a_sheet_that_doesn_t_paint_the_fit_on_the_diameter_the_kernel_adds_is_never_credited(
    tmp_path: Path, size: str, kernel: Drawing, why: str
) -> None:
    """A sheet whose added ``hole_diameter`` paints no fit, limits without "unconfirmed" when their source isn't
    known, or isn't painted at all, is no reply: the fit the request sent is never credited."""
    project = _project(tmp_path, FIT)
    _unsized_hole(project, size)
    _fit(project, _limits(None))

    done, _ = _built(project, kernel)

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "kernel.reply_invalid")
    assert f"paints no fit IF-001 {why}" in sheet["message"]
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["reason"]) == ("unknown", "check.not_run")


def test_a_fit_on_a_size_no_dimension_gives_whose_added_id_the_table_takes_plans_no_sheet(
    tmp_path: Path,
) -> None:
    """The table's ``hole_diameter`` is the base's thickness, so the diameter that would carry the hole's fit has no
    id of its own: BRK-0001 plans no sheet and is ``drawing.unsupported``."""
    project = _project(tmp_path, FIT)
    taken = '  { id = "hole_diameter", operation = "thickness", features = ["base_bottom_face", "base_top_face"] },\n'
    _edit(project, "parts/BRK-0001/part.toml", _HOLE_DIAMETER, taken)
    _fit(project, _limits(_KNOWN))

    done, kernel = _built(project)

    assert kernel.drawn_parts == ["BRK-0002"]
    assert _sheets(done)["BRK-0001"] == ("unknown", "drawing.unsupported")
    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert sheet["report"] == {"interface": "IF-001", "feature": "hole"}
    assert "takes the id of the diameter that would carry the fit" in sheet["message"]
    assert "drawings/BRK-0001.pdf" not in done.planned


def test_a_refused_sheet_leaves_its_limits_not_run(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, _limits('"ISO 286-2, table 2"'))
    refusal = (error("drawing.sheet_too_small", "drawings/BRK-0001.pdf", "no sheet of A4 holds it"),)
    kernel = Drawing(answer=lambda request: KernelSheet("kernel-build123d", findings=refusal, refused=True))

    done, _ = _built(project, kernel)

    result = _checks(done, "drawing.limit_source")["BRK-0001/IF-001"]
    assert (result["status"], result["reason"]) == ("unknown", "check.not_run")


def test_an_open_texture_publishes_the_sheet_and_reads_unknown_naming_the_record_s_reason(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    _edit(project, "parts/BRK-0001/part.toml", _TEXTURE, f'[drawing.surface_texture]\nopen = "{_OPEN}"')

    done, _ = _built(project)
    attached = _attach(project, done)

    sheet = _checks(done, "drawing.sheet")["BRK-0001"]
    assert (sheet["status"], sheet["reason"], sheet["report"]["texture_open"]) == (
        "unknown",
        "drawing.texture_open",
        _OPEN,
    )
    assert _OPEN in sheet["message"]
    assert _sheets(done)["BRK-0002"] == ("pass", None)
    assert attached.outcome == ATTACHED
    tree = _tree(project, attached)
    for pn in ("BRK-0001", "BRK-0002"):
        assert _blob(tree, f"drawings/{pn}.pdf") == (done.job.folder / "drawings" / f"{pn}.pdf").read_bytes()
    present = _checks(done, "outputs_present")["project"]
    assert present["status"] == "pass"


def test_an_auto_scale_s_report_names_the_scale_and_that_auto_chose_it(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _edit(project, "parts/BRK-0001/part.toml", 'scale = "2:1"', 'scale = "auto"')

    done, _ = _built(project)

    report = _checks(done, "drawing.sheet")["BRK-0001"]["report"]
    assert (report["scale"], report["scale_chosen_by"]) == ("2:1", "auto")
    assert _checks(done, "drawing.sheet")["BRK-0002"]["report"]["scale_chosen_by"] == "table"


def _prepared(project: World, version: str) -> Prepared:
    found = prepare(project.open(), version)
    assert isinstance(found, Prepared), found
    return found


def test_release_prepare_lists_the_open_texture_and_the_unconfirmed_limit_apart_and_the_waived_release_ships_both_sheets(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, _limits(f'{{ status = "unknown", reason = "{_UNKNOWN}" }}'))
    _edit(project, "parts/BRK-0001/part.toml", _TEXTURE, f'[drawing.surface_texture]\nopen = "{_OPEN}"')
    version, _ = _version(project)
    done, _ = _build(project, version, _painting("+0.012/0 unconfirmed"))
    _attach(project, done)

    prepared = _prepared(project, version)

    waivable = {(pair.check, pair.subject): pair.reasons for pair in prepared.view.waivable}
    assert waivable[("drawing.sheet", "BRK-0001")] == ["drawing.texture_open"]
    assert waivable[("drawing.limit_source", "BRK-0001/IF-001")] == ["drawing.limit_unconfirmed"]
    shipped = {entry.path for entry in prepared.view.payload}
    assert {"drawings/BRK-0001.pdf", "drawings/BRK-0002.pdf"} <= shipped
    waivers = [
        ReleaseWaiver(check=pair.check, subject=pair.subject, reason="accepted for the bench prototype")
        for pair in prepared.view.waivable
    ]
    approval = Approval(
        version=version,
        view_sha256=prepared.view_sha256,
        by="Sjors",
        channel="chat",
        quote="Release it with those waivers",
        waivers=waivers,
    )
    approved = approve(project.open(), approval)
    assert isinstance(approved, Approved), approved
    assert {"drawings/BRK-0001.pdf", "drawings/BRK-0002.pdf"} <= {
        each.path for each in approved.approval.payload
    }

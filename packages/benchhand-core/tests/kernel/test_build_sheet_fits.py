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

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelDrawSheetInput
from benchhand_contracts.models.release.view_schema import ReleaseWaiver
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


def _painting(suffix: str | None) -> Drawing:
    """The in-process kernel, its sheet's hole diameter painted with ``suffix`` after it, as a provider that draws
    the request's fit does; None paints none."""

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request)
        for item in sheet["items"]:
            if (
                suffix
                and item["kind"] == "text"
                and item["owner"] == "hole_diameter"
                and item["role"] == "value"
            ):
                item["text"] = f"{item['text']} {suffix}"
                box = item["box"]
                box["x1"] = round(box["x0"] + len(item["text"]) * ADVANCE_EM * item["size_mm"], 4)
        return KernelSheet("kernel-build123d", sheet=sheet)

    return Drawing(answer=answer)


def _built(project: World, kernel: Drawing | None = None) -> tuple[BuildDone, Drawing]:
    version, _ = _version(project)
    return _build(project, version, kernel)


def test_a_designation_sends_the_hole_its_own_class_and_no_limit_values(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    _fit(project, 'fit = { hole = "a", designation = "6 H7/g6" }')

    done, kernel = _built(project, _painting("H7"))

    assert _fits(kernel) == {
        "BRK-0001": [{"feature": "hole", "interface": "IF-001", "class": "H7"}],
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

    assert _fits(kernel)["BRK-0001"] == [{"feature": "hole", "interface": "IF-001", "class": "H7"}]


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

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet section of the report (design-v8.7 §§6 Sheet metal, 10; M4.16, bead bhn-hdcaj.16): each matched sheet
result of a sheet part with what a release needs of it, the K with its row, convention and source, the bend order
flatmat proposes with what its model leaves out, and the flat pattern with its bend table, in ``report.json`` and in
the PDF. The results are the sheet plugin's over ``sheet-bracket``'s BRK-0001, from the real provider's recorded
answers (``process/sheet_unfolds.json``)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_core.process.sheet.plugin import held
from benchhand_core.report import (
    JSON_PATH,
    PDF_PATH,
    BuildOutcome,
    ReportRefusedError,
    build_report,
    render_report,
)
from process.sheet_support import FIXTURES
from process.test_sheet import ran

from report.test_report import _built, _query, _revisions

PN = "BRK-0001"
COUPON_ROW = "the row for dc01, 2 mm, straight-88 and v12: coupon three 90° coupons, 2026-12-20"
LEFT_OUT = (
    "the bend zones, formed features, springback, the back gauge, the operator's hands, "
    "hems, joggles and lances, which it sets aside"
)


def _report(
    case: str, tmp_path: Path, edit: Callable[[CheckResult], CheckResult] | None = None
) -> BuildReport:
    """The report of a build of ``sheet-bracket`` whose sheet plugin judged BRK-0001 as the recorded ``case``."""
    root = tmp_path / "sheet-bracket"
    shutil.copytree(FIXTURES / "sheet-bracket", root)
    _, run, _ = ran(case, tmp_path / "tree")
    checks: list[CheckResult] = list(run.results)
    if edit is not None:
        checks = [edit(each) for each in checks]
    return build_report(root, BuildOutcome(_built(root), checks), _revisions(root), "0.1.0")


def test_the_report_shows_each_sheet_check_and_waiver_required_for_the_bend_sequence(tmp_path: Path) -> None:
    """Each of BRK-0001's seven sheet results is in the report in the plugin's order, with what a release needs of
    it: ``sheet.bend_sequence``, a proposal, reads "waiver required" in the PDF, and the report names no waiver."""
    report = _report("bracket-coupon", tmp_path)

    (part,) = report.sheet
    rows = [(c.result.check, c.result.status.value, c.result.reason, c.release.value) for c in part.checks]
    assert rows == [
        ("sheet.unfold", "pass", None, "no waiver needed"),
        ("sheet.k_factor", "pass", None, "no waiver needed"),
        ("sheet.min_flange", "pass", None, "no waiver needed"),
        ("sheet.hole_to_bend", "pass", None, "no waiver needed"),
        ("sheet.bend_relief", "pass", None, "no waiver needed"),
        ("sheet.bend_sequence", "unknown", "bend.sequence_unproven", "waiver required"),
        ("sheet.other_rules", "pass", None, "no waiver needed"),
    ]
    lines = _query(report, "<sheet-check>", "body")
    assert len(lines) == 7
    assert lines[5].startswith(
        "Check sheet.bend_sequence: unknown (bend.sequence_unproven). flatmat proposes"
    )
    assert lines[5].endswith("Release: waiver required.")


def test_a_failed_sheet_check_is_one_no_waiver_clears(tmp_path: Path) -> None:
    report = _report("bracket-flange4", tmp_path)

    needs = {c.result.check: c.release.value for c in report.sheet[0].checks}
    assert needs["sheet.min_flange"] == "no waiver clears it"


def test_the_report_shows_the_k_with_its_row_convention_and_source(tmp_path: Path) -> None:
    """The coupon row's K and, with no matching row, DIN 6935 and why no row matched, each with its convention and
    source, in ``report.json`` and the PDF."""
    coupon = _report("bracket-coupon", tmp_path / "coupon")
    din = _report("bracket-din", tmp_path / "din")

    assert coupon.sheet[0].k is not None and din.sheet[0].k is not None
    assert coupon.sheet[0].k.model_dump(mode="json") == {
        "k": "K 0.42",
        "row": COUPON_ROW,
        "convention": "din",
        "source": "coupon: three 90° coupons, 2026-12-20",
    }
    assert din.sheet[0].k.model_dump(mode="json") == {
        "k": "DIN 6935",
        "row": "no single row of the bend table is for dc01, 2 mm, straight-88 and v12",
        "convention": "din6935",
        "source": "DIN 6935, generic",
    }
    assert _query(coupon, "<sheet-k>", "body") == [
        f"K: K 0.42, convention din, source coupon: three 90° coupons, 2026-12-20. Row: {COUPON_ROW}."
    ]


def test_the_report_shows_the_proposed_bend_order_with_what_the_model_leaves_out(tmp_path: Path) -> None:
    report = _report("bracket-coupon", tmp_path)

    order = report.sheet[0].order
    assert order is not None
    assert order.model_dump(mode="json", include={"order", "unchecked", "nodes"}) == {
        "order": [1, 2],
        "unchecked": [],
        "nodes": 2,
    }
    assert _query(report, "<sheet-order>", "body") == [
        "Proposed bend order: 1, 2 (2 nodes), bends left unchecked: none. It is a proposal, never a pass: "
        f"the model flatmat searches with leaves out {LEFT_OUT}."
    ]


def test_an_order_flatmat_did_not_find_is_no_proposal(tmp_path: Path) -> None:
    """On the fixture's own die no order is searched, so the report proposes none."""
    report = _report("bracket-fixture-brake", tmp_path)

    assert report.sheet[0].order is None
    assert _query(report, "<sheet-order>", "body") == []


def test_the_report_pdf_holds_the_flat_size_and_the_bend_table(tmp_path: Path) -> None:
    report = _report("bracket-coupon", tmp_path)

    flat = report.sheet[0].flat
    assert flat is not None
    assert (flat.flat_size_mm.x, flat.flat_size_mm.y, flat.flat_area_mm2) == (72.922123, 30.0, 2027.622991)
    assert _query(report, "<sheet-flat>", "body") == [
        "Flat pattern: 72.922123 x 30 mm, 2027.622991 mm², from 2 mm sheet, as cut/BRK-0001.dxf and "
        "cut/BRK-0001.bends.json hold it."
    ]
    (table,) = _query(report, "<sheet-bends>", "body")
    assert table == (
        "BendKindDirectionAngle (deg)Inner radius (mm)KAllowance (mm)Deduction (mm)"
        "1bendup9020.424.4610623.538938"
        "2bendup9020.424.4610623.538938"
    )


def test_a_part_whose_unfold_isn_t_a_pass_shows_no_flat_pattern(tmp_path: Path) -> None:
    report = _report("bracket-sharp", tmp_path)

    assert (report.sheet[0].flat, report.sheet[0].k, report.sheet[0].order) == (None, None, None)
    assert _query(report, "<sheet-flat>", "body") == [
        "Flat pattern: none, because sheet.unfold is not a pass."
    ]


def test_a_sheet_report_that_doesn_t_fit_the_contract_refuses_the_report(tmp_path: Path) -> None:
    def broken(result: CheckResult) -> CheckResult:
        if result.check != "sheet.k_factor":
            return result
        return result.model_copy(update={"report": {"k": "K 0.42", "row": "a row"}})

    with pytest.raises(ReportRefusedError, match="^the sheet results of BRK-0001 don't fit the report"):
        _report("bracket-coupon", tmp_path, broken)


def _hem(result: CheckResult) -> CheckResult:
    """``sheet.unfold``'s pass with its bend table a 180 degree hem, as the provider answers one: a bend deduction and
    an outside setback of null."""
    if result.check != "sheet.unfold" or result.report is None:
        return result
    hem = {
        **result.report["bends"][0],
        "kind": "hem",
        "angle": 180.0,
        "bendDeduction": None,
        "outsideSetback": None,
    }
    return result.model_copy(update={"report": {**result.report, "bends": [hem]}})


def test_a_hem_keeps_its_required_null_fields_in_report_json_and_renders_the_pdf(tmp_path: Path) -> None:
    """A hem's ``bendDeduction`` and ``outsideSetback`` are required, nullable fields of the unfold's bend row: the
    emitted ``report.json`` holds both as null and validates, and the PDF sets the deduction as undefined."""
    report = _report("bracket-coupon", tmp_path, _hem)

    rendered = render_report(report)

    (bend,) = json.loads(rendered[JSON_PATH])["sheet"][0]["flat"]["bends"]
    assert (bend["kind"], bend["bendDeduction"], bend["outsideSetback"]) == ("hem", None, None)
    assert {"bendDeduction", "outsideSetback"} <= bend.keys()
    assert BuildReport.model_validate_json(rendered[JSON_PATH]) == report
    assert rendered[PDF_PATH].startswith(b"%PDF")
    (table,) = _query(report, "<sheet-bends>", "body")
    assert table.endswith("undefined"), table


def test_the_sheet_section_is_drawn_from_the_results_it_is_given(tmp_path: Path) -> None:
    """A ``sheet.unfold`` pass the final measurement withdrew, ``unknown`` with ``unfold.cut_missing``, gives a row of
    ``waiver required`` with no flat pattern, whatever report was drawn from the pass before: the section reads
    only the results ``build_report`` is handed, so a report drawn again from the withdrawn results shows it."""

    def withdrawn(result: CheckResult) -> CheckResult:
        return held(result, set())

    report = _report("bracket-coupon", tmp_path, withdrawn)

    (part,) = report.sheet
    unfold = part.checks[0]
    assert (unfold.result.status.value, unfold.result.reason, unfold.release.value) == (
        "unknown",
        "unfold.cut_missing",
        "waiver required",
    )
    assert part.flat is None
    assert "flat" not in json.loads(render_report(report)[JSON_PATH])["sheet"][0]

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report of a build (design-v8.7 §10 Reports and PDF, §14 M4.1): ``report.json`` from the lamp-fdm fixture's
BOM roll-up, parts and identity, ``report/bom.csv`` [C-30, C-10], the customer-furnished table [Q3 (c)], each
expected load case's solve and matched FEA results with the model label [C-31], "safety not assessed" [O28], the
HTML page that embeds the JSON, and the Typst PDF."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepOutput
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.manifest_schema import PartRevision
from benchhand_core.checks.expected import CheckRegistry, Record, expected_set
from benchhand_core.checks.matching import match
from benchhand_core.checks.sweep import sweep_results
from benchhand_core.kernel.document_stage import document_result
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.run import check_project
from benchhand_core.project.load import load_flow, load_part
from benchhand_core.project.manifest import DerivedVersion, derive_version, part_revisions
from benchhand_core.report import (
    BOM_PATH,
    INDEX_PATH,
    JSON_PATH,
    PDF_PATH,
    BuildOutcome,
    ReportRefusedError,
    build_report,
    render_report,
    report_compiler,
    write_report,
)
from checks_support import build_list
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "tests" / "fixtures"
LAMP = FIXTURES / "lamp-fdm"
HINGE = FIXTURES / "hinge-sweep"
HINGE_CLEAR = FIXTURES / "hinge-sweep-clear"
BEAM = FIXTURES / "fea-beam"
BEAM_PART = "parts/BEAM-0001/part.toml"
LABEL = "homogeneous solid model; infill and orientation not modelled"
LMP_0010 = "parts/LMP-0010/part.toml"
UNRESOLVED = 'sourcing = { status = "unresolved"'


def _lamp(tmp_path: Path) -> Path:
    root = tmp_path / "lamp"
    shutil.copytree(LAMP, root)
    return root


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    file = root / relative
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} stands {text.count(old)} times in {relative}"
    file.write_text(text.replace(old, new), encoding="utf-8")


def _drop_line(root: Path, relative: str, start: str) -> None:
    file = root / relative
    lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
    file.write_text("".join(line for line in lines if not line.startswith(start)), encoding="utf-8")


def _revisions(root: Path, previous: dict[str, PartRevision] | None = None) -> dict[str, PartRevision]:
    """Each part's revision as the save derives it from the source at ``root``."""
    capture = {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }
    derived = derive_version(capture)
    assert isinstance(derived, DerivedVersion)
    return part_revisions(derived.part_sources, previous)


def _built(root: Path) -> Built:
    built = load_scene(root, root.name)
    assert isinstance(built, Built), built
    return built


def _matched(root: Path, results: tuple[CheckResult, ...] = ()) -> tuple[CheckResult, ...]:
    """M3.2's matched results of a build of ``root`` whose checks returned ``results``: one per expected pair."""
    pns = [path.parent.name for path in sorted((root / "parts").glob("*/part.toml"))]
    parts = {pn: load_part(root, pn).model for pn in pns}
    assembly = load_assembly(root).model
    record = Record({pn: part for pn, part in parts.items() if part is not None}, assembly)
    return match(expected_set(CheckRegistry(), record, load_flow(root).model), results).results


def _report(
    root: Path,
    analyses: list[AnalysisReport] | None = None,
    checks: tuple[CheckResult, ...] | None = None,
) -> BuildReport:
    matched = _matched(root) if checks is None else checks
    return build_report(root, BuildOutcome(_built(root), matched, analyses or []), _revisions(root), "0.1.0")


def _beam(tmp_path: Path) -> Path:
    """fea-beam with a second load case, ``side``, beside its ``tip``."""
    root = tmp_path / "fea-beam"
    shutil.copytree(BEAM, root)
    side = '\n[[load_case]]\nid = "side"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_end", n = [0.0, 5.0, 0.0] }]\n'
    part = root / BEAM_PART
    part.write_text(part.read_text(encoding="utf-8") + side, encoding="utf-8")
    return root


def _analysis(**fields: Any) -> AnalysisReport:
    level = {"size_mm": 7.2, "nodes": 1180, "max_displacement_mm": 1.31, "max_von_mises_mpa": 5.9}
    base: dict[str, Any] = {
        "part": "BEAM-0001",
        "load_case": "tip",
        "label": LABEL,
        "status": "not_converged",
        "code": "fea.not_converged",
        "levels": [{"level": 1, **level, "nodes_outside_zone": 410}],
        "zone": {"exclude_mm": 5, "features": ["fixed_end", "load_end"]},
    }
    return AnalysisReport.model_validate(base | fields)


CONVERGED = {
    "status": "converged",
    "code": None,
    "levels": [
        {
            "level": 1,
            "size_mm": 7.2,
            "nodes": 1180,
            "max_displacement_mm": 1.335,
            "max_von_mises_mpa": 6.03,
            "nodes_outside_zone": 410,
        },
        {
            "level": 2,
            "size_mm": 4.8,
            "nodes": 3920,
            "max_displacement_mm": 1.36,
            "max_von_mises_mpa": 6.1,
            "nodes_outside_zone": 1630,
        },
    ],
    "loads": [{"feature": "load_end", "applied_n": [0, 0, -10], "resultant_n": [0, 0, -10]}],
    "reaction_n": [0, 0, 10],
    "eligibility": {"eligible": True, "kept_fraction": 0.42},
    "displacement_mm": 1.36,
    "safety_factor": 6.5,
    "regional_safety_factor": 6.6,
}


def _text(node: Any) -> Iterator[str]:
    """The words of a Typst content tree that ``query`` gives, in order."""
    if isinstance(node, list):
        for each in node:
            yield from _text(each)
    elif isinstance(node, dict):
        if node.get("func") == "space":
            yield " "
        yield node.get("text", "")
        for key in ("body", "children", "child"):
            if key in node:
                yield from _text(node[key])


def _query(report: BuildReport, selector: str, field: str) -> list[str]:
    """The text of each element of the PDF's document that ``selector`` finds."""
    found = json.loads(report_compiler(report).query(selector, field=field))
    return ["".join(_text(each)) for each in found]


def _bom_rows(report: BuildReport) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(render_report(report)[BOM_PATH].decode("utf-8"))))


NONE = {"designation": "", "manufacturer": "", "mpn": "", "supplier": ""}


def test_bom_csv_is_the_lamp_roll_up_and_lmp_0010_is_not_orderable() -> None:
    """Each shipped part number once, with the save's revision, the roll-up's quantity, its supply, the authored
    designation, manufacturer, mpn and supplier each in its own column, what a buyer orders and its sourcing status.
    LMP-0010 states unresolved sourcing, so it reads "not orderable": its designation, thread specification and all,
    is kept, and is no order identity [C-30, C-10]. The existing LMP-0003 never ships, so it has no row."""
    assert _bom_rows(_report(LAMP)) == [
        {
            "pn": "LMP-0001",
            "revision": "A",
            "quantity": "1",
            "supply": "make",
            **NONE,
            "order_identity": "",
            "sourcing": "made",
        },
        {
            "pn": "LMP-0004",
            "revision": "A",
            "quantity": "1",
            "supply": "make",
            **NONE,
            "order_identity": "",
            "sourcing": "made",
        },
        {
            "pn": "LMP-0008",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "designation": "Compression limiter CL8000, M4 x 8, brass (E), plain (K)",
            "manufacturer": "SPIROL International Corporation",
            "mpn": "CMPL 4 X 8 EK CL8000",
            "supplier": "",
            "order_identity": "SPIROL International Corporation CMPL 4 X 8 EK CL8000",
            "sourcing": "orderable",
        },
        {
            "pn": "LMP-0009",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "designation": "Headed compression limiter CL8100, M4 x 6, brass (E), plain (K)",
            "manufacturer": "SPIROL International Corporation",
            "mpn": "CMPL 4 X 6 EK CL8100",
            "supplier": "",
            "order_identity": "SPIROL International Corporation CMPL 4 X 6 EK CL8100",
            "sourcing": "orderable",
        },
        {
            "pn": "LMP-0010",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "designation": (
                "Heat-set insert, brass, thread M10x1-6H, L 12.7, OD 12.6 (no catalogue part identified)"
            ),
            "manufacturer": "",
            "mpn": "",
            "supplier": "",
            "order_identity": "",
            "sourcing": "not orderable",
        },
    ]


def test_a_row_takes_the_revision_the_save_derived() -> None:
    """A part whose source changed since the previous version's B is at C in the report and the CSV."""
    previous = {"LMP-0004": PartRevision(source_sha256="0" * 64, rev="B")}
    report = build_report(
        LAMP, BuildOutcome(_built(LAMP), _matched(LAMP)), _revisions(LAMP, previous), "0.2.0"
    )
    assert {row["pn"]: row["revision"] for row in _bom_rows(report)}["LMP-0004"] == "C"


def test_a_bom_part_without_a_revision_refuses_the_report() -> None:
    revisions = _revisions(LAMP)
    del revisions["LMP-0009"]
    with pytest.raises(ReportRefusedError, match="LMP-0009 is in the BOM and has no revision"):
        build_report(LAMP, BuildOutcome(_built(LAMP), _matched(LAMP)), revisions, "0.1.0")


def test_the_supplier_has_its_own_field_and_column_and_orders_nothing(tmp_path: Path) -> None:
    """A supplier is where a part is bought, independent of manufacturer and mpn, so it stands apart and leaves the
    order identity as it was."""
    root = _lamp(tmp_path)
    _edit(
        root,
        "parts/LMP-0008/part.toml",
        'mpn = "CMPL 4 X 8 EK CL8000"\n',
        'mpn = "CMPL 4 X 8 EK CL8000"\nsupplier = "Misumi"\n',
    )
    row = next(each for each in _bom_rows(_report(root)) if each["pn"] == "LMP-0008")
    assert (row["supplier"], row["manufacturer"], row["mpn"]) == (
        "Misumi",
        "SPIROL International Corporation",
        "CMPL 4 X 8 EK CL8000",
    )
    assert row["order_identity"] == "SPIROL International Corporation CMPL 4 X 8 EK CL8000"


def test_a_bought_part_with_no_order_identity_is_not_orderable(tmp_path: Path) -> None:
    """Without its sourcing line, LMP-0010's designation names no part standard, so a buyer has nothing to order."""
    root = _lamp(tmp_path)
    _drop_line(root, LMP_0010, UNRESOLVED)
    row = _report(root).bom[-1]
    assert (row.pn, row.order_identity, row.sourcing.value) == ("LMP-0010", None, "not orderable")


def test_an_eligible_designation_is_the_order_identity(tmp_path: Path) -> None:
    root = _lamp(tmp_path)
    _drop_line(root, LMP_0010, UNRESOLVED)
    _drop_line(root, LMP_0010, "designation = ")
    _edit(root, LMP_0010, 'finish = "Cleaned"\n', 'finish = "Cleaned"\ndesignation = "DIN 471 5x0.6"\n')
    row = _report(root).bom[-1]
    assert (row.pn, row.designation, row.order_identity, row.sourcing.value) == (
        "LMP-0010",
        "DIN 471 5x0.6",
        "DIN 471 5x0.6",
        "orderable",
    )


def test_the_furnished_table_holds_each_existing_part_with_its_ranges(tmp_path: Path) -> None:
    """LMP-0003 is the customer's upper link: its authored ranges and their basis are in report.json, under the
    PDF's heading for customer-furnished equipment [Q3 (c)]."""
    root = _lamp(tmp_path)
    furnished = (
        '\n[furnished]\ndescription = "The customer\'s upper link"\n'
        '[[furnished.ranges]]\ndimension = "hole_pitch"\nmin = 59.8\nmax = 60.2\nunit = "mm"\n'
        'basis = "the customer\'s drawing"\n'
    )
    part = root / "parts/LMP-0003/part.toml"
    part.write_text(part.read_text(encoding="utf-8") + furnished, encoding="utf-8")
    report = _report(root)
    assert [each.model_dump(mode="json", exclude_none=True) for each in report.furnished] == [
        {
            "pn": "LMP-0003",
            "title": "Upper link",
            "description": "The customer's upper link",
            "ranges": [
                {
                    "dimension": "hole_pitch",
                    "min": 59.8,
                    "max": 60.2,
                    "unit": "mm",
                    "basis": "the customer's drawing",
                }
            ],
        }
    ]
    assert "Customer-furnished equipment (not supplied)" in _query(report, "heading", "body")


def test_an_existing_part_without_furnished_ranges_is_still_listed() -> None:
    assert [(each.pn, each.ranges) for each in _report(LAMP).furnished] == [("LMP-0003", [])]


def test_an_unplaced_existing_part_is_furnished_with_all_its_ranges(tmp_path: Path) -> None:
    """Every existing part of the version is customer-furnished, placed or not: LMP-0011, which no occurrence places,
    is listed with each of its 65 ranges, as many as the part contract lets it state (design-v8.7 §2)."""
    root = _lamp(tmp_path)
    ranges = "".join(
        f'[[furnished.ranges]]\ndimension = "d{n}"\nmin = {n}\nmax = {n + 1}\nunit = "mm"\nbasis = "the customer"\n'
        for n in range(65)
    )
    part = root / "parts/LMP-0011/part.toml"
    part.parent.mkdir()
    part.write_text(f'title = "Wall bracket"\nsupply = "existing"\n\n[furnished]\n{ranges}', encoding="utf-8")
    report = _report(root)
    assert [(each.pn, len(each.ranges)) for each in report.furnished] == [("LMP-0003", 0), ("LMP-0011", 65)]
    assert "LMP-0011" not in {row.pn for row in report.bom}
    page = json.loads(_data_script(render_report(report)[INDEX_PATH].decode("utf-8")))
    assert [each["pn"] for each in page["furnished"]] == ["LMP-0003", "LMP-0011"]


def test_the_report_states_safety_not_assessed() -> None:
    """O28: in report.json, and in the PDF's safety block."""
    report = _report(LAMP)
    assert report.safety == "safety not assessed"
    [safety] = _query(report, "<safety>", "body")
    assert safety.endswith("so this report reads: safety not assessed.")


def test_each_expected_load_case_is_listed_with_its_solve_apart_from_its_matched_checks(
    tmp_path: Path,
) -> None:
    """fea-beam with two load cases and a solver report for ``tip`` only. Both cases are in the report: ``tip`` with
    its converged solve and each value labelled with the model's limits [C-31], ``side`` with its solve "not
    assessed". Each case carries M3.2's matched results on its own subject, which, while fea.* is deferred, are
    ``unknown`` with ``check.not_built``: a converged solve is no check status."""
    root = _beam(tmp_path)
    report = _report(root, [_analysis(load_case="tip", **CONVERGED)])
    assert [
        (
            each.part,
            each.load_case,
            None if each.solve is None else each.solve.status.value,
            each.strength.status.value,
            each.strength.reason,
            each.stiffness.status.value,
            each.stiffness.reason,
        )
        for each in report.analyses
    ] == [
        ("BEAM-0001", "side", None, "unknown", "check.not_built", "unknown", "check.not_built"),
        ("BEAM-0001", "tip", "converged", "unknown", "check.not_built", "unknown", "check.not_built"),
    ]
    assert _query(report, "<fea-solve>", "body") == [
        "Solve: not assessed: no solver report exists for this load case.",
        "Solve: converged",
    ]
    assert _query(report, "<fea-value>", "body") == [
        f"Displacement: 1.36 mm ({LABEL})",
        f"Regional safety factor, outside the zones only, not for the whole part: 6.6 ({LABEL})",
    ]
    assert _query(report, "figure", "caption") == [f"Values per mesh level: {LABEL}"]
    assert [line.partition(". ")[0] for line in _query(report, "<fea-check>", "body")] == [
        "Check fea.strength: unknown (check.not_built)",
        "Check fea.stiffness: unknown (check.not_built)",
    ] * 2


def _case_result(check: str, subject: str, status: str, reason: str | None = None) -> CheckResult:
    return CheckResult.model_validate(
        {
            "milestone": "build",
            "check": check,
            "subject": subject,
            "status": status,
            "reason": reason,
            "message": "m",
        }
    )


def test_a_case_takes_the_result_on_its_own_subject(tmp_path: Path) -> None:
    """Each case reads the result on ``<PN>/<case>``, never another case's."""
    root = _beam(tmp_path)
    checks = (
        _case_result("fea.strength", "BEAM-0001/tip", "pass"),
        _case_result("fea.stiffness", "BEAM-0001/tip", "pass"),
        _case_result("fea.strength", "BEAM-0001/side", "unknown", "fea.solver_missing"),
        _case_result("fea.stiffness", "BEAM-0001/side", "unknown", "fea.solver_missing"),
    )
    report = _report(root, [_analysis(load_case="tip", **CONVERGED)], checks)
    assert [
        (each.load_case, each.strength.status.value, each.stiffness.reason) for each in report.analyses
    ] == [
        ("side", "unknown", "fea.solver_missing"),
        ("tip", "pass", None),
    ]


def test_an_expected_fea_pair_without_a_matched_result_refuses_the_report(tmp_path: Path) -> None:
    """A passing result on the project is no result of a case: the report doesn't fall back to it."""
    root = _beam(tmp_path)
    checks = (
        *(each for each in _matched(root) if each.check != "fea.stiffness"),
        _case_result("fea.stiffness", "project", "pass"),
    )
    with pytest.raises(
        ReportRefusedError, match="fea.stiffness on BEAM-0001/side is expected and has no matched"
    ):
        _report(root, [], checks)


def test_a_load_case_id_a_part_repeats_credits_neither_case_and_refuses_the_report(tmp_path: Path) -> None:
    """fea-beam with a second ``tip`` of another force. The save check fails it at the repeat, and the save refuses it
    as no one entity document, but the planner and the report read the source tree: one converged solve of ``tip``
    and one passing result of each check can't be told to be of either case, so each pair fails and the report
    refuses ``BEAM-0001/tip`` instead of crediting two rows."""
    root = tmp_path / "fea-beam"
    shutil.copytree(BEAM, root)
    revisions = _revisions(root)
    twice = '\n[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_end", n = [0.0, 5.0, 0.0] }]\n'
    part = root / BEAM_PART
    part.write_text(part.read_text(encoding="utf-8") + twice, encoding="utf-8")
    schema = {each.check: each for each in check_project(root)}["schema"]
    assert (schema.status.value, schema.reason) == ("fail", "part.load_case_duplicate")
    assert [(each["code"], each["pointer"]) for each in (schema.report or {})["findings"]] == [
        ("part.load_case_duplicate", "/load_case/1/id")
    ]
    refused = derive_version({BEAM_PART: part.read_bytes()})
    assert not isinstance(refused, DerivedVersion)
    assert [(each.code, each.subject) for each in refused.findings] == [("save.invalid", "BEAM-0001/tip")]

    passes = (
        _case_result("fea.strength", "BEAM-0001/tip", "pass"),
        _case_result("fea.stiffness", "BEAM-0001/tip", "pass"),
    )
    checks = _matched(root, passes)

    assert [
        (each.check, each.subject, each.status.value, each.reason)
        for each in checks
        if each.check.startswith("fea.")
    ] == [
        ("fea.strength", "BEAM-0001/tip", "fail", "check.subject_ambiguous"),
        ("fea.stiffness", "BEAM-0001/tip", "fail", "check.subject_ambiguous"),
    ]
    outcome = BuildOutcome(_built(root), checks, [_analysis(load_case="tip", **CONVERGED)])
    with pytest.raises(ReportRefusedError, match="BEAM-0001/tip is ambiguous"):
        build_report(root, outcome, revisions, "0.1.0")


def test_a_solver_report_of_no_expected_case_refuses_the_report(tmp_path: Path) -> None:
    with pytest.raises(ReportRefusedError, match="BEAM-0001/twist, which no made part's load case is"):
        _report(_beam(tmp_path), [_analysis(load_case="twist")])


def test_two_solver_reports_of_one_case_refuse_the_report(tmp_path: Path) -> None:
    with pytest.raises(ReportRefusedError, match="two solver reports name BEAM-0001/tip"):
        _report(_beam(tmp_path), [_analysis(load_case="tip"), _analysis(load_case="tip")])


def test_a_build_with_no_load_case_reads_not_assessed() -> None:
    report = _report(LAMP)
    assert report.analyses == []
    assert _query(report, "<fea-none>", "body") == ["Not assessed: no made part has a load case."]


def _swept(root: Path, *subjects: dict[str, Any]) -> tuple[CheckResult, ...]:
    """M3.2's matched results of a build of ``root``, whose flow lists ``joint_sweep``, with the kernel's sweep reply
    ``subjects`` read against the record's joints."""
    pns = [path.parent.name for path in sorted((root / "parts").glob("*/part.toml"))]
    parts = {pn: load_part(root, pn).model for pn in pns}
    assembly = load_assembly(root).model
    assert assembly is not None
    record = Record({pn: part for pn, part in parts.items() if part is not None}, assembly)
    output = KernelJointSweepOutput.model_validate(
        {
            "operation": "joint_sweep",
            "kernel": {"name": "build123d", "version": "0.14.0"},
            "values": {"subjects": list(subjects)},
        }
    )
    found = sweep_results(assembly.joint or {}, output.values.subjects, ())
    expected = expected_set(CheckRegistry(), record, build_list("joint_sweep")).built("joint_sweep")
    return match(expected, found).results


def _side(joint: str, side: str, **fields: Any) -> dict[str, Any]:
    return {
        "joint": joint,
        "side": side,
        "unit": "deg",
        "deflection_mm": 0.05,
        "samples": 91,
        "left_out": [],
        **fields,
    }


def test_the_sweep_section_lists_the_matched_result_of_each_side_with_its_travel() -> None:
    """hinge-sweep-clear: both sides certified, so each entry is a pass with the travel in degrees, which the page's
    data and the PDF show beside the result's message."""
    checks = _swept(
        HINGE_CLEAR,
        _side("j-001", "low", status="pass", measured=45),
        _side("j-001", "high", status="pass", measured=90),
    )
    report = _report(HINGE_CLEAR, checks=checks)
    assert [
        (each.joint, None if each.side is None else each.side.value, each.result.status.value)
        for each in report.sweeps
    ] == [("j-001", "low", "pass"), ("j-001", "high", "pass")]
    assert [
        (each.result.measured.quantity, each.result.measured.value, each.result.measured.unit.value)
        for each in report.sweeps
        if each.result.measured is not None
    ] == [("travel", 45.0, "deg"), ("travel", 90.0, "deg")]
    json_sweeps = json.loads(render_report(report)[JSON_PATH])["sweeps"]
    assert [each["result"]["measured"]["value"] for each in json_sweeps] == [45.0, 90.0]
    assert [line.rpartition("Travel: ")[2] for line in _query(report, "<sweep-check>", "body")] == [
        "45 deg.",
        "90 deg.",
    ]


def test_a_failing_side_is_listed_with_the_travel_certified_clear_and_an_unknown_one_without() -> None:
    unbounded = [{"a": "moving", "b": "stop-block", "from": 59.984375, "to": 60.0}]
    checks = _swept(
        HINGE,
        _side("j-001", "low", status="unknown", reason="sweep.clearance_unbounded", unbounded=unbounded),
        _side(
            "j-001",
            "high",
            status="fail",
            reason="sweep.collision",
            measured=59.96875,
            collision={"pose": 60.015625, "a": "moving", "b": "stop-block", "overlap_mm3": 1.5},
        ),
    )
    report = _report(HINGE, checks=checks)
    assert [
        (
            each.side.value if each.side else None,
            each.result.status.value,
            each.result.reason,
            each.result.measured is None,
        )
        for each in report.sweeps
    ] == [
        ("low", "unknown", "sweep.clearance_unbounded", True),
        ("high", "fail", "sweep.collision", False),
    ]
    assert report.sweeps[1].result.measured is not None
    assert report.sweeps[1].result.measured.value == 59.96875


def test_a_build_whose_sweep_has_not_run_lists_each_side_unknown_and_each_fixed_joint_not_applicable() -> (
    None
):
    """lamp-fdm: j-003 is revolute and j-007, j-008 and j-009 are fixed, so the report holds all five pairs. While
    the sweep is deferred, a side reads ``check.not_built``, and a fixed joint its declared ``joint.fixed``."""
    assert [
        (
            each.joint,
            None if each.side is None else each.side.value,
            each.result.status.value,
            each.result.reason,
        )
        for each in _report(LAMP).sweeps
    ] == [
        ("j-003", "low", "unknown", "check.not_built"),
        ("j-003", "high", "unknown", "check.not_built"),
        ("j-007", None, "not_applicable", "joint.fixed"),
        ("j-008", None, "not_applicable", "joint.fixed"),
        ("j-009", None, "not_applicable", "joint.fixed"),
    ]


def test_a_side_the_kernel_reply_omits_reads_not_run_in_the_report() -> None:
    """The reply was supplied, so the build ran the sweep: an omitted side is ``check.not_run``, not ``not_built``."""
    report = _report(
        HINGE_CLEAR, checks=_swept(HINGE_CLEAR, _side("j-001", "low", status="pass", measured=45))
    )
    assert [
        (each.side.value if each.side else None, each.result.status.value, each.result.reason)
        for each in report.sweeps
    ] == [("low", "pass", None), ("high", "unknown", "check.not_run")]


def _fixed_only(tmp_path: Path, *joints: str) -> Path:
    """hinge-sweep-clear with its one joint replaced by a fixed joint of each id in ``joints``."""
    root = tmp_path / "fixed-only"
    shutil.copytree(HINGE_CLEAR, root)
    assembly = root / "assembly.toml"
    text = assembly.read_text(encoding="utf-8")
    head = text[: text.index("[joint.j-001]")]
    each = (
        '[joint.{}]\ntype = "fixed"\nparent = "fixed"\nchild = "moving"\n'
        "axis = [1, 0, 0]\norigin = [0, 0, 0]\nnominal = 0\nrange = [0, 0]\n\n"
    )
    assembly.write_text(head + "".join(each.format(joint) for joint in joints), encoding="utf-8")
    return root


def _fixed(joint: str) -> dict[str, Any]:
    return {"joint": joint, "status": "not_applicable", "reason": "fixed_joint"}


def test_an_assembly_with_only_fixed_joints_lists_each_one_not_applicable(tmp_path: Path) -> None:
    root = _fixed_only(tmp_path, "j-001", "j-002")
    report = _report(root, checks=_swept(root, _fixed("j-001"), _fixed("j-002")))
    assert [
        (each.joint, each.side, each.result.status.value, each.result.reason) for each in report.sweeps
    ] == [
        ("j-001", None, "not_applicable", "joint.fixed"),
        ("j-002", None, "not_applicable", "joint.fixed"),
    ]


def test_a_fixed_joint_named_project_keeps_its_joint_where_the_placeholder_has_none(tmp_path: Path) -> None:
    """``project`` is a valid joint id, and it is also the subject of the placeholder pair of a listed ``joint_sweep``
    on a record with no joint. Only the placeholder lacks a joint."""
    root = _fixed_only(tmp_path, "project")
    (real,) = _report(root, checks=_swept(root, _fixed("project"))).sweeps
    assert (real.joint, real.side, real.result.subject, real.result.reason) == (
        "project",
        None,
        "project",
        "joint.fixed",
    )
    assert (
        json.loads(render_report(_report(root, checks=_swept(root, _fixed("project"))))[JSON_PATH])["sweeps"][
            0
        ]["joint"]
        == "project"
    )

    (placeholder,) = _report(BEAM, checks=_matched(BEAM, ()) + _placeholder()).sweeps
    assert (placeholder.joint, placeholder.side, placeholder.result.subject) == (None, None, "project")


def _placeholder() -> tuple[CheckResult, ...]:
    return (
        CheckResult(
            milestone=CheckResultMilestone.build,
            check="joint_sweep",
            subject="project",
            status=CheckResultStatus.unknown,
            reason="check.not_built",
            message="joint_sweep is not built",
        ),
    )


def test_a_build_with_no_joint_reads_the_sweep_not_assessed() -> None:
    report = _report(BEAM)
    assert report.sweeps == []
    assert "Not assessed: the record has no joint to sweep." in _query(report, "<sweep-none>", "body")


def _without_document(checks: tuple[CheckResult, ...]) -> tuple[CheckResult, ...]:
    return tuple(each for each in checks if each.check != "cad.document")


SCOPE = "FreeCAD both writes and reads the document, so its readback checks the document's structure"
NO_TECHDRAW = "the document holds no TechDraw page"


def test_the_pdf_and_the_page_carry_the_cad_document_result_and_say_it_holds_no_techdraw_page() -> None:
    """M4.21: the handover's scope statement is in the rendered report, not only in ``checks.json``."""
    checks = (*_without_document(_matched(BEAM)), document_result("cad/beam.FCStd", None))
    report = _report(BEAM, checks=checks)

    [line] = _query(report, "<document-check>", "body")
    assert line.startswith("Document project: pass.")
    assert SCOPE in line
    assert line.endswith(NO_TECHDRAW)
    assert _query(report, "<document-none>", "body") == []
    rendered = render_report(report)
    on_page = json.loads(_data_script(rendered[INDEX_PATH].decode("utf-8")))["document"]
    assert on_page == json.loads(rendered[JSON_PATH])["document"]
    assert NO_TECHDRAW in on_page["message"]
    assert "FreeCAD document" in rendered[INDEX_PATH].decode("utf-8")


def test_a_build_with_no_document_result_reads_the_document_not_assessed() -> None:
    report = _report(BEAM, checks=_without_document(_matched(BEAM)))

    assert report.document is None
    assert "document" not in json.loads(render_report(report)[JSON_PATH])
    assert _query(report, "<document-none>", "body") == ["Not assessed: this build made no FreeCAD document."]
    assert _query(report, "<document-check>", "body") == []


_DATA_OPEN = '<script id="report-data" type="application/json">'


def _data_script(page: str) -> str:
    """The text of the page's data script, up to the first ``</script>``, where an HTML parser ends it."""
    _, opened, rest = page.partition(_DATA_OPEN)
    assert opened, "the page has no data script"
    return rest.partition("</script>")[0]


def test_the_page_embeds_report_json_whole_even_when_a_title_closes_a_script(tmp_path: Path) -> None:
    """A title holding ``</script>`` stays inside the data script, which reads back as report.json."""
    root = _lamp(tmp_path)
    _edit(root, "parts/LMP-0001/part.toml", 'title = "', 'title = "</script><b>')
    rendered = render_report(_report(root))
    data = _data_script(rendered[INDEX_PATH].decode("utf-8"))
    assert json.loads(data) == json.loads(rendered[JSON_PATH])
    assert json.loads(rendered[JSON_PATH])["bom"][0]["title"].startswith("</script><b>")


def test_write_report_puts_the_four_files_in_the_build_tree(tmp_path: Path) -> None:
    report = _report(LAMP)
    write_report(tmp_path, report)
    rendered = render_report(report)
    assert {path: (tmp_path / path).read_bytes() for path in rendered} == rendered
    assert sorted(rendered) == sorted([JSON_PATH, INDEX_PATH, PDF_PATH, BOM_PATH])
    assert BuildReport.model_validate_json((tmp_path / JSON_PATH).read_bytes()) == report


def test_the_render_opens_no_socket() -> None:
    """Nothing the render runs in Python asks for a host or a connection. The Typst template imports no package,
    which is the only thing Typst downloads."""
    report = _report(LAMP)
    events: list[str] = []
    recording = [True]

    def hook(event: str, _args: tuple[object, ...]) -> None:
        if recording[0] and (event.startswith("socket.") or event.startswith("urllib.")):
            events.append(event)

    sys.addaudithook(hook)
    try:
        render_report(report)
    finally:
        recording[0] = False
    assert events == []


_RENDER_PDF = """
import sys
from pathlib import Path
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_core.report import PDF_PATH, render_report
report = BuildReport.model_validate_json(Path(sys.argv[1]).read_bytes())
Path(sys.argv[2]).write_bytes(render_report(report)[PDF_PATH])
"""


def test_two_clean_runs_give_identical_pdf_bytes(tmp_path: Path) -> None:
    """Two fresh interpreters, which share no Typst cache, set the same report to the same PDF bytes.

    PR tier, about 0.8 s: the byte equality is M4.1's acceptance on every host, and the report PDF ships in each
    release zip, so a PR that makes it vary (a date, a system font) must fail before it merges. The two runs are
    concurrent, so the test costs one interpreter's start and one compile."""
    source = tmp_path / "report.json"
    source.write_bytes(render_report(_report(LAMP))[JSON_PATH])
    outputs = [tmp_path / f"run-{n}.pdf" for n in (1, 2)]
    runs = [subprocess.Popen([sys.executable, "-c", _RENDER_PDF, str(source), str(out)]) for out in outputs]
    assert [run.wait(timeout=60) for run in runs] == [0, 0]
    first, second = (out.read_bytes() for out in outputs)
    assert first.startswith(b"%PDF-")
    assert first == second

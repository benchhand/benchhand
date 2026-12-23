# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report of a build (design-v8.7 §10 Reports and PDF, §14 M4.1): ``report.json`` from the lamp-fdm fixture's
BOM roll-up, parts and identity, ``report/bom.csv`` [C-30, C-10], the customer-furnished table [Q3 (c)], each FEA
value's model label [C-31], "safety not assessed" [O28], the HTML page that embeds the JSON, and the Typst PDF."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.manifest_schema import PartRevision
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.project.manifest import DerivedVersion, derive_version, part_revisions
from benchhand_core.report import (
    BOM_PATH,
    INDEX_PATH,
    JSON_PATH,
    PDF_PATH,
    ReportRefusedError,
    build_report,
    render_report,
    report_compiler,
    write_report,
)

LAMP = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "lamp-fdm"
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
    built = load_scene(root, "lamp-fdm")
    assert isinstance(built, Built), built
    return built


def _report(root: Path, analyses: list[AnalysisReport] | None = None) -> BuildReport:
    return build_report(root, _built(root), _revisions(root), analyses or [], "0.1.0")


def _analysis(**fields: Any) -> AnalysisReport:
    level = {"size_mm": 7.2, "nodes": 1180, "max_displacement_mm": 1.31, "max_von_mises_mpa": 5.9}
    base: dict[str, Any] = {
        "part": "LMP-0004",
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


def test_bom_csv_is_the_lamp_roll_up_and_lmp_0010_is_not_orderable() -> None:
    """Each shipped part number once, with the save's revision, the roll-up's quantity, its supply, what a buyer
    orders and its sourcing status. LMP-0010 states unresolved sourcing, so it reads "not orderable" and its
    designation is no order identity [C-30, C-10]. The existing LMP-0003 never ships, so it has no row."""
    assert _bom_rows(_report(LAMP)) == [
        {
            "pn": "LMP-0001",
            "revision": "A",
            "quantity": "1",
            "supply": "make",
            "order_identity": "",
            "sourcing": "made",
        },
        {
            "pn": "LMP-0004",
            "revision": "A",
            "quantity": "1",
            "supply": "make",
            "order_identity": "",
            "sourcing": "made",
        },
        {
            "pn": "LMP-0008",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "order_identity": "SPIROL International Corporation CMPL 4 X 8 EK CL8000",
            "sourcing": "orderable",
        },
        {
            "pn": "LMP-0009",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "order_identity": "SPIROL International Corporation CMPL 4 X 6 EK CL8100",
            "sourcing": "orderable",
        },
        {
            "pn": "LMP-0010",
            "revision": "A",
            "quantity": "1",
            "supply": "buy",
            "order_identity": "",
            "sourcing": "not orderable",
        },
    ]


def test_a_row_takes_the_revision_the_save_derived() -> None:
    """A part whose source changed since the previous version's B is at C in the report and the CSV."""
    previous = {"LMP-0004": PartRevision(source_sha256="0" * 64, rev="B")}
    report = build_report(LAMP, _built(LAMP), _revisions(LAMP, previous), [], "0.2.0")
    assert {row["pn"]: row["revision"] for row in _bom_rows(report)}["LMP-0004"] == "C"


def test_a_bom_part_without_a_revision_refuses_the_report() -> None:
    revisions = _revisions(LAMP)
    del revisions["LMP-0009"]
    with pytest.raises(ReportRefusedError, match="LMP-0009 is in the BOM and has no revision"):
        build_report(LAMP, _built(LAMP), revisions, [], "0.1.0")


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
    assert (row.pn, row.order_identity, row.sourcing.value) == ("LMP-0010", "DIN 471 5x0.6", "orderable")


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


def test_the_report_states_safety_not_assessed() -> None:
    """O28: in report.json, and in the PDF's safety block."""
    report = _report(LAMP)
    assert report.safety == "safety not assessed"
    [safety] = _query(report, "<safety>", "body")
    assert safety.endswith("so this report reads: safety not assessed.")


def test_each_fea_value_carries_its_model_label() -> None:
    """C-31: the analyses are in report.json by part and load case, and in the PDF each measured value and each
    table of values per level is labelled with the model's limits."""
    analyses = [_analysis(load_case="tip", **CONVERGED), _analysis(part="LMP-0001", load_case="pivot")]
    report = _report(LAMP, analyses)
    assert [(each.part, each.load_case, each.label) for each in report.analyses] == [
        ("LMP-0001", "pivot", LABEL),
        ("LMP-0004", "tip", LABEL),
    ]
    assert _query(report, "<fea-value>", "body") == [
        f"Displacement: 1.36 mm ({LABEL})",
        f"Safety factor: 6.5 ({LABEL})",
    ]
    assert _query(report, "figure", "caption") == [f"Values per mesh level: {LABEL}"] * 2


def test_a_build_with_no_analysis_reads_not_assessed() -> None:
    report = _report(LAMP)
    assert report.analyses == []
    assert _query(report, "<fea-none>", "body") == ["Not assessed: the build ran no static analysis."]


class _Scripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.data: dict[str, str] = {}
        self._id: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._id = dict(attrs).get("id") if tag == "script" else None

    def handle_data(self, data: str) -> None:
        if self._id is not None:
            self.data[self._id] = self.data.get(self._id, "") + data

    def handle_endtag(self, tag: str) -> None:
        self._id = None


def test_the_page_embeds_report_json_whole_even_when_a_title_closes_a_script(tmp_path: Path) -> None:
    """A title holding ``</script>`` stays inside the data script, which reads back as report.json."""
    root = _lamp(tmp_path)
    _edit(root, "parts/LMP-0001/part.toml", 'title = "', 'title = "</script><b>')
    rendered = render_report(_report(root))
    scripts = _Scripts()
    scripts.feed(rendered[INDEX_PATH].decode("utf-8"))
    assert json.loads(scripts.data["report-data"]) == json.loads(rendered[JSON_PATH])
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

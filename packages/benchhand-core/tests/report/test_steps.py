# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly steps of a build's report and its build guide, ``report/assembly.html`` (design-v8.7 §§2, 10, O13;
§14 M4.10, bead bhn-hdcaj.10): the steps in ``report.json``, ``report/index.html`` and ``report/report.pdf``, the
guide set out from them, and the part occurrences each step puts in place and takes out of the scene."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_core.project.assembly import load_assembly
from benchhand_core.report import ASSEMBLY_PATH, INDEX_PATH, JSON_PATH, PDF_PATH, render_report
from benchhand_core.report.guide import render_guide
from benchhand_core.report.steps import report_steps
from project.checks.test_assembly_order import (
    BENCH,
    FRAMED,
    MOUNT_UNIT,
    PLACED_UNIT,
    SEAT_IN_UNIT,
    codes,
    project,
    saved_checks,
    steps,
)
from viewer.test_viewer import needs_browser, probe

from report.test_report import FIXTURES, LAMP, _data_script, _edit, _query, _report

STEPS = FIXTURES / "lamp-fdm-steps"
STEP_IDS = ["heat_set_base_bushing", "place_head", "heat_set_head_bushing", "heat_set_socket_insert"]
INSTRUCTIONS = [
    "Press the bushing in with the iron at the insert's temperature until it sits flush",
    "Set the head's knuckle into the upper link's clevis and hold it there",
    "Press the bushing into the head's counterbore with the iron until its head is seated",
    "Press the lampholder insert into the socket boss with the iron until it sits flush",
]


class _Sections(HTMLParser):
    """Each ``<section>`` of a guide: its id, heading, ``dt`` -> ``dd`` fields and instructions, as the page's text
    reads them."""

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[dict[str, Any]] = []
        self.scripts = 0
        self._tag: str | None = None
        self._term = ""
        self._text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self.scripts += 1
        if tag == "section":
            self.sections.append({"id": dict(attrs)["id"], "heading": "", "fields": {}, "instructions": []})
        if tag in ("h2", "dt", "dd", "li") and self.sections:
            self._tag, self._text = tag, ""

    def handle_data(self, data: str) -> None:
        if self._tag is not None:
            self._text += data

    def handle_endtag(self, tag: str) -> None:
        if tag != self._tag:
            return
        section = self.sections[-1]
        if tag == "h2":
            section["heading"] = self._text
        elif tag == "dt":
            self._term = self._text
        elif tag == "dd":
            section["fields"][self._term] = self._text
        else:
            section["instructions"].append(self._text)
        self._tag = None


def guide_sections(page: bytes) -> _Sections:
    parsed = _Sections()
    parsed.feed(page.decode("utf-8"))
    return parsed


def steps_report(root: Path = STEPS) -> BuildReport:
    return _report(root)


def test_the_report_lists_lamp_fdm_steps_operations_in_sequence_with_what_each_puts_in_place() -> None:
    steps = json.loads(render_report(steps_report())[JSON_PATH])["steps"]

    assert [
        (each["id"], each["kind"], each["part"], each["into"], each["interface"], each["direction"])
        for each in steps
    ] == [
        ("heat_set_base_bushing", "heat_set", "LMP-0008", "LMP-0001", "IF-001", [0.0, 0.0, -1.0]),
        ("place_head", "place", "LMP-0004", "LMP-0003", "IF-006", [0.0, 0.0, -1.0]),
        ("heat_set_head_bushing", "heat_set", "LMP-0009", "LMP-0004", "IF-003", [0.0, -1.0, 0.0]),
        ("heat_set_socket_insert", "heat_set", "LMP-0010", "LMP-0004", "IF-005", [0.0, 0.0, 1.0]),
    ]
    assert [each["instructions"] for each in steps] == [[line] for line in INSTRUCTIONS]
    assert [(each["installs"], each["removes"]) for each in steps] == [
        (["base-bushing"], []),
        (["head"], []),
        (["head-bushing"], []),
        (["head-insert"], []),
    ]


def test_lamp_fdm_has_no_steps_and_its_report_renders_no_guide() -> None:
    rendered = render_report(_report(LAMP))

    assert json.loads(rendered[JSON_PATH])["steps"] == []
    assert ASSEMBLY_PATH not in rendered
    assert _query(_report(LAMP), "<steps-none>", "body") == ["None: the project has no assembly operations."]


def test_the_pdf_and_the_page_list_each_step_in_sequence() -> None:
    report = steps_report()
    rendered = render_report(report)

    assert _query(report, "<step>", "body") == [
        "Step 1, heat_set_base_bushing: heat_set LMP-0008 into LMP-0001 at IF-001 along [0, 0, \u22121].",
        "Step 2, place_head: place LMP-0004 into LMP-0003 at IF-006 along [0, 0, \u22121].",
        "Step 3, heat_set_head_bushing: heat_set LMP-0009 into LMP-0004 at IF-003 along [0, \u22121, 0].",
        "Step 4, heat_set_socket_insert: heat_set LMP-0010 into LMP-0004 at IF-005 along [0, 0, 1].",
    ]
    assert _query(report, "<step-instruction>", "body") == INSTRUCTIONS
    embedded = json.loads(_data_script(rendered[INDEX_PATH].decode("utf-8")))
    assert [each["id"] for each in embedded["steps"]] == STEP_IDS
    assert 'add("h2", "Assembly steps");' in rendered[INDEX_PATH].decode("utf-8")


def test_the_guide_sets_out_each_step_in_sequence_with_its_kind_parts_interface_direction_and_instructions() -> (
    None
):
    parsed = guide_sections(render_report(steps_report())[ASSEMBLY_PATH])

    assert parsed.scripts == 0
    assert [(each["id"], each["heading"]) for each in parsed.sections] == [
        (f"step-{ident}", f"Step {n}: {ident}") for n, ident in enumerate(STEP_IDS, start=1)
    ]
    first = parsed.sections[0]
    assert first["fields"] == {
        "Kind": "heat_set",
        "Part": "LMP-0008, Bushing SPIROL CMPL 4 X 8 EK CL8000",
        "Into": "LMP-0001, Base plate and pivot boss",
        "Interface": "IF-001",
        "Direction": "[0, 0, -1]",
        "Puts in place": "base-bushing",
    }
    assert [each["fields"]["Kind"] for each in parsed.sections] == [
        "heat_set",
        "place",
        "heat_set",
        "heat_set",
    ]
    assert [each["fields"]["Interface"] for each in parsed.sections] == [
        "IF-001",
        "IF-006",
        "IF-003",
        "IF-005",
    ]
    assert [each["instructions"] for each in parsed.sections] == [[line] for line in INSTRUCTIONS]


def test_a_guide_string_that_holds_markup_is_set_as_text(tmp_path: Path) -> None:
    root = tmp_path / "steps"
    shutil.copytree(STEPS, root)
    _edit(
        root,
        "assembly.toml",
        'instructions = ["Set the head',
        'instructions = ["<script>alert(1)</script> Set the head',
    )

    page = render_report(_report(root))[ASSEMBLY_PATH]
    parsed = guide_sections(page)

    assert parsed.scripts == 0
    assert parsed.sections[1]["instructions"][0].startswith("<script>alert(1)</script> Set the head")


def test_the_guide_renders_the_same_bytes_twice_in_fresh_interpreters(tmp_path: Path) -> None:
    source = tmp_path / "report.json"
    source.write_bytes(render_report(steps_report())[JSON_PATH])
    code = (
        "import sys; from pathlib import Path\n"
        "from benchhand_contracts.models.report.report_schema import BuildReport\n"
        "from benchhand_core.report import render_report\n"
        "report = BuildReport.model_validate_json(Path(sys.argv[1]).read_bytes())\n"
        "out = render_report(report)\n"
        "Path(sys.argv[2]).write_bytes(out['report/assembly.html'] + b'\\0' + out['report/report.pdf'])\n"
    )
    outputs = [tmp_path / f"run-{n}" for n in (1, 2)]
    runs = [subprocess.Popen([sys.executable, "-c", code, str(source), str(out)]) for out in outputs]
    assert [run.wait(timeout=60) for run in runs] == [0, 0]
    first, second = (out.read_bytes() for out in outputs)
    assert first.partition(b"\0")[2].startswith(b"%PDF-")
    assert first == second
    assert render_report(steps_report())[PDF_PATH] == first.partition(b"\0")[2]


DOWN = {"direction": [0, 0, -1]}
SEATED = {"acceptance": {"kind": "seated", "features": ["face", "floor"]}}
UNITS = {
    "subassembly": {"arm": {"title": "Arm"}},
    "occurrence": {
        "base": {"pn": "BAS-0001"},
        "cover": {"pn": "COV-0001"},
        "arm-left": {"sub": "arm", "at": [-50, 0, 0]},
        "arm-right": {"sub": "arm", "at": [50, 0, 0]},
        "link": {"pn": "ARM-0001", "parent": "arm"},
        "pin": {"pn": "PIN-0001", "parent": "arm"},
    },
    "operation": [
        {"id": "take_cover_off", "kind": "disassemble", "part": "COV-0001", "into": "BAS-0001", **DOWN},
        {"id": "pin_left", "kind": "insert", "part": "arm@arm-left", "into": "BAS-0001", **DOWN, **SEATED},
        {"id": "place_arms", "kind": "place", "part": "arm", "into": "BAS-0001", **DOWN, **SEATED},
        {
            "id": "seat_pin",
            "kind": "press_fit",
            "part": "@pin",
            "into": "@link",
            "interface": "IF-001",
            **DOWN,
            **SEATED,
        },
        {
            "id": "look",
            "kind": "inspect",
            "part": "BAS-0001",
            "acceptance": {"kind": "inspected", "features": ["top"]},
        },
    ],
}


def test_a_step_names_the_instances_it_installs_and_moves_only_for_its_kind() -> None:
    """A unit placement names the parts of that instance, ``@`` an occurrence each of its instances; a bare unit
    placed twice names no one instance, so its step stays and moves nothing (assembly_order leaves it undecided); a
    disassemble takes its part out, and an inspect moves nothing."""
    steps = report_steps(AssemblyFile.model_validate(UNITS))

    assert [(each.id, each.installs, each.removes) for each in steps] == [
        ("take_cover_off", [], ["cover"]),
        ("pin_left", ["arm-left/link", "arm-left/pin"], []),
        ("place_arms", [], []),
        ("seat_pin", ["arm-left/pin", "arm-right/pin"], []),
        ("look", [], []),
    ]


def test_a_unit_held_by_another_build_is_installed_nowhere_in_the_report_or_the_guide(tmp_path: Path) -> None:
    """The review's case: mount-unit names the unit, which only unit-a inside frame-a holds, so assembly_order leaves
    the step undecided. The report keeps the step with no part in place, and its guide section has no "Puts in place"
    row: the unit's parts aren't credited to the step. PLACED_UNIT, the unit held by the main build, is the control."""
    framed = project(tmp_path / "framed", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), FRAMED)
    [mounted] = [each for each in saved_checks(framed)["assembly_order"] if each.subject == "mount-unit"]
    assert (mounted.status.value, codes(mounted)) == ("unknown", ["order.undecided"])

    rendered = render_report(_report(framed))
    [row] = [each for each in json.loads(rendered[JSON_PATH])["steps"] if each["id"] == "mount-unit"]
    assert (row["part"], row["installs"], row["removes"]) == ("unit", [], [])
    [section] = [
        each for each in guide_sections(rendered[ASSEMBLY_PATH]).sections if each["id"] == "step-mount-unit"
    ]
    assert "Puts in place" not in section["fields"]

    placed = render_report(
        _report(project(tmp_path / "placed", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), PLACED_UNIT))
    )
    [row] = [each for each in json.loads(placed[JSON_PATH])["steps"] if each["id"] == "mount-unit"]
    assert row["installs"] == ["unit-a/bearing", "unit-a/carrier"]
    [section] = [
        each for each in guide_sections(placed[ASSEMBLY_PATH]).sections if each["id"] == "step-mount-unit"
    ]
    assert section["fields"]["Puts in place"] == "unit-a/bearing, unit-a/carrier"


def test_the_guide_labels_hold_and_cure_figures_as_authored() -> None:
    """The guide copies a hold's figures from the record; it doesn't judge them (assembly.hold_short is the save
    check's), so it says they are as authored."""
    hold = {
        "occurrence": {"base": {"pn": "BAS-0001"}},
        "operation": [
            {
                "id": "cure-base",
                "kind": "hold",
                "part": "BAS-0001",
                "duration": {"status": "unknown", "reason": "not measured"},
                "fixture": "bench jig",
                "cure": {"time": {"status": "unknown", "reason": "not measured"}},
            }
        ],
    }
    steps = report_steps(AssemblyFile.model_validate(hold))

    page = render_guide(steps_report().model_copy(update={"steps": steps}))

    [section] = guide_sections(page).sections
    assert section["fields"]["Hold for (as authored)"] == "unknown: not measured"
    assert section["fields"]["Cure (as authored)"].startswith("unknown: not measured")


def test_an_assembly_with_no_operations_has_no_steps() -> None:
    assert report_steps(load_assembly(LAMP).model) == []
    assert report_steps(None) == []


@needs_browser
def test_the_guide_opens_offline_from_a_file_path_with_spaces_and_shows_each_step(tmp_path: Path) -> None:
    """PR-justified: it starts Chrome (about 1 s) because M4.10's acceptance, that the guide opens from a path with
    spaces offline, only a browser can show, and every build of a project with steps ships the page."""
    page = tmp_path / "my lamp v1 (draft)" / "report" / "assembly.html"
    page.parent.mkdir(parents=True)
    page.write_bytes(render_report(steps_report())[ASSEMBLY_PATH])

    opened = probe(page, "--guide")

    assert opened["errors"] == []
    assert set(opened["requests"]) == {"file"}
    assert opened["title"] == "Build guide: Lamp arm 0.1.0"
    assert [each["heading"] for each in opened["sections"]] == [
        f"Step {n}: {ident}" for n, ident in enumerate(STEP_IDS, start=1)
    ]
    assert [dict(each["fields"])["Kind"] for each in opened["sections"]] == [
        "heat_set",
        "place",
        "heat_set",
        "heat_set",
    ]
    assert [each["instructions"] for each in opened["sections"]] == [[line] for line in INSTRUCTIONS]

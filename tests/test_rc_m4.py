# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the M4 gate (tests/test_gate_m4.py) refuses before it credits a release, on records and zips made here, so
the gate's own checks are held without the owner's private record:

- a waiver binds one pair, its status and reason codes, and the record's or the build's evidence for each code; a
  pair it doesn't bind is refused before any approval (tests/_rc_m4.py's `waivers_for`);
- the host's FreeCAD is resolved before the flow isolates its child, so a managed install is passed to the child, and
  `cad.document` is waived only when there is none (`host_freecad`);
- the recipient step fails on a zip without an FDM part's STL, a report or a sheet that is only a PDF header, a blank
  viewer, and an assembly guide without the authored steps (`expected_entries`, `check_pdfs`, `check_viewer`,
  `check_guide`), and reads the text of a PDF Typst wrote."""

from __future__ import annotations

import hashlib
import html
import json
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest
from _rc_m3 import Build, Project
from _rc_m4 import (
    Evidence,
    M4Run,
    Record,
    Waiver,
    authored_steps,
    check_guide,
    check_pdfs,
    check_viewer,
    expected_entries,
    host_freecad,
    unused,
    waivers_for,
    whole_prepare,
)
from _rc_pdf import PdfError, page_texts
from _rc_release import chrome, open_viewer, recipient
from _rc_wheels import ROOT
from benchhand_core.drawing.paint import paint_sheet
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.versions import shipped

SAMPLED = Waiver("fdm.min_feature", "GHA-0001", "unknown", ("wall.sampled",), "sampled above the limit")
SHEET = ROOT / "packages" / "benchhand-core" / "tests" / "drawing" / "fixtures" / "BRK-0001-mixed.sheet.json"
IN_CI = os.environ.get("CI") == "true"
needs_browser = pytest.mark.skipif(
    not (chrome() and (ROOT / "ui" / "viewer" / "node_modules" / "puppeteer-core").is_dir()) and not IN_CI,
    reason="needs a Chrome (PUPPETEER_EXECUTABLE_PATH) and `pnpm install` in ui/",
)


def pair(check: str, subject: str, codes: tuple[str, ...] = (), status: str = "unknown") -> dict[str, Any]:
    return {"check": check, "subject": subject, "status": status, "reasons": list(codes), "message": ""}


def wall(subject: str, measured: float | None, limit: float | None = 0.8) -> dict[str, Any]:
    row: dict[str, Any] = {
        "check": "fdm.min_feature",
        "subject": subject,
        "status": "unknown",
        "reason": "wall.sampled",
    }
    if measured is not None:
        row["measured"] = {"quantity": "wall_thickness", "unit": "mm", "value": measured}
    if limit is not None:
        row["limit"] = {"comparison": "at_least", "quantity": "wall_thickness", "unit": "mm", "value": limit}
    return row


def record(root: Path, parts: dict[str, str], requirements: str = "") -> Path:
    """A record under `root`: each part's `part.toml` text, by PN, and `requirements.toml`."""
    for pn, text in parts.items():
        (root / "parts" / pn).mkdir(parents=True)
        (root / "parts" / pn / "part.toml").write_text(text, encoding="utf-8")
    (root / "requirements.toml").write_text(requirements, encoding="utf-8")
    return root


STEP_PART = 'supply = "make"\nprocess = "fdm"\nstep = "part.step"\n'
MODELLED_PART = 'supply = "make"\nprocess = "fdm"\nmodel = "part.py"\n'


def test_a_wall_waiver_of_one_part_doesnt_clear_the_same_code_on_another(tmp_path: Path) -> None:
    view = {"waivable": [pair("fdm.min_feature", pn, ("wall.sampled",)) for pn in ("GHA-0001", "GHA-0002")]}
    evidence = Evidence(tmp_path, [wall("GHA-0001", 1.0), wall("GHA-0002", 1.0)])

    approved, refused = waivers_for(view, [SAMPLED], evidence)

    assert approved == [{"check": "fdm.min_feature", "subject": "GHA-0001", "reason": SAMPLED.reason}]
    assert refused == ["fdm.min_feature GHA-0002 (unknown ['wall.sampled']): no waiver names it"]


@pytest.mark.parametrize(
    ("row", "why"),
    [
        (wall("GHA-0001", None), "the build states no sampled minimum and limit"),
        (wall("GHA-0001", 1.0, None), "the build states no sampled minimum and limit"),
        (wall("GHA-0001", 0.5), "the sampled minimum 0.5 mm is under the 0.8 mm limit"),
    ],
    ids=["no minimum", "no limit", "under the limit"],
)
def test_a_wall_waiver_needs_a_sampled_minimum_at_or_above_its_limit(
    tmp_path: Path, row: dict[str, Any], why: str
) -> None:
    view = {"waivable": [pair("fdm.min_feature", "GHA-0001", ("wall.sampled",))]}

    approved, refused = waivers_for(view, [SAMPLED], Evidence(tmp_path, [row]))

    assert approved == []
    assert len(refused) == 1 and why in refused[0], refused


def test_a_wall_drawn_at_its_limit_is_waived_through_its_round_off_and_one_a_micron_under_isnt(
    tmp_path: Path,
) -> None:
    """M6.R: the push tube's 0.8 mm nose reads 0.7999999999999999 mm, which the build judges not thin. A minimum a
    float's round-off under the limit counts as at it; one a micron under it is still refused."""
    view = {"waivable": [pair("fdm.min_feature", "GHA-0001", ("wall.sampled",))]}

    at_limit = waivers_for(view, [SAMPLED], Evidence(tmp_path, [wall("GHA-0001", 0.7999999999999999)]))
    under = waivers_for(view, [SAMPLED], Evidence(tmp_path, [wall("GHA-0001", 0.799999)]))

    assert (len(at_limit[0]), at_limit[1]) == (1, [])
    assert under[0] == [] and "under the 0.8 mm limit" in under[1][0], under


class Parts:
    """A server that answers `result.retrieve` with the parts of a cut gate view, in order, and records each call."""

    def __init__(self, parts: list[dict[str, Any]]) -> None:
        self.parts = parts
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, arguments))
        return self.parts.pop(0)


def _view(**lists: list[Any]) -> dict[str, Any]:
    keys = ("checks", "waivable", "failed", "payload", "missing", "mates_with")
    return {"version": "0.1.1", **{key: lists.get(key, []) for key in keys}}


def _part(view: dict[str, Any], handle: str | None, digest: str = "d1", **body: Any) -> dict[str, Any]:
    part: dict[str, Any] = {
        "status": "ok",
        "payload": {"tool": "release.prepare", "whole_status": "ok", "part": 2, **body},
    }
    if view:
        part["payload"]["payload"] = {"view_sha256": digest, "view": view}
    if handle:
        part["truncated"] = {"handle": handle}
    return part


def test_a_cut_gate_view_is_joined_from_every_part_so_a_failed_pair_in_a_later_part_is_read() -> None:
    """M6.R found the seam on gate-test: release.prepare's view came cut (#1629), with `failed` empty in the first
    part, and the M4 flow read the first part as the whole view, so the failure it raised named no failed pair."""
    failed = pair("fdm.min_feature", "GHA-0002", status="fail")
    cut = {
        "status": "ok",
        "payload": {"view_sha256": "d1", "view": _view(waivable=[pair("cad.document", "project")])},
        "truncated": {"handle": "h1"},
    }
    served = Parts(
        [
            _part(_view(waivable=[pair("readback", "GHA-0001")]), "h2"),
            _part(_view(failed=[failed]), None),
        ]
    )

    whole = whole_prepare(served, cut)

    view = whole["payload"]["view"]
    assert view["failed"] == [failed]
    assert [p["check"] for p in view["waivable"]] == ["cad.document", "readback"]
    assert served.calls == [("result.retrieve", {"handle": "h1"}), ("result.retrieve", {"handle": "h2"})]
    assert "truncated" not in whole and cut["payload"]["view"]["failed"] == []


@pytest.mark.parametrize(
    ("part", "why"),
    [
        (_part(_view(), None, lossy=True), "lossy"),
        (_part(_view(), None, digest="d2"), "d2"),
        (_part(_view(), None, whole_status="refused"), "refused"),
    ],
    ids=["lossy", "another digest", "another whole status"],
)
def test_a_part_that_is_lossy_or_of_another_view_is_never_joined(part: dict[str, Any], why: str) -> None:
    cut = {"status": "ok", "payload": {"view_sha256": "d1", "view": _view()}, "truncated": {"handle": "h1"}}

    with pytest.raises(AssertionError, match=why):
        whole_prepare(Parts([part]), cut)


def test_a_waiver_is_refused_for_a_pair_of_another_status_or_codes(tmp_path: Path) -> None:
    warned = Waiver("fdm.material_supported", "GHA-0001", "warn", (), "accepted")
    view = {"waivable": [pair("fdm.material_supported", "GHA-0001", ("material.missing",))]}

    approved, refused = waivers_for(view, [warned], Evidence(tmp_path, []))

    assert (approved, refused) == (
        [],
        ["fdm.material_supported GHA-0001: it is unknown ['material.missing'], its waiver is for warn []"],
    )


REQUIREMENTS = """
[REQ-001]
text = "Stays put."
[REQ-002]
text = "Fits."
status = "not-met"
[REQ-003]
text = "Holds."
quantity = "force"
"""


def test_an_unmeasured_requirement_waiver_needs_a_held_unbound_requirement_not_stated_not_met(
    tmp_path: Path,
) -> None:
    project = record(tmp_path, {}, REQUIREMENTS)
    codes = ("requirement.not_measured",)
    stated = [
        Waiver("requirements_met", req, "unknown", codes, "by inspection")
        for req in ("REQ-001", "REQ-002", "REQ-003", "REQ-004")
    ]
    view = {
        "waivable": [
            pair("requirements_met", req, codes)
            for req in ("REQ-001", "REQ-002", "REQ-003", "REQ-004", "REQ-005")
        ]
    }

    approved, refused = waivers_for(view, stated, Evidence(project, []))

    assert [each["subject"] for each in approved] == ["REQ-001"]
    assert refused == [
        "requirements_met REQ-002 (requirement.not_measured): the record states it not-met",
        "requirements_met REQ-003 (requirement.not_measured): the requirement binds a check (quantity)",
        "requirements_met REQ-004 (requirement.not_measured): the record's requirements.toml holds no such requirement",
        "requirements_met REQ-005 (unknown ['requirement.not_measured']): no waiver names it",
    ]


def features(*pns: str) -> dict[str, Any]:
    rows = [
        {"interface": "IF-001", "occ": pn.lower(), "pn": pn, "feature": "bore", "status": "unread"}
        for pn in pns
    ]
    return {
        "check": "features_present",
        "subject": "project",
        "status": "unknown",
        "report": {"features": rows},
    }


UNREAD = Waiver("features_present", "project", "unknown", ("features.unread",), "STEP imports")
UNREAD_VIEW = {"waivable": [pair("features_present", "project", ("features.unread",))]}


def test_an_unread_feature_waiver_covers_step_imports_only(tmp_path: Path) -> None:
    project = record(tmp_path, {"GHA-0001": STEP_PART, "GHA-0003": MODELLED_PART})

    approved, _ = waivers_for(UNREAD_VIEW, [UNREAD], Evidence(project, [features("GHA-0001")]))
    mixed = features("GHA-0001")
    mixed["report"]["features"].append(
        {"interface": "IF-002", "occ": "m", "pn": "GHA-0003", "feature": "bore", "status": "present"}
    )
    with_present, _ = waivers_for(UNREAD_VIEW, [UNREAD], Evidence(project, [mixed]))
    _, modelled = waivers_for(UNREAD_VIEW, [UNREAD], Evidence(project, [features("GHA-0001", "GHA-0003")]))
    refused_file = {
        "check": "features_present",
        "subject": "project",
        "status": "unknown",
        "report": {"findings": []},
    }
    _, refused = waivers_for(UNREAD_VIEW, [UNREAD], Evidence(project, [refused_file]))

    assert [each["subject"] for each in approved] == ["project"]
    assert with_present == approved
    assert modelled == [
        "features_present project (features.unread): unread features of a part that isn't a STEP import: GHA-0003"
    ]
    assert refused == [
        "features_present project (features.unread): the build lists no feature: the interfaces file is refused or "
        "names none"
    ]


def test_a_waiver_that_names_no_waivable_pair_is_listed() -> None:
    view = {"waivable": [pair("fdm.min_feature", "GHA-0001", ("wall.sampled",))]}
    other = Waiver("fdm.min_feature", "GHA-0002", "unknown", ("wall.sampled",), "")

    assert unused(view, [SAMPLED, other]) == ["fdm.min_feature GHA-0002"]


@pytest.mark.parametrize(
    "case",
    [
        (
            STEP_PART + 'material = "asa"\n',
            "[asa]\nname = 'ASA'\n[asa.fdm]\nnozzle_c = [240, 260]\n",
            "fdm.temperatures",
            "material.missing",
            "asa has an [asa.fdm] table",
        ),
        (
            STEP_PART + "[hints.fdm]\nsupports = 'none'\nnozzle_mm = 0.4\n",
            "",
            "fdm.nozzle_layer",
            "hint.missing",
            "its [hints.fdm] states nozzle_mm",
        ),
    ],
    ids=["a material with its fdm table", "a part that hints a nozzle"],
)
def test_a_material_or_hint_waiver_needs_the_record_to_lack_what_it_says(
    tmp_path: Path, case: tuple[str, str, str, str, str]
) -> None:
    part, materials, check, code, why = case
    project = record(tmp_path, {"GHA-0001": part})
    (project / "materials.toml").write_text(materials, encoding="utf-8")
    waiver = Waiver(check, "GHA-0001", "unknown", (code,), "lacking")

    approved, refused = waivers_for(
        {"waivable": [pair(check, "GHA-0001", (code,))]}, [waiver], Evidence(project, [])
    )

    assert (approved, refused) == ([], [f"{check} GHA-0001 ({code}): {why}"])


def machine(tmp_path: Path) -> Host:
    """A fixture machine with its own home and data folder, an empty PATH and no FREECADCMD."""
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    return Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / ".local" / "share" / "benchhand",
    )


def test_a_managed_freecad_off_path_is_passed_to_the_child_and_its_document_isnt_waived(
    tmp_path: Path,
) -> None:
    host = machine(tmp_path)
    version = shipped().supported()[0]
    folder = host.managed_root / version
    command = folder / "squashfs-root" / "usr" / "bin" / "freecadcmd"
    command.parent.mkdir(parents=True)
    command.write_text(f"#!/bin/sh\necho 'FreeCAD {version}, Libs: {version}R39000'\n", encoding="utf-8")
    command.chmod(0o755)
    install = {
        "version": version,
        "platform": "linux-x86_64",
        "kind": "appimage",
        "url": f"https://example.com/{version}/a.AppImage",
        "sha256": "ab" * 32,
        "freecadcmd": "squashfs-root/usr/bin/freecadcmd",
        "installed_at": "2026-11-30T09:14:02Z",
    }
    (folder / "install.json").write_text(json.dumps(install), encoding="utf-8")

    env, waivers = host_freecad(host)

    assert (env, waivers) == ({"FREECADCMD": str(command.absolute())}, [])


def test_the_document_is_waived_only_on_a_host_with_no_freecad(tmp_path: Path) -> None:
    env, waivers = host_freecad(machine(tmp_path))

    assert env == {}
    assert [(w.check, w.subject, w.status, w.codes) for w in waivers] == [
        ("cad.document", "project", "unknown", ("fcstd.freecad_missing",))
    ]


def test_a_zip_without_an_fdm_part_s_stl_fails_the_recipient_step(tmp_path: Path) -> None:
    checks = json.dumps({"checks": []}).encode()
    build = Build("0.1.0", "c0ffee", "job", {}, tmp_path, {"outputs": []}, checks, {})
    files = ["index.html", "report.pdf", "bom.csv", "viewer.html", "step/product.step", "env/lock.txt"]
    files += ["step/GHA-0001.step", "print/GHA-0001.3mf", "print/hints.json"]
    run = M4Run(
        tmp_path,
        Project({"GHA-0001": "fdm"}, ["GHA-0001"], {}, []),
        None,
        {},
        builds={"A": build},
        record=Record([], False, [], {"GHA-0001": "make"}),
        recipient={"files": files},
    )

    assert sorted(expected_entries(run) - set(files)) == ["print/GHA-0001.stl"]


def release(tmp_path: Path, entries: dict[str, bytes]) -> Path:
    """A zip of `entries`, its manifest listing each with its sha256 and size, approved and with no waiver."""
    listed = [
        {"path": path, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        for path, data in entries.items()
    ]
    manifest = {"entries": listed, "waivers": [], "approval": {"by": "the M4 gate"}}
    zip_path = tmp_path / "release.zip"
    with zipfile.ZipFile(zip_path, "w") as written:
        written.writestr("manifest.json", json.dumps(manifest))
        for path, data in entries.items():
            written.writestr(path, data)
    return zip_path


def test_a_typst_sheet_is_read_as_its_pages_and_text() -> None:
    pages = page_texts(paint_sheet(json.loads(SHEET.read_text(encoding="utf-8"))))

    assert len(pages) == 1
    assert "BRK-0001" in pages[0]


def test_a_report_that_is_only_a_pdf_header_fails_the_recipient_step(tmp_path: Path) -> None:
    sheet = paint_sheet(json.loads(SHEET.read_text(encoding="utf-8")))
    zip_path = release(tmp_path, {"report.pdf": b"%PDF-1.7\n", "drawings/BRK-0001.pdf": sheet})

    found = recipient(zip_path, tmp_path)

    assert found["heads"]["report.pdf"].startswith(b"%PDF-".hex())
    assert found["pdfs"]["drawings/BRK-0001.pdf"]["pages"][0]
    with pytest.raises(PdfError):
        page_texts(b"%PDF-1.7\n")
    with pytest.raises(
        AssertionError, match=r"PDFs the recipient can't open: \{'report.pdf': 'PdfError: no startxref"
    ):
        check_pdfs(found, "0.1.0", ["BRK-0001"])


@needs_browser
@pytest.mark.timeout(180)
def test_a_blank_viewer_fails_the_recipient_step(tmp_path: Path) -> None:
    """PR-justified: it starts Chrome, since only a browser shows that the viewer the recipient opens shows nothing."""
    zip_path = release(tmp_path, {"viewer.html": b"<!doctype html><title>viewer</title><body></body>"})
    found = recipient(zip_path, tmp_path)

    viewer = open_viewer(Path(found["folder"]) / "viewer.html")

    assert viewer["exit"] != 0
    with pytest.raises(AssertionError, match="the viewer didn't open"):
        check_viewer(viewer, ["GHA-0001"])


def test_a_sheet_that_is_only_a_pdf_header_fails_the_recipient_step(tmp_path: Path) -> None:
    """PR #1742 review (P1 #3): the report opens and names the version and its part, and the sheet's bytes match the
    manifest, but the sheet is a PDF header alone: the recipient can't open it, so the step fails."""
    report = paint_sheet(json.loads(SHEET.read_text(encoding="utf-8")))
    for name in ("intact", "header"):
        (tmp_path / name).mkdir()
    intact = release(tmp_path / "intact", {"report.pdf": report, "drawings/BRK-0001.pdf": report})
    header = release(tmp_path / "header", {"report.pdf": report, "drawings/BRK-0001.pdf": b"%PDF-1.7\n"})

    check_pdfs(recipient(intact, tmp_path / "intact"), "0.1.0", ["BRK-0001"])
    found = recipient(header, tmp_path / "header")

    assert found["mismatched"] == []
    with pytest.raises(AssertionError, match=r"PDFs the recipient can't open: \{'drawings/BRK-0001.pdf'"):
        check_pdfs(found, "0.1.0", ["BRK-0001"])


STEPS = [
    {"id": "place_head", "instructions": ["Set the head's knuckle into the upper link's clevis & hold it"]},
    {"id": "heat_set_base_bushing", "instructions": ["Press the bushing in until it sits flush"]},
]
"""Two authored steps, one with characters the guide escapes."""


def guide(steps: list[dict[str, Any]]) -> bytes:
    """An ``assembly.html`` with a section for each of ``steps``, as benchhand_core.report.guide writes it."""
    sections = "".join(
        f'<section id="step-{step["id"]}">\n<h2>Step {number}: {step["id"]}</h2>\n<ol>\n'
        + "".join(f"<li>{html.escape(told)}</li>\n" for told in step["instructions"])
        + "</ol>\n</section>\n"
        for number, step in enumerate(steps, start=1)
    )
    return f"<!doctype html><title>Assembly</title><h1>Assembly</h1>\n{sections}".encode()


def test_a_guide_without_the_authored_steps_fails_the_recipient_step(tmp_path: Path) -> None:
    """PR #1742 review (P1 #3): an ``assembly.html`` whose bytes match the manifest but which holds no step, or
    a step without its instructions, fails; the guide with every step and instruction passes."""
    for name in ("intact", "empty", "silent"):
        (tmp_path / name).mkdir()
    intact = recipient(release(tmp_path / "intact", {"assembly.html": guide(STEPS)}), tmp_path / "intact")
    empty = recipient(release(tmp_path / "empty", {"assembly.html": guide([])}), tmp_path / "empty")
    untold = [STEPS[0], {**STEPS[1], "instructions": []}]
    silent = recipient(release(tmp_path / "silent", {"assembly.html": guide(untold)}), tmp_path / "silent")

    check_guide(intact, STEPS)
    assert empty["mismatched"] == silent["mismatched"] == []
    with pytest.raises(
        AssertionError, match="steps the assembly guide lacks: \\['place_head', 'heat_set_base"
    ):
        check_guide(empty, STEPS)
    with pytest.raises(AssertionError, match="instructions the assembly guide lacks: \\[\\('heat_set_base"):
        check_guide(silent, STEPS)


def test_the_authored_steps_are_the_record_s_operations_in_order(tmp_path: Path) -> None:
    lamp = ROOT / "tests" / "fixtures" / "lamp-fdm-full"

    assert [step["id"] for step in authored_steps(lamp)] == [
        "heat_set_base_bushing",
        "bench_head",
        "heat_set_head_bushing",
        "heat_set_socket_insert",
        "place_head",
    ]
    assert authored_steps(tmp_path) == []

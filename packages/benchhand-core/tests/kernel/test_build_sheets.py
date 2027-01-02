# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part sheets in the build: the plan before dispatch, ``drawing.sheet``, ``draw_sheet`` after each part's STEP, the
painter and ``drawings/<PN>.pdf`` in the attached build (design-v8.7 §§2, 10 Part sheets; §14 M4.12; bead
bhn-hdcaj.12).

A saved copy of ``tests/fixtures/bracket-sheet`` (or of ``bracket-sheet-fit``, its overlay on it) is built by the real
``build_version`` on the in-process kernel of ``kernel/test_build_lock.py``, which keeps a launch record, and attached
by the real :func:`~benchhand_core.kernel.attach.attach`. The kernel's ``draw_sheet`` stands in for kernel-build123d's
(M4.11, ``providers/kernel/tests/kernel/test_drawing.py``): it answers with ``tests/drawing/fixtures/BRK-0001.sheet.json``,
the painted list that the real provider drew for BRK-0001, with the part number, the revision and the date of the
request painted in. The painter is the real one (M4.12a), in its child process."""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import re
import shutil
import socket
import tomllib
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import benchhand_contracts
import pygit2
import pytest
import typst
from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import KernelDrawSheetInput
from benchhand_contracts.models.store.build_failed_schema import BuildFailedLog
from benchhand_core.drawing import paint_in_process, paint_sheet, sheet_text
from benchhand_core.kernel import build_job
from benchhand_core.kernel.assemble_stage import HostKernel
from benchhand_core.kernel.attach import ATTACHED, FAILED_LOG, Attached, attach, build_ref, failed_refs
from benchhand_core.kernel.build_evidence import build_evidence
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sheet_stage import KernelSheet, Sheets, layout_action, sheet_of
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project import named_save
from benchhand_core.project.named_save import SaveStopped
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.record.finding import error
from benchhand_core.release.verify import Verified, verify_version
from benchhand_core.release.view import Prepared, prepare
from pdf_support import page_texts
from project.save_support import World, saved, saving_failed_checks, world
from repo_support import CHECKOUT

from kernel.test_build_imported import STEP as IMPORTED_STEP
from kernel.test_build_imported import _imported_part_toml, _step_bytes
from kernel.test_build_job import artifact
from kernel.test_build_lock import Launching
from kernel.test_build_reuse import Accessor

FIXTURES = CHECKOUT / "tests" / "fixtures"
BRACKET = FIXTURES / "bracket-sheet"
FIT = FIXTURES / "bracket-sheet-fit"
SHEET = json.loads((Path(__file__).parents[1] / "drawing" / "fixtures" / "BRK-0001.sheet.json").read_text())
TWO_SHEETS = json.loads(
    (Path(__file__).parents[1] / "drawing" / "fixtures" / "BRK-0001-two-sheets.sheet.json").read_text()
)
"""BRK-0001 with its view ``right`` on sheet 2, as kernel-build123d draws it under ``multi-sheet`` (bead bhn-ap1t7)."""
_BRACKET_CQ = json.loads(
    (
        CHECKOUT / "providers" / "kernel" / "tests" / "fixtures" / "bracket-sheet-cq" / "features.json"
    ).read_bytes()
)
"""The features document kernel-cadquery wrote for ``bracket-sheet``'s BRK-0002, the solid BRK-0001 is too."""


def _bracket_features(pn: str) -> bytes:
    """``pn``'s features document: kernel-cadquery's for the bracket under ``pn``, each face held as a plane, so the
    build finds every feature id the bracket's model emits and no bore or shaft, as the stand-in's text gave none."""
    (entry,) = copy.deepcopy(_BRACKET_CQ["parts"]).values()
    for feature in entry["features"].values():
        for patch in feature["locator"]["patches"]:
            patch["support_type"] = "plane"
    return json.dumps({"format": _BRACKET_CQ["format"], "parts": {pn: entry}}).encode()


ADVANCE_EM = 1233 / 2048
"""DejaVu Sans Mono's advance, which the layout's text boxes are built from."""
_PAINTED = {"pn": "BRK-0001", "revision": "v0.1.0", "date": "2026-12-23"}
"""What the fixture's title block paints, which :func:`drawn` replaces with the request's."""


def drawn(request: KernelDrawSheetInput, source: dict[str, Any] = SHEET) -> dict[str, Any]:
    """The fixture's painted list, or ``source``, as a sheet of ``request``: its part number, revision and date
    painted in on every sheet, each text box sized to its new text as the layout sizes it."""
    sheet = copy.deepcopy(source)
    block = request.title_block
    swaps = {_PAINTED["pn"]: request.pn, _PAINTED["revision"]: block.revision, _PAINTED["date"]: block.date}
    sheet["pn"] = request.pn
    for page in [sheet, *sheet.get("sheets", ())]:
        for each in page["fields"]:
            each["value"] = swaps.get(each["value"], each["value"])
        for item in page["items"]:
            if item["kind"] == "text" and item["text"] in swaps:
                item["text"] = swaps[item["text"]]
                box = item["box"]
                box["x1"] = round(box["x0"] + len(item["text"]) * ADVANCE_EM * item["size_mm"], 4)
    sheet["items"] += flagged_notes(request)
    _views_of(sheet, request)
    return sheet


def _views_of(sheet: dict[str, Any], request: KernelDrawSheetInput) -> None:
    """A one-sheet stand-in whose views aren't the request's made to draw the request's, each a copy of one of its
    own with the request's id, in the request's order: the host holds a reply to the views the table names."""
    asked = [view.id for view in request.drawing.views or ()]
    own = sheet["views"]
    if "sheets" in sheet or [view["id"] for view in own] == asked:
        return
    sheet["views"] = [_copied(own, index) | {"id": view} for index, view in enumerate(asked)]


_BELOW_MM = 140.0
"""How far below its own view a stand-in's second copy of a view stands: under ``right``, clear of every view."""


def _copied(own: Sequence[dict[str, Any]], index: int) -> dict[str, Any]:
    """A copy of ``own``'s view ``index``, round the list again from ``right``, the one with room below it."""
    if index < len(own):
        return copy.deepcopy(own[index])
    view = copy.deepcopy(own[-1])
    box = view["box"]
    box["y0"], box["y1"] = box["y0"] + _BELOW_MM, box["y1"] + _BELOW_MM
    view["origin_mm"][1] += _BELOW_MM
    return view  # type: ignore[no-any-return]


def _text(owner: str, role: str, text: str, at: tuple[float, float]) -> dict[str, Any]:
    x0, y0 = at
    box = {"x0": x0, "x1": round(x0 + len(text) * ADVANCE_EM * 3.5, 4), "y0": y0, "y1": y0 + 3.5}
    return {
        "box": box,
        "kind": "text",
        "owner": owner,
        "role": role,
        "rotated": False,
        "size_mm": 3.5,
        "text": text,
    }


def flagged_notes(request: KernelDrawSheetInput) -> list[dict[str, Any]]:
    """What the drawing provider paints for each note of the request with a ``reference`` (ruling D4): the note in the
    notes list at its number, its 1-based position plus one, and its flag, ``note_flag_<position>``, that number in a
    square frame, in a clear band of the fixture's sheet."""
    items: list[dict[str, Any]] = []
    for index, note in enumerate(request.drawing.notes or ()):
        if note.reference is None:
            continue
        number, top = str(index + 2), 200.0 + 8.0 * index
        items.append(_text("notes", "note", f"{number}. {note.text}", (120.0, top)))
        frame = {"x0": 100.0, "x1": 107.0, "y0": top - 1.75, "y1": top + 5.25}
        owner = f"note_flag_{index + 1}"
        items.append({"box": frame, "kind": "rect", "owner": owner, "role": "frame", "width_mm": 0.35})
        items.append(_text(owner, "note", number, (102.4, top)))
    return items


@dataclass
class Drawing(Launching):
    """:class:`Launching` that also serves ``draw_sheet`` as kernel-build123d, recording each request: by
    :func:`drawn`, or by ``answer`` when a test gives one."""

    drawings: list[tuple[Path, KernelDrawSheetInput]] = field(default_factory=list)
    answer: Callable[[KernelDrawSheetInput], KernelSheet] | None = None
    negotiated: frozenset[str] = frozenset({"fit-diameter"})
    """The features its provider negotiated with the host, stamped on each reply as ``HostKernel.draw_sheet`` does."""

    def draw_sheet(self, out_dir: Path, request: KernelDrawSheetInput) -> KernelSheet:
        self._dispatch("kernel-build123d")
        self.drawings.append((out_dir, request))
        reply = (
            self.answer(request)
            if self.answer is not None
            else KernelSheet("kernel-build123d", sheet=drawn(request))
        )
        return replace(reply, features=self.negotiated)

    def _files(self, kernel: Any, out_dir: Path, part: Any) -> list[Any]:
        """The stand-in's files, with each bracket's features document (:func:`_bracket_features`): the build looks
        a clearance note's feature up in it."""
        files = super()._files(kernel, out_dir, part)
        if part.pn not in ("BRK-0001", "BRK-0002"):
            return files
        path = part.outputs.model_dump(by_alias=True, exclude_none=True)["features"]
        features = artifact(out_dir, path, "features", _bracket_features(part.pn))
        return [features if each.role == "features" else each for each in files]

    @property
    def drawn_parts(self) -> list[str]:
        return [request.pn for _, request in self.drawings]


def _project(tmp_path: Path, *overlays: Path) -> World:
    """A repository holding a copy of ``bracket-sheet`` with each of ``overlays`` copied over it."""
    folder = tmp_path / "source"
    shutil.copytree(BRACKET, folder, ignore=shutil.ignore_patterns("__pycache__"))
    for overlay in overlays:
        shutil.copytree(overlay, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    return world(tmp_path, source=folder)


def _build(
    project: World,
    version: str,
    kernel: Drawing | None = None,
    paint: Callable[..., bytes] = paint_sheet,
    parts: Sequence[str] | None = None,
) -> tuple[BuildDone, Drawing]:
    kernel = kernel or Drawing()
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), parts, processes=processes, sheets=Sheets(kernel, paint))
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone), done
    return done, kernel


def _attach(project: World, done: BuildDone) -> Attached:
    attached = attach(project.open(), done)
    assert isinstance(attached, Attached), attached
    return attached


def _sheets(done: BuildDone) -> dict[str, tuple[str, str | None]]:
    """Each ``drawing.sheet`` result ``checks.json`` holds, by subject: its status and reason."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {
        each["subject"]: (each["status"], each.get("reason"))
        for each in checks
        if each["check"] == "drawing.sheet"
    }


def _check(done: BuildDone, name: str) -> dict[str, Any]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (found,) = [each for each in checks if each["check"] == name]
    return found  # type: ignore[no-any-return]


def _tree(project: World, attached: Attached) -> pygit2.Tree:
    commit = pygit2.Repository(str(project.root)).get(attached.commit)
    assert isinstance(commit, pygit2.Commit)
    return commit.tree


def _blob(tree: pygit2.Tree, path: str) -> bytes:
    found = tree[path]
    assert isinstance(found, pygit2.Blob)
    return found.data


def _attachment(pdf: bytes) -> bytes:
    """The bytes of the PDF's one embedded file, inflated."""
    found = re.search(rb"/Length (\d+)/Type/EmbeddedFile/Filter/FlateDecode[^>]*>>>>\nstream\n", pdf)
    assert found is not None
    return zlib.decompress(pdf[found.end() : found.end() + int(found.group(1))])


def _version(project: World, message: str = "the bracket") -> tuple[str, pygit2.Oid]:
    found = saved(project.save(message))
    return found.version, found.version_commit


@pytest.fixture(scope="module")
def bracket(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    project = _project(tmp_path_factory.mktemp("bracket"))
    return project, *_version(project)


@pytest.fixture(scope="module")
def attached(bracket: tuple[World, str, pygit2.Oid]) -> tuple[BuildDone, Drawing, Attached]:
    project, version, _ = bracket
    done, kernel = _build(project, version)
    return done, kernel, _attach(project, done)


def test_an_attached_bracket_sheet_build_holds_both_sheets_as_pdf_a_with_their_painted_lists_attached(
    bracket: tuple[World, str, pygit2.Oid], attached: tuple[BuildDone, Drawing, Attached]
) -> None:
    project, _, commit = bracket
    done, kernel, outcome = attached

    assert not done.failed, done.errors
    assert (outcome.outcome, outcome.ref) == (ATTACHED, build_ref(project.open().project_id, commit))
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}
    assert _check(done, "outputs_present")["status"] == "pass"
    assert {"drawings/BRK-0001.pdf", "drawings/BRK-0002.pdf"} <= set(done.planned)
    tree = _tree(project, outcome)
    asked = {request.pn: request for _, request in kernel.drawings}
    for pn in ("BRK-0001", "BRK-0002"):
        pdf = _blob(tree, f"drawings/{pn}.pdf")
        assert pdf == (done.job.folder / "drawings" / f"{pn}.pdf").read_bytes()
        assert b"<pdfaid:part>3</pdfaid:part>" in pdf
        assert b"<pdfaid:conformance>A</pdfaid:conformance>" in pdf
        assert b"<pdfuaid:part>1</pdfuaid:part>" in pdf
        assert _attachment(pdf).decode() == sheet_text(drawn(asked[pn]))
    receipt = json.loads(_blob(tree, "receipt.json"))
    rows = {row["role"]: row for row in receipt["outputs"]}
    assert rows["drawings/BRK-0001.pdf"]["producer"] == rows["report/report.json"]["producer"]


def test_each_sheet_is_asked_for_from_the_part_s_published_step_its_table_and_the_version_s_semver_and_date(
    bracket: tuple[World, str, pygit2.Oid], attached: tuple[BuildDone, Drawing, Attached]
) -> None:
    project, version, commit = bracket
    done, kernel, _ = attached
    repo = pygit2.Repository(str(project.root))
    date = repo.get(commit).peel(pygit2.Commit).commit_time  # type: ignore[union-attr]
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    steps = {row["role"]: row["sha256"] for row in receipt["outputs"]}

    assert kernel.drawn_parts == ["BRK-0001", "BRK-0002"]
    for out_dir, request in kernel.drawings:
        pn = request.pn
        assert out_dir == done.job.folder / "sheets" / pn / "out"
        assert (request.step.path, request.step.sha256) == (
            str(done.job.folder / "step" / f"{pn}.step"),
            steps[f"step/{pn}.step"],
        )
        assert Path(request.features.path) == done.job.folder / "sheets" / pn / "features.json"
        block = request.title_block
        assert (block.revision, block.material) == (version, "PETG")
        assert block.date == datetime.datetime.fromtimestamp(date, datetime.UTC).date().isoformat()
        table = request.drawing.model_dump(mode="json", by_alias=True, exclude_none=True)
        assert table["sheet"] == {"sizes": ["A4", "A3"], "orientation": "landscape", "scale": "2:1"}


def test_two_clean_builds_give_the_same_sheet_bytes(
    bracket: tuple[World, str, pygit2.Oid], attached: tuple[BuildDone, Drawing, Attached]
) -> None:
    project, version, _ = bracket
    first, _, _ = attached

    again, _ = _build(project, version)

    for pn in ("BRK-0001", "BRK-0002"):
        role = Path("drawings") / f"{pn}.pdf"
        assert (again.job.folder / role).read_bytes() == (first.job.folder / role).read_bytes()


def test_the_painter_renders_a_sheet_with_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every socket refuses, and the sheet is painted as it is with them: the render reads nothing from outside."""

    def refused(*args: Any, **kwargs: Any) -> Any:
        raise OSError("the network is off for this test")

    monkeypatch.setattr(socket, "socket", refused)
    monkeypatch.setattr(socket, "create_connection", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)

    assert paint_in_process(SHEET).startswith(b"%PDF-")


def _wider(sheet: dict[str, Any]) -> None:
    text = next(item for item in sheet["items"] if item["kind"] == "text" and not item["rotated"])
    text["box"]["x1"] += 0.5


def _glyph(sheet: dict[str, Any]) -> None:
    """U+2316, the position symbol, isn't in DejaVu Sans Mono."""
    box = {"x0": 10.0, "y0": 10.0, "x1": 10.0 + ADVANCE_EM * 3.5, "y1": 13.5}
    note = {"kind": "text", "role": "note", "owner": "notes", "text": "\u2316", "size_mm": 3.5, "box": box}
    sheet["items"].append({**note, "rotated": False})


def _changed(change: Callable[[dict[str, Any]], None]) -> Callable[[KernelDrawSheetInput], KernelSheet]:
    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request)
        if request.pn == "BRK-0001":
            change(sheet)
        return KernelSheet("kernel-build123d", sheet=sheet)

    return answer


def _too_small(request: KernelDrawSheetInput) -> KernelSheet:
    """BRK-0001 as M4.11's provider answers it when its sheet sizes are A4 only."""
    if request.pn != "BRK-0001":
        return KernelSheet("kernel-build123d", sheet=drawn(request))
    message = "none of the sheet sizes A4 holds the views and annotations at 2:1"
    refused = error("drawing.sheet_too_small", "draw_sheet", message, subject="draw_sheet")
    return KernelSheet("kernel-build123d", findings=(refused,), refused=True)


_UNSHOWN = (
    "dimension pocket_depth: depth: no orthographic or section view of the sheet sees ramp_face and pocket_floor "
    "edge-on, and the sheet draws no auxiliary view yet"
)  # the kernel's refusal of bracket-sheet-incline without its section (M6.4c)


def _refusing(*codes: str) -> Callable[[KernelDrawSheetInput], KernelSheet]:
    """The kernel refusing BRK-0001's sheet with one finding of each of ``codes``, the first the depth no view
    shows, and drawing BRK-0002's."""

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        if request.pn != "BRK-0001":
            return KernelSheet("kernel-build123d", sheet=drawn(request))
        messages = [_UNSHOWN, "none of the sheet sizes A4 holds the views and annotations at 2:1"]
        found = tuple(
            error(code, "draw_sheet", message, subject="draw_sheet")
            for code, message in zip(codes, messages, strict=False)
        )
        return KernelSheet("kernel-build123d", findings=found, refused=True)

    return answer


def test_a_sheet_the_kernel_can_t_draw_reads_unknown_leaves_the_plan_and_release_prepare_lists_it_for_waiver(
    tmp_path: Path,
) -> None:
    """M6.4c: a kernel refusal whose every finding is ``drawing.unsupported``, as a depth that no view sees edge-on
    is, isn't a failed sheet but one the layer can't draw. BRK-0001's ``drawing.sheet`` is ``unknown`` with
    ``drawing.unsupported`` and the kernel's finding, naming the characteristic; its PDF leaves the plan, so the build
    is whole and attached with BRK-0002's sheet, and ``release.prepare`` lists BRK-0001's sheet for a waiver."""
    project = _project(tmp_path)
    version, _ = _version(project)

    done, _ = _build(project, version, Drawing(answer=_refusing("drawing.unsupported")))
    outcome = _attach(project, done)

    assert not done.failed, done.errors
    assert outcome.outcome == ATTACHED
    assert _sheets(done) == {"BRK-0001": ("unknown", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (sheet,) = [each for each in checks if (each["check"], each["subject"]) == ("drawing.sheet", "BRK-0001")]
    assert sheet["report"] == {"findings": [{"code": "drawing.unsupported", "message": _UNSHOWN}]}
    assert "pocket_depth" in sheet["message"]
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert "drawings/BRK-0001.pdf" not in _tree(project, outcome)
    assert "drawings/BRK-0002.pdf" in _tree(project, outcome)
    prepared = prepare(project.open(), version)
    assert isinstance(prepared, Prepared), prepared
    waivable = {(pair.check, pair.subject): pair.reasons for pair in prepared.view.waivable}
    assert waivable[("drawing.sheet", "BRK-0001")] == ["drawing.unsupported"]


def test_a_kernel_refusal_with_another_finding_beside_drawing_unsupported_still_fails_the_sheet(
    tmp_path: Path,
) -> None:
    """M6.4c: only a refusal that is all ``drawing.unsupported`` reads ``unknown``. One that also holds
    ``drawing.sheet_too_small`` is a failed sheet, as before: ``fail`` with its first finding's code, its PDF missing
    from the plan's outputs, and the build recorded as failed."""
    project = _project(tmp_path)
    version, commit = _version(project)

    done, _ = _build(
        project, version, Drawing(answer=_refusing("drawing.unsupported", "drawing.sheet_too_small"))
    )
    outcome = _attach(project, done)

    assert _sheets(done) == {"BRK-0001": ("fail", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])
    repo = pygit2.Repository(str(project.root))
    assert failed_refs(repo, project.open().project_id, commit) == [outcome.ref]


def _datum_and_unplaced(request: KernelDrawSheetInput) -> KernelSheet:
    """The kernel refusing BRK-0001's sheet as it does an axis datum whose added diameter has no place beside an
    independent linear dimension with none either (review of PR #1819 r1, P1 2)."""
    if request.pn != "BRK-0001":
        return KernelSheet("kernel-build123d", sheet=drawn(request))
    found = (
        error(
            "drawing.unsupported",
            "draw_sheet",
            "datum C: role axis: cap has no diameter for its indicator to stand on: no placement on its views "
            "passes the overlap lint",
            subject="draw_sheet",
        ),
        error("drawing.layout_unplaced", "draw_sheet", _LIP, subject="draw_sheet"),
    )
    return KernelSheet("kernel-build123d", findings=found, refused=True)


def test_an_unstood_datum_beside_an_unplaced_dimension_fails_the_sheet_not_a_waivable_unknown(
    tmp_path: Path,
) -> None:
    """A refusal that holds an axis datum's drawing.unsupported beside an independent drawing.layout_unplaced is a
    hard layout refusal: the sheet is ``fail`` with both findings in its report, never ``unknown`` for a waiver."""
    project = _project(tmp_path)
    version, _ = _version(project)

    done, _ = _build(project, version, Drawing(answer=_datum_and_unplaced))

    assert _sheets(done) == {"BRK-0001": ("fail", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    codes = [each["code"] for each in _sheet_result(done, "BRK-0001")["report"]["findings"]]
    assert codes == ["drawing.unsupported", "drawing.layout_unplaced"]
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])


_KEEP = "keep the design as it is: never change a dimension, a fit or a part to fit the sheet"
_SECOND = (
    "or put views on a second sheet: set multi_sheet = true in [drawing.sheet], or give a view sheet = 2"
)
_LAID_OUT = (
    "lay the sheet out another way: list a larger size in [drawing.sheet] sizes, try another scale or "
    f'scale = "auto", or add a detail view of the crowded feature; {_SECOND}; {_KEEP}'
)  # bead bhn-y9xhv: how to lay the sheet out, never a design change
_UNPLACED = (
    'lay the sheet out another way: try another scale or scale = "auto", or add a detail view of the crowded '
    f"feature; {_SECOND}; {_KEEP}"
)  # review of PR #1819 r1, P2: the placer decides a stated scale's places before any paper, so no larger size
_SEEN = (
    "add a view that sees it: an orthographic view normal_to a face of it, or a section view through it; "
    + _KEEP
)
_ORTHOGRAPHIC = (
    "add an orthographic view that sees it: one normal_to a face of it, or along its axis for a round feature; a "
    f"section view doesn't hold it yet; {_KEEP}"
)
_LIP = "dimension lip: no placement on its views passes the overlap lint"
_HEIGHT = "dimension height: no placement on its views passes the overlap lint"
_POCKET = "note 2: reference pocket: no view sees a face of it, so no flag can stand by it"


def _unplaced(request: KernelDrawSheetInput) -> KernelSheet:
    """The kernel refusing BRK-0001's sheet with every refusal of its one pass (bead bhn-jgkqe), as the walkthrough's
    ring sheet read: two dimensions with no place and a note flag no view sees."""
    if request.pn != "BRK-0001":
        return KernelSheet("kernel-build123d", sheet=drawn(request))
    found = (
        error("drawing.layout_unplaced", "draw_sheet", _LIP),
        error("drawing.layout_unplaced", "draw_sheet", _HEIGHT),
        error("drawing.unsupported", "draw_sheet", _POCKET),
    )
    return KernelSheet("kernel-build123d", findings=found, refused=True)


def test_a_sheet_that_can_t_lay_out_lists_every_refusal_and_says_how_to_lay_it_out_not_how_to_change_the_design(
    tmp_path: Path,
) -> None:
    """Beads bhn-y9xhv and bhn-jgkqe: the walkthrough's agent deleted dimensions and turned a 0.3 mm fit into a
    contact to get a sheet through, one refusal per build. A refused sheet's result lists each of the kernel's
    findings, and each layout finding's action says how to lay the sheet out: another size or scale, a detail view,
    or a second sheet; a feature no view sees asks for a view that sees it. None asks for a design
    change."""
    project = _project(tmp_path)
    version, _ = _version(project)

    done, _ = _build(project, version, Drawing(answer=_unplaced))

    result = _sheet_result(done, "BRK-0001")
    assert (result["status"], result["reason"]) == ("fail", "drawing.layout_unplaced")
    assert result["report"]["findings"] == [
        {"code": "drawing.layout_unplaced", "message": _LIP, "action": _UNPLACED},
        {"code": "drawing.layout_unplaced", "message": _HEIGHT, "action": _UNPLACED},
        {"code": "drawing.unsupported", "message": _POCKET, "action": _SEEN},
    ]
    assert result["message"].endswith(f"; to fix it: {_UNPLACED}")


_ADVICE = {
    "too_small": (
        "drawing.sheet_too_small",
        "none of the sheet sizes A4 holds the views and annotations at 2:1",
        _LAID_OUT,
    ),
    "unplaced_at_a_stated_scale": ("drawing.layout_unplaced", _LIP, _UNPLACED),
    "note_flag": ("drawing.unsupported", _POCKET, _SEEN),
    "diameter_rim": (
        "drawing.layout_unplaced",
        "dimension cap_d: no view draws cap's own rim, so no leader can end on it",
        _SEEN,
    ),
    "frame_rim": (
        "drawing.unsupported",
        "tolerance pos_1: no view draws seat's own rim, so no leader can end on it",
        _SEEN,
    ),
    "edge_note": (
        "drawing.unsupported",
        "feature rim: presentation general_note: no view sees its surface of patches 0, so no flag can mark it for note 2",
        _ORTHOGRAPHIC,
    ),
    "profile_frame": (
        "drawing.unsupported",
        "tolerance shade: no view sees a face of shade_profile, so no leader can end on it",
        _ORTHOGRAPHIC,
    ),
    "detail": (
        "drawing.unsupported",
        "detail d1: no view draws insert_hole as a round feature seen along its axis",
        _ORTHOGRAPHIC,
    ),
}
"""Each layout or unseen refusal with the remedy its path supports (review of PR #1819 r1, P2): a larger size only
for a sheet no size holds, and a section only where a section's kept side can hold the annotation."""


@pytest.mark.parametrize("case", sorted(_ADVICE))
def test_a_layout_refusal_offers_only_a_remedy_its_path_supports(case: str) -> None:
    code, message, action = _ADVICE[case]
    assert layout_action(error(code, "draw_sheet", message)).action == action


def _capped(request: KernelDrawSheetInput) -> KernelSheet:
    """The kernel's reply at its bound of 1,000 findings, parsed as the core reads every draw_sheet reply: 999
    ``drawing.unsupported`` and last the ``drawing.feature_unknown`` the provider keeps past them (M6.4c review)."""
    if request.pn != "BRK-0001":
        return KernelSheet("kernel-build123d", sheet=drawn(request))
    findings = [
        {"code": "drawing.unsupported", "message": f"feature cone_{n:04d}: patch 0 is on a cone"}
        for n in range(999)
    ]
    findings.append(
        {"code": "drawing.feature_unknown", "message": "feature zz_missing: not in features.json"}
    )
    output = {
        "operation": "draw_sheet",
        "kernel": {"name": "build123d", "version": "0.14.0"},
        "values": {"findings": findings},
    }
    return sheet_of(
        "kernel-build123d",
        HookOutcome("fail", "the sheet is refused", result={"output": output}),
        frozenset(),
    )


def test_a_capped_kernel_refusal_that_keeps_a_hard_finding_after_999_unsupported_fails_the_sheet(
    tmp_path: Path,
) -> None:
    """M6.4c review: a refusal past the reply's 1,000 findings keeps its first hard finding in the last place, and
    the core reads that reply as a failed sheet, not one to waive: ``fail``, its PDF missing from the plan's outputs,
    and the build recorded as failed."""
    project = _project(tmp_path)
    version, commit = _version(project)

    done, _ = _build(project, version, Drawing(answer=_capped))
    outcome = _attach(project, done)

    assert _sheets(done) == {"BRK-0001": ("fail", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])
    repo = pygit2.Repository(str(project.root))
    assert failed_refs(repo, project.open().project_id, commit) == [outcome.ref]


def test_a_kernel_refusal_of_a_table_that_names_two_views_by_one_id_fails_the_sheet(tmp_path: Path) -> None:
    """M6.4c review: two views by one id is a table that contradicts itself, ``drawing.table_invalid``, which the
    kernel now reports instead of ``drawing.unsupported``. The core reads it as a failed sheet, never one to waive:
    ``fail``, its PDF missing from the plan's outputs."""
    project = _project(tmp_path)
    version, _ = _version(project)

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        if request.pn != "BRK-0001":
            return KernelSheet("kernel-build123d", sheet=drawn(request))
        message = "views: id top names 2 views; each view needs its own id"
        found = (error("drawing.table_invalid", "draw_sheet", message, subject="draw_sheet"),)
        return KernelSheet("kernel-build123d", findings=found, refused=True)

    done, _ = _build(project, version, _LampDrawing(answer=answer))

    assert _sheets(done) == {"BRK-0001": ("fail", "drawing.table_invalid"), "BRK-0002": ("pass", None)}
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])


def _warning() -> Callable[[Mapping[str, Any]], bytes]:
    """The painter, in process for BRK-0001 with Typst's reply carrying a warning, as no list makes Typst 0.15 warn
    (M4.12a); the patch lasts only while that sheet is painted, so the build's report is set as ever."""
    real = typst.Compiler.compile_with_warnings

    def warns(self: typst.Compiler, *args: Any, **kwargs: Any) -> Any:
        output, _ = real(self, *args, **kwargs)
        return output, [SimpleNamespace(message="a warning of the test")]

    def paint(sheet: Mapping[str, Any]) -> bytes:
        if sheet["pn"] != "BRK-0001":
            return paint_sheet(sheet)
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(typst.Compiler, "compile_with_warnings", warns)
            return paint_in_process(sheet)

    return paint


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("text", "sheet.text_metrics"),
        ("glyph", "sheet.glyph_missing"),
        ("warning", "sheet.typst_warning"),
        ("a4", "drawing.sheet_too_small"),
    ],
)
def test_a_refused_sheet_fails_its_check_leaves_its_pdf_missing_and_the_build_is_recorded_as_failed(
    tmp_path: Path, case: str, code: str
) -> None:
    project = _project(tmp_path)
    version, commit = _version(project)
    answers = {"text": _changed(_wider), "glyph": _changed(_glyph), "a4": _too_small}
    paint = _warning() if case == "warning" else paint_sheet
    kernel = Drawing(answer=answers.get(case))

    done, _ = _build(project, version, kernel, paint)
    outcome = _attach(project, done)

    assert _sheets(done) == {"BRK-0001": ("fail", code), "BRK-0002": ("pass", None)}
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])
    repo = pygit2.Repository(str(project.root))
    project_id = project.open().project_id
    assert failed_refs(repo, project_id, commit) == [outcome.ref]
    assert build_ref(project_id, commit) not in repo.references
    log = BuildFailedLog.model_validate_json(_blob(_tree(project, outcome), FAILED_LOG))
    assert {"output.missing", code} <= {each.code for each in log.findings}
    assert [each.subject for each in log.findings if each.code == code] == ["BRK-0001"]


def test_a_sheet_of_another_revision_is_never_painted_or_credited(tmp_path: Path) -> None:
    project = _project(tmp_path)
    version, _ = _version(project)

    def stale(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(
            request.model_copy(
                update={"title_block": request.title_block.model_copy(update={"revision": "9.9.9"})}
            )
        )
        return KernelSheet("kernel-build123d", sheet=sheet)

    done, _ = _build(project, version, Drawing(answer=stale))

    assert _sheets(done) == {
        "BRK-0001": ("fail", "kernel.reply_invalid"),
        "BRK-0002": ("fail", "kernel.reply_invalid"),
    }
    assert not (done.job.folder / "drawings").exists()


@pytest.mark.parametrize("negotiated", [True, False], ids=["multi-sheet", "older-provider"])
def test_a_drawing_of_two_sheets_is_one_pdf_only_from_a_provider_that_negotiated_multi_sheet(
    tmp_path: Path, negotiated: bool
) -> None:
    """Bead bhn-ap1t7: a reply of two sheets from a provider that negotiated ``multi-sheet`` is painted as one PDF of
    both, and the check names the count; every table dimension is read off whichever sheet paints it. From one that
    didn't, the reply is ``kernel.reply_invalid`` and no PDF is written."""
    project = _project(tmp_path)
    version, _ = _version(project)
    features = frozenset({"fit-diameter", "multi-sheet"} if negotiated else {"fit-diameter"})

    def two(request: KernelDrawSheetInput) -> KernelSheet:
        return KernelSheet("kernel-build123d", sheet=drawn(request, TWO_SHEETS))

    done, kernel = _build(project, version, replace(Drawing(answer=two), negotiated=features))

    pdf = done.job.folder / "drawings" / "BRK-0001.pdf"
    if not negotiated:
        assert _sheets(done)["BRK-0001"] == ("fail", "kernel.reply_invalid")
        assert not pdf.exists()
        return
    assert _sheets(done)["BRK-0001"] == ("pass", None)
    pages = page_texts(pdf.read_bytes())
    assert len(pages) == 2
    for number, page in enumerate(pages, start=1):
        assert "BRK-0001" in page and f"{number}/2" in page, (number, page[:500])
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (sheet,) = [c for c in checks if c["check"] == "drawing.sheet" and c["subject"] == "BRK-0001"]
    assert "painted on 2 sheets on A3 at 2:1" in sheet["message"]
    asked = {request.pn: request for _, request in kernel.drawings}
    assert _attachment(pdf.read_bytes()).decode() == sheet_text(drawn(asked["BRK-0001"], TWO_SHEETS))


def _omitted(sheet: dict[str, Any]) -> None:
    del sheet["sheets"]


def _duplicated(sheet: dict[str, Any]) -> None:
    sheet["views"].append(copy.deepcopy(sheet["sheets"][0]["views"][0]))


def _to_sheet_one(sheet: dict[str, Any]) -> None:
    sheet["views"] += sheet.pop("sheets")[0]["views"]


@pytest.mark.parametrize(
    "change", [None, _omitted, _duplicated, _to_sheet_one], ids=["as-asked", "omitted", "duplicated", "moved"]
)
def test_a_reply_without_each_requested_view_once_on_its_pinned_sheet_is_never_painted(
    tmp_path: Path, change: Callable[[dict[str, Any]], None] | None
) -> None:
    """Bead bhn-ap1t7, PR #1780 review r1: BRK-0001's table pins ``right`` to sheet 2. A reply of both sheets as asked
    is painted; one that leaves ``right`` out, draws it twice or draws it on sheet 1 is ``kernel.reply_invalid`` and
    no PDF is written, however valid its painted list reads."""
    project = _project(tmp_path)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    pinned = '{ id = "right", kind = "orthographic", normal_to = "base_end_face" }'
    assert pinned in part.read_text()
    part.write_text(part.read_text().replace(pinned, pinned[:-2] + ", sheet = 2 }"))
    version, _ = _version(project)

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request, TWO_SHEETS if request.pn == "BRK-0001" else SHEET)
        if change is not None and request.pn == "BRK-0001":
            change(sheet)
        return KernelSheet("kernel-build123d", sheet=sheet)

    features = frozenset({"fit-diameter", "multi-sheet"})
    done, _ = _build(project, version, replace(Drawing(answer=answer), negotiated=features))

    pdf = done.job.folder / "drawings" / "BRK-0001.pdf"
    if change is None:
        assert _sheets(done)["BRK-0001"] == ("pass", None)
        assert pdf.exists()
        return
    assert _sheets(done)["BRK-0001"] == ("fail", "kernel.reply_invalid")
    assert not pdf.exists()


def test_a_sheet_replaced_after_the_build_painted_it_is_never_credited(tmp_path: Path) -> None:
    """While BRK-0002's sheet is painted, BRK-0001's published PDF is rewritten: the measurement doesn't find the
    bytes the build painted, so the sheet reads ``unknown`` and its role counts as missing."""
    project = _project(tmp_path)
    version, _ = _version(project)

    def paint(sheet: Mapping[str, Any]) -> bytes:
        if sheet["pn"] == "BRK-0002":
            (published,) = project.folder.glob(".benchhand/tmp/job-*/drawings/BRK-0001.pdf")
            published.write_bytes(b"%PDF- another writer's file\n")
        return paint_sheet(sheet)

    done, _ = _build(project, version, paint=paint)

    assert _sheets(done) == {"BRK-0001": ("unknown", "build.output_changed"), "BRK-0002": ("pass", None)}
    present = _check(done, "outputs_present")
    assert (present["status"], present["report"]["missing"]) == ("fail", ["drawings/BRK-0001.pdf"])


def _replace_step(project: World, pn: str = "BRK-0001") -> Callable[[Mapping[str, Any]], bytes]:
    """The painter, which rewrites part ``pn``'s published STEP while the other bracket's sheet is painted."""

    def paint(sheet: Mapping[str, Any]) -> bytes:
        if sheet["pn"] != pn:
            (step,) = project.folder.glob(f".benchhand/tmp/job-*/step/{pn}.step")
            step.write_bytes(step.read_bytes() + b"\n")
        return paint_sheet(sheet)

    return paint


def _unlink_after_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove BRK-0001's published PDF as soon as the build has published ``checks.json``."""
    real = build_job.publish_in_job

    def publish(job: Any, path: str, data: bytes) -> Any:
        published = real(job, path, data)
        if path == "checks.json":
            (job.folder / "drawings" / "BRK-0001.pdf").unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", publish)


_LOSSES = {
    "step_replaced": ("BRK-0001", False),
    "pdf_unlinked_after_checks": (None, True),
    "pdf_unlinked_with_no_receipt": ("BRK-0002", True),
}
"""Each loss of BRK-0001's sheet evidence: the part whose STEP is rewritten while the other bracket's sheet is
painted, if any, and whether BRK-0001's PDF is removed right after ``checks.json``."""


def _present(checks: Sequence[Mapping[str, Any]]) -> tuple[str, str | None, list[str]]:
    (present,) = [each for each in checks if each["check"] == "outputs_present"]
    return present["status"], present.get("reason"), present.get("report", {}).get("missing", [])


@pytest.mark.parametrize("loss", sorted(_LOSSES))
def test_a_sheet_whose_pdf_or_part_evidence_is_lost_is_never_credited_in_the_build_or_its_failed_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loss: str
) -> None:
    """BRK-0001's STEP rewritten while BRK-0002's sheet is painted, or its PDF removed right after ``checks.json``:
    BRK-0001's sheet reads ``unknown`` with ``build.output_changed`` in the build's checks and in the failed ref's
    ``checks.json``, no whole build is attached, and BRK-0002 keeps its pass (PR #1406 review r1, P0). A PDF so
    removed is a planned output missing, in both: so it is too when BRK-0002's STEP was rewritten while BRK-0001's
    sheet was painted, so no receipt is due (PR #1406 delta review, P0)."""
    project = _project(tmp_path)
    version, commit = _version(project)
    replaced, unlinked = _LOSSES[loss]
    paint = paint_sheet if replaced is None else _replace_step(project, replaced)
    if unlinked:
        _unlink_after_checks(monkeypatch)

    done, _ = _build(project, version, paint=paint)
    outcome = _attach(project, done)

    own = {
        each.subject: (each.status.value, each.reason)
        for each in done.checks
        if each.check == "drawing.sheet"
    }
    assert own["BRK-0001"] == ("unknown", "build.output_changed")
    if replaced != "BRK-0002":
        assert own["BRK-0002"] == ("pass", None)
    else:  # BRK-0002 failed, so no receipt was due and no receipt's recheck ran
        assert {row["pn"]: row["state"] for row in done.rows}["BRK-0002"] == "failed"
    assert _sheets(done) == own
    project_id = project.open().project_id
    assert outcome.outcome != ATTACHED
    assert build_ref(project_id, commit) not in pygit2.Repository(str(project.root)).references
    kept = json.loads(_blob(_tree(project, outcome), "checks.json"))["checks"]
    assert {
        each["subject"]: (each["status"], each.get("reason"))
        for each in kept
        if each["check"] == "drawing.sheet"
    } == own
    if unlinked:
        builds = [each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in done.checks]
        for checks in (builds, kept):
            status, reason, missing = _present(checks)
            assert (status, reason) == ("fail", "output.missing")
            assert "drawings/BRK-0001.pdf" in missing


_BASE_END = (
    'a = { occ = "bracket", feature = "hole" }',
    'a = { occ = "bracket", feature = "base_end_face" }',
)
_LENGTH = ('{ id = "length", operation = "plane_separation"', '{ id = "length", operation = "length"')
_PIN_LIMITS = 'fit = { hole = "a", limits = { b = { size_mm = 5.0, lower_mm = 0.004, upper_mm = 0.012 } } }'
_EMPTY_LIMITS = ("clearance_mm = 1.0", 'fit = { hole = "a", limits = {} }')
_UNSTATED_FITS = {
    "plane_separation": (
        [("interfaces.toml", _BASE_END), ("interfaces.toml", _EMPTY_LIMITS)],
        ("length", "base_end_face"),
    ),
    "length": (
        [
            ("interfaces.toml", _BASE_END),
            ("interfaces.toml", _EMPTY_LIMITS),
            ("parts/BRK-0001/part.toml", _LENGTH),
        ],
        ("length", "base_end_face"),
    ),
    "empty_limits": (
        [("interfaces.toml", ("clearance_mm = 1.0", 'fit = { hole = "a", limits = {} }'))],
        None,
    ),
    "blank_designation": (
        [("interfaces.toml", ("clearance_mm = 1.0", 'fit = { hole = "a", designation = " " }'))],
        None,
    ),
    "limits_of_the_pin_only": ([("interfaces.toml", ("clearance_mm = 1.0", _PIN_LIMITS))], None),
}
"""Each edit of ``bracket-sheet-fit`` whose IF-001 still states nothing BRK-0001's sheet can draw a size to, with the
dimension and the feature it names (the hole's diameter when None)."""


@pytest.mark.parametrize("case", sorted(_UNSTATED_FITS))
def test_a_size_on_a_fit_that_states_nothing_for_its_side_plans_no_sheet_and_needs_a_waiver(
    tmp_path: Path, case: str
) -> None:
    """``bracket-sheet-fit`` with IF-001's ``fit`` table stating nothing for BRK-0001's hole: empty limits, a blank
    designation, or limits of the pin's end alone, so BRK-0001 plans no sheet and its ``drawing.sheet`` is
    ``unknown``; BRK-0002's sheet is drawn and the build is whole. So it is with empty limits on the face a
    ``plane_separation`` or a ``length`` sizes (PR #1406 review r1, P0). A fit with no ``fit`` table that states only
    its clearance is drawn as a note (ruling D14,
    ``test_a_fit_that_states_only_its_clearance_is_drawn_as_a_flagged_note_on_its_part_s_sheet``)."""
    project = _project(tmp_path, FIT)
    edits, named = _UNSTATED_FITS[case]
    for path, (old, new) in edits:
        file = project.folder / path
        assert old in file.read_text()
        file.write_text(file.read_text().replace(old, new))
    version, _ = _version(project)
    dimension, feature = named or ("hole_diameter", "hole")

    done, kernel = _build(project, version)
    outcome = _attach(project, done)

    assert not done.failed, done.errors
    assert outcome.outcome == ATTACHED
    assert kernel.drawn_parts == ["BRK-0002"]
    assert _sheets(done) == {"BRK-0001": ("unknown", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (unsupported,) = [
        each for each in checks if (each["check"], each["subject"]) == ("drawing.sheet", "BRK-0001")
    ]
    assert unsupported["report"] == {"interface": "IF-001", "dimension": dimension, "feature": feature}
    assert "IF-001" in unsupported["message"]
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert "drawings/BRK-0001.pdf" not in _tree(project, outcome)
    assert "drawings/BRK-0002.pdf" in _tree(project, outcome)


_HOLE_DIAMETER = '  { id = "hole_diameter", operation = "diameter", features = ["hole"] },\n'


@pytest.mark.parametrize("size", ["general", "interface"])
def test_a_size_no_dimension_gives_whose_fit_states_nothing_for_its_side_plans_no_sheet(
    tmp_path: Path, size: str
) -> None:
    """``bracket-sheet-fit`` without BRK-0001's ``hole_diameter`` row, the hole ``size = <size>``: the kernel would
    add the hole's diameter to carry IF-001, but IF-001's limits are empty, so no fit can follow it. BRK-0001
    plans no sheet and is ``drawing.unsupported``, as a table dimension on the hole would be, never a diameter drawn
    with no fit (PR #1490 review r1, P0; bead bhn-hdcaj.36, D2)."""
    project = _project(tmp_path, FIT)
    interfaces = project.folder / "interfaces.toml"
    interfaces.write_text(interfaces.read_text().replace(*_EMPTY_LIMITS))
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    assert _HOLE_DIAMETER in part.read_text()
    text = part.read_text().replace(_HOLE_DIAMETER, "")
    part.write_text(text.replace('hole = { size = "general" }', f'hole = {{ size = "{size}" }}'))
    version, _ = _version(project)

    done, kernel = _build(project, version)
    outcome = _attach(project, done)

    assert not done.failed, done.errors
    assert kernel.drawn_parts == ["BRK-0002"]
    assert _sheets(done) == {"BRK-0001": ("unknown", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (unsupported,) = [
        each for each in checks if (each["check"], each["subject"]) == ("drawing.sheet", "BRK-0001")
    ]
    assert unsupported["report"] == {"interface": "IF-001", "feature": "hole"}
    assert "states nothing for this part's side" in unsupported["message"]
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert "drawings/BRK-0001.pdf" not in _tree(project, outcome)


_CLEARANCE_NOTE = "IF-001: 1 mm clearance to BRK-0003 shank"
_CLEARANCE_ON = {
    "a_sized_hole": ([], "hole"),
    "a_sized_plane": ([("interfaces.toml", _BASE_END)], "base_end_face"),
    "an_unsized_hole": ([("parts/BRK-0001/part.toml", (_HOLE_DIAMETER, ""))], "hole"),
}
"""Where ``bracket-sheet-fit``'s IF-001, which states only its clearance, lands on BRK-0001, by the edits that put it
there and the feature it names: the hole its ``hole_diameter`` sizes, the end face its ``length`` plane separation
sizes, or the hole with no size dimension, whose diameter the kernel would add for a fit."""


def _sheet_result(done: BuildDone, pn: str) -> dict[str, Any]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (found,) = [each for each in checks if (each["check"], each["subject"]) == ("drawing.sheet", pn)]
    return found  # type: ignore[no-any-return]


def _edited(tmp_path: Path, edits: Sequence[tuple[str, tuple[str, str]]]) -> World:
    project = _project(tmp_path, FIT)
    for path, (old, new) in edits:
        file = project.folder / path
        assert old in file.read_text(), (path, old)
        file.write_text(file.read_text().replace(old, new))
    return project


@pytest.mark.parametrize("case", sorted(_CLEARANCE_ON))
def test_a_fit_that_states_only_its_clearance_is_drawn_as_a_flagged_note_on_its_part_s_sheet(
    tmp_path: Path, case: str
) -> None:
    """Ruling D14 (bead bhn-hdcaj.36.3): IF-001 states only ``clearance_mm = 1.0`` between BRK-0001's feature and
    the pin's shank, so BRK-0001's sheet is asked for with the note "IF-001: 1 mm clearance to BRK-0003 shank" after
    the table's own, referring to that feature so its flag stands by it, and no fit; the sheet that paints the note and
    its flag passes. Wherever the fit lands, sized or not, it holds back no sheet."""
    edits, feature = _CLEARANCE_ON[case]
    project = _edited(tmp_path, edits)
    version, _ = _version(project)

    done, kernel = _build(project, version)
    outcome = _attach(project, done)

    assert not done.failed, done.errors
    assert sorted(kernel.drawn_parts) == ["BRK-0001", "BRK-0002"]
    (request,) = [each for _, each in kernel.drawings if each.pn == "BRK-0001"]
    assert not request.fits
    notes = [each.model_dump(mode="json", exclude_none=True) for each in request.drawing.notes or ()]
    table = tomllib.loads((project.folder / "parts" / "BRK-0001" / "part.toml").read_text())["drawing"]
    assert notes == [
        *table.get("notes", []),
        {"kind": "general", "text": _CLEARANCE_NOTE, "reference": feature},
    ]
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}
    assert "drawings/BRK-0001.pdf" in _tree(project, outcome)


def _clearance_painted(
    change: Callable[[list[dict[str, Any]]], None],
) -> Callable[[KernelDrawSheetInput], KernelSheet]:
    """The kernel's sheet with ``change`` made to the items it paints for the request's referenced notes."""

    def answer(request: KernelDrawSheetInput) -> KernelSheet:
        sheet = drawn(request)
        noted = flagged_notes(request)
        sheet["items"] = [each for each in sheet["items"] if each not in noted]
        change(noted)
        sheet["items"] += noted
        return KernelSheet("kernel-build123d", sheet=sheet)

    return answer


def _retext(role: str, owner: str, text: str) -> Callable[[list[dict[str, Any]]], None]:
    def change(items: list[dict[str, Any]]) -> None:
        for each in items:
            if (each["kind"], each["role"], each["owner"]) == ("text", role, owner):
                each["text"] = text
                each["box"]["x1"] = round(each["box"]["x0"] + len(text) * ADVANCE_EM * each["size_mm"], 4)

    return change


def _without(kind: str, owner: str) -> Callable[[list[dict[str, Any]]], None]:
    def change(items: list[dict[str, Any]]) -> None:
        items[:] = [each for each in items if (each["kind"], each["owner"]) != (kind, owner)]

    return change


def _twice(items: list[dict[str, Any]]) -> None:
    for each in [each for each in items if each["owner"] == "notes"]:
        again = copy.deepcopy(each)
        again["box"] |= {"y0": each["box"]["y0"] + 40.0, "y1": each["box"]["y1"] + 40.0}
        items.append(again)


def _contradicted(items: list[dict[str, Any]]) -> None:
    """The note painted as before, and a second row at its number, 3, stating another clearance, in clear space."""
    for each in [each for each in items if each["owner"] == "notes"]:
        text = "3. IF-001: 2 mm clearance to BRK-0003 shank"
        items.append(_text("notes", "note", text, (120.0, each["box"]["y0"] + 40.0)))


def _moved(kind: str, owner: str, dx: float, grow: float = 0.0) -> Callable[[list[dict[str, Any]]], None]:
    """The ``kind`` item of ``owner`` moved ``dx`` mm across the sheet, and widened by ``grow`` mm."""

    def change(items: list[dict[str, Any]]) -> None:
        for each in items:
            if (each["kind"], each["owner"]) == (kind, owner):
                each["box"] |= {"x0": each["box"]["x0"] + dx, "x1": each["box"]["x1"] + dx + grow}

    return change


_MISNOTED = {
    "no_note": _without("text", "notes"),
    "no_frame": _without("rect", "note_flag_2"),
    "no_flag": _without("text", "note_flag_2"),
    "another_flag_number": _retext("note", "note_flag_2", "2"),
    "another_clearance": _retext("note", "notes", "3. IF-001: 2 mm clearance to BRK-0003 shank"),
    "another_mate": _retext("note", "notes", "3. IF-001: 1 mm clearance to BRK-0002 shank"),
    "another_number": _retext("note", "notes", f"4. {_CLEARANCE_NOTE}"),
    "painted_twice": _twice,
    "a_contradicting_note_at_its_number": _contradicted,
    "its_number_outside_its_frame": _moved("text", "note_flag_2", 30.0),
    "an_oblong_frame": _moved("rect", "note_flag_2", 0.0, grow=7.0),
}
"""Each way a sheet can lose or misstate IF-001's clearance note, the request's second note, which the notes list
paints as 3, or its flag: the number in one square frame that holds it (PR #1627 review r1, P0s 1 and 2)."""


@pytest.mark.parametrize("case", sorted(_MISNOTED))
def test_a_sheet_that_loses_or_misstates_the_clearance_note_or_its_flag_is_never_credited(
    tmp_path: Path, case: str
) -> None:
    """A reply that doesn't paint IF-001's note once at its number, 3, with the clearance and the mate the request
    sent, and its flag ``note_flag_2`` as that number in one frame, is ``kernel.reply_invalid``: BRK-0001's sheet
    fails and no PDF is written, so the fit is never credited as drawn."""
    project = _project(tmp_path, FIT)
    version, _ = _version(project)

    done, _ = _build(project, version, Drawing(answer=_clearance_painted(_MISNOTED[case])))

    assert _sheets(done)["BRK-0001"] == ("fail", "kernel.reply_invalid")
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()


_UNNOTED = {
    "a_mate_of_no_part": (
        'b = { occ = "pin", feature = "shank" }',
        'b = { occ = "BRK-0099", feature = "shank" }',
    ),
    "no_clearance": ("clearance_mm = 1.0", "clearance_mm = 0.0"),
    "a_negative_clearance": ("clearance_mm = 1.0", "clearance_mm = -0.5"),
}


@pytest.mark.parametrize("case", sorted(_UNNOTED))
def test_a_clearance_only_fit_no_note_can_state_plans_no_sheet_and_names_the_fit(
    tmp_path: Path, case: str
) -> None:
    """IF-001 states only its clearance, but its mating end names no part, or the clearance isn't a positive finite
    size, so no note can state it: BRK-0001 plans no sheet, and its ``drawing.sheet`` is ``drawing.unsupported``
    naming IF-001 and the hole."""
    project = _edited(tmp_path, [("interfaces.toml", _UNNOTED[case])])
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        outcome = saved(project.save("IF-001 can't be noted"))

    done, kernel = _build(project, outcome.version)

    assert "BRK-0001" not in kernel.drawn_parts
    assert "drawings/BRK-0001.pdf" not in done.planned
    sheet = _sheet_result(done, "BRK-0001")
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.unsupported")
    assert sheet["report"] == {"interface": "IF-001", "feature": "hole"}
    assert "IF-001" in sheet["message"]


def test_a_clearance_only_fit_whose_mate_occurrence_places_no_part_of_the_version_plans_no_sheet(
    tmp_path: Path,
) -> None:
    """IF-001's mate is the occurrence ``pin``, but the assembly places ``BRK-0099`` there, a part the version doesn't
    hold. The save records the dangling reference without refusing the version, and a build of BRK-0001 alone sends
    no assembly, so the sheet is what holds it back: no note names that part as the mate (PR #1627 review r1, P0 4).
    BRK-0001 plans no sheet, and its ``drawing.sheet`` is ``drawing.unsupported`` naming IF-001."""
    project = _edited(tmp_path, [("assembly.toml", ('pn = "BRK-0003"', 'pn = "BRK-0099"'))])
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        outcome = saved(project.save("the pin places no part"))

    done, kernel = _build(project, outcome.version, parts=["BRK-0001"])

    assert "BRK-0001" not in kernel.drawn_parts
    assert "drawings/BRK-0001.pdf" not in done.planned
    sheet = _sheet_result(done, "BRK-0001")
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.unsupported")
    assert sheet["report"] == {"interface": "IF-001", "feature": "hole"}
    assert "occurrence pin names no part of the version" in sheet["message"]


def test_a_kernel_refusal_of_the_clearance_note_names_the_fit(tmp_path: Path) -> None:
    """A kernel that can't flag the note, as when no view sees its feature, refuses ``note 2``, the request's note
    for IF-001: the refusal names the fit and its feature instead, as the rc.10 list reads it, and a finding on
    another note keeps its own name."""

    def refusing(request: KernelDrawSheetInput) -> KernelSheet:
        if request.pn != "BRK-0001":
            return KernelSheet("kernel-build123d", sheet=drawn(request))
        messages = ("note 2: reference hole: no view sees a face of it", "note 1: reference cap: unseen")
        found = tuple(
            error("drawing.unsupported", "parts/BRK-0001/part.toml", m, subject="BRK-0001") for m in messages
        )
        return KernelSheet("kernel-build123d", findings=found, refused=True)

    project = _project(tmp_path, FIT)
    version, _ = _version(project)

    done, _ = _build(project, version, Drawing(answer=refusing))

    sheet = _sheet_result(done, "BRK-0001")
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.unsupported")
    assert [each["message"] for each in sheet["report"]["findings"]] == [
        "interface IF-001 hole: its clearance note 2: reference hole: no view sees a face of it",
        "note 1: reference cap: unseen",
    ]


@pytest.mark.parametrize("assembly", ["valid", "invalid"])
def test_an_invalid_pinned_interfaces_file_is_not_taken_as_no_interfaces(
    tmp_path: Path, assembly: str
) -> None:
    """A second interface whose ``clearance_mm`` is a boolean breaks ``interfaces.toml``'s contract: the save records
    it, and BRK-0001, which the file's interfaces name, gets no sheet role, draw request or pass; its sheet is
    ``unknown`` with ``record.schema``, not drawn as if no fit named its hole (PR #1406 review r1, P0). So it is when
    the assembly is invalid too, so no occurrence the file names resolves to a part (PR #1406 delta review, P0)."""
    project = _project(tmp_path, FIT)
    interfaces = project.folder / "interfaces.toml"
    broken = '\n[IF-002]\nkind = "contact"\na = { occ = "bracket", feature = "base_bottom_face" }\n'
    broken += 'b = { occ = "pin", feature = "shank" }\nclearance_mm = true\n'
    interfaces.write_text(interfaces.read_text() + broken)
    invalid = {"interfaces.toml"}
    if assembly == "invalid":
        placed = project.folder / "assembly.toml"
        assert "at = [60, 0, 0]" in placed.read_text()
        placed.write_text(placed.read_text().replace("at = [60, 0, 0]", "at = true"))
        invalid.add("assembly.toml")
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        outcome = saved(project.save("an interface breaks its contract"))

    done, kernel = _build(project, outcome.version)

    assert {each.path for each in outcome.findings if each.code == "record.schema"} == invalid
    assert "BRK-0001" not in kernel.drawn_parts
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()
    sheets = _sheets(done)
    assert sheets["BRK-0001"] == ("unknown", "record.schema")
    if assembly == "valid":
        assert kernel.drawn_parts == ["BRK-0002"]
        assert sheets["BRK-0002"] == ("pass", None)
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (invalid_sheet,) = [
        each for each in checks if (each["check"], each["subject"]) == ("drawing.sheet", "BRK-0001")
    ]
    assert invalid_sheet["report"]["file"] == "interfaces.toml"
    assert {each["code"] for each in invalid_sheet["report"]["findings"]} == {"record.schema"}


_SIZE_ROWS = re.compile(
    r'^  \{ id = "[a-z_]+", operation = "(?:plane_separation|thickness|width|diameter|radius)".*\n', re.M
)


@pytest.mark.parametrize("size", ["general", "interface"])
def test_an_invalid_pinned_interfaces_file_holds_back_a_sheet_of_unsized_features_only(
    tmp_path: Path, size: str
) -> None:
    """BRK-0001's table without its size dimensions, each feature ``size = <size>``, so the kernel could add the
    hole's diameter, to carry a fit when one names it: with ``interfaces.toml`` broken, whether a fit names the hole
    isn't known, so its sheet is ``unknown`` with ``record.schema``, not drawn as if no fit named it (PR #1490 review
    r1, P0; bead bhn-hdcaj.36, D2)."""
    project = _project(tmp_path, FIT)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    text, removed = _SIZE_ROWS.subn("", part.read_text())
    assert removed == 8
    part.write_text(text.replace('{ size = "general" }', f'{{ size = "{size}" }}'))
    interfaces = project.folder / "interfaces.toml"
    broken = '\n[IF-002]\nkind = "contact"\na = { occ = "bracket", feature = "base_bottom_face" }\n'
    broken += 'b = { occ = "pin", feature = "shank" }\nclearance_mm = true\n'
    interfaces.write_text(interfaces.read_text() + broken)
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        outcome = saved(project.save("an interface breaks its contract"))

    done, kernel = _build(project, outcome.version)

    assert kernel.drawn_parts == ["BRK-0002"]
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert _sheets(done)["BRK-0001"] == ("unknown", "record.schema")


def test_a_fit_whose_occurrence_an_invalid_assembly_leaves_unresolved_still_holds_back_the_sheet(
    tmp_path: Path,
) -> None:
    """``bracket-sheet-fit`` with an invalid ``assembly.toml``: IF-001's ``bracket`` resolves to no part, so it may
    name BRK-0001, whose hole it states only a clearance for; BRK-0001 plans no sheet and its ``drawing.sheet`` is
    ``unknown`` with ``drawing.unsupported`` (PR #1406 delta review, P0)."""
    project = _project(tmp_path, FIT)
    placed = project.folder / "assembly.toml"
    placed.write_text(placed.read_text().replace("at = [60, 0, 0]", "at = true"))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        outcome = saved(project.save("the assembly breaks its contract"))

    done, kernel = _build(project, outcome.version)

    assert [each.path for each in outcome.findings if each.code == "record.schema"] == ["assembly.toml"]
    assert "BRK-0001" not in kernel.drawn_parts
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert _sheets(done)["BRK-0001"] == ("unknown", "drawing.unsupported")


def test_a_project_with_no_drawing_defaults_plans_no_sheet_and_says_which_table_is_missing(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    config = project.folder / "benchhand.toml"
    text = config.read_text()
    config.write_text(text[: text.index("# The part-sheet defaults")])
    version, _ = _version(project)

    done, kernel = _build(project, version)

    assert kernel.drawings == []
    assert _sheets(done) == {
        "BRK-0001": ("unknown", "drawing.unsupported"),
        "BRK-0002": ("unknown", "drawing.unsupported"),
    }
    assert not any(role.startswith("drawings/") for role in done.planned)
    assert _check(done, "outputs_present")["status"] == "pass"


def test_a_fit_with_a_designation_plans_the_sheet(tmp_path: Path) -> None:
    project = _project(tmp_path, FIT)
    interfaces = project.folder / "interfaces.toml"
    interfaces.write_text(
        interfaces.read_text().replace("clearance_mm = 1.0", 'fit = { hole = "a", designation = "H11/h9" }')
    )
    version, _ = _version(project)

    def classed(request: KernelDrawSheetInput) -> KernelSheet:
        """The fixture's sheet with the hole's class painted after its diameter, as the provider draws it (M4.15)."""
        sheet = drawn(request)
        for item in sheet["items"]:
            if item["kind"] == "text" and item["owner"] == "hole_diameter" and item["role"] == "value":
                item["text"] += " H11"
                item["box"]["x1"] = round(
                    item["box"]["x0"] + len(item["text"]) * ADVANCE_EM * item["size_mm"], 4
                )
        return KernelSheet("kernel-build123d", sheet=sheet)

    done, kernel = _build(project, version, Drawing(answer=classed))

    assert kernel.drawn_parts == ["BRK-0001", "BRK-0002"]
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}


def test_the_lamp_has_no_drawing_table_and_plans_no_sheet(tmp_path: Path) -> None:
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    kernel = Drawing()
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    without = build_version(
        project.open(), kernel, BuildCall(version, new_ulid(), processes=processes), Accessor()
    )
    assert isinstance(without, BuildDone)

    done, kernel = _build(project, version)

    assert kernel.drawings == []
    assert done.planned == without.planned
    assert not any(role.startswith("drawings/") for role in done.planned)
    assert _sheets(done) == {"project": ("not_applicable", "drawing.no_sheet")} == _sheets(without)


def test_a_drawing_change_is_a_patch_and_the_next_build_draws_the_new_sheet_with_the_part_reused(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    version, _ = _version(project)
    _build(project, version)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    note = "Remove burrs; edges per ISO 13715."
    part.write_text(part.read_text().replace(note, "Remove all burrs; edges per ISO 13715."))

    patch = saved(project.save("a sheet note reworded"))
    done, kernel = _build(project, patch.version)

    assert patch.suggestion is not None and patch.suggestion.bump is not None
    assert (patch.version, patch.suggestion.bump.value) == ("0.1.1", "patch")
    assert {row["pn"]: row["state"] for row in done.payload()["parts"]}["BRK-0001"] == "reused"
    asked = {request.pn: request for _, request in kernel.drawings}
    notes = asked["BRK-0001"].drawing.model_dump(mode="json", by_alias=True, exclude_none=True)["notes"]
    assert [each["text"] for each in notes] == ["Remove all burrs; edges per ISO 13715."]
    assert asked["BRK-0001"].title_block.revision == "0.1.1"
    assert _sheets(done)["BRK-0001"] == ("pass", None)


def test_a_long_tag_prefix_never_reaches_the_title_block_whose_revision_is_the_semver(tmp_path: Path) -> None:
    """bhn-fej7q: a second project in a repository takes a tag prefix, fixed after its first save, and a prefix such
    as ``lamp-fdm-full-v`` made the tag name overflow the Rev. cell, so every sheet was refused."""
    project = _project(tmp_path)
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "lamp-fdm-full-v"\n')
    saved_version = saved(project.save("a prefixed project"))

    done, kernel = _build(project, saved_version.version)

    assert saved_version.tag == "lamp-fdm-full-v0.1.0"
    assert saved_version.version == "0.1.0"
    assert {request.pn: request.title_block.revision for _, request in kernel.drawings} == {
        "BRK-0001": "0.1.0",
        "BRK-0002": "0.1.0",
    }
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}


def _imported(project: World, pn: str = "BRK-0001") -> None:
    """Make ``pn`` a part imported as STEP, as ``kernel/test_build_imported.py`` does, keeping its ``[drawing]``."""
    folder = project.folder / "parts" / pn
    (folder / "model.py").unlink()
    (folder / IMPORTED_STEP).write_bytes(_step_bytes(pn))
    toml = folder / "part.toml"
    toml.write_text(_imported_part_toml(toml.read_text(encoding="utf-8")), encoding="utf-8")


@pytest.mark.parametrize("readable", [True, False], ids=["read back", "unreadable"])
def test_an_imported_part_s_sheet_is_drawn_from_the_step_its_kernel_read_back_and_never_without_it(
    tmp_path: Path, readable: bool
) -> None:
    """PR-justified: an imported part (bhn-jathi) builds through its kernel like a modelled one, so its sheet is
    asked for from the STEP the kernel wrote back, with the features document its build gave; one whose STEP the
    kernel couldn't read has no geometry to draw, so no sheet is asked for and none passes."""
    project = _project(tmp_path)
    _imported(project)
    version, _ = _version(project, "an imported bracket")

    done, kernel = _build(project, version, Drawing() if readable else Drawing(failing=("BRK-0001",)))

    asked = {request.pn: request for _, request in kernel.drawings}
    if readable:
        assert {row["pn"]: row["state"] for row in done.payload()["parts"]}["BRK-0001"] == "built"
        assert asked["BRK-0001"].step.path == str(done.job.folder / "step" / "BRK-0001.step")
        assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}
    else:
        assert sorted(asked) == ["BRK-0002"]
        assert _sheets(done) == {"BRK-0001": ("unknown", "check.not_run"), "BRK-0002": ("pass", None)}
        assert not (done.job.folder / "drawings" / "BRK-0001.pdf").exists()


def test_a_refused_sheet_reply_carries_the_sheet_s_own_findings() -> None:
    output = {
        "operation": "draw_sheet",
        "kernel": {"name": "build123d", "version": "0.14.0"},
        "values": {"findings": [{"code": "drawing.layout_unplaced", "message": "no room for hole_diameter"}]},
    }
    outcome = HookOutcome("fail", "the sheet is refused", result={"output": output})

    found = sheet_of("kernel-build123d", outcome, frozenset())

    assert (found.sheet, found.refused) == (None, True)
    assert [(each.code, each.message) for each in found.findings] == [
        ("drawing.layout_unplaced", "no room for hole_diameter")
    ]


def test_a_drawn_sheet_reply_gives_its_painted_list_as_the_reply_s_json() -> None:
    """The protocol's example of a drawn ``KernelDrawSheetOutput``: its sheet is the reply's JSON, as written."""
    (output,) = [each for each in _examples(_DRAW_SHEET_OUTPUT) if "sheet" in each["values"]]
    outcome = HookOutcome("pass", None, result={"output": output})

    found = sheet_of("kernel-build123d", outcome, frozenset())

    assert (found.sheet, found.findings, found.refused) == (output["values"]["sheet"], (), False)


def test_a_drawn_sheet_whose_coverage_is_not_pass_gives_no_sheet() -> None:
    (output,) = [each for each in _examples(_DRAW_SHEET_OUTPUT) if "sheet" in each["values"]]
    outcome = HookOutcome("unknown", "the provider doesn't serve draw_sheet", result={"output": output})

    found = sheet_of("kernel-cadquery", outcome, frozenset())

    assert found.sheet is None
    assert found.findings


class _Lease:
    """A leased provider that negotiated ``features`` and answers every call with ``outcome``."""

    failure = None
    max_in_flight = 1

    def __init__(self, features: frozenset[str], outcome: HookOutcome) -> None:
        self.features = features
        self._outcome = outcome

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def call(self, _hook: str, _params: dict[str, Any]) -> SimpleNamespace:
        return SimpleNamespace(
            result=lambda _timeout: self._outcome, uses=(), dispatched=True, cancel=lambda: None
        )


@pytest.mark.parametrize("features", [frozenset(), frozenset({"fit-diameter", "progress"})])
def test_the_host_kernel_gives_the_sheet_the_features_its_provider_negotiated(
    features: frozenset[str],
) -> None:
    (output,) = [each for each in _examples(_DRAW_SHEET_OUTPUT) if "sheet" in each["values"]]
    lease = _Lease(features, HookOutcome("pass", None, result={"output": output}))
    host = SimpleNamespace(
        project_root=Path("/project"),
        open_inputs=lambda _report, _names: (),
        lease=lambda *_, **__: lease,
        record_uses=lambda *_: None,
    )
    report = SimpleNamespace(context=SimpleNamespace(call_id="call"), provider=lambda _name: None)
    kernel = HostKernel(host, report, lambda: False)  # type: ignore[arg-type]  # only what draw_sheet reaches
    request = SimpleNamespace(model_dump=lambda **_: {"operation": "draw_sheet"})

    found = kernel.draw_sheet(Path("/out"), request)  # type: ignore[arg-type]

    assert (found.sheet, found.features) == (output["values"]["sheet"], features)


_DRAW_SHEET_OUTPUT = (
    "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelDrawSheetOutput"
)


def _examples(schema_id: str) -> list[dict[str, Any]]:
    path = Path(benchhand_contracts.__file__).parent / "examples" / "provider" / "protocol.examples.json"
    cases = json.loads(path.read_text())["cases"]
    return [each for case in cases if case["schema_id"] == schema_id for each in case["valid"]]


# lamp-fdm-sheets: the lamp with both reference drawing blocks and the heat-set limits (bead bhn-hdcaj.36, batch K)

LAMP_SHEETS = FIXTURES / "lamp-fdm-sheets"
_LAMP_FITS = {
    "LMP-0001": [("seat", "IF-001", 7.77, 0.04, False)],
    "LMP-0004": [("seat", "IF-003", 7.77, 0.04, False), ("insert_hole", "IF-005", 11.95, 0.05, True)],
}
"""Each made part's fits as ``interfaces.toml`` states them: the feature, the interface, the size and the equal
deviation either side, and whether the source is unknown (IF-005's, as the reference's note says)."""
_LAMP_PAINTED = {
    ("seat", False): "\u23007.77 \u00b10.04",
    ("insert_hole", False): "\u230011.95 \u00b10.05",
    ("insert_hole", True): "\u230011.95 \u00b10.05 unconfirmed",
}
"""What the provider paints for each fitted feature's added diameter, by whether its limits are unconfirmed."""


_LAMP_CQ = json.loads(
    (CHECKOUT / "providers" / "kernel" / "tests" / "fixtures" / "lamp-fdm-cq" / "features.json").read_bytes()
)
"""The features documents kernel-cadquery wrote for ``lamp-fdm``'s LMP-0001 and LMP-0004, which the kernel suite's
sheets are drawn from: the build reads which features are axes from them (``fits.axis_features``)."""


def _lamp_features(pn: str) -> bytes:
    """``pn``'s features document as kernel-cadquery wrote it, or the stand-in's text for a part without a sheet."""
    if pn not in _LAMP_CQ["parts"]:
        return f"features of {pn}".encode()
    return json.dumps({"format": _LAMP_CQ["format"], "parts": {pn: _LAMP_CQ["parts"][pn]}}).encode()


@dataclass
class _LampDrawing(Drawing):
    """:class:`Drawing` whose built LMP-0001 and LMP-0004 hold the features documents kernel-cadquery wrote for
    them (:data:`_LAMP_CQ`), so the build reads their bores and shafts as a real build does."""

    def _files(self, kernel: Any, out_dir: Path, part: Any) -> list[Any]:
        files = super()._files(kernel, out_dir, part)
        if part.pn not in _LAMP_CQ["parts"]:
            return files
        path = part.outputs.model_dump(by_alias=True, exclude_none=True)["features"]
        features = artifact(out_dir, path, "features", _lamp_features(part.pn))
        return [features if each.role == "features" else each for each in files]


def _lamp_fitted(request: KernelDrawSheetInput) -> KernelSheet:
    """The fixture's painted list as ``request``'s sheet, with the diameter the kernel adds for each fitted feature
    (``<feature>_diameter``) painted with its fit, and an annotation model that binds each to its feature."""
    sheet = drawn(request)
    (template,) = [
        each
        for each in sheet["items"]
        if each["kind"] == "text" and each["owner"] == "hole_diameter" and each["role"] == "value"
    ]
    dimensions = []
    for fit in request.fits or ():
        text = _LAMP_PAINTED[fit.feature, bool(fit.unconfirmed)]
        item = copy.deepcopy(template) | {"owner": f"{fit.feature}_diameter", "text": text}
        top = 40.0 + 6.0 * len(dimensions)  # a clear band of the fixture's sheet, one line per added diameter
        width = round(len(text) * ADVANCE_EM * item["size_mm"], 4)
        item["box"] = {"x0": 40.0, "x1": 40.0 + width, "y0": top, "y1": top + item["size_mm"]}
        sheet["items"].append(item)
        entry = {"id": f"{fit.feature}_diameter", "operation": "diameter", "features": [fit.feature]}
        dimensions.append(entry | {"value_mm": fit.size_mm, "basic": False, "text": text})
    return KernelSheet("kernel-build123d", sheet=sheet, annotations={"dimensions": dimensions})


def _edit_file(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new), encoding="utf-8")


def _lamp(
    tmp_path: Path,
    *edits: Callable[[Path], None],
    answer: Callable[[KernelDrawSheetInput], KernelSheet] = _lamp_fitted,
) -> tuple[BuildDone, Drawing]:
    """A saved copy of ``lamp-fdm-sheets``, changed by ``edits`` first, built with a kernel that answers ``answer``."""
    folder = tmp_path / "source"
    shutil.copytree(LAMP_SHEETS, folder, ignore=shutil.ignore_patterns("__pycache__"))
    for edit in edits:
        edit(folder)
    project = world(tmp_path, source=folder)
    done, kernel = _build(project, _version(project, "the lamp's sheets")[0], _LampDrawing(answer=answer))
    return done, kernel


def _lamp_checks(done: BuildDone, check: str) -> dict[str, dict[str, Any]]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == check}


def _sent_fits(kernel: Drawing) -> dict[str, list[dict[str, Any]]]:
    return {
        request.pn: [
            each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in request.fits or ()
        ]
        for _, request in kernel.drawings
    }


def test_the_lamp_s_open_texture_publishes_both_sheets_and_reads_unknown_naming_the_reference_s_reason(
    tmp_path: Path,
) -> None:
    """M4.15's open texture on the lamp: both reference blocks state ``surface_texture.open`` with the reference's
    reason, so each painted sheet is published and its ``drawing.sheet`` is ``unknown`` with
    ``drawing.texture_open``, naming that reason, never a pass."""
    done, kernel = _lamp(tmp_path)

    reason = tomllib.loads((LAMP_SHEETS / "parts" / "LMP-0001" / "part.toml").read_text(encoding="utf-8"))[
        "drawing"
    ]["surface_texture"]["open"]
    assert sorted(kernel.drawn_parts) == ["LMP-0001", "LMP-0004"]
    for _, request in kernel.drawings:
        assert request.drawing.model_dump(mode="json", exclude_none=True)["surface_texture"] == {
            "open": reason
        }
    sheets = _lamp_checks(done, "drawing.sheet")
    assert {pn: (each["status"], each["reason"]) for pn, each in sheets.items()} == {
        pn: ("unknown", "drawing.texture_open") for pn in ("LMP-0001", "LMP-0004")
    }
    for pn, each in sheets.items():
        assert each["report"]["texture_open"] == reason
        assert (done.job.folder / "drawings" / f"{pn}.pdf").read_bytes().startswith(b"%PDF-")


def test_the_lamp_s_heat_set_limits_are_sent_and_if_005_s_unknown_source_reads_unconfirmed(
    tmp_path: Path,
) -> None:
    """M4.15's limit sources on the lamp: IF-001 and IF-003 state SPIROL's flyer, so their limits pass with it;
    IF-005's source is unknown, so its limits are sent unconfirmed and read ``unknown`` with
    ``drawing.limit_unconfirmed`` and the reference's reason."""
    done, kernel = _lamp(tmp_path)

    assert _sent_fits(kernel) == {
        pn: [
            {"feature": feature, "interface": interface, "size_mm": size, "lower_mm": -dev, "upper_mm": dev}
            | ({"unconfirmed": True} if unconfirmed else {})
            for feature, interface, size, dev, unconfirmed in sent
        ]
        for pn, sent in _LAMP_FITS.items()
    }
    limits = _lamp_checks(done, "drawing.limit_source")
    assert {subject: (each["status"], each.get("reason")) for subject, each in limits.items()} == {
        "LMP-0001/IF-001": ("pass", None),
        "LMP-0004/IF-003": ("pass", None),
        "LMP-0004/IF-005": ("unknown", "drawing.limit_unconfirmed"),
    }
    assert limits["LMP-0004/IF-003"]["report"]["source"].startswith("SPIROL CMPL CL8000/CL8100")
    assert "no maker searched lists" in limits["LMP-0004/IF-005"]["report"]["reason"]
    assert limits["LMP-0004/IF-005"]["report"]["painted"] == "\u230011.95 \u00b10.05 unconfirmed"


def _swap_if_005(folder: Path) -> None:
    """IF-005 with its ends swapped: the insert's knurl is ``a``, the head's hole ``b``, and its limits ``b``'s."""
    ends = (
        'a = { occ = "head", feature = "insert_hole" }\nb = { occ = "head-insert", feature = "knurl" }',
        'a = { occ = "head-insert", feature = "knurl" }\nb = { occ = "head", feature = "insert_hole" }',
    )
    hole = (
        'fit = { hole = "a", limits = { a = { size_mm = 11.95',
        'fit = { hole = "b", limits = { b = { size_mm = 11.95',
    )
    for old, new in (ends, hole):
        _edit_file(folder / "interfaces.toml", old, new)


def test_swapping_if_005_s_ends_keeps_its_unconfirmed_limits_on_the_head_s_insert_hole(
    tmp_path: Path,
) -> None:
    """M4.15's swapped ends on the lamp: the hole is ``b`` and its limits are ``b``'s, so they stay on LMP-0004's
    insert hole, unconfirmed as before, and the insert's knurl gets none."""
    done, kernel = _lamp(tmp_path, _swap_if_005)

    sent = _sent_fits(kernel)["LMP-0004"]
    assert [each for each in sent if each["interface"] == "IF-005"] == [
        {
            "feature": "insert_hole",
            "interface": "IF-005",
            "size_mm": 11.95,
            "lower_mm": -0.05,
            "upper_mm": 0.05,
        }
        | {"unconfirmed": True}
    ]
    result = _lamp_checks(done, "drawing.limit_source")["LMP-0004/IF-005"]
    assert (result["status"], result["reason"]) == ("unknown", "drawing.limit_unconfirmed")


def _a4_only(folder: Path) -> None:
    _edit_file(folder / "parts" / "LMP-0004" / "part.toml", 'sizes = ["A3", "A2"]', 'sizes = ["A4"]')


def test_the_lamp_head_s_sheet_on_a4_alone_asks_for_auto_and_a_too_small_refusal_fails_it(
    tmp_path: Path,
) -> None:
    """M4.15's A4-only auto on the lamp: LMP-0004's table limited to A4 asks for ``auto`` on A4 alone. The kernel
    refuses the sheet with ``drawing.sheet_too_small`` once no scale fits, as the real provider does
    (``providers/kernel/tests/kernel/test_drawing.py``): a failure, not a waivable unsupported item, and no PDF."""

    def too_small(request: KernelDrawSheetInput) -> KernelSheet:
        if request.pn != "LMP-0004":
            return _lamp_fitted(request)
        message = "sheet: no scale auto tries places every view and annotation on A4"
        finding = error("drawing.sheet_too_small", "parts/LMP-0004/part.toml", message, subject="LMP-0004")
        return KernelSheet("kernel-build123d", findings=(finding,), refused=True)

    done, kernel = _lamp(tmp_path, _a4_only, answer=too_small)

    (request,) = [each for _, each in kernel.drawings if each.pn == "LMP-0004"]
    assert request.drawing.model_dump(mode="json", exclude_none=True)["sheet"] == {
        "sizes": ["A4"],
        "scale": "auto",
    }
    sheet = _lamp_checks(done, "drawing.sheet")["LMP-0004"]
    assert (sheet["status"], sheet["reason"]) == ("fail", "drawing.sheet_too_small")
    assert not (done.job.folder / "drawings" / "LMP-0004.pdf").exists()
    assert _lamp_checks(done, "drawing.sheet")["LMP-0001"]["reason"] == "drawing.texture_open"


def test_the_lamp_head_s_reference_block_draws_if_006_as_its_clearance_note(
    tmp_path: Path,
) -> None:
    """The K list's former ``interface IF-006`` entry in process (bead bhn-hdcaj.36.3, ruling D14): LMP-0004's block
    gives datum A's plane a general size, and IF-006 names that plane with only ``clearance_mm``, so the head's sheet is
    asked for with the note "IF-006: 0.2 mm clearance to LMP-0003 head_clevis" after the block's three, flagged by
    ``knuckle_seating_face``, and no fit for IF-006, and is painted."""
    done, kernel = _lamp(tmp_path)

    assert sorted(kernel.drawn_parts) == ["LMP-0001", "LMP-0004"]
    (request,) = [each for _, each in kernel.drawings if each.pn == "LMP-0004"]
    notes = [each.model_dump(mode="json", exclude_none=True) for each in request.drawing.notes or ()]
    assert len(notes) == 4
    assert notes[3] == {
        "kind": "general",
        "text": "IF-006: 0.2 mm clearance to LMP-0003 head_clevis",
        "reference": "knuckle_seating_face",
    }
    assert "IF-006" not in {fit.interface for fit in request.fits or ()}
    sheet = _lamp_checks(done, "drawing.sheet")["LMP-0004"]
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.texture_open")
    assert (done.job.folder / "drawings" / "LMP-0004.pdf").read_bytes().startswith(b"%PDF-")


def _if_006_on_datum_a(folder: Path) -> None:
    _edit_file(
        folder / "interfaces.toml",
        'b = { occ = "head", feature = "knuckle_seating_face" }',
        'b = { occ = "head", feature = "A" }',
    )


def test_a_clearance_note_on_a_feature_the_part_s_features_document_doesn_t_hold_is_never_sent(
    tmp_path: Path,
) -> None:
    """IF-006 names the head's feature ``A``, which no feature id can be, but LMP-0004's block labels datum A: the
    kernel reads a note's ``reference`` as a datum label first, so it would flag the note by
    ``knuckle_seating_face`` (PR #1627 review r1, P0 3). The build looks the literal feature up in the head's verified
    features document first, so the sheet isn't asked for: it is ``drawing.unsupported`` naming IF-006 and ``A``,
    with no PDF."""
    done, kernel = _lamp(tmp_path, _if_006_on_datum_a)

    assert "LMP-0004" not in kernel.drawn_parts
    sheet = _lamp_checks(done, "drawing.sheet")["LMP-0004"]
    assert (sheet["status"], sheet["reason"]) == ("unknown", "drawing.unsupported")
    assert sheet["report"] == {"interface": "IF-006", "feature": "A"}
    assert "IF-006" in sheet["message"]
    assert not (done.job.folder / "drawings" / "LMP-0004.pdf").exists()


def _reused_with_sheets(tmp_path: Path) -> tuple[World, BuildDone]:
    """A second build of the bracket whose parts both come from the part cache, after a sheet note's change, which
    draws both sheets again: a sheet is never cached."""
    project = _project(tmp_path)
    _build(project, _version(project)[0])
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    note = "Remove burrs; edges per ISO 13715."
    part.write_text(part.read_text().replace(note, "Remove all burrs; edges per ISO 13715."))
    done, _ = _build(project, saved(project.save("a sheet note reworded")).version)
    assert {row["pn"]: row["state"] for row in done.payload()["parts"]} == {
        "BRK-0001": "reused",
        "BRK-0002": "reused",
    }
    assert _sheets(done) == {"BRK-0001": ("pass", None), "BRK-0002": ("pass", None)}
    return project, done


def _credit(project: World, done: BuildDone) -> object:
    return build_evidence(project.folder, done.job_id, {"payload": done.payload()})


def test_a_reused_part_s_sheet_the_build_drew_again_is_credited_with_its_build(tmp_path: Path) -> None:
    """A fresh install's second build of a version whose sheets draw, from parts the cache gives, is credited: the
    sheet's PDF names the build, not the part's entry, and it is the bytes ``drawing.sheet`` says the build published
    (found by the rc.10 acceptance, bead bhn-hdcaj.36 batch K)."""
    project, done = _reused_with_sheets(tmp_path)

    assert _credit(project, done) is None


def test_a_sheet_beside_a_reused_part_that_the_build_didn_t_draw_gets_no_credit(tmp_path: Path) -> None:
    """A PDF at a reused part's sheet role whose bytes aren't the ones the build's ``drawing.sheet`` published, its
    receipt row made to match, is no output of that build: ``build.evidence_missing``."""
    project, done = _reused_with_sheets(tmp_path)
    _plant_sheet(done, "BRK-0001")

    found = _credit(project, done)

    assert isinstance(found, Finding) and found.code == "build.evidence_missing", found
    assert "drawings/BRK-0001.pdf names a producer its part row doesn't give it" in found.message


def _plant_sheet(done: BuildDone, pn: str, producer: str | None = None) -> None:
    """Bytes at ``pn``'s sheet role this build never drew, its receipt row made to match, and naming ``producer``
    when given."""
    planted = b"%PDF-1.7 a sheet this build never drew\n"
    role = f"drawings/{pn}.pdf"
    (done.job.folder / role).write_bytes(planted)
    receipt_path = done.job.folder / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    (row,) = [each for each in receipt["outputs"] if each["role"] == role]
    row |= {"sha256": hashlib.sha256(planted).hexdigest(), "size": len(planted)}
    if producer is not None:
        row["producer"] = producer
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")


def test_a_reused_part_s_sheet_whose_row_names_its_own_entry_still_needs_the_bytes_the_build_drew(
    tmp_path: Path,
) -> None:
    """A changed PDF at BRK-0001's sheet role whose receipt row names BRK-0001's own part-cache entry, BRK-0002's
    fresh sheet untouched: a sheet is never cached, so no entry vouches for it, and it gets no credit
    (``build.evidence_missing``), whatever producer its row claims (bead bhn-hdcaj.36 batch K, review r1)."""
    project, done = _reused_with_sheets(tmp_path)
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    (entry,) = [row["entry"] for row in receipt["parts"] if row["pn"] == "BRK-0001"]
    _plant_sheet(done, "BRK-0001", producer=entry)

    found = _credit(project, done)

    assert isinstance(found, Finding) and found.code == "build.evidence_missing", found
    assert "drawings/BRK-0001.pdf names a producer its part row doesn't give it" in found.message


def test_a_kept_build_whose_reused_parts_sheets_it_drew_again_passes_release_prepare_and_version_verify(
    tmp_path: Path,
) -> None:
    """The second bracket build, both parts from the cache and both sheets drawn again, attached: release
    preparation and version verification hold its reuse evidence to the job reader's rule, with the kept build's
    validated ``checks.json``, so neither reads it as ``output.reuse_unbound`` or ``build.reuse_unbound``."""
    project, done = _reused_with_sheets(tmp_path)
    assert _credit(project, done) is None
    assert _attach(project, done).outcome == ATTACHED
    version = done.job.version

    prepared = prepare(project.open(), version)
    verified = verify_version(project.open(), version)

    assert isinstance(prepared, Prepared), prepared
    present = next(each for each in prepared.view.checks if each.check.value == "outputs_present")
    assert present.reason != "output.reuse_unbound", present.message
    assert isinstance(verified, Verified), verified
    assert {each.check: each.verdict for each in verified.checks}["reuse"] == "pass", verified.findings
    assert "build.reuse_unbound" not in {each.code for each in verified.findings}


@pytest.mark.parametrize(("length", "result"), [(109, ("pass", None)), (110, ("fail", "drawing.cell_unfit"))])
def test_a_version_whose_title_no_title_cell_holds_plans_no_sheet_of_the_part_and_names_the_cell(
    tmp_path: Path, length: int, result: tuple[str, str | None]
) -> None:
    """A version saved with a title the schema check fails on (one word of 110 characters, past the 109 the Title cell
    holds at 1.8 mm) builds; its part's sheet is ``fail`` with ``drawing.cell_unfit`` before any request is sent, so
    it is never a drawing failure, and the other part's sheet is drawn (bead bhn-it4fx). 109 is drawn."""
    project = _project(tmp_path)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    part.write_text(part.read_text().replace('title = "L-bracket 2 mm"', f'title = "{"t" * length}"'))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version, _ = _version(project)

    done, kernel = _build(project, version)

    assert _sheets(done)["BRK-0001"] == result
    assert _sheets(done)["BRK-0002"] == ("pass", None)
    if result[0] == "pass":
        assert kernel.drawn_parts == ["BRK-0001", "BRK-0002"]
        return
    assert kernel.drawn_parts == ["BRK-0002"]
    message = _sheet_result(done, "BRK-0001")["message"]
    assert "Title cell" in message
    assert "110 characters" in message
    assert "drawings/BRK-0001.pdf" not in done.planned


_PART_SHEET = 'sizes = ["A4", "A3"]\norientation = "landscape"\n'
_UNDRAWN = {
    "part_portrait": (
        "parts/BRK-0001/part.toml",
        _PART_SHEET,
        'sizes = ["A4", "A3"]\norientation = "portrait"\n',
    ),
    "part_ansi": (
        "parts/BRK-0001/part.toml",
        _PART_SHEET,
        'sizes = ["A4", "ANSI B"]\norientation = "landscape"\n',
    ),
    "default_portrait": (
        "benchhand.toml",
        'default_sheet = { sizes = ["A3"] }',
        'default_sheet = { sizes = ["A3"], orientation = "portrait" }',
    ),
    "default_ansi": (
        "benchhand.toml",
        'default_sheet = { sizes = ["A3"] }',
        'default_sheet = { sizes = ["ANSI B"] }',
    ),
}
"""A sheet orientation or size the layer doesn't draw, in BRK-0001's [drawing.sheet] or the product's default_sheet,
as a file and its edit. A default one reaches BRK-0001 only once its own sheet states neither key."""


@pytest.mark.parametrize("case", sorted(_UNDRAWN))
def test_a_version_saved_before_the_sheet_support_refusal_still_opens_and_builds_with_its_sheet_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Bead bhn-tokcz (review of PR #1819 r1, P1 1): the save refuses a sheet the layer doesn't draw, but a version
    saved before that refusal still opens and builds. Its sheet reads unknown with drawing.unsupported, a release
    may waive it, no request is sent and no PDF is planned; the other part's sheet is drawn."""
    path, old, new = _UNDRAWN[case]
    project = _project(tmp_path)
    file = project.folder / path
    assert old in file.read_text()
    file.write_text(file.read_text().replace(old, new))
    if path == "benchhand.toml":
        part = project.folder / "parts" / "BRK-0001" / "part.toml"
        part.write_text(part.read_text().replace(_PART_SHEET, ""))
    refused = project.save("the bracket")
    assert isinstance(refused, SaveStopped)
    assert (refused.finding.code, refused.published) == ("drawing.unsupported", False)

    monkeypatch.setattr(
        named_save, "_unsupported_sheets", lambda _project: []
    )  # as a save before the refusal
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version, _ = _version(project)
    project.open()
    done, kernel = _build(project, version)

    assert _sheets(done) == {"BRK-0001": ("unknown", "drawing.unsupported"), "BRK-0002": ("pass", None)}
    assert kernel.drawn_parts == ["BRK-0002"]
    assert "drawings/BRK-0001.pdf" not in done.planned
    assert "doesn't draw" in _sheet_result(done, "BRK-0001")["message"]


_NOTE = '{ kind = "finish", text = "Remove burrs; edges per ISO 13715." },'
_UNFIT = {
    "a_wrapped_title_of_200": ([('title = "L-bracket 2 mm"', f'title = "{"a" * 99} {"b" * 100}"')], None),
    "a_wrapped_title_of_201": (
        [('title = "L-bracket 2 mm"', f'title = "{"a" * 100} {"b" * 100}"')],
        "drawing.over_budget",
    ),
    "a_view_at_101_1": (
        [('normal_to = "front_face" }', 'normal_to = "front_face", scale = "101:1" }')],
        "drawing.over_budget",
    ),
    "a_mark_with_no_composition": (
        [('title = "L-bracket 2 mm"', 'title = "x\u0301"')],
        "drawing.text_unsupported",
    ),
}
"""Edits to BRK-0001's ``part.toml`` that the save's ``schema`` check fails on, each with the code its sheet fails
with before any request is sent, or None for one at the boundary, which is drawn (review of PR #1797 r1)."""


@pytest.mark.parametrize("case", sorted(_UNFIT))
def test_a_version_holding_a_value_past_the_wire_or_the_font_plans_no_sheet_of_the_part(
    tmp_path: Path, case: str
) -> None:
    edits, code = _UNFIT[case]
    project = _project(tmp_path)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    for old, new in edits:
        assert old in part.read_text()
        part.write_text(part.read_text().replace(old, new))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version, _ = _version(project)

    done, kernel = _build(project, version)

    assert _sheets(done)["BRK-0002"] == ("pass", None)
    if code is None:
        assert _sheets(done)["BRK-0001"] == ("pass", None)
        return
    assert _sheets(done)["BRK-0001"] == ("fail", code)
    assert kernel.drawn_parts == ["BRK-0002"]


def test_a_title_of_decomposed_accents_is_sent_and_drawn_normalized(tmp_path: Path) -> None:
    """45 ``e`` + U+0301 are sent as 45 U+00E9, the text the record checks measured (review r1, P1 2)."""
    project = _project(tmp_path)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    part.write_text(part.read_text().replace('title = "L-bracket 2 mm"', f'title = "{"e\u0301" * 45}"'))
    version, _ = _version(project)

    done, kernel = _build(project, version)

    (request,) = [each for _, each in kernel.drawings if each.pn == "BRK-0001"]
    assert str(getattr(request.title_block.title, "root", request.title_block.title)) == "\u00e9" * 45
    assert _sheets(done)["BRK-0001"] == ("pass", None)


@pytest.mark.parametrize("count", [99, 100])
def test_a_clearance_note_counts_toward_the_sheet_s_100_notes(tmp_path: Path, count: int) -> None:
    """``bracket-sheet-fit``'s IF-001 adds a note to BRK-0001's sheet: 99 of the record's and it are sent, 100 notes
    in all; 100 and it plan no sheet, with the code the save's ``schema`` check fails with too (review r1, P1 3). The
    fake kernel's flags hold two digits, so the sent sheet's paint isn't judged here."""
    project = _project(tmp_path, FIT)
    part = project.folder / "parts" / "BRK-0001" / "part.toml"
    notes = " ".join(f'{{ kind = "general", text = "note {index}" }},' for index in range(count))
    part.write_text(part.read_text().replace(_NOTE, notes))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version, _ = _version(project)

    done, kernel = _build(project, version)

    sent = [each for _, each in kernel.drawings if each.pn == "BRK-0001"]
    if count == 99:
        assert [len(each.drawing.notes or ()) for each in sent] == [100]
        return
    assert sent == []
    assert _sheets(done)["BRK-0001"] == ("fail", "drawing.over_budget")
    assert "holds 101 notes" in _sheet_result(done, "BRK-0001")["message"]

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""fidelity: the derived basis of a bought part, the findings of its check and whether it counts as a pass, row by
row of spec 005's decision table (FR-012 to FR-017, FR-085), and how the check meets a STEP artifact that is
missing, no regular file or outside the record, and a model.py that is no regular file."""

from __future__ import annotations

import hashlib
import os
import signal
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any

import pytest
import yaml
from benchhand_core.flow import merge
from benchhand_core.record import documents, fidelity
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Part
from benchhand_core.record.validate import validate

STEP_BYTES = b"ISO-10303-21;\nHEADER;\nFILE_NAME('bearing.step');\nENDSEC;\nEND-ISO-10303-21;\n"
STEP_SHA = hashlib.sha256(STEP_BYTES).hexdigest()
OTHER_BYTES = b"ISO-10303-21;\nHEADER;\nFILE_NAME('another bearing.step');\nENDSEC;\nEND-ISO-10303-21;\n"
STEP_FILE = "bearing.step"
URL = "https://example.com/catalogue/bearing-625"
PN = "BRG-0001"
OTHER = "BRG-0002"
ENVELOPE_NAME = "model.py"
PART_FILE = "part.yaml"

FIDELITY_CODES = {
    "part.fidelity_envelope",
    "part.dimension_source_missing",
    "part.envelope_missing",
    "part.step_missing",
    "part.step_changed",
}
AS_BOUGHT, ENVELOPE, NOT_CLEARED = (
    fidelity.Basis.as_bought,
    fidelity.Basis.envelope,
    fidelity.Basis.not_cleared,
)
WARNING, ERROR = Severity.warning, Severity.error

Step = str | bytes | None
"""A part's STEP: None, "url" (named by url and sha256, no artifact), "named" (an artifact with no file) or the
bytes of its named artifact's file."""


def part_folder(pn: str) -> str:
    return f"{documents.PARTS_DIR}/{pn}"


def part_path(pn: str) -> str:
    return f"{part_folder(pn)}/{PART_FILE}"


def envelope_path(pn: str) -> str:
    return f"{part_folder(pn)}/{ENVELOPE_NAME}"


def artifact(pn: str) -> str:
    """The STEP artifact as the record names it, relative to design/."""
    return f"parts/{pn}/sources/{STEP_FILE}"


def artifact_path(pn: str) -> str:
    return f"{documents.DESIGN}/{artifact(pn)}"


def bought_part(pn: str, *, source: bool, step: Step) -> dict[str, Any]:
    part: dict[str, Any] = {
        "PN": pn,
        "rev": "X1",
        "title": "Deep groove ball bearing",
        "material": "Bearing steel",
        "process": "purchased",
        "finish": "As supplied",
        "mass_target": 5,
        "make_buy": "buy",
    }
    geometry: dict[str, Any] = {}
    if source:
        geometry["dimension_source"] = {
            "kind": "datasheet",
            "reference": "Supplier catalogue, dimensions table",
            "url": URL,
            "accessed": "2026-11-28",
        }
    if step == "url":
        geometry["step"] = {"origin": "supplier", "sha256": STEP_SHA, "url": URL, "accessed": "2026-11-28"}
    elif step is not None:
        geometry["step"] = {"origin": "supplier", "sha256": STEP_SHA, "artifact": artifact(pn)}
    if geometry:
        part["bought_geometry"] = geometry
    return part


def write_part(root: Path, part: dict[str, Any]) -> Path:
    folder = root / part_folder(part["PN"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / PART_FILE).write_text(yaml.safe_dump(part, sort_keys=False), encoding="utf-8")
    return folder


def make(root: Path, pn: str, *, envelope: bool, source: bool, step: Step = None) -> Path:
    """A bought part and its folder: a model.py when `envelope`, and the STEP file when `step` is its bytes."""
    folder = write_part(root, bought_part(pn, source=source, step=step))
    if envelope:
        (folder / ENVELOPE_NAME).write_text("import cadquery\n", encoding="utf-8")
    if isinstance(step, bytes):
        (folder / "sources").mkdir()
        (folder / "sources" / STEP_FILE).write_bytes(step)
    return folder


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / documents.PARTS_DIR).mkdir(parents=True)
    return project


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder outside the record holding a model.py and a STEP whose bytes match the recorded sha256, so a
    read that followed a link to them would count."""
    folder = tmp_path / "outside"
    (folder / "sources").mkdir(parents=True)
    (folder / ENVELOPE_NAME).write_bytes(b"raise SystemExit('outside')\n")
    (folder / "sources" / STEP_FILE).write_bytes(STEP_BYTES)
    return folder


@pytest.fixture
def alarm() -> Iterator[None]:
    """Fail a test that blocks for more than five seconds instead of hanging the run."""

    def blocked(_signum: int, _frame: FrameType | None) -> None:
        raise TimeoutError("the check blocked")

    previous = signal.signal(signal.SIGALRM, blocked)
    signal.alarm(5)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


Row = tuple[str, Severity, str | None, str | None]
"""A finding as a test compares it: its code, its severity, its project-relative path and its pointer."""

Reading = tuple[fidelity.Basis, list[Row], bool]
"""What a test expects of a part: its basis, its exact findings and whether it counts as a pass."""


def rows(findings: tuple[Finding, ...] | list[Finding]) -> list[Row]:
    return [(finding.code, finding.severity, finding.path, finding.pointer) for finding in findings]


def assess_one(root: Path, pn: str) -> fidelity.PartFidelity:
    assessed = fidelity.assess(root)
    assert list(assessed) == [pn]
    return assessed[pn]


def assert_reading(reading: fidelity.PartFidelity, expected: Reading, pn: str, root: Path) -> None:
    """The basis, the exact findings and counts_as_pass; each finding names the part and quotes no host path,
    no file bytes and no hash."""
    basis, findings, passes = expected
    assert reading.basis is basis
    assert rows(reading.findings) == findings
    assert fidelity.counts_as_pass(reading.basis, reading.findings) is passes
    for finding in reading.findings:
        assert finding.subject == pn
        assert_quotes_nothing(finding, root)


def assert_quotes_nothing(finding: Finding, root: Path) -> None:
    assert str(root.parent) not in finding.message
    assert str(root.parent) not in (finding.path or "")
    assert STEP_SHA not in finding.message
    assert "ISO-10303" not in finding.message


def warned(pn: str) -> Row:
    return ("part.fidelity_envelope", WARNING, part_path(pn), "/bought_geometry/dimension_source")


def no_source(pn: str) -> Row:
    return ("part.dimension_source_missing", ERROR, part_path(pn), None)


def no_envelope(pn: str) -> Row:
    return ("part.envelope_missing", ERROR, envelope_path(pn), None)


def missing(pn: str) -> Row:
    return ("part.step_missing", ERROR, artifact_path(pn), None)


def changed(pn: str) -> Row:
    return ("part.step_changed", ERROR, artifact_path(pn), None)


def step_refused(pn: str) -> Row:
    """A STEP artifact refused: located at its part's part.yaml and the artifact field, never at its own path."""
    return ("record.path_refused", ERROR, part_path(pn), "/bought_geometry/step/artifact")


@dataclass(frozen=True)
class Case:
    """One row of the decision table, as one bought part."""

    envelope: bool
    source: bool
    step: Step
    expected: Callable[[str], Reading]


TABLE = {
    "envelope and source, no STEP": Case(True, True, None, lambda pn: (ENVELOPE, [warned(pn)], True)),
    "a STEP named by url and sha256, no artifact": Case(False, False, "url", lambda _: (AS_BOUGHT, [], True)),
    "a named artifact whose bytes match": Case(False, False, STEP_BYTES, lambda _: (AS_BOUGHT, [], True)),
    "envelope, no source": Case(True, False, None, lambda pn: (NOT_CLEARED, [no_source(pn)], False)),
    "source, no envelope": Case(False, True, None, lambda pn: (NOT_CLEARED, [no_envelope(pn)], False)),
    "neither": Case(False, False, None, lambda pn: (NOT_CLEARED, [no_source(pn), no_envelope(pn)], False)),
    "envelope and source, the named artifact missing": Case(
        True, True, "named", lambda pn: (ENVELOPE, [missing(pn), warned(pn)], False)
    ),
    "envelope and source, the named artifact changed": Case(
        True, True, OTHER_BYTES, lambda pn: (ENVELOPE, [changed(pn), warned(pn)], False)
    ),
    "envelope, no source, the named artifact missing": Case(
        True, False, "named", lambda pn: (NOT_CLEARED, [missing(pn), no_source(pn)], False)
    ),
    "source, no envelope, the named artifact changed": Case(
        False, True, OTHER_BYTES, lambda pn: (NOT_CLEARED, [changed(pn), no_envelope(pn)], False)
    ),
    "neither, the named artifact changed": Case(
        False,
        False,
        OTHER_BYTES,
        lambda pn: (NOT_CLEARED, [changed(pn), no_source(pn), no_envelope(pn)], False),
    ),
}


@pytest.mark.parametrize("case", TABLE.values(), ids=TABLE.keys())
def test_each_row_of_the_decision_table(root: Path, case: Case) -> None:
    make(root, PN, envelope=case.envelope, source=case.source, step=case.step)

    reading = assess_one(root, PN)

    assert_reading(reading, case.expected(PN), PN, root)
    assert fidelity.check(root) == list(reading.findings)


def test_the_sc_003_four_parts(root: Path) -> None:
    make(root, "BRG-0001", envelope=True, source=True)
    make(root, "BRG-0002", envelope=False, source=False, step="url")
    make(root, "BRG-0003", envelope=True, source=False)
    make(root, "BRG-0004", envelope=False, source=True)

    assessed = fidelity.assess(root)

    assert_reading(assessed["BRG-0001"], (ENVELOPE, [warned("BRG-0001")], True), "BRG-0001", root)
    assert_reading(assessed["BRG-0002"], (AS_BOUGHT, [], True), "BRG-0002", root)
    assert_reading(assessed["BRG-0003"], (NOT_CLEARED, [no_source("BRG-0003")], False), "BRG-0003", root)
    assert_reading(assessed["BRG-0004"], (NOT_CLEARED, [no_envelope("BRG-0004")], False), "BRG-0004", root)


def test_a_made_part_has_no_basis_and_no_finding(root: Path) -> None:
    made = bought_part("FRM-0001", source=False, step=None) | {"make_buy": "make", "process": "fdm"}
    write_part(root, made)

    assert fidelity.assess(root) == {}
    assert fidelity.check(root) == []


def test_validate_gives_none_of_the_fidelity_findings(template: Path) -> None:
    make(template, "BRG-0001", envelope=True, source=True)
    make(template, "BRG-0002", envelope=False, source=False, step="url")
    make(template, "BRG-0003", envelope=True, source=False, step="named")
    make(template, "BRG-0004", envelope=False, source=True, step=OTHER_BYTES)
    assert {finding.code for finding in fidelity.check(template)} == FIDELITY_CODES

    codes = {finding.code for finding in validate(template)}

    assert not codes & FIDELITY_CODES


def test_the_basis_has_three_values_and_the_stage_domain_stays_f0_to_f3() -> None:
    assert {basis.value for basis in fidelity.Basis} == {"F3-as-bought", "F3-envelope", "not cleared"}
    assert merge.FIDELITIES == ("F0", "F1", "F2", "F3")


# --- the basis is derived from the part: a settled match can't clear a part with no STEP -----------------------


@pytest.mark.parametrize("matched", [True, False], ids=["matched", "unmatched"])
@pytest.mark.parametrize("envelope", [True, False], ids=["envelope", "no-envelope"])
@pytest.mark.parametrize("source", [True, False], ids=["source", "no-source"])
def test_a_part_without_a_step_is_never_as_bought_whatever_the_caller_passes(
    source: bool, envelope: bool, matched: bool
) -> None:
    bare = Part.model_validate(bought_part(PN, source=source, step=None))

    expected = ENVELOPE if envelope and source else NOT_CLEARED
    assert fidelity.basis(bare, envelope, artifact_matched=matched) is expected


def test_a_step_with_no_artifact_counts_and_a_named_one_only_once_its_bytes_matched() -> None:
    by_url = Part.model_validate(bought_part(PN, source=False, step="url"))
    named = Part.model_validate(bought_part(PN, source=False, step="named"))

    assert fidelity.basis(by_url, False) is AS_BOUGHT
    assert fidelity.basis(named, False) is NOT_CLEARED
    assert fidelity.basis(named, False, artifact_matched=True) is AS_BOUGHT


# --- model.py is a file seen, never run: only a regular file is an envelope --------------------------------------


@pytest.mark.usefixtures("alarm")
def test_a_counting_step_beside_a_fifo_model_py_gives_no_finding(root: Path) -> None:
    folder = make(root, PN, envelope=False, source=False, step=STEP_BYTES)
    os.mkfifo(folder / ENVELOPE_NAME)

    reading = assess_one(root, PN)

    assert_reading(reading, (AS_BOUGHT, [], True), PN, root)


@pytest.mark.usefixtures("alarm")
@pytest.mark.parametrize("kind", ["fifo", "folder"])
def test_a_model_py_that_is_no_regular_file_is_not_available_without_blocking(root: Path, kind: str) -> None:
    folder = make(root, PN, envelope=False, source=True)
    if kind == "fifo":
        os.mkfifo(folder / ENVELOPE_NAME)
    else:
        (folder / ENVELOPE_NAME).mkdir()

    reading = assess_one(root, PN)

    assert_reading(reading, (NOT_CLEARED, [no_envelope(PN)], False), PN, root)


def test_a_model_py_that_cant_be_examined_is_no_envelope(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make(root, PN, envelope=True, source=True)
    real = Path.is_file

    def refused(path: Path) -> bool:
        if path.name == ENVELOPE_NAME:
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(Path, "is_file", refused)

    reading = assess_one(root, PN)

    assert_reading(reading, (NOT_CLEARED, [no_envelope(PN)], False), PN, root)


# --- a named STEP artifact that is no regular file, or lies outside the record, doesn't count -----------------------


@pytest.mark.usefixtures("alarm")
@pytest.mark.parametrize("kind", ["folder", "fifo"])
def test_a_step_artifact_that_is_a_folder_or_a_fifo_doesnt_count_and_doesnt_block(
    root: Path, kind: str
) -> None:
    folder = make(root, PN, envelope=True, source=True, step="named")
    (folder / "sources").mkdir()
    target = folder / "sources" / STEP_FILE
    if kind == "folder":
        target.mkdir()
    else:
        os.mkfifo(target)

    reading = assess_one(root, PN)

    assert_reading(reading, (ENVELOPE, [missing(PN), warned(PN)], False), PN, root)


def test_a_step_artifact_linked_outside_the_record_is_refused(root: Path, outside: Path) -> None:
    folder = make(root, PN, envelope=True, source=True, step="named")
    (folder / "sources").mkdir()
    (folder / "sources" / STEP_FILE).symlink_to(outside / "sources" / STEP_FILE)

    reading = assess_one(root, PN)

    assert_reading(reading, (ENVELOPE, [step_refused(PN), warned(PN)], False), PN, root)


def with_artifact(part: Part, text: str) -> Part:
    """`part` with its STEP artifact set to `text`, unchecked, as a caller could hand the check any part."""
    geometry = part.bought_geometry
    assert geometry is not None and geometry.step is not None
    step = geometry.step.model_copy(update={"artifact": text})
    return part.model_copy(update={"bought_geometry": geometry.model_copy(update={"step": step})})


@pytest.mark.parametrize("kind", ["climbing", "absolute"])
def test_an_artifact_path_that_climbs_or_is_absolute_is_refused_and_the_next_part_is_assessed(
    root: Path, outside: Path, kind: str
) -> None:
    make(root, PN, envelope=True, source=True)
    make(root, OTHER, envelope=False, source=False, step=STEP_BYTES)
    target = outside / "sources" / STEP_FILE
    text = str(target) if kind == "absolute" else f"../../outside/sources/{STEP_FILE}"
    hostile = with_artifact(Part.model_validate(bought_part(PN, source=True, step="named")), text)
    counted = Part.model_validate(bought_part(OTHER, source=False, step=STEP_BYTES))

    reading = fidelity.assess_part(root, PN, hostile)
    other = fidelity.assess_part(root, OTHER, counted)

    assert_reading(reading, (ENVELOPE, [step_refused(PN), warned(PN)], False), PN, root)
    assert_reading(other, (AS_BOUGHT, [], True), OTHER, root)
    assert text not in reading.findings[0].message


def test_the_contract_refuses_a_climbing_artifact_so_check_assesses_only_the_parts_that_read(
    root: Path,
) -> None:
    hostile = bought_part(PN, source=True, step="named")
    hostile["bought_geometry"]["step"]["artifact"] = f"parts/{PN}/sources/../../../outside/{STEP_FILE}"
    (write_part(root, hostile) / ENVELOPE_NAME).write_text("import cadquery\n", encoding="utf-8")
    make(root, OTHER, envelope=True, source=True, step=STEP_BYTES)

    assessed = fidelity.assess(root)

    assert list(assessed) == [OTHER]
    assert_reading(assessed[OTHER], (AS_BOUGHT, [], True), OTHER, root)


def test_a_part_yaml_that_fails_its_contract_has_no_basis(root: Path) -> None:
    write_part(root, bought_part(PN, source=True, step=None) | {"mass_target": "heavy"})
    make(root, OTHER, envelope=True, source=True)

    assessed = fidelity.assess(root)

    assert list(assessed) == [OTHER]
    assert fidelity.check(root) == list(assessed[OTHER].findings)


def test_a_project_with_no_record_has_no_part(tmp_path: Path) -> None:
    assert fidelity.assess(tmp_path) == {}
    assert fidelity.check(tmp_path) == []

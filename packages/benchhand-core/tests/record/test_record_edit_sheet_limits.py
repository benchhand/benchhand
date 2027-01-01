# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.edit`` refuses a value no part sheet can hold, at the limit's boundary, on a copy of ``bracket-sheet``
(limits audit, Drawing; beads bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-fla3u, bhn-2nqrr, bhn-1q9hw).

The title block's cells shrink a value to 1.8 mm and wrap it at a space onto two lines
(``benchhand_core.drawing.cellfit``), so the boundaries here are those of one word on one line at 1.8 mm: 109
characters for the Title cell, 100 for Finish, 63 for Material, and 49 on each of two lines for the General
tolerances. A value at the boundary is written; one past it is ``drawing.cell_unfit``, which names the field, the cell
and the length, and nothing is written. So is a stated scale past 1:100, as ``drawing.over_budget``, a note past 500
characters and more than 100 notes. A value the file holds already stays, so an edit of another value still writes."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.project.open import Opened, open_project
from repo_support import CHECKOUT

from record.test_record_edit_tool import codes, edit, read

BRACKET = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
PART = "parts/BRK-0001/part.toml"
NOTES = '{ kind = "finish", text = "Remove burrs; edges per ISO 13715." },'


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("template") / "bracket"
    shutil.copytree(BRACKET, folder)
    assert isinstance(open_project(folder.resolve(), init=True), Opened)
    return folder.resolve()


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "bracket"
    shutil.copytree(template, folder, symlinks=True)
    return folder.resolve()


def _edit(root: Path, path: str, old: str, new: str):
    text, start = read(root, path)
    assert old in text
    return edit(root, path, start, text.replace(old, new, 1))


def _notes(count: int, length: int) -> str:
    return " ".join(f'{{ kind = "finish", text = "{"n" * length}" }},' for _ in range(count))


def _policy(angular: str) -> tuple[str, str]:
    return (
        "[drawing.tolerance_policies.fdm_general]",
        '[drawing.tolerance_policies.fine]\nkind = "limits"\nlinear_mm = 1e-42\n'
        f'angular_deg = {angular}\napplies_to = ["fdm"]\nreference = "calibration"\n\n'
        "[drawing.tolerance_policies.fdm_general]",
    )


@dataclass(frozen=True)
class Case:
    path: str
    old: str
    form: str
    limit: int
    cell: str


CASES = {
    "title": Case(PART, 'title = "L-bracket 2 mm"', 'title = "{}"', 109, "Title"),
    "finish": Case(PART, 'finish = "As printed; deburred"', 'finish = "{}"', 100, "Finish"),
    "material": Case("materials.toml", 'name = "PETG"', 'name = "{}"', 63, "Material"),
}


@pytest.mark.parametrize("field", list(CASES))
def test_a_title_block_value_at_its_cell_s_fit_limit_is_written_and_one_past_it_is_refused(
    root: Path, field: str
) -> None:
    case = CASES[field]
    path, old, form, limit, cell, letter = case.path, case.old, case.form, case.limit, case.cell, field[0]
    at_limit = _edit(root, path, old, form.format(letter * limit))
    assert (at_limit.status, at_limit.findings) == (EnvelopeStatus.ok, [])
    before = (root / path).read_bytes()

    past = _edit(root, path, form.format(letter * limit), form.format(letter * (limit + 1)))

    assert (past.status, codes(past)) == (EnvelopeStatus.error, ["drawing.cell_unfit"])
    [finding] = past.findings
    assert finding.path == path
    assert f"is {limit + 1:,} characters" in finding.message
    assert f"{cell} cell" in finding.message
    assert f"at most {limit} on one line" in finding.message
    assert (root / path).read_bytes() == before


def test_a_long_title_with_spaces_is_written_as_the_cell_wraps_it(root: Path) -> None:
    """Two lines of 109 at 1.8 mm: a 200-character title of short words fits."""
    title = " ".join(["word"] * 40)[:200]
    result = _edit(root, PART, 'title = "L-bracket 2 mm"', f'title = "{title}"')
    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])


def test_a_tolerance_policy_whose_text_fits_two_lines_is_written_and_one_past_is_refused(root: Path) -> None:
    """±1e-42 mm and ±1e-45° are 49 characters on each of two lines; 1e-46° makes the second 50 (bead bhn-2nqrr)."""
    old, new = _policy("1e-45")
    assert _edit(root, "benchhand.toml", old, new).status is EnvelopeStatus.ok

    past = _edit(root, "benchhand.toml", "angular_deg = 1e-45", "angular_deg = 1e-46")

    assert codes(past) == ["drawing.cell_unfit"]
    assert past.findings[0].pointer == "/drawing/tolerance_policies/fine"
    assert "General tolerances cell" in past.findings[0].message


def test_a_stated_scale_up_to_1_100_is_written_and_one_past_it_is_refused(root: Path) -> None:
    """The sheet draws scales from 1:100 to 100:1, three digits a side (bead bhn-fla3u)."""
    assert _edit(root, PART, 'scale = "2:1"', 'scale = "1:100"').status is EnvelopeStatus.ok

    past = _edit(root, PART, 'scale = "1:100"', 'scale = "1:101"')
    long = _edit(root, PART, 'scale = "1:100"', 'scale = "1:1000000000"')

    assert codes(past) == codes(long) == ["drawing.over_budget"]
    assert past.findings[0].pointer == "/drawing/sheet/scale"


@pytest.mark.parametrize(
    ("count", "length", "refused"), [(1, 500, False), (1, 501, True), (100, 1, False), (101, 1, True)]
)
def test_notes_up_to_the_annotation_model_s_bounds_are_written_and_one_past_is_refused(
    root: Path, count: int, length: int, refused: bool
) -> None:
    """A note is at most 500 characters and a sheet holds 100 (bead bhn-1q9hw)."""
    result = _edit(root, PART, NOTES, _notes(count, length))
    if not refused:
        assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
        return
    assert codes(result) == ["drawing.over_budget"]
    expected = "/drawing/notes/0/text" if length > 1 else "/drawing/notes"
    assert result.findings[0].pointer == expected


def test_an_edit_of_another_value_keeps_a_long_value_the_file_already_holds(root: Path) -> None:
    """Reading stays tolerant: a title no cell holds, written by hand, doesn't stop an edit of the finish."""
    text = (root / PART).read_text()
    (root / PART).write_text(text.replace('title = "L-bracket 2 mm"', f'title = "{"t" * 110}"'))

    result = _edit(root, PART, 'finish = "As printed; deburred"', 'finish = "As printed"')

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])


def test_a_project_with_no_drawing_defaults_takes_any_material_name(root: Path) -> None:
    text, start = read(root, "benchhand.toml")
    assert (
        edit(root, "benchhand.toml", start, text[: text.index("# The part-sheet defaults")]).status
        is EnvelopeStatus.ok
    )

    result = _edit(root, "materials.toml", 'name = "PETG"', f'name = "{"m" * 64}"')

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])

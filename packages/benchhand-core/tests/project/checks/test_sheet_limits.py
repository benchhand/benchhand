# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``schema`` save check fails on a record value no part sheet can hold, at the boundary of each limit, on a copy
of ``bracket-sheet`` (limits audit, Drawing; beads bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-fla3u, bhn-2nqrr,
bhn-1q9hw; review of PR #1797 r1). The boundaries are ``benchhand_core.drawing.cellfit``'s, whose measure and fit the
drawing provider paints by, and the wire's; the same value one past each is ``fail`` at its field. The bracket's own
values pass, as each case's value at its limit does."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from repo_support import CHECKOUT

from .support import edit, findings, save_checks

BRACKET = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
FIT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet-fit"
PART = "parts/BRK-0001/part.toml"
NOTE = '{ kind = "finish", text = "Remove burrs; edges per ISO 13715." },'
POLICY = "[drawing.tolerance_policies.fdm_general]"


def _policy(angular: str) -> str:
    return (
        f'[drawing.tolerance_policies.fine]\nkind = "limits"\nlinear_mm = 1e-42\nangular_deg = {angular}\n'
        f'applies_to = ["fdm"]\nreference = "calibration"\n\n{POLICY}'
    )


def _notes(count: int, length: int) -> str:
    return " ".join(f'{{ kind = "finish", text = "{"n" * length}" }},' for _ in range(count))


@dataclass(frozen=True)
class Limit:
    path: str
    old: str
    at: str
    past: str
    code: str
    pointer: str
    subject: str = "BRK-0001"


LIMITS = {
    "title": Limit(
        PART,
        'title = "L-bracket 2 mm"',
        f'title = "{"t" * 109}"',
        f'title = "{"t" * 110}"',
        "drawing.cell_unfit",
        "/title",
    ),
    "finish": Limit(
        PART,
        'finish = "As printed; deburred"',
        f'finish = "{"f" * 100}"',
        f'finish = "{"f" * 101}"',
        "drawing.cell_unfit",
        "/finish",
    ),
    "material": Limit(
        "materials.toml",
        'name = "PETG"',
        f'name = "{"m" * 63}"',
        f'name = "{"m" * 64}"',
        "drawing.cell_unfit",
        "/petg/name",
        "petg.name",
    ),
    "scale": Limit(
        PART,
        'scale = "2:1"',
        'scale = "100:1"',
        'scale = "101:1"',
        "drawing.over_budget",
        "/drawing/sheet/scale",
    ),
    "tolerance": Limit(
        "benchhand.toml",
        POLICY,
        _policy("1e-45"),
        _policy("1e-46"),
        "drawing.cell_unfit",
        "/drawing/tolerance_policies/fine",
        "drawing.tolerance_policies.fine",
    ),
    "wrapped_title": Limit(
        PART,
        'title = "L-bracket 2 mm"',
        f'title = "{"a" * 99} {"b" * 100}"',
        f'title = "{"a" * 100} {"b" * 100}"',
        "drawing.over_budget",
        "/title",
    ),
    "wrapped_finish": Limit(
        PART,
        'finish = "As printed; deburred"',
        f'finish = "{"a" * 99} {"b" * 100}"',
        f'finish = "{"a" * 100} {"b" * 100}"',
        "drawing.over_budget",
        "/finish",
    ),
    "view_scale": Limit(
        PART,
        'normal_to = "front_face" }',
        'normal_to = "front_face", scale = "2:1" }',
        'normal_to = "front_face", scale = "101:1" }',
        "drawing.over_budget",
        "/drawing/views/0/scale",
    ),
    "detail_scale": Limit(
        PART,
        '{ id = "right", kind = "orthographic", normal_to = "base_end_face" },',
        '{ id = "right", kind = "orthographic", normal_to = "base_end_face" },\n'
        '  { id = "detail_hole", kind = "detail", feature = "hole", scale = "100:1" },',
        '{ id = "right", kind = "orthographic", normal_to = "base_end_face" },\n'
        '  { id = "detail_hole", kind = "detail", feature = "hole", scale = "101:1" },',
        "drawing.over_budget",
        "/drawing/views/3/scale",
    ),
    "accent": Limit(
        PART,
        'title = "L-bracket 2 mm"',
        f'title = "{"e\u0301" * 45}"',
        'title = "x\u0301"',
        "drawing.text_unsupported",
        "/title",
    ),
    "note": Limit(PART, NOTE, _notes(1, 195), _notes(1, 196), "drawing.over_budget", "/drawing/notes/0/text"),
    "long_note": Limit(
        PART, NOTE, _notes(1, 195), _notes(1, 500), "drawing.over_budget", "/drawing/notes/0/text"
    ),
    "notes": Limit(PART, NOTE, _notes(100, 1), _notes(101, 1), "drawing.over_budget", "/drawing/notes"),
}


@pytest.fixture
def bracket(tmp_path: Path) -> Path:
    root = tmp_path / "bracket"
    shutil.copytree(BRACKET, root)
    return root


@pytest.mark.parametrize("name", list(LIMITS))
def test_a_value_at_its_limit_passes_and_one_past_it_fails_at_its_field(bracket: Path, name: str) -> None:
    limit = LIMITS[name]
    edit(bracket, limit.path, limit.old, limit.at)
    assert save_checks(bracket)["schema"].status.value == "pass", limit.at
    edit(bracket, limit.path, limit.at, limit.past)

    result = save_checks(bracket)["schema"]

    assert (result.status.value, result.reason) == ("fail", limit.code)
    assert findings(result) == [("fail", limit.code, limit.subject)]
    [found] = (result.report or {})["findings"]
    assert (found["path"], found["pointer"]) == (limit.path, limit.pointer)
    assert "so no part sheet can be drawn with it" in found["message"]


def test_a_part_with_no_drawing_table_has_no_sheet_to_fit(bracket: Path) -> None:
    """A title no Title cell holds is a part's own affair until it has a ``[drawing]`` table."""
    text = (bracket / PART).read_text(encoding="utf-8")
    (bracket / PART).write_text(
        text.replace('title = "L-bracket 2 mm"', f'title = "{"t" * 110}"'), encoding="utf-8"
    )
    assert save_checks(bracket)["schema"].status.value == "fail"
    head, _, _ = (bracket / PART).read_text(encoding="utf-8").partition("[drawing]")
    (bracket / PART).write_text(head, encoding="utf-8")
    assert save_checks(bracket)["schema"].status.value == "pass"


def test_a_project_with_no_drawing_defaults_takes_any_material_name(bracket: Path) -> None:
    """A material is drawn only in a project whose ``benchhand.toml`` has ``[drawing]``: without it no sheet is."""
    edit(bracket, "materials.toml", 'name = "PETG"', f'name = "{"m" * 64}"')
    assert save_checks(bracket)["schema"].status.value == "fail"
    config = bracket / "benchhand.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text[: text.index("# The part-sheet defaults")], encoding="utf-8")
    schema = save_checks(bracket)["schema"]
    assert "drawing.cell_unfit" not in [code for _, code, _ in findings(schema)]


@pytest.mark.parametrize(("count", "status"), [(99, "pass"), (100, "fail")])
def test_a_clearance_note_counts_toward_the_sheet_s_100_notes(bracket: Path, count: int, status: str) -> None:
    """``bracket-sheet-fit``'s IF-001 adds a note to BRK-0001's sheet, as the build does: 99 of the record's and it
    pass, 100 and it fail at the notes with the code the build plans no sheet with (review of PR #1797 r1, P1 3)."""
    shutil.copytree(FIT, bracket, dirs_exist_ok=True)
    edit(
        bracket,
        PART,
        NOTE,
        " ".join(f'{{ kind = "general", text = "note {index}" }},' for index in range(count)),
    )

    result = save_checks(bracket)["schema"]

    assert result.status.value == status
    if status == "fail":
        [found] = (result.report or {})["findings"]
        assert (found["code"], found["pointer"]) == ("drawing.over_budget", "/drawing/notes")
        assert "holds 100 notes and 1 of its clearance-only fits" in found["message"]

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``schema`` save check fails on a record value no part sheet can hold, at the boundary of each limit, on a copy
of ``bracket-sheet`` (limits audit, Drawing; beads bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-fla3u, bhn-2nqrr,
bhn-1q9hw). The boundaries are ``benchhand_core.drawing.cellfit``'s, which the drawing provider paints by; the same
value one past each is ``fail`` at its field."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from repo_support import CHECKOUT

from .support import edit, findings, save_checks

BRACKET = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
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
    "note": Limit(PART, NOTE, _notes(1, 500), _notes(1, 501), "drawing.over_budget", "/drawing/notes/0/text"),
    "notes": Limit(PART, NOTE, _notes(100, 1), _notes(101, 1), "drawing.over_budget", "/drawing/notes"),
}


@pytest.fixture
def bracket(tmp_path: Path) -> Path:
    root = tmp_path / "bracket"
    shutil.copytree(BRACKET, root)
    return root


def test_the_bracket_s_own_values_fit_its_sheet(bracket: Path) -> None:
    assert save_checks(bracket)["schema"].status.value == "pass"


@pytest.mark.parametrize("name", list(LIMITS))
def test_a_value_at_its_limit_passes_and_one_past_it_fails_at_its_field(bracket: Path, name: str) -> None:
    limit = LIMITS[name]
    edit(bracket, limit.path, limit.old, limit.at)
    assert save_checks(bracket)["schema"].status.value == "pass"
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

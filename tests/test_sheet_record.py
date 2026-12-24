# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet record (design-v8.7 §§6, 7; M3.23, bead bhn-ni4ib.24).

``sheet-bracket`` is the project of the bead's acceptance: a 2 mm DC01 bracket on §7's ``brake-a``. It loads through
the project loaders, its ``[hints.sheet]`` and ``[dc01.sheet]`` tables and its machine resolve, and a table that
breaks its contract is a ``record.schema`` finding at the field. The press brake's own rules are
``packages/benchhand-core/tests/machines/test_sheet_machines.py``.

``sheet-box`` (M3.25) is the fixture whose bends no press-brake order clears. Not here: the sheet checks, the unfold and
the bend plan, which are ``packages/benchhand-core/tests/process/test_sheet.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.sheet_schema import (
    SheetHints,
    SheetMaterial,
    SheetSource,
    SheetSourceKind,
)
from benchhand_core.machines.library import judge_library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.project import load
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.settings import load_project_settings

BRACKET = Path(__file__).resolve().parent / "fixtures" / "sheet-bracket"
BOX = Path(__file__).resolve().parent / "fixtures" / "sheet-box"
PART_FILE = "parts/BRK-0001/part.toml"
MATERIALS_FILE = "materials.toml"


def _text(relative: str) -> str:
    return (BRACKET / relative).read_text(encoding="utf-8")


def test_sheet_bracket_loads_and_validates() -> None:
    loaded: list[load.Loaded[Any]] = [
        load.load_part(BRACKET, "BRK-0001"),
        load.load_materials(BRACKET),
        load.load_machines(BRACKET),
        load.load_flow(BRACKET),
        load_assembly(BRACKET),
        load_project_settings(BRACKET),
    ]

    assert [(each.path, each.findings) for each in loaded if each.findings or each.model is None] == []


def test_sheet_box_loads_and_validates_as_a_1_5_mm_dc01_part_on_the_same_press_brake() -> None:
    loaded: list[load.Loaded[Any]] = [
        load.load_part(BOX, "BOX-0001"),
        load.load_materials(BOX),
        load.load_machines(BOX),
        load.load_flow(BOX),
        load_assembly(BOX),
        load_project_settings(BOX),
    ]

    assert [(each.path, each.findings) for each in loaded if each.findings or each.model is None] == []
    part = loaded[0].model
    assert part is not None and part.hints is not None
    assert (part.process, part.material) == ("sheet", "dc01")
    assert part.hints.sheet == SheetHints(punch="straight-88", die="v12")
    assert (BOX / "machines.toml").read_bytes() == (BRACKET / "machines.toml").read_bytes()


def test_sheet_bracket_is_a_2_mm_dc01_part_hinted_to_the_punch_and_die_of_brake_a() -> None:
    part = load.load_part(BRACKET, "BRK-0001")
    materials = load.load_materials(BRACKET)
    settings = load_project_settings(BRACKET).document

    assert part.model is not None and materials.model is not None and settings is not None
    assert (part.model.process, part.model.material) == ("sheet", "dc01")
    assert part.model.hints is not None
    assert part.model.hints.sheet == SheetHints(punch="straight-88", die="v12")
    assert part.document is not None
    assert part.document["parameters"]["thickness"] == 2.0
    assert part.document["parameters"]["inner_radius"] == 2.0
    assert part.document["parameters"]["hole_diameter"] == 6.0
    material = materials.model.root["dc01"]
    assert material.sheet == SheetMaterial(
        rm_mpa=410,
        min_r_over_t=0.5,
        min_r_over_t_along_grain=1.0,
        hem_allowed=True,
        source=SheetSource(
            kind=SheetSourceKind.standard, ref="EN 10130, DC01: Rm 270 to 410 MPa", date="2026-12-22"
        ),
    )
    assert settings["machines"] == {"sheet": "brake-a"}


def test_the_brake_of_sheet_bracket_resolves_from_the_projects_file_and_holds_the_tools_its_hints_name() -> (
    None
):
    view = load_machine_view(BRACKET)
    library = judge_library(BRACKET, b"")

    resolved = resolve_in_use(view, library, "sheet")

    assert view.needed == ("sheet",)
    assert isinstance(resolved, ResolvedMachine), resolved
    assert resolved.id == "brake-a"
    part = load.load_part(BRACKET, "BRK-0001").document
    assert part is not None
    hints = part["hints"]["sheet"]
    assert hints["punch"] in {tool.name for tool in resolved.model.punches}  # type: ignore[union-attr]
    assert hints["die"] in {tool.name for tool in resolved.model.dies}  # type: ignore[union-attr]


HINT_REFUSALS = {
    "no die": ('die = "v12"\n', "", "/hints/sheet"),
    "no punch": ('punch = "straight-88"\n', "", "/hints/sheet"),
    "an unknown field": ('die = "v12"\n', 'die = "v12"\nbends = 2\n', "/hints/sheet"),
    "a rolling direction of 360": (
        'die = "v12"\n',
        'die = "v12"\nrolling_direction_deg = 360\n',
        "/hints/sheet/rolling_direction_deg",
    ),
    "a negative rolling direction": (
        'die = "v12"\n',
        'die = "v12"\nrolling_direction_deg = -1\n',
        "/hints/sheet/rolling_direction_deg",
    ),
}


@pytest.mark.parametrize(("before", "after", "pointer"), HINT_REFUSALS.values(), ids=HINT_REFUSALS.keys())
def test_a_hints_sheet_table_that_breaks_a_rule_is_refused_at_the_field(
    before: str, after: str, pointer: str
) -> None:
    text = _text(PART_FILE).replace(before, after)
    assert text != _text(PART_FILE)

    found = load.judge(PART_FILE, text, load.PART)

    assert found.model is None
    assert [each.pointer for each in found.findings] == [pointer]


def test_a_hints_sheet_table_may_give_a_rolling_direction() -> None:
    text = _text(PART_FILE).replace('die = "v12"\n', 'die = "v12"\nrolling_direction_deg = 90\n')

    found = load.judge(PART_FILE, text, load.PART)

    assert found.findings == ()
    assert found.model is not None and found.model.hints is not None
    assert found.model.hints.sheet == SheetHints(punch="straight-88", die="v12", rolling_direction_deg=90)


MATERIAL_REFUSALS = {
    "no source": (
        'source = { kind = "standard", ref = "EN 10130, DC01: Rm 270 to 410 MPa", date = "2026-12-22" }\n',
        "",
        "/dc01/sheet",
    ),
    "a source kind of rumour": ('kind = "standard"', 'kind = "rumour"', "/dc01/sheet/source/kind"),
    "a source date of text": ('date = "2026-12-22"', 'date = "last week"', "/dc01/sheet/source/date"),
    "no strength": ("rm_mpa = 410\n", "", "/dc01/sheet"),
    "a zero strength": ("rm_mpa = 410", "rm_mpa = 0", "/dc01/sheet/rm_mpa"),
    "a negative minimum radius": ("min_r_over_t = 0.5", "min_r_over_t = -0.5", "/dc01/sheet/min_r_over_t"),
    "an unknown field": ("hem_allowed = true\n", "hem_allowed = true\nhem_max_t = 1.9\n", "/dc01/sheet"),
}


@pytest.mark.parametrize(
    ("before", "after", "pointer"), MATERIAL_REFUSALS.values(), ids=MATERIAL_REFUSALS.keys()
)
def test_a_material_sheet_table_that_breaks_a_rule_is_refused_at_the_field(
    before: str, after: str, pointer: str
) -> None:
    text = _text(MATERIALS_FILE).replace(before, after)
    assert text != _text(MATERIALS_FILE)

    found = load.judge(MATERIALS_FILE, text, load.MATERIALS)

    assert found.model is None
    assert [each.pointer for each in found.findings] == [pointer]


def test_a_project_machines_file_refuses_a_bend_row_without_a_source_at_the_row() -> None:
    text = _text("machines.toml").replace(
        '\nsource = { kind = "coupon", ref = "three 90° coupons", date = "2026-12-20" }', ""
    )
    assert text != _text("machines.toml")

    found = load.judge("machines.toml", text, load.MACHINES)

    assert found.model is None
    assert [each.code for each in found.findings] == ["record.schema"]
    assert "source" in found.findings[0].message


MACHINE_REFUSALS = {
    "an ansi K of 1.2": (
        'convention = "din"\nk = 0.84',
        'convention = "ansi"\nk = 1.2',
        "/brake-a/bends/0/k",
    ),
    "both k and a K table": (
        "k = 0.84",
        "k = 0.84\nk_by_r_over_t = [{ r_over_t = 1.0, k = 0.8 }]",
        "/brake-a/bends/0",
    ),
    "neither k nor a K table": ("k = 0.84\n", "", "/brake-a/bends/0"),
}


@pytest.mark.parametrize(
    ("before", "after", "pointer"), MACHINE_REFUSALS.values(), ids=MACHINE_REFUSALS.keys()
)
def test_the_machines_contract_alone_refuses_a_k_its_row_cannot_state(
    before: str, after: str, pointer: str
) -> None:
    text = _text("machines.toml").replace(before, after)
    assert text != _text("machines.toml")

    found = load.judge("machines.toml", text, load.MACHINES)

    assert found.model is None
    assert [(each.code, each.pointer) for each in found.findings] == [("record.schema", pointer)]

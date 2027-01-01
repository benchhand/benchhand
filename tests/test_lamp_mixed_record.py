# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``lamp-mixed`` record (bead bhn-4lbpl): one project of two processes, a lamp whose base and head are printed
and whose two arm links are sheet-metal parts.

It loads through the project loaders; each part names its own process, the project names a machine for each process
it uses, and the sheet parts hold what ``sheet-bracket``'s part holds (a model, a hint for the punch and die, a DC01
material with its sheet table and the press brake ``brake-a``). The printed, bought and free files are the
``lamp-fdm-full`` ones byte for byte, so the fixture can't drift from the lamp it derives from. The installed
wheels' run of it is ``tests/test_acceptance_journey.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.sheet_schema import SheetHints
from benchhand_core.machines.library import judge_library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.project import load
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.settings import load_project_settings

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MIXED = FIXTURES / "lamp-mixed"
FULL = FIXTURES / "lamp-fdm-full"
PROCESS = {"LMP-0001": "fdm", "LMP-0002": "sheet", "LMP-0003": "sheet", "LMP-0004": "fdm"}
BOUGHT = ["LMP-0008", "LMP-0009", "LMP-0010"]
TAKEN = [
    "MAPPING.md",
    "requirements.toml",
    "assets/fonts/base-engraving.ttf",
    *(f"parts/{pn}/{name}" for pn in ("LMP-0001", "LMP-0004", *BOUGHT) for name in ("model.py", "part.toml")),
]
"""The files that are ``lamp-fdm-full``'s, byte for byte."""


def test_lamp_mixed_loads_and_validates() -> None:
    loaded: list[load.Loaded[Any]] = [
        *(load.load_part(MIXED, pn) for pn in (*PROCESS, *BOUGHT)),
        load.load_materials(MIXED),
        load.load_machines(MIXED),
        load.load_interfaces(MIXED),
        load.load_requirements(MIXED),
        load.load_flow(MIXED),
        load_assembly(MIXED),
        load_project_settings(MIXED),
    ]

    assert [(each.path, each.findings) for each in loaded if each.findings or each.model is None] == []


@pytest.mark.parametrize("name", TAKEN)
def test_the_printed_and_bought_parts_and_their_notes_are_lamp_fdm_fulls(name: str) -> None:
    assert (MIXED / name).read_bytes() == (FULL / name).read_bytes()


def test_each_part_names_its_own_process_and_the_project_names_a_machine_for_each() -> None:
    processes = {pn: load.load_part(MIXED, pn).model for pn in PROCESS}
    settings = load_project_settings(MIXED).document

    assert {pn: part.process for pn, part in processes.items() if part is not None} == PROCESS
    assert settings is not None and settings["machines"] == {"fdm": "h2d", "sheet": "brake-a"}
    assert {pn: part.supply.value for pn, part in processes.items() if part is not None} == dict.fromkeys(
        PROCESS, "make"
    )


def test_the_sheet_parts_are_dc01_hinted_to_the_punch_and_die_of_the_brake_sheet_bracket_has() -> None:
    materials = load.load_materials(MIXED).model
    assert materials is not None
    bracket = load.load_materials(FIXTURES / "sheet-bracket").model
    assert bracket is not None
    for pn in ("LMP-0002", "LMP-0003"):
        part = load.load_part(MIXED, pn)
        assert part.model is not None and part.model.hints is not None and part.document is not None
        assert (part.model.material, part.model.hints.sheet) == (
            "dc01",
            SheetHints(punch="straight-88", die="v12"),
        )
        assert part.document["parameters"]["thickness"] == 2.0
        # A U of a flange taller than half its base needs a gooseneck punch, which sheet.other_rules fails.
        assert 2 * part.document["parameters"]["flange_height"] <= part.document["parameters"]["base_width"]
    assert materials.root["dc01"] == bracket.root["dc01"]
    assert (MIXED / "machines.toml").read_bytes() == (
        FIXTURES / "sheet-bracket" / "machines.toml"
    ).read_bytes()


def test_the_press_brake_resolves_from_the_projects_file_and_the_printer_is_left_to_the_guided_machine_new() -> (
    None
):
    view = load_machine_view(MIXED)

    resolved = resolve_in_use(view, judge_library(MIXED, b""), "sheet")

    assert set(view.needed) == {"fdm", "sheet"}
    assert isinstance(resolved, ResolvedMachine), resolved


def test_each_links_model_is_brk_0001s_and_the_assembly_places_each_link_on_the_arm() -> None:
    bracket = (FIXTURES / "sheet-bracket" / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")
    for pn in ("LMP-0002", "LMP-0003"):
        model = (MIXED / "parts" / pn / "model.py").read_text(encoding="utf-8")
        assert model.endswith(bracket.split('"""', 2)[2])
    assembly = load_assembly(MIXED).model
    assert assembly is not None and assembly.occurrence is not None
    placed = {each: assembly.occurrence[each].at for each in ("lower-link", "upper-link")}
    assert all(at is not None for at in placed.values()), placed

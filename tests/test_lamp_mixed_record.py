# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``lamp-mixed`` record (bead bhn-4lbpl): one project of two processes, a lamp whose base and head are printed
and whose two arm links are sheet-metal parts.

It loads through the project loaders; each part names its own process, the project names a machine for each process
it uses, and the press brake's punch and die are tools of flatmat's catalogue, so the sheet checks that need the tools
run. What the build does with the record is checked by the installed wheels' run of it, in
``tests/test_acceptance_journey.py``; this file holds only what a loader can say."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from benchhand_contracts.models.process.sheet_schema import SheetDie, SheetHints, SheetPunch
from benchhand_core.machines.library import judge_library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.process.sheet.tooling import flatmat_names
from benchhand_core.project import load
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.settings import load_project_settings

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MIXED = FIXTURES / "lamp-mixed"
PROCESS = {"LMP-0001": "fdm", "LMP-0002": "sheet", "LMP-0003": "sheet", "LMP-0004": "fdm"}
BOUGHT = ["LMP-0008", "LMP-0009", "LMP-0010"]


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


def test_each_part_names_its_own_process_and_the_project_names_a_machine_for_each() -> None:
    processes = {pn: load.load_part(MIXED, pn).model for pn in PROCESS}
    settings = load_project_settings(MIXED).document

    assert {pn: part.process for pn, part in processes.items() if part is not None} == PROCESS
    assert settings is not None and settings["machines"] == {"fdm": "h2d", "sheet": "brake-a"}
    assert {pn: part.supply.value for pn, part in processes.items() if part is not None} == dict.fromkeys(
        PROCESS, "make"
    )
    view = load_machine_view(MIXED)
    assert set(view.needed) == {"fdm", "sheet"}
    # The printer is left to the journey's guided machine.new; the press brake is the project's own file's.
    assert isinstance(resolve_in_use(view, judge_library(MIXED, b""), "sheet"), ResolvedMachine)


def test_the_sheet_parts_are_dc01_hinted_to_the_brakes_flatmat_catalogue_tools() -> None:
    machines = load.load_machines(MIXED).document
    assert machines is not None
    brake = machines["brake-a"]
    for pn in ("LMP-0002", "LMP-0003"):
        part = load.load_part(MIXED, pn).model
        assert part is not None and part.hints is not None
        assert (part.material, part.hints.sheet) == ("dc01", SheetHints(punch="straight-88", die="v12"))
    # flatmat's catalogue names a tool by its figures: the straight punch, and the V12 of 88 degrees with its typical
    # 1.2 mm shoulder. Tools of other figures leave the tooling checks unknown (bend.tooling_missing).
    punch = SheetPunch.model_validate(
        next(each for each in brake["punches"] if each["name"] == "straight-88")
    )
    die = SheetDie.model_validate(next(each for each in brake["dies"] if each["name"] == "v12"))
    assert flatmat_names(punch, die) == ("straight_88", "V12")


def _drawing(lamp: str, pn: str) -> dict[str, Any]:
    """The ``[drawing]`` table of part ``pn`` of the fixture ``lamp``."""
    text = (FIXTURES / lamp / "parts" / pn / "part.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["drawing"]


def test_the_printed_parts_drawing_blocks_are_lamp_fdm_full_s_whose_sheets_draw() -> None:
    """Each printed part's ``[drawing]`` is lamp-fdm-full's, whose journey releases both sheets: LMP-0004's holds
    its ``end`` view, without which the layer refuses the head's sheet (``shade_profile``'s cones unseen, PR #1776)
    and the release ships no ``drawings/LMP-0004.pdf``."""
    printed = [pn for pn, process in PROCESS.items() if process == "fdm"]

    assert {pn: _drawing("lamp-mixed", pn) for pn in printed} == {
        pn: _drawing("lamp-fdm-full", pn) for pn in printed
    }

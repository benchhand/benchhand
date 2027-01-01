# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.11 walkthrough's fourth and fifth observer passes, through the server (beads bhn-fvu9j, bhn-gr4vm and
bhn-tokcz): the flow a new project starts with, the assembly fix texts applied as written, and the drawing values the
save accepts.

Each case opens a copy of ``lamp-fdm-steps``, whose LMP-0003 upper link is existing equipment, with its own server,
and saves through ``version.save`` as an agent does."""

from __future__ import annotations

import shutil
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.ulid import new_ulid
from repo_support import CHECKOUT
from test_server_tools import Session, _start

STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"
ASSEMBLY = "assembly.toml"
PLACE_EXISTING = """
[[operation]]
id = "upper-in"
kind = "place"
part = "LMP-0003"
into = "LMP-0001"
direction = [0, 0, -1]
acceptance = { kind = "engaged", features = ["knuckle_seating_face"] }
retained_by = { status = "unknown", reason = "the upper link stands on the base as it is" }
"""
"""A place of the existing upper link, as the walkthrough's agent placed its existing light."""
INSPECT_EXISTING = """
[[operation]]
id = "upper-in"
kind = "inspect"
part = "LMP-0003"
acceptance = { kind = "inspected", features = ["knuckle_seating_face"] }
"""
"""The same step turned into an inspect, as the agent did next."""


@pytest.fixture
def lamp(tmp_path: Path) -> Iterator[Session]:
    """A copy of ``lamp-fdm-steps`` with no ``flow.toml``, opened with ``init`` and given its printer."""
    folder = tmp_path / "lamp"
    shutil.copytree(STEPS, folder)
    (folder / "flow.toml").unlink()
    session = _start(folder.resolve(), tmp_path)
    session.ok("project.open", {"init": True})
    session.machine()
    yield session
    assert session.client.end_input() == 0


def _save(session: Session) -> dict[str, Any]:
    envelope = session.client.call("version.save", {"message": "The lamp", "op_id": new_ulid()})
    assert envelope["status"] == "ok", envelope["findings"]
    return envelope


def _failed(envelope: dict[str, Any], checks: tuple[str, ...]) -> list[dict[str, Any]]:
    """Every finding of a failed result of ``checks`` in a save's reply."""
    return [
        finding
        for result in envelope["payload"]["checks"]
        if result["check"] in checks and result["status"] == "fail"
        for finding in (result.get("report") or {}).get("findings", [])
        if finding["status"] == "fail"
    ]


def _with_step(session: Session, step: str) -> None:
    path = session.folder / ASSEMBLY
    text = path.read_text(encoding="utf-8")
    at = text.index('[[operation]]\nid = "place_head"')
    path.write_text(text[:at] + step.lstrip() + "\n" + text[at:], encoding="utf-8")


def _without_step(session: Session, step: str) -> None:
    path = session.folder / ASSEMBLY
    path.write_text(path.read_text(encoding="utf-8").replace(step.lstrip() + "\n", ""), encoding="utf-8")


AREA = ("assembly_operations", "assembly_order")


def test_the_installed_twice_fix_for_existing_equipment_applied_as_written_saves_clean(lamp: Session) -> None:
    """Bead bhn-gr4vm: the walkthrough's agent placed existing equipment, was told to "remove the duplicate step, or
    disassemble first", turned the step into an inspect and failed the next save with existing.equipment_operated.
    The fix now names the one operation the save accepts, deleting the step, and an inspect of existing equipment
    says the same, with its article right. Each fix, applied as written, leaves the assembly area clean."""
    _with_step(lamp, PLACE_EXISTING)
    placed = _failed(_save(lamp), AREA)
    assert [(each["code"], each["subject"], each["message"]) for each in placed] == [
        (
            "assembly.installed_twice",
            "upper-in",
            "upper-in installs LMP-0003, which is existing equipment, in place from the start: delete upper-in, as "
            "existing equipment needs no step and an adjust, inspect or hold of it is refused too",
        )
    ]

    _without_step(lamp, PLACE_EXISTING)
    _with_step(lamp, INSPECT_EXISTING)
    inspected = _failed(_save(lamp), AREA)
    assert ("existing.equipment_operated", "upper-in") in [
        (each["code"], each["subject"]) for each in inspected
    ]
    operated = next(each for each in inspected if each["code"] == "existing.equipment_operated")
    assert operated["message"] == (
        "upper-in is an inspect of existing part LMP-0003, which the build doesn't act on: existing equipment is in "
        "place from the start and needs no step, so delete upper-in"
    )

    _without_step(lamp, INSPECT_EXISTING)
    assert _failed(_save(lamp), AREA) == []


def test_a_new_project_s_flow_lists_every_check_its_record_makes_applicable(lamp: Session) -> None:
    """Bead bhn-fvu9j: the flow.toml an init writes left out assembly_operations, assembly_order and other checks
    that applied, so the walkthrough's agent edited it by hand. The init now lists each check the record's parts,
    joints and assembly make applicable."""
    flow = tomllib.loads((lamp.folder / "flow.toml").read_text(encoding="utf-8"))
    assert flow["save"]["checks"] == [
        "schema",
        "references",
        "assembly_lint",
        "assembly_operations",
        "assembly_order",
    ]
    assert flow["build"]["checks"][-1] == "assembly.insertion_access"
    assert [each["code"] for each in _save(lamp)["findings"] if each["code"] == "check.unlisted"] == []


def test_a_save_warns_when_its_flow_leaves_out_an_applicable_check(lamp: Session) -> None:
    """Bead bhn-fvu9j: a flow.toml written before a check applied, as the walkthrough's was, gets a warning on the
    save that names each check it leaves out with the list to add it to."""
    path = lamp.folder / "flow.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(', "assembly_operations", "assembly_order"', "").replace(
            '  "assembly.insertion_access",\n', ""
        ),
        encoding="utf-8",
    )
    (warned,) = [each for each in _save(lamp)["findings"] if each["code"] == "check.unlisted"]
    assert (warned["severity"], warned["path"], warned["action"]) == (
        "warning",
        "flow.toml",
        "Add each to its list in flow.toml: [save] assembly_operations, assembly_order; "
        "[build] assembly.insertion_access.",
    )


def test_the_save_refuses_a_sheet_the_drawing_layer_can_t_draw_and_names_what_it_draws(lamp: Session) -> None:
    """Bead bhn-tokcz: the save accepted a portrait sheet, which the build then left undrawn as drawing.unsupported.
    The save's schema check now fails it at the value, naming the orientations and sizes the layer draws."""
    part = lamp.folder / "parts" / "LMP-0001" / "part.toml"
    part.write_text(
        part.read_text(encoding="utf-8")
        + '\n[drawing]\ntype = "detail"\nviews = [{ id = "front", kind = "orthographic", normal_to = "top_face" }]\n'
        '\n[drawing.sheet]\nsizes = ["A3", "ANSI B"]\norientation = "portrait"\n',
        encoding="utf-8",
    )
    found = [
        (each["code"], each["pointer"], each["message"])
        for result in _save(lamp)["payload"]["checks"]
        if result["check"] == "schema"
        for each in (result.get("report") or {}).get("findings", [])
        if each["code"] == "drawing.unsupported"
    ]
    path = "parts/LMP-0001/part.toml"
    assert found == [
        (
            "drawing.unsupported",
            "/drawing/sheet/orientation",
            f"{path} drawing.sheet.orientation is portrait, which the sheet layer doesn't draw: it draws landscape, "
            "so no part sheet can be drawn with it",
        ),
        (
            "drawing.unsupported",
            "/drawing/sheet/sizes/1",
            f"{path} drawing.sheet.sizes[1] is ANSI B, which the sheet layer doesn't draw: it draws A4, A3, A2, A1, "
            "A0, so no part sheet can be drawn with it",
        ),
    ]

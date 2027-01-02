# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.11 walkthrough's fourth and fifth observer passes, through the server (beads bhn-fvu9j, bhn-gr4vm and
bhn-tokcz): the flow a new project starts with, the assembly fix texts applied as written, and the drawing values the
save accepts.

Each case opens a copy of ``lamp-fdm-steps``, whose LMP-0003 upper link is existing equipment, with its own server,
and saves through ``version.save`` as an agent does."""

from __future__ import annotations

import re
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


def _refused(session: Session) -> list[dict[str, Any]]:
    """The error findings a save's refusal lifts from its failed checks: a save whose own check fails makes no
    version (``save.checks_failed``, bead bhn-v9chz), so the failed check's findings come in the reply, not in a
    saved version's ``checks``."""
    envelope = session.client.call("version.save", {"message": "The lamp", "op_id": new_ulid()})
    assert envelope["status"] == "error", envelope
    findings = envelope["findings"]
    assert findings[0]["code"] == "save.checks_failed", findings
    return [each for each in findings[1:] if each["severity"] == "error"]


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


def _statuses(envelope: dict[str, Any], checks: tuple[str, ...]) -> dict[str, str]:
    """The status of each of ``checks`` in a save's reply, by check."""
    return {
        result["check"]: result["status"]
        for result in envelope["payload"]["checks"]
        if result["check"] in checks
    }


def test_the_installed_twice_fix_for_existing_equipment_applied_as_written_saves_clean(lamp: Session) -> None:
    """Bead bhn-gr4vm: the walkthrough's agent placed existing equipment, was told to "remove the duplicate step, or
    disassemble first", turned the step into an inspect and failed the next save with existing.equipment_operated.
    Each fix now names the one operation the save accepts, deleting the step, with its article right, and each one
    applied as written passes the assembly checks on the next save."""
    _with_step(lamp, PLACE_EXISTING)
    placed = _refused(lamp)
    assert [(each["code"], each["subject"], each["message"]) for each in placed] == [
        (
            "assembly.installed_twice",
            "upper-in",
            "upper-in installs LMP-0003, which is existing equipment, in place from the start: delete upper-in, as "
            "existing equipment needs no step and an adjust, inspect or hold of it is refused too",
        )
    ]
    _without_step(lamp, PLACE_EXISTING)
    assert _statuses(_save(lamp), AREA) == dict.fromkeys(AREA, "pass")

    _with_step(lamp, INSPECT_EXISTING)
    operated = [each for each in _refused(lamp) if each["code"] == "existing.equipment_operated"]
    assert {each["subject"] for each in operated} == {"upper-in"}
    assert (
        "upper-in is an inspect of existing part LMP-0003, which the build doesn't act on: existing equipment is in "
        "place from the start and needs no step, so delete upper-in"
    ) in [each["message"] for each in operated]
    assert all("delete" in each["message"] for each in operated)
    _without_step(lamp, INSPECT_EXISTING)
    # The first clean save made this source's version, so a second save of it is save.no_change: change a byte.
    with (lamp.folder / ASSEMBLY).open("a", encoding="utf-8") as file:
        file.write("# the inspect step deleted\n")
    assert _statuses(_save(lamp), AREA) == dict.fromkeys(AREA, "pass")


def _flow(session: Session) -> dict[str, Any]:
    return tomllib.loads((session.folder / "flow.toml").read_text(encoding="utf-8"))


def _warned(envelope: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [each for each in envelope["findings"] if each["code"] == code]


def test_a_new_project_s_flow_lists_every_check_its_record_makes_applicable(lamp: Session) -> None:
    """Bead bhn-fvu9j: the flow.toml an init writes left out assembly_operations, assembly_order and other checks
    that applied, so the walkthrough's agent edited it by hand. The init now lists each check the record's parts,
    joints and assembly make applicable, as the build expects them: the save finds none left out."""
    flow = _flow(lamp)
    assert {"assembly_operations", "assembly_order"} <= set(flow["save"]["checks"])
    assert "assembly.insertion_access" in flow["build"]["checks"]
    envelope = _save(lamp)
    assert _warned(envelope, "check.unlisted") == []
    assert _warned(envelope, "process.unsupported") == []


def _rewrite_flow(session: Session, *edits: tuple[str, str]) -> None:
    path = session.folder / "flow.toml"
    text = path.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in text
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


def _unlisted(envelope: dict[str, Any]) -> str:
    (warned,) = _warned(envelope, "check.unlisted")
    assert (warned["severity"], warned["path"]) == ("warning", "flow.toml")
    return str(warned["action"])


def test_a_save_warns_when_its_flow_leaves_out_an_applicable_check(lamp: Session) -> None:
    """Bead bhn-fvu9j: a flow.toml written before a check applied, as the walkthrough's was, gets a warning on the
    save that names each check it leaves out with the list to add it to."""
    _rewrite_flow(
        lamp, (', "assembly_operations", "assembly_order"', ""), ('  "assembly.insertion_access",\n', "")
    )
    action = _unlisted(_save(lamp))
    assert "[save] assembly_operations, assembly_order" in action
    assert "assembly.insertion_access" in action


def test_a_partial_process_list_is_warned_for_each_process_check_the_build_expects(lamp: Session) -> None:
    """Review of PR #1819 r1, P1 3: a flow that lists one FDM check in place of fdm.* leaves out the FDM checks the
    build expects of the lamp's printed parts, which then read unknown with check.excluded. The save warns for each
    of them, from the build's own FDM plugin, and never for the one it lists."""
    _rewrite_flow(lamp, ('"fdm.*"', '"fdm.temperatures"'))
    action = _unlisted(_save(lamp))
    (build,) = re.findall(r"\[build\] ([^;]*?)(?:;|\.$)", action)
    warned = set(build.split(", "))
    assert {"fdm.fits_build_volume", "fdm.min_feature", "fdm.nozzle_layer", "fdm.print_readback"} <= warned
    assert "fdm.temperatures" not in warned


def test_an_init_seeds_no_bare_id_for_a_process_no_plugin_runs_and_the_save_says_so(tmp_path: Path) -> None:
    """Review of PR #1819 r1, P1 3: a made part whose process no shipped plugin runs has no check a list entry
    could name. The init seeds no bare process id for it, and the save reports the process as unsupported, apart
    from the check lists, rather than asking for an entry that would credit nothing."""
    folder = tmp_path / "lamp"
    shutil.copytree(STEPS, folder)
    (folder / "flow.toml").unlink()
    part = folder / "parts" / "LMP-0004" / "part.toml"
    part.write_text(
        part.read_text(encoding="utf-8").replace('process = "fdm"', 'process = "cnc"'), encoding="utf-8"
    )
    session = _start(folder.resolve(), tmp_path)
    session.ok("project.open", {"init": True})
    session.machine()

    flow = _flow(session)
    assert [
        each
        for milestone in ("save", "build", "release")
        for each in flow[milestone]["checks"]
        if each.startswith("cnc")
    ] == []
    envelope = session.client.call("version.save", {"message": "The lamp", "op_id": new_ulid()})
    (unsupported,) = _warned(envelope, "process.unsupported")
    assert "cnc" in unsupported["message"]
    assert [each for each in _warned(envelope, "check.unlisted") if "cnc" in each["message"]] == []
    assert session.client.end_input() == 0


PART_DRAWING = (
    '[drawing]\ntype = "detail"\nviews = [{ id = "front", kind = "orthographic", normal_to = "top_face" }]\n'
)
PRODUCT_DRAWING = """[drawing]
definition = "model_and_drawing"
projection = "first_angle"
general_tolerance_policy = "fdm_general"
standards = { dimensioning = "ISO 129-1", tolerancing = "ISO 1101" }

[drawing.tolerance_policies.fdm_general]
kind = "standard"
standard = "ISO 2768-1:1989"
class = "m"
applies_to = ["fdm"]
"""
UNDRAWN = {
    "part_portrait": (
        "part",
        'orientation = "portrait"',
        "/drawing/sheet/orientation",
        "drawing.sheet.orientation",
    ),
    "part_ansi": ("part", 'sizes = ["A3", "ANSI B"]', "/drawing/sheet/sizes/1", "drawing.sheet.sizes[1]"),
    "default_portrait": (
        "product",
        'sizes = ["A3"]\norientation = "portrait"',
        "/drawing/default_sheet/orientation",
        "drawing.default_sheet.orientation",
    ),
    "default_ansi": (
        "product",
        'sizes = ["A3", "ANSI B"]',
        "/drawing/default_sheet/sizes/1",
        "drawing.default_sheet.sizes[1]",
    ),
}
"""A sheet value the drawing layer doesn't draw, in a part's [drawing.sheet] or the product's default_sheet: the
table it is in, its line, and the pointer and field the refusal names."""
DRAWS = {"orientation": "landscape", "sizes": "A4, A3, A2, A1, A0"}


def _undrawn(folder: Path, case: str) -> str:
    """Write ``case``'s value into ``folder``; the path of the file that holds it."""
    table, line, _, _ = UNDRAWN[case]
    if table == "part":
        path = "parts/LMP-0001/part.toml"
        text = f"\n{PART_DRAWING}\n[drawing.sheet]\n{line}\n"
    else:
        path = "benchhand.toml"
        text = f"\n{PRODUCT_DRAWING}\n[drawing.default_sheet]\n{line}\n"
    file = folder / path
    file.write_text(file.read_text(encoding="utf-8") + text, encoding="utf-8")
    return path


@pytest.mark.parametrize("case", sorted(UNDRAWN))
def test_the_save_refuses_a_sheet_the_drawing_layer_can_t_draw_and_makes_no_version(
    lamp: Session, case: str
) -> None:
    """Bead bhn-tokcz: the save made a version with a portrait or an ANSI sheet, which the build then left undrawn as
    drawing.unsupported. The save now refuses it at the value, names what the layer draws, and makes no tag."""
    before = lamp.ok("version.list", {})["versions"]
    path = _undrawn(lamp.folder, case)
    _, _, at, field = UNDRAWN[case]

    envelope = lamp.client.call("version.save", {"message": "The lamp", "op_id": new_ulid()})

    assert envelope["status"] != "ok"
    (refusal,) = [each for each in envelope["findings"] if each["code"] == "drawing.unsupported"]
    value = "portrait" if "orientation" in field else "ANSI B"
    draws = DRAWS["orientation" if "orientation" in field else "sizes"]
    assert (refusal["severity"], refusal["path"], refusal["pointer"], refusal["message"]) == (
        "error",
        path,
        at,
        f"{path} {field} is {value}, which the sheet layer doesn't draw: it draws {draws}, so no part sheet can be "
        "drawn with it, so no version was made",
    )
    assert lamp.ok("version.list", {})["versions"] == before

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Results that tell the truth, through ``benchhand mcp``'s own server (the owner's rc.11 walkthrough, pass 3).

Each test drives a copy of ``tests/fixtures/lamp-fdm`` through the server as ``test_server_build`` does, with the
fixture kernel provider:

- bhn-x46xh: a save whose records fail their schema more often than the result bound holds still shows every error
  in the reply it delivers, and leaves the payload out first;
- bhn-ylhmg: ``version.save`` with ``dry_run`` reports those errors and makes no version, and the ``op_id`` stays
  free for the save that follows;
- bhn-69j78: ``jobs.result`` of a build whose checks fail reads ``fail``, with each failing check as an error, though
  the job succeeded;
- bhn-tbmso: the print plates place a part as many times as the BOM counts it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.kernel import plate_stage
from benchhand_core.project.ulid import new_ulid
from test_server_build import (  # noqa: F401  (_locked, _no_freecad, served and world are fixtures)
    Served,
    World,
    _finished,
    _initialised,
    _locked,
    _no_freecad,
    _ok,
    _save,
    _serve,
    served,
    world,
)

BROKEN_JOINTS = 10
"""Joints with neither a type nor an axis: each fails the assembly schema, and together they put a save's reply over
the result bound, as the walkthrough's 0.9.0 did."""
SCHEMA = "record.schema"
SMALL_BED = {"build_volume_mm": [12, 12, 12], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
"""The lamp's printer, ``h2d``, with a bed the fixture kernel's 15 mm tall parts don't fit: ``fdm.fits_build_volume``
fails on each."""
SPARE = '\n[kit.spare-base]\npn = "LMP-0001"\nqty = 1\n'
"""A spare base plate: the BOM counts two of LMP-0001, one placed and one in the kit."""


def _break_joints(lamp: Path) -> None:
    with (lamp / "assembly.toml").open("a", encoding="utf-8") as assembly:
        for n in range(BROKEN_JOINTS):
            assembly.write(f'\n[joint.broken-{n:02d}]\nparent = "base"\nchild = "head"\n')


def _opened(at: World, started: list[Served]) -> Served:
    _initialised(at, started)
    server = _serve(at, at.lamp, started)
    _ok(server.call("project.open", {}))
    return server


def _codes(envelope: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [each for each in envelope["findings"] if each["code"] == code]


def test_a_save_over_the_result_bound_shows_every_schema_error_and_leaves_the_payload_out(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-x46xh (P0): the errors of a save sat only in the part the result bound cut off, behind an ``ok``."""
    server = _opened(world, served)
    _break_joints(world.lamp)

    sent = server.call("version.save", {"message": "Broken joints", "op_id": new_ulid()})

    assert sent.get("truncated") is not None, (
        "the reply must be over the bound for this test to mean anything"
    )
    assert "payload" not in sent
    assert sent["truncated"]["left_out"]["findings"]["error"] == 0
    errors = _codes(sent, SCHEMA)
    assert len(errors) >= BROKEN_JOINTS
    assert {each["path"] for each in errors} == {"assembly.toml"}
    assert all(each["severity"] == "error" for each in errors)
    assert sent["next_actions"][-1]["tool"] == "result.retrieve"


def test_a_dry_run_save_reports_the_record_errors_and_makes_no_version(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-ylhmg: every record error cost a version number, so the agent wrote its own validator."""
    server = _opened(world, served)
    with (world.lamp / "assembly.toml").open("a", encoding="utf-8") as assembly:
        assembly.write('\n[joint.broken]\nparent = "base"\nchild = "head"\n')
    op_id = new_ulid()

    checked = server.call("version.save", {"message": "Check", "op_id": op_id, "dry_run": True})

    assert (checked["status"], checked["verdict"]) == ("ok", "fail"), checked
    payload = checked["payload"]
    assert (payload["dry_run"], payload["published"], payload["version"]) == (True, False, "0.1.0")
    assert _codes(checked, SCHEMA)
    assert _ok(server.call("version.list", {}))["versions"] == []
    saved = _ok(server.call("version.save", {"message": "Saved", "op_id": op_id}))
    assert (saved["version"], saved["retried"]) == ("0.1.0", False)


def test_jobs_result_of_a_build_whose_checks_fail_reads_fail_with_each_failure(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-69j78 (P1): jobs.result read ``succeeded`` with no findings while build checks failed."""
    work = world.tmp_path / "init"
    work.mkdir()
    init = _serve(world, work, served)
    _ok(init.call("project.open", {"folder": str(world.lamp), "init": True}))
    _ok(init.call("machine.new", {"process": "fdm", "id": "h2d", "fields": SMALL_BED}))
    init.end()
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    job_id = server.call("model.build", {"version": _save(server)})["job"]["jobId"]
    assert _finished(server, job_id)["status"] == "succeeded"

    result = server.call("jobs.result", {"job_id": job_id})

    assert (result["status"], result["verdict"]) == ("ok", "fail"), result
    failed = _codes(result, "build.check_failed")
    assert {each["subject"] for each in failed} >= {
        "fdm.fits_build_volume/LMP-0001",
        "fdm.fits_build_volume/LMP-0004",
    }
    assert all(each["severity"] == "error" for each in failed)
    (counted,) = _codes(result, "build.checks_counted")
    assert f"{len(failed)} fail" in counted["message"]


def test_the_plates_place_a_part_as_many_times_as_the_bom_counts_it(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bhn-tbmso: the plate held one of each part while the BOM needed two of some."""
    asked: list[dict[str, Any]] = []
    request = plate_stage._Stage._request  # noqa: SLF001 - the request the kernel is sent, as built

    def recorded(self: Any, *args: Any) -> Any:
        found = request(self, *args)
        if isinstance(found, dict):
            asked.append(found)
        return found

    monkeypatch.setattr(plate_stage._Stage, "_request", recorded)  # noqa: SLF001
    with (world.lamp / "assembly.toml").open("a", encoding="utf-8") as assembly:
        assembly.write(SPARE)
    server = _opened(world, served)
    job_id = server.call("model.build", {"version": _save(server)})["job"]["jobId"]
    assert _finished(server, job_id)["status"] == "succeeded"

    (plates,) = asked
    items = [item["pn"] for plate in plates["plates"] for item in plate["items"]]
    assert sorted(items) == ["LMP-0001", "LMP-0001", "LMP-0004"]
    assert [each["pn"] for each in plates["geometry"]] == ["LMP-0001", "LMP-0004"]


HEAD_FIT = '\n[IF-003.fit]\nhole = "a"\ndesignation = "H7/g6"\n'
"""The head seat's fit, IF-003, with an ISO 286 class for the head, LMP-0004, the hole: only a sheet carries it."""


def test_release_prepare_names_a_made_part_whose_fit_states_a_class_and_that_has_no_sheet(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-fy1tc: no part asked for a sheet and nothing flagged it, so the agent drew its own sections."""
    with (world.lamp / "interfaces.toml").open("a", encoding="utf-8") as interfaces:
        interfaces.write(HEAD_FIT)
    server = _opened(world, served)
    version = _save(server)
    job_id = server.call("model.build", {"version": version})["job"]["jobId"]
    assert _finished(server, job_id)["status"] == "succeeded"

    prepared = server.call("release.prepare", {"version": version})

    sheets = {
        (pair["subject"], pair["status"], tuple(pair["reasons"]))
        for pair in _pairs(_every_part(server, prepared))
        if pair["check"] == "drawing.sheet"
    }
    assert sheets == {("LMP-0004", "unknown", ("drawing.sheet_missing",))}


def _every_part(server: Served, first: dict[str, Any]) -> list[dict[str, Any]]:
    """``first`` and each part of it ``result.retrieve`` returns, in order."""
    parts = [first]
    while (truncated := parts[-1].get("truncated")) is not None:
        parts.append(server.call("result.retrieve", {"handle": truncated["handle"]}))
        assert parts[-1]["status"] == "ok", parts[-1]
    return parts


def _pairs(found: Any) -> list[dict[str, Any]]:
    """Every release pair anywhere in ``found``: an object with a check, a subject, a status and reasons."""
    if isinstance(found, list):
        return [pair for each in found for pair in _pairs(each)]
    if not isinstance(found, dict):
        return []
    own = [found] if {"check", "subject", "status", "reasons"} <= found.keys() else []
    return own + [pair for each in found.values() for pair in _pairs(each)]

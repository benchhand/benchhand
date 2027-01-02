# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Results that tell the truth, through ``benchhand mcp``'s own server (the owner's rc.11 walkthrough, pass 3).

Each test drives a copy of ``tests/fixtures/lamp-fdm`` through the server as ``test_server_build`` does, with the
fixture kernel provider:

- bhn-x46xh: a save whose records fail their schema more often than the result bound holds still shows every error
  in the reply it delivers, and leaves the payload out first;
- bhn-ylhmg: ``version.save`` with ``dry_run`` gives the reply the save would: the save's refusal when its own
  check fails, else the version and tag it would take, and makes no version, so the ``op_id`` stays free for the
  save that follows;
- bhn-69j78: ``jobs.result`` of a build whose checks fail reads ``fail``, with each failing check as an error, though
  the job succeeded;
- bhn-tbmso: the print plates place a part as many times as the BOM counts it."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from benchhand_core.project.named_save import CHECKS_FAILED
from benchhand_core.project.ulid import new_ulid
from test_server_build import (  # noqa: F401  (_locked, _no_freecad, served and world are fixtures)
    FAKE_KERNEL,
    MANIFESTS,
    SWEEPER,
    Served,
    World,
    _finished,
    _initialised,
    _locked,
    _manifest,
    _no_freecad,
    _ok,
    _save,
    _serve,
    served,
    world,
)

CORE_3MF = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"

BROKEN_JOINTS = 9
"""Joints with neither a type nor an axis: each fails the assembly schema, and together they put a save's reply over
the result bound, as the walkthrough's 0.9.0 did, while its checks payload was sent. Ten filled the refusal to 34 bytes
under the bound, so the envelope's op_id (`envelope/envelope` 0.10.0) pushed it over; nine leave it room."""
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


def test_a_dry_run_over_many_schema_errors_gives_the_save_s_refusal_whole_with_every_error(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-x46xh (P0): the errors of a save sat only in the part the result bound cut off, behind an ``ok`` and its
    checks payload. A save whose check fails is refused since bhn-v9chz, and its dry run gives that refusal, which
    carries no checks payload: the reply is whole and shows every schema error. The cut that leaves a crowding
    payload out before an error is guarded in ``test_result_retrieve``."""
    server = _opened(world, served)
    _break_joints(world.lamp)

    sent = server.call("version.save", {"message": "Broken joints", "op_id": new_ulid(), "dry_run": True})

    assert sent.get("truncated") is None, sent["truncated"]
    assert (sent["status"], sent["findings"][0]["code"], sent["payload"]) == (
        "error",
        CHECKS_FAILED,
        {"published": False},
    )
    errors = _codes(sent, SCHEMA)
    assert len(errors) >= BROKEN_JOINTS
    assert {each["path"] for each in errors} == {"assembly.toml"}
    assert all(each["severity"] == "error" for each in errors)


def _shape(envelope: dict[str, Any]) -> list[tuple[str, str, str | None, str | None]]:
    """Each finding of ``envelope`` as its code, severity, path and subject, in order: what a dry run and the save
    after it share, whose messages may differ in what the save keeps."""
    return [
        (each["code"], each["severity"], each.get("path"), each.get("subject"))
        for each in envelope["findings"]
    ]


def test_a_dry_run_of_a_save_its_own_check_refuses_names_no_version_and_gives_the_save_s_refusal(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-ylhmg over bhn-v9chz: the dry run read ``ok`` and named 0.1.0 and its tag while the save it judged, whose
    own schema check fails, refuses with ``save.checks_failed``. It gives that refusal now, with the check's errors
    and no version or tag, and the save that follows with the same ``op_id`` refuses alike."""
    server = _opened(world, served)
    with (world.lamp / "assembly.toml").open("a", encoding="utf-8") as assembly:
        assembly.write('\n[joint.broken]\nparent = "base"\nchild = "head"\n')
    op_id = new_ulid()

    checked = server.call("version.save", {"message": "Check", "op_id": op_id, "dry_run": True})

    assert checked["status"] == "error", checked
    assert checked["findings"][0]["code"] == CHECKS_FAILED
    assert "kept as a draft" not in checked["findings"][0]["message"]  # a dry run makes no draft
    assert checked["payload"] == {"published": False}
    assert [action["tool"] for action in checked["next_actions"]] == ["version.save"]
    assert _codes(checked, SCHEMA)
    assert _ok(server.call("version.list", {}))["versions"] == []
    sent = server.call("version.save", {"message": "Saved", "op_id": op_id})
    assert (sent["status"], sent["payload"]) == ("error", {"published": False}), sent
    assert _shape(sent) == _shape(checked)
    assert [action["tool"] for action in sent["next_actions"]] == ["version.save"]
    assert _ok(server.call("version.list", {}))["versions"] == []


def test_a_dry_run_of_a_save_that_passes_names_the_version_and_tag_the_save_then_takes(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-ylhmg: a dry run of a save whose checks pass still names the version and tag a save would take, the save
    after it with the same ``op_id`` takes exactly those, and the dry run used no version number."""
    server = _opened(world, served)
    op_id = new_ulid()

    checked = server.call("version.save", {"message": "Check", "op_id": op_id, "dry_run": True})

    assert checked["status"] == "ok", checked
    payload = checked["payload"]
    assert (payload["dry_run"], payload["published"], payload["version"]) == (True, False, "0.1.0")
    assert not _codes(checked, CHECKS_FAILED)
    assert _ok(server.call("version.list", {}))["versions"] == []
    saved = _ok(server.call("version.save", {"message": "Saved", "op_id": op_id}))
    assert (saved["version"], saved["tag"]) == (payload["version"], payload["tag"])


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


def _plate_items(plate: Path) -> list[str]:
    """The part each build item of the plate 3MF ``plate`` places, by its object's name, in order."""
    with zipfile.ZipFile(plate) as archive:
        model = ElementTree.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - the build's own file
    names = {
        each.get("id"): each.get("name") for each in model.iterfind(f"{CORE_3MF}resources/{CORE_3MF}object")
    }
    return [str(names[each.get("objectid")]) for each in model.iterfind(f"{CORE_3MF}build/{CORE_3MF}item")]


def _readbacks(at: World, job_id: str) -> dict[str, dict[str, Any]]:
    """Each part's ``fdm.print_readback`` result in the job's ``checks.json``, by part number."""
    checks = json.loads((at.lamp / ".benchhand" / "tmp" / f"job-{job_id}" / "checks.json").read_bytes())
    return {each["subject"]: each for each in checks["checks"] if each["check"] == "fdm.print_readback"}


def _spare_built(at: World, started: list[Served]) -> tuple[str, dict[str, Any]]:
    """The lamp with a spare LMP-0001 built through the server: the job's id and its ``jobs.result``."""
    with (at.lamp / "assembly.toml").open("a", encoding="utf-8") as assembly:
        assembly.write(SPARE)
    server = _opened(at, started)
    job_id = server.call("model.build", {"version": _save(server)})["job"]["jobId"]
    _finished(server, job_id)
    return str(job_id), server.call("jobs.result", {"job_id": job_id})


def _errors(result: dict[str, Any]) -> list[tuple[str, str]]:
    """Each error of a ``jobs.result``, the kept build's own too, as ``(code, message)``."""
    kept = result.get("payload", {}).get("result", {})
    findings = [*result.get("findings", []), *kept.get("findings", [])]
    return [(each["code"], each["message"]) for each in findings if each["severity"] == "error"]


def test_the_plates_place_a_part_as_many_times_as_the_bom_counts_it(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-tbmso: the plate held one of each part while the BOM needed two of some. The fixture kernel takes the
    plates request only as the production exporter does and writes the plate's 3MF with its writer, so the published
    plate holds two build items of LMP-0001."""
    job_id, result = _spare_built(world, served)

    assert not _errors(result), _errors(result)
    plate = world.lamp / ".benchhand" / "tmp" / f"job-{job_id}" / "print" / "plates" / "h2d-1.3mf"
    assert sorted(_plate_items(plate)) == ["LMP-0001", "LMP-0001", "LMP-0004"]
    assert _readbacks(world, job_id)["LMP-0001"]["status"] != "fail"


def test_a_part_whose_copies_the_published_plates_don_t_hold_fails_its_print_readback_with_both_counts(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """bhn-tbmso: the copies laid out counted as printed though no plate came back. The kernel withholds the
    lamp's one plate, so none of LMP-0001's two copies is on a published plate."""
    manifest = world.tmp_path / "user-config" / MANIFESTS[1]
    plain = json.dumps([sys.executable, str(FAKE_KERNEL), SWEEPER])
    withheld = json.dumps([sys.executable, str(FAKE_KERNEL), SWEEPER, "withhold-plate"])
    manifest.write_text(_manifest(SWEEPER).replace(plain, withheld), encoding="utf-8")
    job_id, _ = _spare_built(world, served)

    found = _readbacks(world, job_id)["LMP-0001"]
    assert found["status"] == "fail", found
    assert "0 of the 2 copies of LMP-0001" in found["message"], found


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

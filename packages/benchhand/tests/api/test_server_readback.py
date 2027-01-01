# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A print readback that can't run, through ``benchhand mcp`` (bead bhn-pc07o).

rc.11's kernel environment had no lib3mf on Linux arm64: every part's ``fdm.print_readback`` read ``unknown``, the
build reported ``succeeded`` with no finding, and ``env.doctor`` said nothing. The build now names the readback it
couldn't run. The doctor's ``kernel.readback.lock`` fails on a print kernel whose lock installs no lib3mf or trimesh
here and passes on the lock benchhand ships, and its ``kernel.readback``, the readback in the environment itself,
is never ``pass`` from the lock alone (PR #1810 review r1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from test_server_build import (
    PROVIDER,
    SWEEPER,
    Served,
    World,
    _finished,
    _initialised,
    _locked,  # noqa: F401 - autouse: the fixture kernels' launches are recorded in an environment
    _manifest,
    _no_freecad,  # noqa: F401 - autouse: no FreeCAD is found
    _ok,
    _save,
    _serve,
    served,  # noqa: F401 - fixture
    world,  # noqa: F401 - fixture
)
from test_server_stdio import REPOSITORY

SHIPPED_LOCK = REPOSITORY / "providers" / "kernel" / "manifests" / "locks" / "kernel-build123d.txt"
READBACK = "kernel.readback"
LOCK = "kernel.readback.lock"
HASH = "--hash=sha256:" + "a" * 64
"""A wheel digest: the doctor reads the lock's names, versions and markers, and installs nothing."""


def _unread_sweeper(made: World) -> None:
    """The print export's kernel, the fixture, reads no print file back, as one without lib3mf."""
    sweep = made.tmp_path / "user-config" / "sweep" / "benchhand-provider.toml"
    sweep.write_text(_manifest(SWEEPER).replace(f'"{SWEEPER}"]', f'"{SWEEPER}", "no-oracle"]'))


def test_a_build_that_reads_no_print_file_back_succeeds_with_a_finding_naming_each_part(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    _unread_sweeper(world)
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    version = _save(server)

    started = server.call("model.build", {"version": version})
    handle = _finished(server, started["job"]["jobId"])
    kept = _ok(server.call("jobs.result", {"job_id": started["job"]["jobId"]}))["result"]

    assert handle["status"] == "succeeded", kept
    named = [each for each in kept["findings"] if each["code"] == "build.readback_unavailable"]
    assert len(named) == 1, kept["findings"]
    assert all(pn in named[0]["message"] for pn in ("LMP-0001", "LMP-0004")), named
    assert named[0]["action"].startswith("Run benchhand doctor")


def _uv_kernel(user_config: Path, lock: str, *, oracle: bool) -> None:
    """A ``kernel-build123d`` of kind ``uv`` whose lock is ``lock``, the only provider the user selects; without
    ``oracle`` its environment reads no print file back, as one whose lib3mf doesn't load."""
    folder = user_config / "print"
    folder.mkdir(parents=True)
    (folder / "kernel-build123d.txt").write_text(lock, encoding="utf-8")
    digest = hashlib.sha256(lock.encode()).hexdigest()
    manifest = _manifest(SWEEPER)
    if not oracle:
        manifest = manifest.replace(f'"{SWEEPER}"]', f'"{SWEEPER}", "no-oracle"]')
    manifest = manifest.replace(
        '[environment]\nkind = "system"\n',
        '[environment]\nkind = "uv"\nrequires-python = "==3.12.*"\ndependencies = ["trimesh==5.2.6"]\n\n'
        f'[environment.lock]\npath = "kernel-build123d.txt"\nsha256 = "{digest}"\n',
    )
    (folder / "benchhand-provider.toml").write_text(manifest, encoding="utf-8")
    manifests = json.dumps(["kernel/benchhand-provider.toml", "print/benchhand-provider.toml"])
    (user_config / "benchhand.toml").write_text(
        f"[providers]\nmanifests = {manifests}\nselect = {json.dumps([PROVIDER, SWEEPER])}\n"
    )


def _readback(
    made: World, started: list[Served], lock: str, *, oracle: bool = True
) -> dict[str, dict[str, Any]]:
    """The doctor's two readback checks by id, each with the codes of the doctor's findings."""
    (made.tmp_path / "user-config" / "sweep" / "benchhand-provider.toml").unlink()
    _uv_kernel(made.tmp_path / "user-config", lock, oracle=oracle)
    _initialised(made, started)
    server = _serve(made, made.lamp, started)
    _ok(server.call("project.open", {}))
    doctor = server.call("env.doctor", {})
    codes = {each["code"] for each in doctor["findings"]}
    checks = {each["id"]: {**each, "codes": codes} for each in doctor["payload"]["checks"]}
    return {READBACK: checks[READBACK], LOCK: checks[LOCK]}


def test_the_doctor_fails_the_readback_of_a_print_kernel_whose_lock_installs_no_lib3mf_here(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """rc.11's arm64 gap: lib3mf is locked for another platform only, so this one's environment has none."""
    lock = f"lib3mf==2.5.0 ; platform_machine == 'no-such-machine' {HASH}\ntrimesh==5.2.6 {HASH}\n"
    check = _readback(world, served, lock)[LOCK]

    assert (check["status"], check["required"]) == ("fail", True), check
    assert "no lib3mf" in check["reason"]
    assert "doctor.kernel.readback.lock.fail" in check["codes"]


def test_the_doctor_passes_the_lock_benchhand_ships_as_a_lock_check(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """The shipped lock declares lib3mf and trimesh for this platform: a fact of the lock, not of the readback."""
    check = _readback(world, served, SHIPPED_LOCK.read_text(encoding="utf-8"))[LOCK]

    assert check["status"] == "pass", check
    names = {fact["name"] for fact in check["facts"]}
    assert names in ({"lib3mf", "trimesh"}, {"py-lib3mf", "trimesh"}), check


def test_the_doctor_never_passes_the_readback_of_an_environment_whose_lib3mf_doesnt_load(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
) -> None:
    """PR #1810 review r1, false credit: a runnable print kernel whose lock lists both distributions, in an
    environment that reads no print file back. The lock check reports both entries; the readback stays unknown, not
    pass, and the cold doctor built no environment to tell."""
    lock = f"lib3mf==2.5.0 {HASH}\ntrimesh==5.2.6 {HASH}\n"
    checks = _readback(world, served, lock, oracle=False)

    locked, readback = checks[LOCK], checks[READBACK]
    assert locked["status"] == "pass", locked
    assert {fact["name"]: fact["value"] for fact in locked["facts"]} == {
        "lib3mf": "2.5.0",
        "trimesh": "5.2.6",
    }
    assert readback["status"] == "unknown", readback
    assert LOCK in readback["reason"] and "no probe has run" in readback["reason"]
    assert "doctor.kernel.readback.unknown" in readback["codes"]

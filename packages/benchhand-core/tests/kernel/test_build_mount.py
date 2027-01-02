# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job measures the mounts of the fixed joints of the scene its assembly was built from (design-v8.7 §2
Assembly operations, §5 Build; §14 M4.22; O28; bead bhn-hdcaj.22).

A saved copy of ``lamp-fdm``, whose fixed joint ``j-007`` mounts the bushing LMP-0008 into the base LMP-0001 at
``SEAT`` and whose flow lists ``mount``, is built by the real ``build_version``. The kernel is the in-process stand-in
of ``test_build_job``: its ``mount_distance`` reply puts both sides as far from the point as the point is from
``SEAT``, or is the reply a test gives. The kernel's own measurement runs in the kernel suite
(``providers/kernel/tests/kernel/test_mount_distance.py``), the judgement on literal replies in
``checks/test_mount.py`` and a mount on a revolute joint in ``project/checks/test_save_checks.py``."""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import (
    KernelJointSweepInput,
    KernelMountDistanceInput,
    KernelName,
)
from benchhand_core.kernel import build_job
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.mount_stage import KernelMount, mount_of
from benchhand_core.kernel.sweep_stage import KernelSweep
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from project.save_support import World, saved, world

from kernel.test_build_job import (
    LAMP_PARTS,
    FakeKernel,
    late_lost,
    mount_reply,
    sweep_reply,
    unlink_after_checks,
)
from kernel.test_build_sweep import STALLED_NOTE, passed_deadline_advice, passed_deadline_report, timed_out

PROTOCOL = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelMountDistanceInput"
SEAT = (3.935, 0.0, 21.5)
J_007 = 'child = "base-bushing"\n'
LATCH_S = 30.0
"""How long one side of a pair of latches waits for the other: only a build that runs them one after the other
waits it out."""


def _lamp(tmp_path: Path, point: tuple[float, float, float] = SEAT) -> World:
    """A lamp whose ``j-007`` declares a mount at ``point`` and whose build list names ``mount``."""
    found = world(tmp_path, lamp=True)
    mount = f"mount = {{ point = [{point[0]}, {point[1]}, {point[2]}] }}\n"
    _edit(found.folder / "assembly.toml", J_007, J_007 + mount)
    _edit(found.folder / "flow.toml", '  "joint_sweep",\n', '  "joint_sweep",\n  "mount",\n')
    return found


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _measuring(request: KernelMountDistanceInput) -> KernelMount:
    """As far from both parts as the mount point is from ``SEAT``."""
    (mount,) = request.mounts
    far = math.dist(mount.point, SEAT)
    return KernelMount("kernel-cadquery", mount_reply(request, parent=far, child=far))


def _build(project: World, version: str, kernel: FakeKernel | None = None) -> tuple[BuildDone, FakeKernel]:
    kernel = kernel or FakeKernel(measured=_measuring)
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), None))
    assert isinstance(done, BuildDone), done
    return done, kernel


def _mounts(done: BuildDone) -> dict[str, dict[str, Any]]:
    """The ``mount`` results ``checks.json`` holds, by subject."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == "mount"}


def _outcome(result: dict[str, Any]) -> tuple[str, str | None]:
    return result["status"], result.get("reason")


@pytest.fixture(scope="module")
def seated(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """A saved lamp whose ``j-007`` mounts at its seat and whose build list names ``mount``."""
    project = _lamp(tmp_path_factory.mktemp("seated"))
    return project, saved(project.save("a mounted bushing")).version


@pytest.fixture(scope="module")
def built(seated: tuple[World, str]) -> tuple[BuildDone, FakeKernel]:
    return _build(*seated)


def test_a_mount_on_the_bushing_s_seat_passes(built: tuple[BuildDone, FakeKernel]) -> None:
    done, kernel = built

    assert not done.failed, done.errors
    ((_, out_dir, request),) = kernel.mounts
    assert out_dir == done.job.folder / "mount"
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(PROTOCOL, asked) == []
    assert [(each["joint"], each["parent"], each["child"], each["point"]) for each in asked["mounts"]] == [
        ("j-007", "base", "base-bushing", [3.935, 0.0, 21.5])
    ]
    assert sorted(each["pn"] for each in asked["geometry"]) == LAMP_PARTS
    ((_, _, assembled),) = kernel.assembles
    assert (
        asked["geometry"] == assembled.model_dump(mode="json", by_alias=True, exclude_none=True)["geometry"]
    )
    found = _mounts(done)
    assert {subject: _outcome(each) for subject, each in found.items()} == {"j-007": ("pass", None)}
    assert found["j-007"]["message"] == (
        "j-007: the mount point lies on LMP-0001 (0 mm) and LMP-0008 (0 mm), within 0.01 mm."
    )
    assert (done.job.folder / "receipt.json").is_file()


def test_the_report_holds_the_mount_line_of_the_joint(built: tuple[BuildDone, FakeKernel]) -> None:
    done, _ = built

    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())

    assert [
        (each["joint"], each["result"]["status"], each["result"]["message"]) for each in report["mounts"]
    ] == [
        (
            "j-007",
            "pass",
            "j-007: the mount point lies on LMP-0001 (0 mm) and LMP-0008 (0 mm), within 0.01 mm.",
        )
    ]


def test_a_mount_moved_0_1_mm_off_the_seat_fails_naming_the_base(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    project = _lamp(tmp_path_factory.mktemp("off"), (SEAT[0], 0.1, SEAT[2]))
    version = saved(project.save("a mount off its seat")).version

    done, _ = _build(project, version)

    assert not done.failed, done.errors
    result = _mounts(done)["j-007"]
    assert _outcome(result) == ("fail", "mount.off_contact")
    assert result["report"]["missed"] == ["LMP-0001", "LMP-0008"]
    assert "LMP-0001 by 0.1 mm" in result["message"]


def test_only_a_joint_that_declares_a_mount_gets_a_mount_result(built: tuple[BuildDone, FakeKernel]) -> None:
    done, kernel = built

    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]

    assert sorted(each["subject"] for each in checks if each["check"] == "mount") == ["j-007"]
    assert [each.joint for each in kernel.mounts[0][2].mounts] == ["j-007"]


def test_a_build_of_a_flow_that_leaves_mount_out_sends_no_mount_request(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    project = _lamp(tmp_path_factory.mktemp("left-out"))
    _edit(project.folder / "flow.toml", '  "mount",\n', "")
    version = saved(project.save("a mount the list leaves out")).version

    done, kernel = _build(project, version)

    assert kernel.mounts == []
    assert _outcome(_mounts(done)["j-007"]) == ("unknown", "check.excluded")


def test_the_sweep_and_the_mount_of_a_build_on_two_providers_are_in_flight_together(
    seated: tuple[World, str],
) -> None:
    """bhn-07scr: the lamp's parts are cadquery's, so its mount goes to kernel-cadquery and its joint sweep to
    kernel-build123d, and the two requests overlap: each waits, at its provider, for the other to have been sent."""
    project, version = seated
    sweeping, mounting = threading.Event(), threading.Event()
    met: dict[str, bool] = {}

    def sweep(request: KernelJointSweepInput) -> KernelSweep:
        sweeping.set()
        met["sweep"] = mounting.wait(LATCH_S)
        return KernelSweep("kernel-build123d", sweep_reply(request))

    def mount(request: KernelMountDistanceInput) -> KernelMount:
        mounting.set()
        met["mount"] = sweeping.wait(LATCH_S)
        return _measuring(request)

    done, _ = _build(project, version, FakeKernel(swept=sweep, measured=mount))

    assert not done.failed, done.errors
    assert met == {"sweep": True, "mount": True}
    assert _outcome(_mounts(done)["j-007"]) == ("pass", None)


def test_the_sweep_and_the_mount_of_a_build_on_one_provider_run_one_after_the_other(
    seated: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPT r1 on #1836: a build whose parts are build123d's, or of both kernels, assembles on build123d, so its mount,
    reach and insertion go to kernel-build123d, as its sweep does. The provider runs one request at a time and the
    host charges the wait to the request's deadline, so the sweep runs first, on the build's own thread, and the
    mount is sent once it has answered. The lamp's models import cadquery, which a save on build123d refuses, so the
    build's assembling kernel is made build123d here."""
    project, version = seated
    monkeypatch.setattr(build_job, "assembling_kernel", lambda _kernels: KernelName.build123d)
    ran: list[tuple[str, threading.Thread]] = []

    def sweep(request: KernelJointSweepInput) -> KernelSweep:
        ran.append(("sweep", threading.current_thread()))
        reply = KernelSweep("kernel-build123d", sweep_reply(request))
        ran.append(("swept", threading.current_thread()))
        return reply

    def mount(request: KernelMountDistanceInput) -> KernelMount:
        ran.append(("mount", threading.current_thread()))
        return KernelMount("kernel-build123d", mount_reply(request))

    done, kernel = _build(project, version, FakeKernel(swept=sweep, measured=mount))

    assert not done.failed, done.errors
    assert [each.value for each, _, _ in kernel.mounts] == ["build123d"]
    assert [each for each, _ in ran] == ["sweep", "swept", "mount"]
    assert {thread for _, thread in ran} == {threading.current_thread()}
    assert _outcome(_mounts(done)["j-007"]) == ("pass", None)


def test_a_mount_the_kernel_refuses_is_unmeasured_and_the_build_goes_on(seated: tuple[World, str]) -> None:
    project, version = seated
    refused = error(
        "kernel.query_invalid", "kernel-cadquery", "no solid on the child", subject="mount_distance"
    )
    kernel = FakeKernel(measured=lambda _request: KernelMount("kernel-cadquery", finding=refused))

    done, _ = _build(project, version, kernel)

    assert not done.failed, done.errors
    result = _mounts(done)["j-007"]
    assert _outcome(result) == ("unknown", "mount.unmeasured")
    assert result["report"]["code"] == "kernel.query_invalid"
    assert "no solid on the child" in result["message"]
    assert (done.job.folder / "receipt.json").is_file()


def test_a_mount_the_host_stopped_at_its_deadline_is_a_timeout_naming_the_operation_and_the_deadline(
    seated: tuple[World, str],
) -> None:
    """Bead bhn-yxku6: the host's own timeout of the ``mount_distance`` request, at the 300 s default, leaves the mount
    ``mount.timeout``, never ``mount.unmeasured``: the message names the operation, the hook, the deadline and the
    setting to raise, and ends with the tail of the provider's standard error; the report holds the same facts beside
    the mount's own."""
    project, version = seated
    stopped = mount_of("kernel-cadquery", timed_out("kernel-cadquery"))

    done, _ = _build(project, version, FakeKernel(measured=lambda _request: stopped))

    assert not done.failed, done.errors
    result = _mounts(done)["j-007"]
    assert _outcome(result) == ("unknown", "mount.timeout")
    assert result["report"] == {
        "joint": "j-007",
        "point_mm": list(SEAT),
        "tolerance_mm": 0.01,
        **passed_deadline_report("kernel-cadquery", "mount_distance"),
    }
    assert result["message"] == (
        "j-007: the mount point on base isn't measured, so it can't be judged: "
        + passed_deadline_advice("kernel-cadquery", "mount_distance")
        + "kernel-cadquery gave no mount distance"
        + STALLED_NOTE
    )


def test_a_reply_for_another_joint_is_never_credited_to_the_mount(seated: tuple[World, str]) -> None:
    project, version = seated

    def other(request: KernelMountDistanceInput) -> KernelMount:
        reply = mount_reply(request).model_dump(mode="json", by_alias=True)
        reply["values"]["mounts"][0]["joint"] = "j-008"
        return KernelMount("kernel-cadquery", type(mount_reply(request)).model_validate(reply))

    done, _ = _build(project, version, FakeKernel(measured=other))

    assert _outcome(_mounts(done)["j-007"]) == ("unknown", "mount.unmeasured")


def test_a_build_of_some_parts_sends_no_mount_request_and_the_mount_is_unmeasured(
    seated: tuple[World, str],
) -> None:
    project, version = seated
    kernel = FakeKernel(measured=_measuring)

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), ["LMP-0008"]))

    assert isinstance(done, BuildDone)
    assert kernel.mounts == []
    assert _outcome(_mounts(done)["j-007"]) == ("unknown", "mount.unmeasured")


def test_two_builds_of_one_version_give_identical_mount_results(
    seated: tuple[World, str], built: tuple[BuildDone, FakeKernel]
) -> None:
    first, _ = built

    again, _ = _build(*seated)

    assert set(_mounts(first)) == {"j-007"}
    assert _mounts(again) == _mounts(first)


def test_a_step_the_mount_measured_removed_after_checks_json_withdraws_its_pass(
    seated: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 review r1 (P0): the mount distance measured LMP-0001's verified STEP, then it is removed just after
    ``checks.json``. The build has no receipt, and the mount's pass reads unknown with ``build.output_changed`` in
    ``checks.json``, the build's own checks and the report."""
    unlink_after_checks(monkeypatch, "step/LMP-0001.step")

    done, _ = _build(*seated)

    assert not (done.job.folder / "receipt.json").exists()
    assert late_lost(done, "mount") == [
        (surface, "j-007", "unknown", "build.output_changed")
        for surface in ("checks", "checks.json", "report")
    ]


SURFACES = ("checks", "checks.json", "report")
WITHDRAWN = ("unknown", "build.output_changed")
FIXED = ("not_applicable", "joint.fixed")


def _withdrawn_rows(done: BuildDone) -> None:
    """The mount and each measured sweep row of ``done`` read unknown with ``build.output_changed`` on every surface,
    and each fixed joint's declared exemption stays as it is."""
    assert late_lost(done, "mount") == [(surface, "j-007", *WITHDRAWN) for surface in SURFACES]
    swept = {"j-003/high": WITHDRAWN, "j-003/low": WITHDRAWN, "j-007": FIXED, "j-008": FIXED, "j-009": FIXED}
    assert late_lost(done, "joint_sweep") == sorted(
        (surface, subject, *outcome) for surface in SURFACES for subject, outcome in swept.items()
    )


ASSEMBLY_ROLES = (
    "assemble/models/assembly/scene.step",
    "assemble/models/assembly/scene.glb",
    "step/product.step",
    "viewer/product.glb",
)


@pytest.mark.parametrize("role", ASSEMBLY_ROLES)
def test_a_file_of_the_assembly_removed_after_checks_json_withdraws_each_assembly_row_judged_from_its_scene(
    seated: tuple[World, str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """Bead bhn-lv50v: the mount and the joint sweep were measured over the scene the assemble stage wrote. When a
    scene or product file of that stage is removed just after ``checks.json``, the build has no receipt and each of
    those rows reads unknown with ``build.output_changed`` in ``checks.json``, the build's own checks and the
    report, as a row judged from a removed part file does. The old code withdrew only rows judged from a part's
    files, so these stayed as published."""
    unlink_after_checks(monkeypatch, role)

    done, _ = _build(*seated)

    assert not (done.job.folder / "receipt.json").exists()
    _withdrawn_rows(done)


@pytest.mark.parametrize("role", ["step/LMP-0001.step", "assemble/models/assembly/scene.step"])
def test_a_file_replaced_while_the_commit_gate_waits_withdraws_the_assembly_rows_and_writes_no_receipt(
    seated: tuple[World, str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """PR #1903 review r1 (P1): the outputs are still the measured files when the build asks its commit gate, which
    replaces one, then lets the receipt through. The build reads them again after the gate, so it fails with
    ``build.output_changed``, writes no receipt, and each mount and measured sweep row the file was judged from is
    withdrawn on every surface. The old code wrote the receipt from the check before the gate."""
    project, version = seated
    jobs: list[Path] = []

    def settle() -> bool:
        (job,) = jobs
        (job / role).write_bytes(b"other bytes than the measured file\n")
        return True

    kernel = FakeKernel(measured=_measuring)
    real = build_job.publish_in_job

    def seen(job: Any, relative: str, data: bytes) -> Any:
        if job.folder not in jobs:
            jobs.append(job.folder)
        return real(job, relative, data)

    monkeypatch.setattr(build_job, "publish_in_job", seen)

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), None, settle=settle))

    assert isinstance(done, BuildDone), done
    assert done.failed
    assert "build.output_changed" in {each.code for each in done.errors}, done.errors
    assert not (done.job.folder / "receipt.json").exists()
    _withdrawn_rows(done)

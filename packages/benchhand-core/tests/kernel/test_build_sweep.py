# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job sweeps the joints of the scene its assembly was built from (design-v8.7 §5 Build, §6 Motion sweeps;
§14 M3.12; bead bhn-ni4ib.13).

A saved ``lamp-fdm`` is built by the real ``build_version``. The kernel is the in-process stand-in of
``test_build_job``: its ``joint_sweep`` reply passes each moving side with its authored travel, or is the reply a test
gives. The kernel's own sweep runs in the kernel suite (``providers/kernel/tests/kernel/test_joint_sweep.py``), and
the request through the real provider host in ``api/test_build_tools.py``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput, KernelJointSweepOutput
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.sweep_stage import KernelSweep
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel

PROTOCOL = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelJointSweepInput"


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    return found, saved(found.save("the lamp")).version


def _build(project: World, version: str, kernel: FakeKernel, parts: list[str] | None = None) -> BuildDone:
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), parts))
    assert isinstance(done, BuildDone), done
    return done


def _swept(done: BuildDone) -> dict[str, dict[str, Any]]:
    """The ``joint_sweep`` results ``checks.json`` holds, by subject."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == "joint_sweep"}


def _outcome(result: dict[str, Any]) -> tuple[str, str | None, Any]:
    measured = result.get("measured")
    return result["status"], result.get("reason"), measured and (measured["value"], measured["unit"])


FIXED = {each: ("not_applicable", "joint.fixed", None) for each in ("j-007", "j-008", "j-009")}


def test_every_joint_of_lamp_fdm_gets_one_result_per_side_from_one_sweep_of_the_built_scene(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert not done.failed, done.errors
    ((out_dir, request),) = kernel.sweeps
    assert out_dir == done.job.folder / "sweep"
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(PROTOCOL, asked) == []
    assert [(each["joint"], each["type"], each["range"]) for each in asked["joints"]] == [
        ("j-003", "revolute", [-45.0, 45.0]),
        ("j-007", "fixed", [0.0, 0.0]),
        ("j-008", "fixed", [0.0, 0.0]),
        ("j-009", "fixed", [0.0, 0.0]),
    ]
    assert (asked["joints"][0]["parent"], asked["joints"][0]["child"]) == ("upper-link", "head")
    assert {(each["occurrence"], each["pn"]) for each in asked["occurrences"]} == {
        ("base", "LMP-0001"),
        ("base-bushing", "LMP-0008"),
        ("upper-link", "LMP-0003"),
        ("head", "LMP-0004"),
        ("head-bushing", "LMP-0009"),
        ("head-insert", "LMP-0010"),
    }
    assert [(each["id"], each["kind"], each["a"], each["b"]) for each in asked["fits"]] == [
        ("IF-001", "fit", "base", "base-bushing"),
        ("IF-003", "fit", "head", "head-bushing"),
        ("IF-005", "fit", "head", "head-insert"),
        ("IF-006", "fit", "upper-link", "head"),
    ]
    ((_, _, assembled),) = kernel.assembles
    assert (
        asked["geometry"] == assembled.model_dump(mode="json", by_alias=True, exclude_none=True)["geometry"]
    )
    assert sorted(each["pn"] for each in asked["geometry"]) == LAMP_PARTS
    assert {subject: _outcome(each) for subject, each in _swept(done).items()} == {
        "j-003/low": ("pass", None, (45.0, "deg")),
        "j-003/high": ("pass", None, (45.0, "deg")),
        **FIXED,
    }
    assert (done.job.folder / "receipt.json").is_file()


def _replying(*subjects: dict[str, Any]) -> Any:
    def reply(_request: KernelJointSweepInput) -> KernelSweep:
        kernel_id = {"name": "build123d", "version": "0.13.0"}
        output = {"operation": "joint_sweep", "kernel": kernel_id, "values": {"subjects": list(subjects)}}
        return KernelSweep("kernel-build123d", KernelJointSweepOutput.model_validate(output))

    return reply


def _side(side: str, **fields: Any) -> dict[str, Any]:
    run = {
        "joint": "j-003",
        "side": side,
        "unit": "deg",
        "deflection_mm": 0.05,
        "samples": 46,
        "left_out": [],
    }
    return {**run, **fields}


def test_a_side_whose_sweep_collides_fails_with_the_travel_clear_of_it_and_the_other_side_still_passes(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    collision = {"pose": 30.015625, "a": "head", "b": "upper-link", "overlap_mm3": 4.0}
    kernel = FakeKernel(
        swept=_replying(
            _side("low", status="pass", measured=45.0),
            _side("high", status="fail", reason="sweep.collision", measured=29.96875, collision=collision),
        )
    )

    done = _build(project, version, kernel)

    found = {subject: _outcome(each) for subject, each in _swept(done).items()}
    assert (found["j-003/low"], found["j-003/high"]) == (
        ("pass", None, (45.0, "deg")),
        ("fail", "sweep.collision", (29.96875, "deg")),
    )
    assert _swept(done)["j-003/high"]["report"]["collision"]["b"] == "upper-link"


def test_a_reply_that_leaves_a_side_out_gives_that_side_check_not_run(lamp: tuple[World, str]) -> None:
    project, version = lamp
    kernel = FakeKernel(swept=_replying(_side("low", status="pass", measured=45.0)))

    done = _build(project, version, kernel)

    assert _outcome(_swept(done)["j-003/high"]) == ("unknown", "check.not_run", None)


def test_a_sweep_the_kernel_refuses_leaves_each_side_unknown_and_the_build_goes_on(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    refused = error(
        "kernel.query_invalid", "kernel-build123d", "python-fcl is missing", subject="joint_sweep"
    )
    kernel = FakeKernel(swept=lambda _request: KernelSweep("kernel-build123d", finding=refused))

    done = _build(project, version, kernel)

    assert not done.failed, done.errors
    found = _swept(done)
    assert {subject: _outcome(each) for subject, each in found.items()} == {
        "j-003/low": ("unknown", "sweep.not_run", None),
        "j-003/high": ("unknown", "sweep.not_run", None),
        **FIXED,
    }
    assert found["j-003/low"]["report"] == {"code": "kernel.query_invalid"}
    assert "python-fcl is missing" in found["j-003/low"]["message"]
    assert (done.job.folder / "receipt.json").is_file()


def test_a_build_of_some_parts_sends_no_sweep_and_each_side_is_unknown(lamp: tuple[World, str]) -> None:
    project, version = lamp
    kernel = FakeKernel()

    done = _build(project, version, kernel, parts=["LMP-0001"])

    assert kernel.sweeps == []
    found = {subject: _outcome(each) for subject, each in _swept(done).items()}
    assert (found["j-003/low"], found["j-003/high"]) == (("unknown", "sweep.not_run", None),) * 2


def test_a_flow_that_leaves_joint_sweep_out_of_its_build_list_sends_no_sweep(tmp_path: Path) -> None:
    project = world(tmp_path, lamp=True)
    flow = project.folder / "flow.toml"
    flow.write_text(flow.read_text().replace('  "joint_sweep",\n', "", 1))
    version = saved(project.save("no sweep")).version
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert kernel.sweeps == []
    found = {subject: _outcome(each) for subject, each in _swept(done).items()}
    assert (found["j-003/low"], found["j-003/high"]) == (("unknown", "check.excluded", None),) * 2

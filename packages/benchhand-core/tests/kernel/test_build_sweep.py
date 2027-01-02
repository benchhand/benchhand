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
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput, KernelJointSweepOutput
from benchhand_core.kernel import build_job
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.sweep_stage import KernelSweep, sweep_of
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.connection_waiters import HookRequest, _timeout_of, _Waiter
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.findings import STDERR_LABEL
from benchhand_core.record.finding import error
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel, late_lost, unlink_after_checks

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
    assert "providers.timeouts" not in found["j-003/low"]["message"]
    assert (done.job.folder / "receipt.json").is_file()


STALLED_STDERR = b"OCCT: BRepAlgoAPI_Cut still running on the thread's helix\n"
"""What the provider wrote to its standard error before it hung."""
STALLED_NOTE = f"\n{STDERR_LABEL}:\n{STALLED_STDERR.decode()}"
"""How a finding's message ends with :data:`STALLED_STDERR`, as the host keeps the tail of a failure."""


def timed_out(provider: str, seconds: float = 300.0) -> ProviderFailure:
    """The failure the host's own timer gives a ``kernel/inspect`` request of ``provider`` it stopped at its deadline
    of ``seconds``, the 300 s default unless given, with the tail :data:`STALLED_STDERR` of its standard error."""
    waiter = _Waiter(
        HookRequest("kernel", "inspect", {}), Future(), None, None, f"{provider}:kernel/inspect", seconds
    )
    failure = _timeout_of(waiter)
    failure.stderr_tail = STALLED_STDERR
    return failure


def passed_deadline_report(provider: str, operation: str) -> dict[str, Any]:
    """The report a check result holds of a ``kernel/inspect`` ``operation`` of ``provider`` that :func:`timed_out`
    stopped at the 300 s default."""
    return {
        "code": "infra.provider.timeout",
        "provider": provider,
        "hook": "kernel/inspect",
        "operation": operation,
        "deadline_s": 300.0,
        "setting": f"{provider}:kernel/inspect",
    }


def passed_deadline_advice(provider: str, operation: str) -> str:
    """What a check result's message says of a ``kernel/inspect`` ``operation`` of ``provider`` that
    :func:`timed_out` stopped at the 300 s default, up to what the provider gave no answer of."""
    return (
        f"the {operation} request of {provider}:kernel/inspect passed its deadline of 300 s; to allow longer, set "
        f'[providers.timeouts] "{provider}:kernel/inspect" = <seconds> in benchhand.toml, at most 4800. '
    )


def test_a_sweep_that_passed_its_hook_deadline_is_a_timeout_naming_the_operation_the_deadline_and_the_key_to_raise(
    lamp: tuple[World, str],
) -> None:
    """The hook's own timeout failure, as the host's timer makes it for the 300 s default, reaches each side as
    ``sweep.timeout``, never ``sweep.not_run`` (bead bhn-kfh1w): the message opens with the operation, the hook, the
    deadline and the setting to raise, and ends with the tail of the provider's standard error (PR #1888 review r1);
    the report holds the same facts."""
    project, version = lamp
    kernel = FakeKernel(swept=lambda _request: sweep_of("kernel-build123d", timed_out("kernel-build123d")))

    done = _build(project, version, kernel)

    assert not done.failed, done.errors
    found = _swept(done)
    assert {subject: _outcome(each) for subject, each in found.items()} == {
        "j-003/low": ("unknown", "sweep.timeout", None),
        "j-003/high": ("unknown", "sweep.timeout", None),
        **FIXED,
    }
    assert found["j-003/low"]["report"] == {
        "code": "infra.provider.timeout",
        "provider": "kernel-build123d",
        "hook": "kernel/inspect",
        "operation": "joint_sweep",
        "deadline_s": 300.0,
        "setting": "kernel-build123d:kernel/inspect",
    }
    assert found["j-003/low"]["message"].startswith(
        "j-003/low wasn't swept: the joint_sweep request of kernel-build123d:kernel/inspect passed its deadline of "
        '300 s; to allow longer, set [providers.timeouts] "kernel-build123d:kernel/inspect" = <seconds> in '
        "benchhand.toml, at most 4800. "
    )
    assert found["j-003/low"]["message"].endswith(STALLED_NOTE), found["j-003/low"]["message"]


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


@pytest.mark.parametrize(
    ("high", "outcome"),
    [
        (
            _side("high", status="pass", measured=45.0, samples=1),
            ("unknown", "sweep.reply_inconsistent", None),
        ),
        (
            _side("high", status="pass", measured=45.0, samples=45),
            ("unknown", "sweep.reply_inconsistent", None),
        ),
        (_side("high", status="pass", measured=45.0, samples=46), ("pass", None, (45.0, "deg"))),
    ],
    ids=["one sample", "one short", "nominal and every step"],
)
def test_a_pass_on_fewer_poses_than_its_travel_takes_is_never_credited(
    lamp: tuple[World, str], high: dict[str, Any], outcome: tuple[str, str | None, Any]
) -> None:
    """A sweep of 45° takes the pose at nominal and one at every whole degree: 46. A high side that passes on fewer
    contradicts the kernel's own sampling, so it is no travel, and the valid low side still passes."""
    project, version = lamp
    kernel = FakeKernel(swept=_replying(_side("low", status="pass", measured=45.0), high))

    done = _build(project, version, kernel)

    found = {subject: _outcome(each) for subject, each in _swept(done).items()}
    assert (found["j-003/low"], found["j-003/high"]) == (("pass", None, (45.0, "deg")), outcome)


def test_a_side_that_leaves_out_a_region_the_request_never_gave_is_never_credited(
    lamp: tuple[World, str],
) -> None:
    """The high side passes its 45° leaving out the fit IF-006 the build sent, with a region added that the request
    doesn't hold: an exemption the build never gave, so the side is no travel. The low side, which leaves out the
    row as sent, still passes."""
    project, version = lamp

    def reply(request: KernelJointSweepInput) -> KernelSweep:
        (sent,) = [each for each in request.fits or [] if each.id == "IF-006"]
        row = sent.model_dump(mode="json", by_alias=True, exclude_none=True)
        region = {"min": [-500.0, -500.0, -500.0], "max": [500.0, 500.0, 500.0]}
        widened = {**row, "a_region": region, "b_region": region}
        assert widened != row
        return _replying(
            _side("low", status="pass", measured=45.0, left_out=[row]),
            _side("high", status="pass", measured=45.0, left_out=[widened]),
        )(request)

    done = _build(project, version, FakeKernel(swept=reply))

    found = {subject: _outcome(each) for subject, each in _swept(done).items()}
    assert (found["j-003/low"], found["j-003/high"]) == (
        ("pass", None, (45.0, "deg")),
        ("unknown", "sweep.reply_inconsistent", None),
    )
    assert "IF-006" in _swept(done)["j-003/high"]["message"]


def _hooked(coverage: str, reason: str | None, high: Any) -> HookOutcome:
    """A ``kernel/inspect`` hook's outcome whose raw ``joint_sweep`` output passes both 45° sides, the high one with
    ``high`` as its travel."""
    subjects = [_side("low", status="pass", measured=45.0), _side("high", status="pass", measured=high)]
    kernel_id = {"name": "build123d", "version": "0.13.0"}
    output = {"operation": "joint_sweep", "kernel": kernel_id, "values": {"subjects": subjects}}
    return HookOutcome(coverage, reason, {"output": output})


def test_a_sweep_whose_hook_coverage_is_unknown_gives_no_output_and_keeps_the_reason() -> None:
    """Two valid 45° rows from a hook that says its coverage is unknown: the sweep didn't finish, so nothing is
    read from it, and its warning, with the reason, is what the build records."""
    found = sweep_of("kernel-build123d", _hooked("unknown", "high endpoint not reached", 45.0))

    assert found.output is None
    assert found.finding is not None
    assert (found.finding.code, found.finding.message) == (
        "kernel.coverage_unknown",
        "high endpoint not reached",
    )


@pytest.mark.parametrize(
    ("high", "read"), [(True, False), (45.0, True)], ids=["a JSON true", "the number 45.0"]
)
def test_a_raw_sweep_output_is_judged_by_its_schema_before_its_model_reads_it(
    high: Any, *, read: bool
) -> None:
    """A ``true`` where a travel goes breaks the contract, though a lax model would read it as 1: the reply is
    invalid. The same output with a number is read."""
    found = sweep_of("kernel-build123d", _hooked("pass", None, high))

    assert (found.output is not None) == read
    assert (found.finding.code if found.finding is not None else None) == (
        None if read else "kernel.reply_invalid"
    )


SAVED_END = 'a = { occ = "upper-link", feature = "head_clevis" }'
ALLOWED_END = 'a = { occ = "upper-link", feature = "head_clevis", region = { min = [-500, -500, -500], max = [500, 500, 500] } }'
"""IF-006's end on the upper link as saved, and with a region around the whole link, which would leave the pair out of
the head joint's clearance bound."""


def _fit(kernel: FakeKernel, fit: str) -> dict[str, Any]:
    ((_, request),) = kernel.sweeps
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    (found,) = [each for each in asked["fits"] if each["id"] == fit]
    return found


def test_a_contact_region_added_only_while_the_record_is_read_never_reaches_the_sweep(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): the staged ``interfaces.toml`` gives IF-006 a region around the whole
    upper link, which would leave the link and the head out of the sweep's clearance bound, only while the build
    reads its record, and the saved bytes are back on either side of that read. The build parses the interfaces from
    the very bytes it checked against the version's manifest, so the sweep gets IF-006 as saved, with no region,
    exactly as an untouched build sends it."""
    project, version = lamp
    control = FakeKernel()
    _build(project, version, control)
    real = build_job.load_project

    def widened(source: Path) -> Any:
        staged = source / "interfaces.toml"
        saved_bytes = staged.read_bytes()
        assert saved_bytes.decode().count(SAVED_END) == 1
        staged.write_text(saved_bytes.decode().replace(SAVED_END, ALLOWED_END))
        try:
            return real(source)
        finally:
            staged.write_bytes(saved_bytes)

    monkeypatch.setattr(build_job, "load_project", widened)
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert not done.failed, done.errors
    assert _fit(kernel, "IF-006") == _fit(control, "IF-006")
    assert "aRegion" not in _fit(kernel, "IF-006")


def test_a_step_the_sweep_posed_removed_after_checks_json_withdraws_its_passes(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 review r1 (P0): the sweep posed LMP-0004's verified STEP, then it is removed just after
    ``checks.json``. The build has no receipt, and each side the sweep passed reads unknown with
    ``build.output_changed`` in ``checks.json``, the build's own checks and the report; the fixed joints keep their
    declared exemption."""
    project, version = lamp
    unlink_after_checks(monkeypatch, "step/LMP-0004.step")

    done = _build(project, version, FakeKernel())

    assert not (done.job.folder / "receipt.json").exists()
    sides = [("unknown", "build.output_changed")] * 2 + [("not_applicable", "joint.fixed")] * 3
    assert late_lost(done, "joint_sweep") == sorted(
        (surface, subject, *outcome)
        for surface in ("checks", "checks.json", "report")
        for subject, outcome in zip(
            ("j-003/high", "j-003/low", "j-007", "j-008", "j-009"), sides, strict=True
        )
    )

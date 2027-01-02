# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build judges the insertion path of each step that installs a part (bead bhn-i1lhf).

``lamp-fdm-full`` is built as it stands, its head a bench unit whose bushing and insert go in on the bench, and
``lamp-fdm-steps`` with ``assembly.insertion_access`` listed, the order that presses the bushing in after the head is
seated in the upper link's clevis. The kernel is the in-process stand-in of ``test_build_job``; each part's build record
gives its bounds, a 20 mm cube at the origin. The kernel's own sweep of the lamp's real geometry runs in the kernel suite
(``providers/kernel/tests/kernel/test_insertion_access.py``: the seated head's cheek stops the bushing, and the bench
order is clear); this module is the host's half: the request built from each step's state, and the result of each
reply."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from benchhand_contracts import violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import KernelToolReachInput
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.reach_stage import KernelReach, reach_of
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release.checks import ReleaseFacts, release_checks
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from kernel.test_build_job import FakeKernel, reach_reply
from kernel.test_build_sweep import STALLED_NOTE, passed_deadline_advice, passed_deadline_report, timed_out

FIXTURES = CHECKOUT / "tests" / "fixtures"
PROTOCOL = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelToolReachInput"
CHECK = "assembly.insertion_access"
BOX = {"min": [0.0, 0.0, 0.0], "max": [20.0, 20.0, 20.0]}


def _record(pn: str) -> bytes:
    return json.dumps({"pn": pn, "metrics": {"bounds_mm": BOX}}).encode()


def _saved(tmp_path: Path, lamp: str, *, listed: bool) -> tuple[World, str]:
    found = world(tmp_path, source=FIXTURES / lamp)
    flow = found.folder / "flow.toml"
    if listed:
        text = flow.read_text()
        assert CHECK not in text
        flow.write_text(text.replace('  "joint_sweep",\n', f'  "joint_sweep",\n  "{CHECK}",\n', 1))
    return found, saved(found.save("the lamp")).version


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _saved(tmp_path_factory.mktemp("full"), "lamp-fdm-full", listed=False)


@pytest.fixture(scope="module")
def blocked(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _saved(tmp_path_factory.mktemp("blocked"), "lamp-fdm-steps", listed=True)


def _build(project: tuple[World, str], kernel: FakeKernel) -> tuple[BuildDone, dict[str, dict[str, Any]]]:
    folder, version = project
    done = build_version(folder.open(), kernel, BuildCall(version, new_ulid(), None))
    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return done, {each["subject"]: each for each in checks if each["check"] == CHECK}


def _asked(kernel: FakeKernel, done: BuildDone) -> dict[str, Any]:
    """The one insertion request the build sent, as JSON."""
    [request] = [
        request for _, out_dir, request in kernel.reaches if out_dir == done.job.folder / "insertion"
    ]
    return request.model_dump(mode="json", by_alias=True, exclude_none=True)


def test_the_fixed_lamp_sweeps_each_inserted_part_in_its_own_build_and_passes(
    full: tuple[World, str],
) -> None:
    """One request, in its own folder, that holds one reach per travelling occurrence: the bench steps sweep past
    the sub-build's own parts only, so the existing upper link is no obstacle of the bushing on the bench; the main
    build's base bushing meets it. The head unit travels as one, its three members each a reach whose unit is the
    whole unit, past the base and its bushing, and the upper link it goes into, its receiver, which is an obstacle of
    every step as well (PR #1778 review r1, P1). The lamp's interfaces state no region, so no reach carries a fit.
    Every step passes on the kernel's clear reply."""
    kernel = FakeKernel(build_records=_record)

    done, results = _build(full, kernel)

    asked = _asked(kernel, done)
    assert violations(PROTOCOL, asked) == []
    rows = {
        each["id"]: (each["base"], each["unit"], each["in_place"], each["receiving"], each["approach"])
        for each in asked["reaches"]
    }
    head = ["head", "head-bushing", "head-insert"]
    assert rows == {
        "heat_set_base_bushing#0": (
            "base-bushing",
            ["base-bushing"],
            ["base", "upper-link"],
            "base",
            [0.0, 0.0, -1.0],
        ),
        "heat_set_head_bushing#0": ("head-bushing", ["head-bushing"], ["head"], "head", [0.0, -1.0, 0.0]),
        "heat_set_socket_insert#0": (
            "head-insert",
            ["head-insert"],
            ["head", "head-bushing"],
            "head",
            [0.0, 0.0, 1.0],
        ),
        "place_head#0": (
            "head",
            head,
            ["base", "base-bushing", "upper-link"],
            "upper-link",
            [0.0, 0.0, -1.0],
        ),
        "place_head#1": (
            "head-bushing",
            head,
            ["base", "base-bushing", "upper-link"],
            "upper-link",
            [0.0, 0.0, -1.0],
        ),
        "place_head#2": (
            "head-insert",
            head,
            ["base", "base-bushing", "upper-link"],
            "upper-link",
            [0.0, 0.0, -1.0],
        ),
    }
    assert all(each["unit_travels"] is True and "fits" not in each for each in asked["reaches"])
    assert {each["id"]: each["envelope"]["pn"] for each in asked["reaches"]}["place_head#1"] == "LMP-0009"
    # Every part sits at the zero pose, so the swept box is the 20 mm cube: its diagonal plus 1 mm.
    assert [each["reach_mm"] for each in asked["reaches"]] == [pytest.approx(math.sqrt(3) * 20 + 1)] * len(
        rows
    )
    assert {subject: each["status"] for subject, each in results.items()} == {
        "heat_set_base_bushing": "pass",
        "heat_set_head_bushing": "pass",
        "heat_set_socket_insert": "pass",
        "place_head": "pass",
    }


def _collides(request: KernelToolReachInput) -> KernelReach:
    """The kernel's reply as it reads the lamp's geometry: the bushing, pressed in with the upper link in place,
    meets its clevis cheek 2.1 mm out."""
    subjects: dict[str, dict[str, Any]] = {}
    placed = {each.occurrence: each.placement for each in request.occurrences}
    for each in request.reaches:
        if each.base == "head-bushing" and "upper-link" in each.in_place:
            subjects[each.id] = {
                "id": each.id,
                "base_placement": placed[each.base],
                "envelope_mm": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
                "samples": 4,
                "intervals": [
                    {"from": 0, "to": 2.0, "status": "clear", "obstacles": []},
                    {"from": 2.1, "to": 2.1, "status": "collision", "obstacles": ["upper-link"]},
                ],
                "status": "fail",
                "reason": "reach.collision",
                "measured": 2.0,
                "collision": {"pose": 2.1, "obstacle": "upper-link", "overlap_mm3": 3.5},
            }
    return KernelReach("kernel-build123d", reach_reply(request, **subjects))


def test_the_bushing_pressed_in_after_the_head_is_seated_fails_naming_the_upper_link(
    blocked: tuple[World, str],
) -> None:
    """lamp-fdm-steps' order, which assembly_order passes: the bushing's sweep holds the seated upper link, and the
    kernel's collision with it fails the step with insertion.blocked. The same reply clears every other step."""
    kernel = FakeKernel(build_records=_record, reached=_collides)

    done, results = _build(blocked, kernel)

    reaches = {each["id"]: each for each in _asked(kernel, done)["reaches"]}
    assert reaches["heat_set_head_bushing#0"]["in_place"] == ["base", "base-bushing", "head", "upper-link"]
    found = results["heat_set_head_bushing"]
    assert (found["status"], found["reason"]) == ("fail", "insertion.blocked")
    assert "head-bushing meets upper-link 2.1 mm along its approach" in found["message"]
    assert {
        subject: each["status"] for subject, each in results.items() if subject != "heat_set_head_bushing"
    } == {
        "heat_set_base_bushing": "pass",
        "place_head": "pass",
        "heat_set_socket_insert": "pass",
    }


def test_a_part_whose_record_holds_no_bounds_is_unassessed_and_never_asked(full: tuple[World, str]) -> None:
    """How far a part must travel is read from the bounds of its build record. Without them no reach is sent, and
    each step is unknown with insertion.unassessed, never a pass."""
    kernel = FakeKernel()

    done, results = _build(full, kernel)

    assert [out for _, out, _ in kernel.reaches if out == done.job.folder / "insertion"] == []
    assert {(each["status"], each["reason"]) for each in results.values()} == {
        ("unknown", "insertion.unassessed")
    }
    assert "has no bounds in its build record" in results["place_head"]["message"]


def test_a_reply_that_gives_nothing_leaves_every_step_not_run(full: tuple[World, str]) -> None:
    """A kernel that gives no usable reply, such as a provider that doesn't list reach-insertion, leaves each step
    unknown with insertion.not_run."""
    from benchhand_core.record.finding import error

    refused = error("kernel.provider_outdated", "kernel-build123d", "no reach-insertion", subject="kernel")
    kernel = FakeKernel(
        build_records=_record, reached=lambda _: KernelReach("kernel-build123d", finding=refused)
    )

    _, results = _build(full, kernel)

    assert {(each["status"], each["reason"]) for each in results.values()} == {
        ("unknown", "insertion.not_run")
    }
    assert "gave no insertion path: no reach-insertion" in results["place_head"]["message"]


def test_an_insertion_path_the_host_stopped_at_its_deadline_is_a_timeout_naming_the_operation_and_the_deadline(
    full: tuple[World, str],
) -> None:
    """Bead bhn-yxku6: the host's own timeout of the insertion paths' ``tool_reach`` request, at the 300 s default,
    leaves each step ``insertion.timeout``, never ``insertion.not_run``: the message names the operation, the hook,
    the deadline and the setting to raise, and ends with the tail of the provider's standard error; each part's
    report holds the same facts."""
    stopped = reach_of("kernel-build123d", timed_out("kernel-build123d"))
    kernel = FakeKernel(build_records=_record, reached=lambda _request: stopped)

    _, results = _build(full, kernel)

    assert {(each["status"], each["reason"]) for each in results.values()} == {
        ("unknown", "insertion.timeout")
    }
    why = passed_deadline_advice("kernel-build123d", "tool_reach") + "kernel-build123d gave no insertion path"
    for step, result in results.items():
        accesses = result["report"]["accesses"]
        assert accesses == [
            {
                "tool": each["tool"],
                "reason": "insertion.timeout",
                **passed_deadline_report("kernel-build123d", "tool_reach"),
            }
            for each in accesses
        ]
        lines = "; ".join(f"{each['tool']}: {why}{STALLED_NOTE}" for each in accesses)
        assert result["message"] == f"{step}'s tool path isn't shown to be clear: {lines}"


_SPLIT = ("place_head", "heat_set_head_bushing")


@pytest.fixture(scope="module")
def split(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """lamp-fdm-steps with the check listed, the place of the head and the blocked bushing step after it moved into
    ``assembly/arm.toml``, which the sequence reads before the root: the root keeps the other steps, which pass."""
    found = world(tmp_path_factory.mktemp("split"), source=FIXTURES / "lamp-fdm-steps")
    flow = found.folder / "flow.toml"
    flow.write_text(flow.read_text().replace('  "joint_sweep",\n', f'  "joint_sweep",\n  "{CHECK}",\n', 1))
    root = found.folder / "assembly.toml"
    document = tomlkit.parse(root.read_text())
    steps = document["operation"]
    moved = [each for each in steps if each["id"] in _SPLIT]
    document["operation"] = [each for each in steps if each["id"] not in _SPLIT]
    root.write_text(tomlkit.dumps(document))
    (found.folder / "assembly").mkdir()
    (found.folder / "assembly" / "arm.toml").write_text(tomlkit.dumps({"operation": moved}))
    return found, saved(found.save("the lamp, split")).version


def test_a_blocked_step_in_a_sub_build_file_is_swept_and_fails_the_release(split: tuple[World, str]) -> None:
    """The expected set and the sweep read the same multi-file sequence (PR #1778 review r1, P1; the merged model
    already held the sub-build file's steps, so this guards the cross-file path rather than a failure seen): the
    bushing's step,
    declared in ``assembly/arm.toml``, is expected and swept, its ``insertion.blocked`` is in the build's results and
    its receipt, and the release's ``build_checks`` fails on it, though every root step passes."""
    kernel = FakeKernel(build_records=_record, reached=_collides)

    done, results = _build(split, kernel)

    assert "heat_set_head_bushing#0" in {each["id"] for each in _asked(kernel, done)["reaches"]}
    found = results["heat_set_head_bushing"]
    assert (found["status"], found["reason"]) == ("fail", "insertion.blocked")
    assert results["heat_set_base_bushing"]["status"] == "pass"
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    expected = [(row["check"], row["subject"]) for row in receipt["expected"]]
    assert (CHECK, "heat_set_head_bushing") in expected
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    facts = ReleaseFacts(
        save_results=[],
        build_results=[CheckResult.model_validate(each) for each in checks],
        expected=expected,
        requirements=None,
        parts={},
        flow=None,
        machines={},
        snapshots={},
    )
    [gate] = [each for each in release_checks(facts) if each.check.value == "build_checks"]
    assert gate.status.value == "fail"
    assert (CHECK, "heat_set_head_bushing", "fail") in {
        (pair.check, pair.subject, getattr(pair.status, "value", pair.status)) for pair in gate.covers
    }

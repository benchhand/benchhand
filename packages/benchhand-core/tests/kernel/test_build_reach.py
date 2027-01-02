# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job judges the tool reach of each step with ``tool_access`` (design-v8.8 §14 M6.7b; bead bhn-bn3w.9.21).

A saved copy of ``lamp-fdm-steps`` whose ``heat_set_head_bushing`` step names a soldering iron is built by the real
``build_version``. The kernel is the in-process stand-in of ``test_build_job``: its ``tool_reach`` reply certifies each
reach, or is the reply a test gives. The kernel's own reach runs in the kernel suite
(``providers/kernel/tests/kernel/test_tool_reach.py``); this module is the host's half: the request it builds from the
step's state, and what each reply, or none, makes of the step's result."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import KernelToolReachInput
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.reach_stage import KernelReach, reach_of
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from kernel.test_build_job import FakeKernel, late_lost, reach_reply, unlink_after_checks
from kernel.test_build_sweep import STALLED_NOTE, passed_deadline_advice, passed_deadline_report, timed_out

STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"
PROTOCOL = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelToolReachInput"
STEP = "heat_set_head_bushing"
IRON = (
    'tool_access = [{ tool = "soldering iron", approach = [0, -1, 0], envelope_part = "LMP-0010", '
    'reach = { status = "known", value = { value = 20, units = "mm" }, basis = "supplier_typical", '
    'sources = [{ kind = "datasheet", reference = "iron TDS", url = "https://example.com/iron.pdf", '
    'accessed = "2026-11-24" }] } }]\n'
)
INSTRUCTION = 'instructions = ["Press the bushing into the head\'s counterbore with the iron until its head is seated"]\n'


def _project(tmp_path: Path, access: str = IRON, *, listed: bool = True) -> tuple[World, str]:
    """``lamp-fdm-steps`` saved with ``access`` written into ``STEP``, and ``assembly.tool_reach`` listed in its build
    checks unless ``listed`` says not."""
    found = world(tmp_path, source=STEPS)
    assembly = found.folder / "assembly.toml"
    text = assembly.read_text()
    assert text.count(INSTRUCTION) == 1
    assembly.write_text(text.replace(INSTRUCTION, INSTRUCTION + access, 1))
    flow = found.folder / "flow.toml"
    if listed:
        flow.write_text(
            flow.read_text().replace('  "joint_sweep",\n', '  "joint_sweep",\n  "assembly.tool_reach",\n')
        )
    return found, saved(found.save("the lamp")).version


@pytest.fixture(scope="module")
def iron(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _project(tmp_path_factory.mktemp("iron"))


@pytest.fixture(scope="module")
def named(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _project(tmp_path_factory.mktemp("named"), 'tool_access = [{ tool = "3 mm hex key" }]\n')


@pytest.fixture(scope="module")
def bare(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _project(tmp_path_factory.mktemp("bare"), "")


@pytest.fixture(scope="module")
def unlisted(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    return _project(tmp_path_factory.mktemp("unlisted"), listed=False)


@pytest.fixture(scope="module")
def called_project(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """``iron`` with ``STEP`` given the legal id ``project``, the subject a check's placeholder stands on."""
    found = world(tmp_path_factory.mktemp("called-project"), source=STEPS)
    assembly = found.folder / "assembly.toml"
    text = assembly.read_text().replace(f'id = "{STEP}"', 'id = "project"', 1)
    assembly.write_text(text.replace(INSTRUCTION, INSTRUCTION + IRON, 1))
    flow = found.folder / "flow.toml"
    flow.write_text(
        flow.read_text().replace('  "joint_sweep",\n', '  "joint_sweep",\n  "assembly.tool_reach",\n')
    )
    return found, saved(found.save("the lamp")).version


def _build(project: World, version: str, kernel: FakeKernel) -> BuildDone:
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), None))
    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    return done


def _results(done: BuildDone) -> dict[str, dict[str, Any]]:
    """The ``assembly.tool_reach`` results ``checks.json`` holds, by subject."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == "assembly.tool_reach"}


def _read(done: BuildDone, name: str) -> bytes:
    return (done.job.folder / name).read_bytes()


def test_a_step_with_tool_access_gets_one_request_built_from_its_state_and_one_pass(
    iron: tuple[World, str],
) -> None:
    project, version = iron
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    ((_, out_dir, request),) = kernel.reaches
    assert out_dir == done.job.folder / "reach"
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(PROTOCOL, asked) == []
    [reach] = asked["reaches"]
    assert {key: reach[key] for key in reach if key != "in_place"} == {
        "id": f"{STEP}#0",
        "base": "head-bushing",
        "unit": ["head-bushing"],
        "receiving": "head",
        "approach": [0.0, -1.0, 0.0],
        "reach_mm": 20.0,
        "envelope": {"pn": "LMP-0010"},
    }
    assert reach["in_place"] == ["base", "base-bushing", "head", "head-bushing", "upper-link"]
    assert {each["occurrence"] for each in asked["occurrences"]} == set(reach["in_place"])
    assert {each["pn"] for each in asked["geometry"]} == {
        "LMP-0001",
        "LMP-0003",
        "LMP-0004",
        "LMP-0008",
        "LMP-0009",
        "LMP-0010",
    }
    [result] = _results(done).values()
    assert (result["subject"], result["status"], result.get("reason"), "measured" in result) == (
        STEP,
        "pass",
        None,
        False,
    )
    assert re.fullmatch(
        r"heat_set_head_bushing: soldering iron backs out clear over 20 mm past 5 occurrence\(s\)",
        result["message"],
    )


def test_a_collision_fails_the_step_naming_the_obstacle_and_the_distance_along_the_approach(
    iron: tuple[World, str],
) -> None:
    project, version = iron
    collision = {
        "id": f"{STEP}#0",
        "base_placement": None,
        "envelope_mm": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
        "samples": 9,
        "intervals": [
            {"from": 0, "to": 10.0, "status": "clear", "obstacles": []},
            {"from": 10.015625, "to": 10.015625, "status": "collision", "obstacles": ["head"]},
        ],
        "status": "fail",
        "reason": "reach.collision",
        "measured": 10.0,
        "collision": {"pose": 10.015625, "obstacle": "head", "overlap_mm3": 3.5},
    }

    def reply(request: KernelToolReachInput) -> KernelReach:
        row = {**collision, "base_placement": request.occurrences[0].placement}
        placed = {each.occurrence: each.placement for each in request.occurrences}
        row["base_placement"] = placed["head-bushing"]
        return KernelReach("kernel-build123d", reach_reply(request, **{f"{STEP}#0": row}))

    done = _build(project, version, FakeKernel(reached=reply))

    [result] = _results(done).values()
    assert (result["status"], result["reason"], "measured" in result) == ("fail", "reach.collision", False)
    assert result["message"] == (
        "heat_set_head_bushing: soldering iron meets head 10.0156 mm along its approach (clear to 10 mm)"
    )
    assert result["report"]["accesses"][0]["obstacle"] == "head"
    assert result["report"]["accesses"][0]["travel_mm"] == 10.015625


def _stub(request: KernelToolReachInput, **changes: Any) -> dict[str, Any]:
    """The kernel's passing subject of the one reach of ``request``, with ``changes``."""
    [each] = request.reaches
    placed = {found.occurrence: found.placement for found in request.occurrences}
    return {
        "id": each.id,
        "base_placement": placed[each.base],
        "envelope_mm": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
        "samples": 2,
        "intervals": [{"from": 0, "to": each.reach_mm, "status": "clear", "obstacles": []}],
        "status": "pass",
        "measured": each.reach_mm,
        **changes,
    }


def test_a_reach_the_kernel_couldnt_bound_or_afford_leaves_the_step_unknown_with_its_clearance_unbounded(
    iron: tuple[World, str],
) -> None:
    project, version = iron

    def reply(request: KernelToolReachInput) -> KernelReach:
        row = _stub(request, intervals=[], status="unknown", reason="reach.budget_exceeded")
        del row["measured"]
        return KernelReach("kernel-build123d", reach_reply(request, **{row["id"]: row}))

    done = _build(project, version, FakeKernel(reached=reply))

    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "reach.clearance_unbounded")


def test_a_pass_that_ends_short_of_the_requested_reach_is_never_credited(iron: tuple[World, str]) -> None:
    project, version = iron

    def reply(request: KernelToolReachInput) -> KernelReach:
        short = {"intervals": [{"from": 0, "to": 5.0, "status": "clear", "obstacles": []}], "measured": 5.0}
        row = _stub(request, **short)
        return KernelReach("kernel-build123d", reach_reply(request, **{row["id"]: row}))

    done = _build(project, version, FakeKernel(reached=reply))

    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "reach.reply_inconsistent")
    assert (
        result["report"]["accesses"][0]["problem"]
        == "its pass is certified over 5 mm, not the requested 20 mm"
    )


def test_a_call_that_gives_no_reply_leaves_the_step_not_run_and_the_build_goes_on(
    iron: tuple[World, str],
) -> None:
    project, version = iron

    def reply(_request: KernelToolReachInput) -> KernelReach:
        return KernelReach(
            "kernel-build123d", finding=error("kernel.query_invalid", "kernel-build123d", "refused")
        )

    done = _build(project, version, FakeKernel(reached=reply))

    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "reach.not_run")
    assert result["message"] == (
        "heat_set_head_bushing's tool path isn't shown to be clear: soldering iron: kernel-build123d gave no tool reach: refused"
    )
    assert (done.job.folder / "receipt.json").is_file()


def test_a_reach_the_host_stopped_at_its_deadline_is_a_timeout_naming_the_operation_and_the_deadline(
    iron: tuple[World, str],
) -> None:
    """Bead bhn-yxku6: the host's own timeout of the ``tool_reach`` request, at the 300 s default, leaves the step
    ``reach.timeout``, never ``reach.not_run``: the message names the operation, the hook, the deadline and the
    setting to raise, and ends with the tail of the provider's standard error; the tool's report holds the same
    facts."""
    project, version = iron
    stopped = reach_of("kernel-build123d", timed_out("kernel-build123d"))

    done = _build(project, version, FakeKernel(reached=lambda _request: stopped))

    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "reach.timeout")
    assert result["report"] == {
        "accesses": [
            {
                "tool": "soldering iron",
                "reason": "reach.timeout",
                **passed_deadline_report("kernel-build123d", "tool_reach"),
            }
        ]
    }
    assert result["message"] == (
        "heat_set_head_bushing's tool path isn't shown to be clear: soldering iron: "
        + passed_deadline_advice("kernel-build123d", "tool_reach")
        + "kernel-build123d gave no tool reach"
        + STALLED_NOTE
    )


def test_a_tool_known_by_name_only_stays_unknown_and_the_kernel_is_never_asked(
    named: tuple[World, str],
) -> None:
    project, version = named
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert kernel.reaches == []
    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "reach.envelope_missing")
    assert result["message"] == (
        "heat_set_head_bushing's tool path isn't shown to be clear: 3 mm hex key: "
        "it is known by name only: it has no envelope_part, so its envelope is unknown"
    )


def test_a_project_with_no_step_that_has_tool_access_sends_no_request_and_the_listed_check_reads_not_run(
    bare: tuple[World, str],
) -> None:
    project, version = bare
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert kernel.reaches == []
    [result] = _results(done).values()
    assert (result["subject"], result["status"], result["reason"]) == ("project", "unknown", "check.not_run")


def test_a_step_whose_id_is_project_is_asked_like_any_other(called_project: tuple[World, str]) -> None:
    """PR #1441 review r1, P2: ``project`` is a legal step id. A step with that id and a tool access is a subject of
    the check, not its placeholder, so its reach is sent and it passes."""
    project, version = called_project
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    ((_, _, request),) = kernel.reaches
    assert [each.id for each in request.reaches] == ["project#0"]
    [result] = _results(done).values()
    assert (result["subject"], result["status"]) == ("project", "pass")


def test_a_build_whose_flow_leaves_the_check_out_marks_it_excluded_and_asks_nothing(
    unlisted: tuple[World, str],
) -> None:
    project, version = unlisted
    kernel = FakeKernel()

    done = _build(project, version, kernel)

    assert kernel.reaches == []
    [result] = _results(done).values()
    assert (result["status"], result["reason"]) == ("unknown", "check.excluded")


def test_the_report_and_the_build_guide_show_each_steps_result_beside_it(iron: tuple[World, str]) -> None:
    project, version = iron

    done = _build(project, version, FakeKernel())

    report = json.loads(_read(done, "report/report.json"))
    reaches = {step["id"]: step.get("tool_reach") for step in report["steps"]}
    assert {step: found and (found["status"], found["check"]) for step, found in reaches.items()} == {
        "heat_set_base_bushing": None,
        "place_head": None,
        STEP: ("pass", "assembly.tool_reach"),
        "heat_set_socket_insert": None,
    }
    guide = _read(done, "report/assembly.html").decode()
    assert (
        "<dt>Tool reach</dt><dd>pass: heat_set_head_bushing: soldering iron backs out clear over 20 mm"
        in guide
    )
    assert guide.count("<dt>Tool reach</dt>") == 1


@pytest.mark.parametrize(
    "role", ["step/LMP-0004.step", "kernel/*/parts/LMP-0010/*.step"], ids=["receiving part", "envelope part"]
)
def test_a_step_the_reach_was_judged_from_removed_after_checks_json_withdraws_its_pass(
    iron: tuple[World, str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """PR #1489 review r1 (P0): the tool reach was judged from LMP-0004's verified STEP, and from LMP-0010's, the
    iron's envelope part, then one of them is removed just after ``checks.json``. The build has no receipt, and the
    step's pass reads unknown with ``build.output_changed`` in ``checks.json``, the build's own checks and the
    report."""
    project, version = iron
    unlink_after_checks(monkeypatch, role)

    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), None))

    assert isinstance(done, BuildDone), done
    assert not (done.job.folder / "receipt.json").exists()
    assert late_lost(done, "assembly.tool_reach") == [
        (surface, STEP, "unknown", "build.output_changed") for surface in ("checks", "checks.json", "report")
    ]

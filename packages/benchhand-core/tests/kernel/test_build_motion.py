# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job runs the assembly's motion cases (design-v8.8 M6.9b; O29 (c); bead bhn-bn3w.9.25).

A saved ``lamp-fdm-motion`` is built by the real ``build_version``, its parts and assembly by ``test_build_job``'s
in-process kernel. Its one case, ``head-reach``, holds the head tilt ``j-003`` level under REQ-004's 0.8 kg head. The
build's provider port is :class:`Port`: it records every request and answers the kernel's ``mass_props`` with each
part's mass, centre and inertia, and ``dynamics/hold`` with a reply a test gives. The head, LMP-0004, is an FDM part
with no infill stated, so its solid mass is only an estimate: a hold of the head earns no pass unless a test states
its infill as 100 %. The real ``dynamics-mujoco`` runs the case in
``providers/dynamics-mujoco/host_tests/test_lamp_motion.py``."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding, violations
from benchhand_core.kernel import build_job
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.project import job as job_module
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, ProviderFailure
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from kernel.test_build_job import CHECKS, LAMP_PARTS, FakeKernel

FIXTURES = CHECKOUT / "tests" / "fixtures"
LAMP_MOTION = FIXTURES / "lamp-fdm-motion"
HOLD_INPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/DynamicsHoldInput"
MASS_INPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelInspectInput"
SUBJECT = "head-reach/j-003"
OCCURRENCES = {"base", "base-bushing", "upper-link", "head", "head-bushing", "head-insert"}


def mass_reply(parts: list[dict[str, Any]]) -> HookOutcome:
    output = {
        "operation": "mass_props",
        "kernel": {"name": "build123d", "version": "0.13.0"},
        "values": {"parts": parts},
    }
    return HookOutcome("pass", None, {"output": output})


INERTIA = [100.0, 200.0, 250.0, 0.0, -5.0, 0.0]


def every_mass(stage: dict[str, Any]) -> HookOutcome:
    """10 g per part asked, at its own centre (0, 0, pn's last digit), with :data:`INERTIA` about it."""
    return mass_reply(
        [
            {
                "pn": pn,
                "volume_mm3": 1000.0,
                "mass_g": 10.0,
                "centre_mm": [0.0, 0.0, float(pn[-1])],
                "inertia_g_mm2": INERTIA,
            }
            for pn in stage["parts"]
        ]
    )


def drift_of(value: float) -> Callable[[dict[str, Any]], HookOutcome]:
    def reply(stage: dict[str, Any]) -> HookOutcome:
        output = {"case": stage["case"], "drift": [{"joint": "j-003", "unit": "deg", "value": value}]}
        return HookOutcome("pass", None, {"output": output})

    return reply


@dataclass
class Port:
    """The build's provider port: records each request and answers by the provider's name."""

    hold: Callable[[dict[str, Any]], HookOutcome | ProviderFailure] = field(
        default_factory=lambda: drift_of(0.25)
    )
    mass: Callable[[dict[str, Any]], HookOutcome | ProviderFailure] = every_mass
    asked: list[tuple[str, Path, dict[str, Any], str]] = field(default_factory=list)

    def request(
        self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build"
    ) -> HookOutcome | ProviderFailure:
        sent = json.loads(json.dumps(dict(stage)))
        self.asked.append((name, out_dir, sent, hook))
        return self.mass(sent) if name == "kernel-build123d" else self.hold(sent)


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    return found, saved(found.save("the lamp")).version


@pytest.fixture(scope="module")
def motion(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    found = world(tmp_path_factory.mktemp("motion"), source=LAMP_MOTION)
    return found, saved(found.save("the lamp at full reach")).version


HEAD_HINTS = "[hints.fdm]\n"
LINK_MATERIAL = 'material = "aluminium"\n'


@pytest.fixture(scope="module")
def solid_head(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """``lamp-fdm-motion`` with the head printed at 100 % infill, so every part that moves has a known mass, and the
    upper link given its own density, 2.0 g/cm^3, over its aluminium's 2.70."""
    found = world(tmp_path_factory.mktemp("solid"), source=LAMP_MOTION)
    part = found.folder / "parts" / "LMP-0004" / "part.toml"
    text = part.read_text()
    assert text.count(HEAD_HINTS) == 1
    part.write_text(text.replace(HEAD_HINTS, f"{HEAD_HINTS}infill_pct = 100\n"))
    link = found.folder / "parts" / "LMP-0003" / "part.toml"
    text = link.read_text()
    assert text.count(LINK_MATERIAL) == 1
    link.write_text(text.replace(LINK_MATERIAL, f"{LINK_MATERIAL}density_g_cm3 = 2.0\n"))
    return found, saved(found.save("a solid head")).version


def _build(project: World, version: str, port: Port | None) -> BuildDone:
    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), dynamics=port))
    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    return done


def _held(done: BuildDone) -> dict[str, Any]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    ((one),) = [each for each in checks if each["check"] == "motion.hold"]
    return one


def test_a_plain_lamp_fdm_build_asks_no_provider_for_motion(lamp: tuple[World, str]) -> None:
    port = Port()

    done = _build(*lamp, port)

    assert port.asked == []
    assert not (done.job.folder / "motion").exists()


def test_a_motion_case_sends_the_kernel_s_masses_and_the_scene_s_bodies_and_is_judged_measured(
    solid_head: tuple[World, str],
) -> None:
    port = Port()

    held = _held(_build(*solid_head, port))

    (mass_name, mass_dir, mass, mass_hook), (hold_name, hold_dir, hold, hold_hook) = port.asked
    assert (mass_name, mass_hook, mass_dir.name) == ("kernel-build123d", "kernel/inspect", "mass")
    assert violations(MASS_INPUT, mass) == []
    assert (mass["parts"], mass["inertia"]) == (sorted(LAMP_PARTS), True)
    # PR #1271 delta review (note): the upper link's own density, as the part contract and the FreeCAD document read it
    assert {(each["pn"], each["gPerCm3"]) for each in mass["densities"]} == {
        ("LMP-0001", 1.27),
        ("LMP-0003", 2.0),
        ("LMP-0004", 1.27),
        ("LMP-0008", 8.50),
        ("LMP-0009", 8.50),
        ("LMP-0010", 8.50),
    }
    assert (hold_name, hold_hook, hold_dir.name) == ("dynamics-mujoco", "dynamics/hold", "1")
    assert violations(HOLD_INPUT, hold) == []
    assert {each["occurrence"] for each in hold["bodies"]} == OCCURRENCES
    head = next(each for each in hold["bodies"] if each["occurrence"] == "head")
    assert (head["mass_g"], head["centre_mm"], head["inertia_g_mm2"]) == (10.0, [0.0, 0.0, 4.0], INERTIA)
    assert hold["payloads"] == [{"occurrence": "head", "mass_g": 800.0, "at": [430.0, 0.0, 50.0]}]
    assert (hold["duration_s"], [j["held"] for j in hold["joints"] if j["joint"] == "j-003"]) == (
        10.0,
        [True],
    )
    assert (held["subject"], held["status"], held["measured"]) == (
        SUBJECT,
        "pass",
        {"quantity": "drift", "value": 0.25, "unit": "deg"},
    )


def test_a_drift_past_req_008_s_limit_fails_measured(solid_head: tuple[World, str]) -> None:
    port = Port(hold=drift_of(2.5))

    held = _held(_build(*solid_head, port))

    assert (held["status"], held["measured"]["value"]) == ("fail", 2.5)
    assert [hook for *_, hook in port.asked] == ["kernel/inspect", "dynamics/hold"]


def _head(stage: dict[str, Any]) -> dict[str, Any]:
    return next(each for each in stage["bodies"] if each["occurrence"] == "head")


def test_a_drift_within_the_limit_of_a_moving_part_with_an_estimated_mass_is_unknown(
    motion: tuple[World, str],
) -> None:
    """PR #1271 review r1 (P1, the lead's ruling): opposing loads mean the heavier solid doesn't bound the drift. The
    head and its 0.8 kg load balance at the head's solid mass and drift nothing, and at its real, lighter, printed
    mass they would not: the drift is kept as information, and earns no pass. The base is an FDM part too, but it
    moves with no held joint, so it isn't named."""

    def balanced(stage: dict[str, Any]) -> HookOutcome:
        value = 0.0 if _head(stage)["mass_g"] == 10.0 else 3.0
        return drift_of(value)(stage)

    port = Port(hold=balanced)

    held = _held(_build(*motion, port))

    assert (held["status"], held["reason"]) == ("unknown", "motion.mass_estimated")
    assert held["measured"] == {"quantity": "drift", "value": 0.0, "unit": "deg"}
    assert "LMP-0004" in held["message"]
    assert "LMP-0001" not in held["message"]
    assert [hook for *_, hook in port.asked] == ["kernel/inspect", "dynamics/hold"]


def test_a_fail_of_an_estimated_mass_stands_only_when_the_low_end_fails_too(
    motion: tuple[World, str],
) -> None:
    """The case is sent once more with the head at the low end of its mass, 0.1 % of its solid mass with no infill
    stated, its inertia scaled with it and its centre kept; the brass parts keep theirs."""
    port = Port(hold=drift_of(2.5))

    held = _held(_build(*motion, port))

    assert (held["status"], held["measured"]["value"]) == ("fail", 2.5)
    (_, nominal_dir, nominal, _), (_, low_dir, low, low_hook) = port.asked[1:]
    assert (nominal_dir.name, low_dir.name, low_hook) == ("1", "1-low", "dynamics/hold")
    assert violations(HOLD_INPUT, low) == []
    assert _head(low)["mass_g"] == pytest.approx(0.01)
    assert _head(low)["inertia_g_mm2"] == pytest.approx([each * 0.001 for each in INERTIA])
    assert _head(low)["centre_mm"] == _head(nominal)["centre_mm"]
    insert = [each for each in low["bodies"] if each["occurrence"] == "head-insert"]
    assert insert == [each for each in nominal["bodies"] if each["occurrence"] == "head-insert"]


def test_a_fail_at_an_estimated_mass_that_holds_at_its_low_end_is_unknown(motion: tuple[World, str]) -> None:
    def heavy_falls(stage: dict[str, Any]) -> HookOutcome:
        return drift_of(2.5 if _head(stage)["mass_g"] == 10.0 else 0.5)(stage)

    held = _held(_build(*motion, Port(hold=heavy_falls)))

    assert (held["status"], held["reason"]) == ("unknown", "motion.mass_estimated")
    assert held["measured"]["value"] == 2.5


def test_two_mass_rows_for_one_part_send_no_case(motion: tuple[World, str]) -> None:
    """PR #1271 review r1 (P1): a second, lighter row for the head would win by list order: nothing tells which is
    the part's, so no case is sent."""

    def twice(stage: dict[str, Any]) -> HookOutcome:
        rows = every_mass(stage).result["output"]["values"]["parts"]  # type: ignore[index]
        lighter = {**next(row for row in rows if row["pn"] == "LMP-0004"), "mass_g": 1.0}
        return mass_reply([*rows, lighter])

    port = Port(mass=twice)

    held = _held(_build(*motion, port))

    assert [name for name, *_ in port.asked] == ["kernel-build123d"]
    assert (held["status"], held["reason"]) == ("unknown", "motion.not_run")
    assert "two masses for LMP-0004" in held["message"]


def test_a_mass_reply_without_an_inertia_sends_no_case(motion: tuple[World, str]) -> None:
    def bare(stage: dict[str, Any]) -> HookOutcome:
        rows = every_mass(stage).result["output"]["values"]["parts"]  # type: ignore[index]
        return mass_reply([{k: v for k, v in row.items() if k != "inertia_g_mm2"} for row in rows])

    port = Port(mass=bare)

    held = _held(_build(*motion, port))

    assert [name for name, *_ in port.asked] == ["kernel-build123d"]
    assert (held["status"], held["reason"]) == ("unknown", "motion.not_run")


def _flat_inertia(pn: str) -> Callable[[dict[str, Any]], HookOutcome]:
    def reply(stage: dict[str, Any]) -> HookOutcome:
        rows = every_mass(stage).result["output"]["values"]["parts"]  # type: ignore[index]
        return mass_reply([{**row, "inertia_g_mm2": [0.0] * 6} if row["pn"] == pn else row for row in rows])

    return reply


def test_a_mass_reply_that_makes_a_moving_part_a_point_sends_no_case(solid_head: tuple[World, str]) -> None:
    """PR #1271 delta review (P0): six zeros for the head, which the case's held joint turns, would give back the
    point model, whose drift can pass where the solid's fails: the case isn't sent, and nothing is measured."""
    port = Port(mass=_flat_inertia("LMP-0004"))

    held = _held(_build(*solid_head, port))

    assert [name for name, *_ in port.asked] == ["kernel-build123d"]
    assert (held["status"], held["reason"], held.get("measured")) == ("unknown", "motion.not_run", None)
    assert "head, which moves with the case" in held["message"]


def test_a_point_inertia_for_a_part_that_doesn_t_move_still_sends_the_case(
    solid_head: tuple[World, str],
) -> None:
    port = Port(mass=_flat_inertia("LMP-0001"))

    held = _held(_build(*solid_head, port))

    assert [hook for *_, hook in port.asked] == ["kernel/inspect", "dynamics/hold"]
    assert held["status"] == "pass"


def test_a_head_step_replaced_while_the_case_runs_withholds_the_motion_credit(
    solid_head: tuple[World, str],
) -> None:
    """PR #1271 review r1 (P1): the build's final measurement finds the head's published STEP isn't the verified
    bytes its mass came from: the part fails with build.output_changed, and neither checks.json nor the build's own
    checks hold a motion pass or a drift, nor does the report, which the build publishes before that measurement."""
    project, version = solid_head

    def replaced(stage: dict[str, Any]) -> HookOutcome:
        job = Path(port.asked[-1][1]).parents[1]
        (step,) = [
            each
            for each in job.rglob("LMP-0004*.step")
            if each.relative_to(job).parts[0] not in {"kernel", "motion", "source"}
        ]
        os.chmod(step, 0o644)
        step.write_bytes(b"another step")
        return drift_of(0.25)(stage)

    port = Port(hold=replaced)
    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), dynamics=port))
    assert isinstance(done, BuildDone), done

    assert {
        row["pn"]: (row["state"], row["error"]["code"]) for row in done.rows if row["state"] != "built"
    } == {"LMP-0004": ("failed", "build.output_changed")}
    held = _held(done)
    assert (held["status"], held["reason"], held.get("measured"), held.get("limit")) == (
        "unknown",
        "build.output_changed",
        None,
        None,
    )
    ((reported),) = [each for each in done.checks if each.check == "motion.hold"]
    assert (reported.status.value, reported.reason, reported.measured) == (
        "unknown",
        "build.output_changed",
        None,
    )
    assert "drift" not in (done.job.folder / "report" / "report.json").read_text(encoding="utf-8")


def test_a_head_step_removed_after_the_checks_withdraws_the_motion_pass_with_the_receipt(
    solid_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1271 delta review (P0): the build measured the head's STEP, credited a known-mass 0.25 deg hold and
    published ``checks.json``; the STEP is removed then. The recheck before the receipt finds it and withholds the
    receipt, and neither ``checks.json`` nor the build's own checks keep the pass or its drift."""
    project, version = solid_head
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / "step" / "LMP-0004.step").unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), dynamics=Port()))

    assert isinstance(done, BuildDone), done
    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    held = _held(done)
    assert (held["status"], held["reason"], held.get("measured"), held.get("limit")) == (
        "unknown",
        "build.output_changed",
        None,
        None,
    )
    assert "step/LMP-0004.step was removed or replaced" in held["message"]
    ((reported),) = [each for each in done.checks if each.check == "motion.hold"]
    assert (reported.status.value, reported.reason, reported.measured) == (
        "unknown",
        "build.output_changed",
        None,
    )
    assert [each.name for each in done.job.folder.iterdir() if each.name.endswith(".tmp")] == []


@pytest.mark.parametrize(
    "timed_out",
    [
        lambda _stage: HookOutcome(
            "fail", "motion.timeout: the run passed its bound of 240 s of wall time at 3 s of the case"
        ),
        lambda _stage: ProviderFailure(
            PROVIDER_TIMEOUT, "provider.timeout", "dynamics/hold passed its deadline"
        ),
    ],
    ids=["provider-bound", "host-deadline"],
)
def test_a_run_past_its_bound_is_unknown_with_motion_timeout(
    motion: tuple[World, str], timed_out: Any
) -> None:
    held = _held(_build(*motion, Port(hold=timed_out)))

    assert (held["status"], held["reason"], held.get("measured")) == ("unknown", "motion.timeout", None)


def test_a_part_the_kernel_gives_no_mass_sends_no_case(motion: tuple[World, str]) -> None:
    def no_insert(stage: dict[str, Any]) -> HookOutcome:
        rows = every_mass(stage).result["output"]["values"]["parts"]  # type: ignore[index]
        return mass_reply([row for row in rows if row["pn"] != "LMP-0010"])

    port = Port(mass=no_insert)

    held = _held(_build(*motion, port))

    assert [name for name, *_ in port.asked] == ["kernel-build123d"]
    assert (held["status"], held["reason"]) == ("unknown", "motion.not_run")
    assert "LMP-0010" in held["message"]


def test_a_case_without_friction_asks_for_no_mass_and_no_hold(tmp_path: Path) -> None:
    project = world(tmp_path, source=LAMP_MOTION)
    assembly = project.folder / "assembly.toml"
    text = assembly.read_text()
    figure = 'friction_nm = { value = 1.5, source = "design target of the head pivot\'s clamp screw; not measured" }\n'
    assert text.count(figure) == 1
    assembly.write_text(text.replace(figure, ""))
    port = Port()

    held = _held(_build(project, saved(project.save("no friction")).version, port))

    assert port.asked == []
    assert (held["status"], held["reason"]) == ("unknown", "motion.friction_missing")


def test_a_build_with_no_provider_port_leaves_the_case_not_run(motion: tuple[World, str]) -> None:
    held = _held(_build(*motion, None))

    assert (held["status"], held["reason"]) == ("unknown", "motion.not_run")


# --- a declared part mass (M6.9c; bead bhn-9ga8a) --------------------------------------------------------------

HEAD_MODEL = 'model = "model.py"\n'


def _declaring(tmp_path: Path, mass: str) -> tuple[World, str]:
    """``lamp-fdm-motion`` with the head, an FDM part with no infill stated, declaring ``mass``, a TOML inline table."""
    project = world(tmp_path, source=LAMP_MOTION)
    part = project.folder / "parts" / "LMP-0004" / "part.toml"
    text = part.read_text()
    assert text.count(HEAD_MODEL) == 1
    part.write_text(text.replace(HEAD_MODEL, f"{HEAD_MODEL}mass = {mass}\n"))
    return project, saved(project.save("a weighed head")).version


SOURCE = "slicer export, PLA draft profile 17"
DECLARED = f'{{ value = {{ value = 42.5, units = "g" }}, source = "{SOURCE}" }}'


@pytest.fixture(scope="module")
def weighed_head(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """The head declared at 42.5 g by a slicer, where the kernel's solid gives 10 g."""
    return _declaring(tmp_path_factory.mktemp("weighed"), DECLARED)


def test_a_moving_fdm_part_that_declares_its_mass_is_run_at_it_and_a_drift_within_the_limit_passes(
    weighed_head: tuple[World, str],
) -> None:
    """The declared mass is known: the head is sent at 42.5 g, its inertia scaled with it and its centre kept, and
    the hold earns its pass with no motion.mass_estimated. The base, an FDM part that moves with no held joint, keeps
    the kernel's mass."""
    port = Port()

    held = _held(_build(*weighed_head, port))

    assert [hook for *_, hook in port.asked] == ["kernel/inspect", "dynamics/hold"]
    hold = port.asked[1][2]
    assert violations(HOLD_INPUT, hold) == []
    assert _head(hold)["mass_g"] == 42.5
    assert _head(hold)["inertia_g_mm2"] == pytest.approx([each * 4.25 for each in INERTIA])
    assert _head(hold)["centre_mm"] == [0.0, 0.0, 4.0]
    base = next(each for each in hold["bodies"] if each["occurrence"] == "base")
    assert (base["mass_g"], base["inertia_g_mm2"]) == (10.0, INERTIA)
    assert (held["subject"], held["status"], held.get("reason"), held["measured"]) == (
        SUBJECT,
        "pass",
        None,
        {"quantity": "drift", "value": 0.25, "unit": "deg"},
    )
    # PR #1324 review r1, P0: the pass names the declared evidence it rests on, which checks.json lists with its source
    assert held["report"]["declared_mass"] == ["LMP-0004"]
    assert "the run sent LMP-0004 at its declared 42.5 g" in held["message"]


def test_an_fdm_part_s_declared_mass_added_to_the_staged_copy_earns_no_pass_under_the_saved_version(
    motion: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1324 review r1, P0: the saved head declares no mass. An editor's declaration, swapped in atomically just
    after the job stages its source and before the build reads its record, isn't the version's part.toml, so the
    build asks no part and publishes no checks: nothing is credited under the version's commit."""
    real = build_job.open_job
    jobs: list[Any] = []

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert not isinstance(job, Finding), job
        jobs.append(job)
        staged = job.source / "parts" / "LMP-0004" / "part.toml"
        text = staged.read_text()
        assert text.count(HEAD_MODEL) == 1
        fresh = staged.with_name("part.toml.new")
        fresh.write_text(text.replace(HEAD_MODEL, f"{HEAD_MODEL}mass = {DECLARED}\n"))
        os.replace(fresh, staged)
        return job

    monkeypatch.setattr(build_job, "open_job", opened)
    port, kernel = Port(), FakeKernel()
    project, version = motion

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), dynamics=port))

    assert isinstance(done, Finding), done
    assert (done.code, done.path) == ("build.source_changed", "source/parts/LMP-0004/part.toml")
    assert (kernel.asked, port.asked) == ([], [])
    assert not (jobs[0].folder / "checks.json").exists()


def test_a_staged_part_toml_restored_after_its_parts_are_built_earns_no_pass_from_the_edited_geometry(
    weighed_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1324 review r2, P0: an editor drops the head's declared mass and thins its shade wall from 2.4 to 1.2 in
    the staged copy, then restores the version's exact bytes before the assembly. The parts must be planned from
    the same verified read the motion masses come from, so the thinner geometry, which holds at 0.25 deg where the
    saved one drifts 2.5 deg past the 1 deg limit, never earns a motion.hold pass under the saved version."""
    real = build_job.open_job
    jobs: list[Any] = []
    saved_bytes: list[bytes] = []

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert not isinstance(job, Finding), job
        jobs.append(job)
        staged = job.source / "parts" / "LMP-0004" / "part.toml"
        data = staged.read_bytes()
        saved_bytes.append(data)
        text = data.decode()
        assert text.count(f"mass = {DECLARED}\n") == 1 and text.count("shade_wall = 2.4\n") == 1
        edited = text.replace(f"mass = {DECLARED}\n", "").replace("shade_wall = 2.4\n", "shade_wall = 1.2\n")
        fresh = staged.with_name("part.toml.new")
        fresh.write_text(edited)
        os.replace(fresh, staged)
        return job

    walls: list[Any] = []

    class Restoring(FakeKernel):
        def build_parts(self, kernel: Any, out_dir: Path, stage: Any) -> Any:
            walls.extend(
                (each.parameters or {}).get("shade_wall") for each in stage.parts if each.pn == "LMP-0004"
            )
            return super().build_parts(kernel, out_dir, stage)

        def build_assemble(self, kernel: Any, out_dir: Path, stage: Any) -> Any:
            staged = jobs[0].source / "parts" / "LMP-0004" / "part.toml"
            fresh = staged.with_name("part.toml.new")
            fresh.write_bytes(saved_bytes[0])
            os.replace(fresh, staged)
            return super().build_assemble(kernel, out_dir, stage)

    monkeypatch.setattr(build_job, "open_job", opened)
    port = Port(hold=lambda stage: drift_of(0.25 if walls == [1.2] else 2.5)(stage))
    project, version = weighed_head

    done = build_version(project.open(), Restoring(), BuildCall(version, new_ulid(), dynamics=port))

    checks_json = jobs[0].folder / "checks.json"
    checks = json.loads(checks_json.read_bytes())["checks"] if checks_json.exists() else []
    assert [each for each in checks if each["check"] == "motion.hold" and each["status"] == "pass"] == []
    assert isinstance(done, Finding), done
    assert (done.code, done.path) == ("build.source_changed", "source/parts/LMP-0004/part.toml")
    assert (walls, port.asked) == ([], [])


STAGED_EDITS = {
    "requirements.toml": ('limit = { max = 1, unit = "deg" }', 'limit = { max = 5, unit = "deg" }'),
    "flow.toml": ('  "motion.hold",\n', ""),
    "benchhand.toml": ('kernel = "cadquery"', 'kernel = "build123d"'),
}


@pytest.mark.parametrize("path", sorted(STAGED_EDITS))
def test_a_project_file_edited_after_staging_earns_no_credit_under_the_saved_version(
    solid_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Bead bhn-3990o: the saved head drifts 2.5 deg past REQ-008's 1 deg limit, so its motion.hold fails. An
    editor's change to the staged copy, swapped in atomically just after the job stages its source and before the
    build reads its record, isn't the version's file: REQ-008 loosened to 5 deg, which would pass the drift;
    motion.hold dropped from the flow's build checks, which would exclude the fail; or the parts' default kernel
    changed, which would build other geometry. The build asks no part and publishes no checks, so nothing is credited
    under the version's commit."""
    old, new = STAGED_EDITS[path]
    real = build_job.open_job
    jobs: list[Any] = []

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert not isinstance(job, Finding), job
        jobs.append(job)
        staged = job.source / path
        text = staged.read_text()
        assert text.count(old) == 1
        fresh = staged.with_name(f"{path}.new")
        fresh.write_text(text.replace(old, new))
        os.replace(fresh, staged)
        return job

    monkeypatch.setattr(build_job, "open_job", opened)
    port, kernel = Port(hold=drift_of(2.5)), FakeKernel()
    project, version = solid_head

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), dynamics=port))

    checks_json = jobs[0].folder / "checks.json"
    checks = json.loads(checks_json.read_bytes())["checks"] if checks_json.exists() else []
    assert [each for each in checks if each["check"] == "motion.hold" and each["status"] == "pass"] == []
    assert isinstance(done, Finding), done
    assert (done.code, done.path) == ("build.source_changed", f"source/{path}")
    assert (kernel.asked, port.asked) == ([], [])
    assert not checks_json.exists() and not (jobs[0].folder / "receipt.json").exists()


SAVED_PAYLOAD = 'mass = { value = 0.8, units = "kg" }'
LIGHT_PAYLOAD = 'mass = { value = 0.1, units = "kg" }'


def _drift_by_payload(stage: dict[str, Any]) -> HookOutcome:
    """2.5 deg under the saved 800 g head, past REQ-008's 1 deg, and 0.25 deg under a 100 g one."""
    (payload,) = stage["payloads"]
    return drift_of(2.5 if payload["mass_g"] == 800.0 else 0.25)(stage)


def test_a_payload_lightened_only_while_the_record_is_read_never_turns_the_saved_drift_into_a_pass(
    solid_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): the staged assembly's 0.8 kg head is lightened to 0.1 kg only while the
    build reads its record, and the saved bytes are back on either side of that read, so both checks of the staged
    assembly find the version's file. The build parses the assembly from the very bytes it checked against the
    version's manifest, so the case runs at 800 g and its 2.5 deg drift fails, as an untouched build's does."""
    real = build_job.load_project

    def lightened(source: Path) -> Any:
        staged = source / "assembly.toml"
        saved_bytes = staged.read_bytes()
        assert saved_bytes.decode().count(SAVED_PAYLOAD) == 1
        staged.write_text(saved_bytes.decode().replace(SAVED_PAYLOAD, LIGHT_PAYLOAD))
        try:
            return real(source)
        finally:
            staged.write_bytes(saved_bytes)

    control = _held(_build(*solid_head, Port(hold=_drift_by_payload)))
    monkeypatch.setattr(build_job, "load_project", lightened)
    port = Port(hold=_drift_by_payload)

    held = _held(_build(*solid_head, port))

    assert (control["status"], control["measured"]["value"]) == ("fail", 2.5)
    assert (held["status"], held["measured"]["value"]) == ("fail", 2.5)
    ((_, _, hold, _),) = [each for each in port.asked if each[3] == "dynamics/hold"]
    assert hold["payloads"] == [{"occurrence": "head", "mass_g": 800.0, "at": [430.0, 0.0, 50.0]}]


def test_a_payload_lightened_after_staging_stops_a_partial_build_before_any_part(
    solid_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review): a staged assembly that isn't the version's file is refused before any part
    is asked, a build of some parts too, which sends no assemble stage and so never reached the old check."""
    real = build_job.open_job
    jobs: list[Any] = []

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert not isinstance(job, Finding), job
        jobs.append(job)
        staged = job.source / "assembly.toml"
        staged.write_text(staged.read_text().replace(SAVED_PAYLOAD, LIGHT_PAYLOAD))
        return job

    monkeypatch.setattr(build_job, "open_job", opened)
    port, kernel = Port(hold=_drift_by_payload), FakeKernel()
    project, version = solid_head

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), ["LMP-0004"], dynamics=port))

    assert isinstance(done, Finding), done
    assert (done.code, done.path) == ("build.source_changed", "source/assembly.toml")
    assert (kernel.asked, port.asked) == ([], [])
    assert not (jobs[0].folder / "checks.json").exists() and not (jobs[0].folder / "receipt.json").exists()


def test_an_assembly_grown_past_its_read_bound_after_staging_stops_a_partial_build_before_any_part(
    solid_head: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1387 review, P2): a staged ``assembly.toml`` that can't be read, here grown past the
    TOML read bound just after staging, is refused before any part is asked, a build of some parts too, not left for
    the assemble stage such a build never sends."""
    real = build_job.open_job
    jobs: list[Any] = []

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert not isinstance(job, Finding), job
        jobs.append(job)
        with (job.source / "assembly.toml").open("a") as staged:
            staged.write("#" * (TOML_CAP_BYTES + 1) + "\n")
        return job

    monkeypatch.setattr(build_job, "open_job", opened)
    port, kernel = Port(hold=_drift_by_payload), FakeKernel()
    project, version = solid_head

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), ["LMP-0004"], dynamics=port))

    assert isinstance(done, Finding), done
    assert done.code != "build.source_changed", done
    assert (kernel.asked, port.asked) == ([], [])
    assert not (jobs[0].folder / "checks.json").exists() and not (jobs[0].folder / "receipt.json").exists()


def test_a_fail_of_a_part_that_declares_its_mass_stands_with_no_low_end_run(
    weighed_head: tuple[World, str],
) -> None:
    port = Port(hold=drift_of(2.5))

    held = _held(_build(*weighed_head, port))

    assert (held["status"], held.get("reason"), held["measured"]["value"]) == ("fail", None, 2.5)
    assert [hook for *_, hook in port.asked] == ["kernel/inspect", "dynamics/hold"]
    assert held["report"]["declared_mass"] == ["LMP-0004"]


@pytest.mark.parametrize(
    "value",
    ['{ lower = 40, upper = 45, units = "g" }', '{ value = 0, units = "g" }'],
    ids=["interval", "zero"],
)
def test_a_declared_mass_that_is_no_single_mass_above_0_sends_no_case(tmp_path: Path, value: str) -> None:
    """Fail closed: the run has no figure for the head, and its solid mass is not what the record declares."""
    port = Port()

    held = _held(_build(*_declaring(tmp_path, f'{{ value = {value}, source = "slicer estimate" }}'), port))

    assert port.asked == []
    assert (held["status"], held["reason"]) == ("unknown", "motion.not_run")
    assert "LMP-0004 declares a mass" in held["message"]


# --- each declared mass once per build (bead bhn-vxfcy) ---------------------------------------------------------

CASE = 'id = "head-reach"\n'
VERIFIED = 'verified_by = [{ check = "motion.hold", subject = "head-reach/j-003" }]'
CASES = 64
"""The most motion cases one assembly holds (``project/assembly``'s ``motion_case``, at most 64)."""
LONG_SOURCE = "slicer export of the PLA draft profile 17 at 0.2 mm layers, 3 walls and gyroid infill; " * 2
assert len(LONG_SOURCE) <= 256, "the contract bounds a declared mass source at 256 characters"


@pytest.fixture(scope="module")
def weighed_cases(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """The head declared at 42.5 g with a long source, and ``head-reach`` run as 64 cases, the most an assembly holds,
    each judged by REQ-008."""
    project = world(tmp_path_factory.mktemp("cases"), source=LAMP_MOTION)
    part = project.folder / "parts" / "LMP-0004" / "part.toml"
    text = part.read_text()
    declared = f'{{ value = {{ value = 42.5, units = "g" }}, source = "{LONG_SOURCE}" }}'
    part.write_text(text.replace(HEAD_MODEL, f"{HEAD_MODEL}mass = {declared}\n"))
    assembly = project.folder / "assembly.toml"
    text = assembly.read_text()
    case = text[text.index("[[motion_case]]") :]
    assert case.count(CASE) == 1
    more = "".join("\n" + case.replace(CASE, f'id = "reach-{n:02}"\n') for n in range(2, CASES + 1))
    assembly.write_text(text + more)
    requirements = project.folder / "requirements.toml"
    text = requirements.read_text()
    assert text.count(VERIFIED) == 1
    subjects = ", ".join(
        f'{{ check = "motion.hold", subject = "{name}/j-003" }}'
        for name in ["head-reach", *(f"reach-{n:02}" for n in range(2, CASES + 1))]
    )
    requirements.write_text(text.replace(VERIFIED, f"verified_by = [{subjects}]"))
    return project, saved(project.save("a weighed head at 64 reaches")).version


def test_checks_json_lists_a_declared_mass_once_however_many_cases_rest_on_it(
    weighed_cases: tuple[World, str],
) -> None:
    """Each of the 64 judged results names the head by part number, and checks.json holds its mass and its source
    once, so a large scene's cases can't push checks.json past the 64 MiB its evidence reader reads."""
    done = _build(*weighed_cases, Port())

    data = (done.job.folder / "checks.json").read_bytes()
    document = json.loads(data)
    assert violations(CHECKS, document) == []
    held = [each for each in document["checks"] if each["check"] == "motion.hold"]
    assert [(each["status"], each["report"]["declared_mass"]) for each in held] == [
        ("pass", ["LMP-0004"])
    ] * CASES
    assert document["declared_mass"] == [
        {
            "part": "LMP-0004",
            "declared": {"value": {"value": 42.5, "units": "g"}, "source": LONG_SOURCE},
            "mass_g": 42.5,
        }
    ]
    assert data.count(LONG_SOURCE.encode()) == 1


def heavy(stage: dict[str, Any]) -> HookOutcome:
    """49.0 g per part asked, at its own centre, with :data:`INERTIA` about it."""
    parts = every_mass(stage).result["output"]["values"]["parts"]  # type: ignore[index]
    return mass_reply([{**row, "mass_g": 49.0} for row in parts])


def test_the_declared_mass_the_table_records_is_the_mass_the_request_sent(tmp_path: Path) -> None:
    """PR #1367 review r1, P0: the kernel's 49.0 g scaled by 1.0 / 49.0 is 0.9999999999999999, so a body built as
    mass times ratio sent another float than the 1.0 g checks.json recorded as sent. The body's mass is the
    declared one itself, and the table's row and the request carry the very same number."""
    port = Port(mass=heavy)
    declared = '{ value = { value = 1.0, units = "g" }, source = "weighed" }'

    done = _build(*_declaring(tmp_path, declared), port)

    document = json.loads((done.job.folder / "checks.json").read_bytes())
    assert violations(CHECKS, document) == []
    ((row),) = document["declared_mass"]
    sent = _head(port.asked[1][2])
    assert [each["status"] for each in document["checks"] if each["check"] == "motion.hold"] == ["pass"]
    assert (row["part"], row["mass_g"], sent["mass_g"]) == ("LMP-0004", 1.0, 1.0)
    assert sent["inertia_g_mm2"] == pytest.approx([each / 49.0 for each in INERTIA])


def test_a_checks_json_past_the_bound_its_evidence_reader_reads_is_never_published_or_receipted(
    weighed_cases: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1367 review r1, P2: nothing but the byte count bounds a declared mass source, repeated across parts, and
    the 64 results that name it. A document one byte past the bound fails the build with
    ``build.checks_too_large``, with no ``checks.json`` and no receipt, and nothing of it is cut; at the bound, it
    is published."""
    size = len((_build(*weighed_cases, Port()).job.folder / "checks.json").read_bytes())
    monkeypatch.setattr(job_module, "RECEIPT_MAX_BYTES", size)
    project, version = weighed_cases

    fits = _build(project, version, Port())
    assert len((fits.job.folder / "checks.json").read_bytes()) == size
    assert (fits.job.folder / "receipt.json").exists()

    monkeypatch.setattr(job_module, "RECEIPT_MAX_BYTES", size - 1)
    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), dynamics=Port()))

    codes = [each.code for each in (done.errors if isinstance(done, BuildDone) else [done])]
    assert "build.checks_too_large" in codes
    folder = done.job.folder if isinstance(done, BuildDone) else None
    if folder is not None:
        assert not (folder / "checks.json").exists()
        assert not (folder / "receipt.json").exists()


def test_a_document_past_the_bound_is_refused_whole() -> None:
    bound = job_module.RECEIPT_MAX_BYTES
    assert job_module.checks_too_large("checks.json", bytes(bound)) is None
    refused = job_module.checks_too_large("checks.json", bytes(bound + 1))
    assert refused is not None
    assert (refused.code, refused.path) == ("build.checks_too_large", "checks.json")

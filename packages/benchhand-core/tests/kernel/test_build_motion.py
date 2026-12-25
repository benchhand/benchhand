# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job runs the assembly's motion cases (design-v8.8 M6.9b; O29 (c); bead bhn-bn3w.9.25).

A saved ``lamp-fdm-motion`` is built by the real ``build_version``, its parts and assembly by ``test_build_job``'s
in-process kernel. Its one case, ``head-reach``, holds the head tilt ``j-003`` level under REQ-004's 0.8 kg head. The
build's provider port is :class:`Port`: it records every request and answers the kernel's ``mass_props`` with each
part's mass and centre, and ``dynamics/hold`` with a reply a test gives. The real ``dynamics-mujoco`` runs the case in
``providers/dynamics-mujoco/host_tests/test_lamp_motion.py``."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, ProviderFailure
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel

FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures"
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


def every_mass(stage: dict[str, Any]) -> HookOutcome:
    """10 g per part asked, at its own centre (0, 0, pn's last digit)."""
    return mass_reply(
        [
            {"pn": pn, "volume_mm3": 1000.0, "mass_g": 10.0, "centre_mm": [0.0, 0.0, float(pn[-1])]}
            for pn in stage["parts"]
        ]
    )


def drift_of(value: float) -> Callable[[dict[str, Any]], HookOutcome | ProviderFailure]:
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
    motion: tuple[World, str],
) -> None:
    port = Port()

    held = _held(_build(*motion, port))

    (mass_name, mass_dir, mass, mass_hook), (hold_name, hold_dir, hold, hold_hook) = port.asked
    assert (mass_name, mass_hook, mass_dir.name) == ("kernel-build123d", "kernel/inspect", "mass")
    assert violations(MASS_INPUT, mass) == []
    assert mass["parts"] == sorted(LAMP_PARTS)
    assert {(each["pn"], each["gPerCm3"]) for each in mass["densities"]} == {
        ("LMP-0001", 1.27),
        ("LMP-0003", 2.70),
        ("LMP-0004", 1.27),
        ("LMP-0008", 8.50),
        ("LMP-0009", 8.50),
        ("LMP-0010", 8.50),
    }
    assert (hold_name, hold_hook, hold_dir.name) == ("dynamics-mujoco", "dynamics/hold", "1")
    assert violations(HOLD_INPUT, hold) == []
    assert {each["occurrence"] for each in hold["bodies"]} == OCCURRENCES
    head = next(each for each in hold["bodies"] if each["occurrence"] == "head")
    assert (head["mass_g"], head["centre_mm"]) == (10.0, [0.0, 0.0, 4.0])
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


def test_a_drift_past_req_008_s_limit_fails_measured(motion: tuple[World, str]) -> None:
    held = _held(_build(*motion, Port(hold=drift_of(2.5))))

    assert (held["status"], held["measured"]["value"]) == ("fail", 2.5)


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

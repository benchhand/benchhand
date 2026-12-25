# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider as the host starts it, ``python -m benchhand_dynamics_mujoco``, driven by the conformance kit, and
the single pendulum the tests run: a 10 mm cube on a horizontal arm, about a hinge along y, under gravity down z."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from lock import MANIFEST

FOLDER = Path(__file__).resolve().parents[1]
METHOD = "dynamics/hold"
IDENTITY = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]


def launch_command(manifest: dict[str, Any]) -> list[str]:
    """The manifest's own ``command``, with this interpreter, which has the provider installed, for ``python``."""
    command = list(manifest["command"])
    if command[0] == "python":
        command[0] = sys.executable
    return command


COMMAND = launch_command(load_manifest(MANIFEST))


@pytest.fixture
def kit(tmp_path: Path) -> Kit:
    scratch = tmp_path / "kit"
    scratch.mkdir()
    return Kit(
        command=COMMAND, scratch=scratch, env=provider_environment([]), manifest=load_manifest(MANIFEST)
    )


CUBE_MM = 10.0
"""The side of the cube each body of the pendulum is, unless a test gives it its own inertia."""


def cube(mass_g: float) -> list[float]:
    """A solid cube's inertia about its own centre, ``[xx, yy, zz, xy, xz, yz]`` in g mm^2: m a^2 / 6 on each axis."""
    moment = mass_g * CUBE_MM**2 / 6
    return [moment, moment, moment, 0.0, 0.0, 0.0]


def cube_kg_m2(mass_kg: float) -> float:
    """The same moment in kg m^2, for a closed form."""
    return mass_kg * (CUBE_MM / 1000) ** 2 / 6


def body(
    occurrence: str, mass_g: float, centre_mm: list[float], inertia_g_mm2: list[float] | None = None
) -> dict[str, Any]:
    """A ``DynamicsBody`` at the identity placement: a solid :func:`cube` unless ``inertia_g_mm2`` says otherwise."""
    return {
        "occurrence": occurrence,
        "placement": IDENTITY,
        "mass_g": mass_g,
        "centre_mm": centre_mm,
        "inertia_g_mm2": list(cube(mass_g) if inertia_g_mm2 is None else inertia_g_mm2),
    }


def pendulum(
    *,
    mass_g: float = 1000.0,
    arm_mm: float = 100.0,
    friction_nm: float = 0.5,
    duration_s: float = 0.05,
    start: float = 0.0,
    **joint: Any,
) -> dict[str, Any]:
    """A ``DynamicsHoldInput`` of one hinge, ``j-001`` along y at the origin, held with ``friction_nm``: the arm
    ``arm`` is a cube of ``mass_g`` centred ``arm_mm`` along x, so gravity's torque about the hinge is m g L and its
    inertia about the hinge m L^2 plus the cube's own, m a^2 / 6."""
    return {
        "case": "pendulum",
        "joints": [
            {
                "joint": "j-001",
                "type": "revolute",
                "parent": "base",
                "child": "arm",
                "axis": [0, 1, 0],
                "origin": [0, 0, 0],
                "nominal": 0,
                "range": [-90, 90],
                "start": start,
                "held": True,
                "friction_nm": friction_nm,
                **joint,
            }
        ],
        "gravity_m_s2": [0, 0, -9.81],
        "duration_s": duration_s,
        "payloads": [],
        "bodies": [body("base", 500.0, [0, 0, -10]), body("arm", mass_g, [arm_mm, 0, 0])],
    }


def call(kit: Kit, hold_input: dict[str, Any]) -> dict[str, Any]:
    """One ``dynamics/hold`` call on a fresh provider: its reply message, checked by the kit."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        params["input"] = hold_input
        return kit.checked_call(session, METHOD, params).message


def result_of(message: dict[str, Any]) -> dict[str, Any]:
    assert "error" not in message, message
    return message["result"]


def error_of(message: dict[str, Any]) -> tuple[str, str]:
    return message["error"]["data"]["code"], message["error"]["message"]

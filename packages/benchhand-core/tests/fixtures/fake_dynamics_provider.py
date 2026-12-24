# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stub ``dynamics`` provider of the core's motion tests (design-v8.8 M6.9a), standing in for the MuJoCo one
until M6.9b: ``python fake_dynamics_provider.py``. It serves ``dynamics/hold`` and runs no simulation: each
held joint of the case drifts 0.5 per second of ``duration_s``, in degrees for a revolute joint and mm for a prismatic
one, so a 1 s case gives 0.5 deg and a 4 s case 2 deg."""

from __future__ import annotations

from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

RATE = 0.5
"""The stub's drift per second of the case."""
provider = Provider(
    "dynamics-stub",
    "1.0.0",
    ProviderOptions(needs=Needs(freecad=False, chromium=False, network=False), max_in_flight=1),
)


@provider.hook("dynamics", "hold")
def hold(params: HookParamsBase, _ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    asked = params.input
    units = {"revolute": "deg", "prismatic": "mm"}
    drift = [
        {
            "joint": joint["joint"],
            "unit": units[joint["type"]],
            "value": RATE * asked["duration_s"],
        }
        for joint in asked["joints"]
        if joint["held"]
    ]
    output = {"case": asked["case"], "drift": drift}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


if __name__ == "__main__":
    provider.run()

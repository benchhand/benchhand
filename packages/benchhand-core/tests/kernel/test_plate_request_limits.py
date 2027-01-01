# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A plate's request holds a material id to 128 characters and a plate name, ``<machine id>-<n>``, to a machine id
of 64 (``KernelExportPlate``, ``KernelPlateName``), while the record and the config take an id of any length. The
plates stage refuses a request past either bound before it dispatches anything, as ``build.plates_unrun``."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from benchhand_core.kernel.plate_stage import PLATES_UNRUN, PlateInputs, Plates, _Stage
from benchhand_core.process.fdm.plates import Footprint, layout

PN = "LMP-0001"
SHA = "0" * 64
BED = (250.0, 250.0)


def _asked(machine: str, material: str) -> dict[str, Any] | str:
    """The request the stage makes for one part on the bed of ``machine``, printed in ``material``: the request, or
    the code of the finding that refuses it."""
    plates = layout(
        machine, [*BED, 250.0], [Footprint(PN, material, ((0.0, 0.0, 0.0), (10.0, 10.0, 10.0)), None)]
    )
    part = SimpleNamespace(hints=None)  # only its hints are read
    inputs = PlateInputs(
        machine=None,
        parts=cast("Any", {PN: part}),
        geometry=cast(
            "Any",
            {
                PN: SimpleNamespace(
                    step=Path("/p/a.step"),
                    step_sha256=SHA,
                    glb=Path("/p/a.glb"),
                    glb_sha256=SHA,
                    source="built",
                )
            },
        ),
        prints={PN: SHA},
    )
    stage = _Stage(Plates(kernel=cast("Any", None)), cast("Any", None), inputs)

    asked = stage._request(
        plates.plates, BED, {PN: {"path": "/p/print/a.3mf", "sha256": SHA}}, Path("/p/exports")
    )  # noqa: SLF001
    return asked if isinstance(asked, dict) else asked.code


@pytest.mark.parametrize(
    ("machine", "material", "outcome"),
    [
        ("m" * 64, "p" * 128, "asked"),
        ("m" * 65, "p" * 128, PLATES_UNRUN),
        ("m" * 64, "p" * 129, PLATES_UNRUN),
    ],
    ids=["64-and-128", "machine-65", "material-129"],
)
def test_a_plate_request_holds_a_machine_id_of_64_and_a_material_id_of_128_and_no_more(
    machine: str, material: str, outcome: str
) -> None:
    asked = _asked(machine, material)

    if outcome == "asked":
        assert isinstance(asked, dict)
        assert [(plate["name"], plate["material"]) for plate in asked["plates"]] == [
            (f"{machine}-1", material)
        ]
    else:
        assert asked == outcome

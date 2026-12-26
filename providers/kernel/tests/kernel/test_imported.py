# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel provider does with a part imported as STEP (design-v8.7 §2; protocol 2.24.0; bead bhn-jathi): a
``parts`` request whose ``modelFormat`` is ``step`` names the part's STEP file as its ``model``. The worker reads
that file's one top-level shape, from its verified copy when the request names its ``sources``, and then writes,
reads back, measures and depicts it as it does a built part, under the request's product name. It runs no hook, so
a ``manufacture`` is refused and its features document holds no feature. Driven over the protocol against the real
provider and the real kernel (``provider_driver.py``); `task kernel-test -- cadquery|build123d` runs it."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters, step
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

PN = "IMP-0001"
VENDOR_NAME = "Vendor bracket 12-34"
"""The product name the imported file carries, which the part's own STEP replaces with the request's."""


def _box_step(path: Path) -> bytes:
    """Write a 10 by 20 by 30 mm box as STEP to ``path``, as another CAD tool's export, and give its bytes."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: PLC0415 - the kernel's OCCT, imported in its suite

    path.parent.mkdir(parents=True, exist_ok=True)
    step.write_step(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), VENDOR_NAME, path)
    return path.read_bytes()


def _request(project: Path, out: Path, **fields: Any) -> dict[str, Any]:
    """The request of the imported part :data:`PN`, its STEP file below ``project`` among its sources, its outputs
    below ``out``, with ``fields`` set on it."""
    model = project / "parts" / PN / "part.step"
    data = _box_step(model)
    folder = out / "parts" / PN
    folder.mkdir(parents=True, exist_ok=True)
    request = {
        "pn": PN,
        "name": f"{PN} Bracket",
        "model": str(model),
        "modelFormat": "step",
        "kernel": SUITE,
        "outputs": {
            "step": str(folder / "part.step"),
            "glb": str(folder / "part.glb"),
            "record": str(folder / "build.json"),
            "features": str(folder / "features.json"),
        },
        "expectedSolids": 1,
        "sources": {
            "root": str(project),
            "files": {f"parts/{PN}/part.step": hashlib.sha256(data).hexdigest()},
        },
    }
    return request | fields


def _build(tmp_path: Path, **fields: Any) -> tuple[Path, Result]:
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    request = _request(project, out, **fields)
    with provider(project, scratch) as host:
        return out, host.build(out, [request], 1)


def test_an_imported_step_is_written_back_measured_and_depicted_as_a_built_part(tmp_path: Path) -> None:
    out, built = _build(tmp_path)

    ((row,),) = (built.parts,)
    assert (row["pn"], row["status"]) == (PN, "pass"), row
    folder = out / "parts" / PN
    record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    assert record["metrics"]["volume_mm3"] == pytest.approx(6000.0)
    assert record["metrics"]["solids"] == 1
    assert record["metrics"]["bounds_mm"] == {"min": [0.0, 0.0, 0.0], "max": [10.0, 20.0, 30.0]}
    assert (record["readback"]["valid"], record["readback"]["solids_match"]) == (True, True)
    read = step.read_step(folder / "part.step")
    assert (read.name, read.volume_mm3) == (f"{PN} Bracket", pytest.approx(6000.0))
    assert record["outputs"][0]["sha256"] == hashlib.sha256((folder / "part.step").read_bytes()).hexdigest()
    assert (folder / "part.glb").read_bytes().startswith(b"glTF")
    features = json.loads((folder / "features.json").read_text(encoding="utf-8"))
    assert features["parts"] == {PN: {"features": {}}}


def test_an_imported_step_with_a_manufactured_state_fails_with_kernel_manufacture_refused(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "out" / "parts" / PN
    outputs = {
        "step": str(folder / "part.step"),
        "glb": str(folder / "part.glb"),
        "record": str(folder / "build.json"),
        "manufactureStep": str(folder / "manufacture.step"),
    }

    _, built = _build(tmp_path, manufacture={"state": "flat", "tolerance": {"rel": 0.01}}, outputs=outputs)

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.manufacture_refused"), row
    assert [each.name for each in folder.iterdir()] == []


@pytest.mark.parametrize("digest", ["valid", "bad"])
def test_an_import_whose_step_output_is_its_own_file_is_refused_and_the_file_keeps_its_bytes(
    tmp_path: Path, digest: str
) -> None:
    """PR #1412 review r1, P0: with ``outputs.step`` set to the imported file, the AP242 writer wrote over it, and
    with a digest that didn't hold, the failed part's cleanup removed it. Both requests fail with
    ``kernel.destination_refused`` before anything is read or written, and the file keeps its bytes."""
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    request = _request(project, out)
    imported = Path(request["model"])
    kept = imported.read_bytes()
    request["outputs"] = request["outputs"] | {"step": str(imported)}
    if digest == "bad":
        request["sources"]["files"] = {f"parts/{PN}/part.step": "0" * 64}

    with provider(project, scratch) as host:
        built = host.build(out, [request], 1)

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.destination_refused"), row
    assert imported.read_bytes() == kept
    assert list((out / "parts" / PN).iterdir()) == []

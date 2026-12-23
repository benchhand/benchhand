# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The freeze runs spec 003's storage precondition before the gate's approval and requirements (spec 001, FR-024;
spec 003, FR-037): a manifest-listed binary of a made part that is missing from the sealed version always refuses the
freeze with `objects.absent` naming the file, whatever the manufacturing-output requirement or the approval reader
would say of it first. Each case freezes the lamp-arm record on its sealed v1, whose four made parts list their STEP,
GLB and build.json, and writes nothing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import seal

from .test_evidence_binding import FREEZE_REQUIRES, GATED_EDGES
from .test_record_reconcile import FREEZE_OUTPUTS, VERSION, publish
from .transition_support import _approval_request, _approve, _at, _edited_flow, _project, _stage_of, _state

KEPT_REQUIRES = f"        - {FREEZE_OUTPUTS}\n        - answer.approved\n"
STEP = "build/parts/LMP-0001.step"
ABSENT = f"{VERSION}/{STEP}"
SEALED = ".benchhand/sealed"


def _sealed(root: Path) -> dict[str, bytes]:
    """Every file of the sealed store, `.benchhand/sealed/`, which `_project` leaves out with the rest of
    `.benchhand/`: the seal and manifest of v1 under test included."""
    folder = root / SEALED
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _binaries_sealed(root: Path) -> None:
    """v1's manifest, as a seal that names each part's STEP a binary writes it."""
    folder = root / VERSION
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    seal(
        folder,
        **{key: value for key, value in published.items() if key != "files"},
        binaries=sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*.step")),
    )


def _storage(root: Path, choice: str | None) -> None:
    """The project's `storage.sealed_binaries`, as a person edits product.yaml; none leaves the default."""
    if choice is None:
        return
    path = root / "design/product.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["storage"] = {**data.get("storage", {}), "sealed_binaries": choice}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize(
    "choice", [pytest.param(None, id="default-storage"), pytest.param("git", id="git-storage")]
)
def test_a_missing_made_part_binary_is_refused_as_absent_before_the_gate_judges_it(
    lamp_arm: Path, flow_folder: Path, tmp_path: Path, choice: str | None
) -> None:
    """The freeze gate keeps the shipped manufacturing-output requirement, which a made part whose STEP is missing
    from the sealed version doesn't meet, so it would refuse the freeze without naming the file. The precondition
    runs first and names it, and no decision is written and the stage stays. With the file present the same freeze
    passes, so the requirement is the one that would have refused."""
    # Every gate behind the freeze is off its edge and the staged gates' requirement is dropped, so the made parts'
    # outputs and the approval are what the freeze gate asks.
    flow: LoadedFlow = _edited_flow(flow_folder, *GATED_EDGES, (FREEZE_REQUIRES, KEPT_REQUIRES))
    assert FREEZE_OUTPUTS in [r.expression for r in flow.requirements("design_freeze", "human")]
    _at(lamp_arm, "design_freeze")
    _storage(lamp_arm, choice)
    publish(lamp_arm)
    _binaries_sealed(lamp_arm)
    control = tmp_path / "control"
    shutil.copytree(lamp_arm, control)
    passed = _approve(_state(control, flow), version="v1", request=_approval_request())
    assert (passed.status, _stage_of(control)) == (EnvelopeStatus.ok, "release")
    (lamp_arm / ABSENT).unlink()
    before, sealed = _project(lamp_arm), _sealed(lamp_arm)
    assert f"{VERSION.removeprefix(f'{SEALED}/')}/manifest.json" in sealed

    result = _approve(_state(lamp_arm, flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.advanced) == (EnvelopeStatus.refused, None, False)
    assert result.stage is not None and result.stage.value == "design_freeze"
    assert result.reason is not None and result.reason.startswith("objects.absent: ")
    assert [(found.code, found.path) for found in result.findings] == [("objects.absent", ABSENT)]
    assert _project(lamp_arm) == before
    assert _sealed(lamp_arm) == sealed
    assert _stage_of(lamp_arm) == "design_freeze"
    assert not list((lamp_arm / "design/decisions").glob("DR-012-*"))

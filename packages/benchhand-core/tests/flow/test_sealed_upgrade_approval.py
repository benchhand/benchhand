# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An approval on a version the prototype sealed in the test project's legacy shapes (px53.3 G3, bead bhn-zvp10).

The test project's sealed versions v20 to v36 hold fits with `limits_mm`, which record version 3 has no field for, and
v10 an assembly.yaml that migrate's rules refuse. Sealed history isn't edited, so the read-time upgrade must cover
them. Each case builds v1 of the lamp-arm record under hw/versions/, as the prototype sealed it, and rewrites its
snapshot into one of those shapes at record_version 2, sealing it again as a build of that record would. The approval
then goes through `transition` with that version: the upgrade moves each fit's limits into its note, so the approval
binds when the record now holds that note, and a shape the upgrade can't cover is refused with each gap named."""

from __future__ import annotations

import json
from pathlib import Path

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.flow.definition import LoadedFlow
from record.evidence.conftest import build_legacy, seal

from .test_transition import _approval_request, _approve, _at, _decision, _project, _stage_of, _state
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

VERSION = "hw/versions/v1"
INTERFACES = "design/interfaces.yaml"
IF_001_NOTE = (
    'note: "pin journal 5 f7 in the SPIROL CL8000 bore 5.05/5.15 (vendor limits, not ISO 286): diametral '
    'clearance 0.060/0.172 (cad-fits STK-101, DR-004)"'
)
IF_001_LIMITS = "limits_mm: {hole: [5.05, 5.15], shaft: [4.97, 4.99], decision: DR-004}"
IF_002_FIT = "running_fit: {fit: 5 H8/f7, hole: {PN: LMP-0003, feature: elbow_bore}, shaft: {PN: LMP-0006, feature: journal}"
IF_002_LIMITS = "limits_mm: {hole: [5.0, 5.018], shaft: [4.978, 4.99], decision: DR-003}"
# The notes the hand edit of `migrate.fit_limits_mm` writes, which the sealed fits are read with.
IF_001_FOLDED = (
    'note: "pin journal 5 f7 in the SPIROL CL8000 bore 5.05/5.15 (vendor limits, not ISO 286): diametral '
    'clearance 0.060/0.172 (cad-fits STK-101, DR-004); limits_mm hole 5.05/5.15, shaft 4.97/4.99 (DR-004)"'
)
IF_002_FOLDED = 'note: "limits_mm hole 5.0/5.018, shaft 4.978/4.99 (DR-003)"'


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _reseal(root: Path) -> None:
    """Seal v1 again over its edited snapshot, with the fields its manifest had."""
    folder = root / VERSION
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del fields["files"]
    seal(folder, **fields)


def _built_as_prototype(root: Path) -> Path:
    """Build v1 under hw/versions/ at stage intent, and put its snapshot at record_version 2; its record folder."""
    _at(root, "intent")
    build_legacy(root)
    record = root / VERSION / "record"
    _replace(record / "product.yaml", "record_version: 3", "record_version: 2")
    return record


def _fits_with_limits_mm(root: Path) -> None:
    """v1 sealed with the limits of two fits in limits_mm, one fit with a note and one without, while the record
    now holds them in each fit's note as the hand edit wrote them."""
    design = root / INTERFACES
    _replace(design, IF_001_NOTE, IF_001_FOLDED)
    _replace(design, IF_002_FIT, f"{IF_002_FIT}, {IF_002_FOLDED}")
    sealed = _built_as_prototype(root) / "interfaces.yaml"
    _replace(sealed, IF_001_FOLDED, f"{IF_001_NOTE}, {IF_001_LIMITS}")
    _replace(sealed, f"{IF_002_FIT}, {IF_002_FOLDED}", f"{IF_002_FIT}, {IF_002_LIMITS}")
    _reseal(root)


def test_an_approval_binds_a_prototype_version_whose_fits_hold_limits_mm(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _fits_with_limits_mm(lamp_arm)
    sealed = (lamp_arm / VERSION / "record/interfaces.yaml").read_bytes()

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.findings) == (EnvelopeStatus.ok, "DR-011", ())
    front = _decision(lamp_arm, "DR-011")
    assert front.version == "v1"
    assert front.evidence_sha256 is not None and len(front.evidence_sha256) == 64
    assert _stage_of(lamp_arm) == "specify"
    assert (lamp_arm / VERSION / "record/interfaces.yaml").read_bytes() == sealed  # read, never written back


def test_an_approval_on_a_version_whose_limits_mm_differ_from_the_note_now_is_refused_naming_the_interface(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _fits_with_limits_mm(lamp_arm)
    _replace(lamp_arm / INTERFACES, "limits_mm hole 5.05/5.15,", "limits_mm hole 5.05/5.16,")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.pointer, f.subject) for f in result.findings] == [
        ("approval.evidence_unavailable", "/version", None),
        ("approval.evidence_unavailable", "/version", "interface:IF-001"),
    ]
    assert _project(lamp_arm) == before


def test_an_approval_on_a_version_whose_assembly_does_not_upgrade_is_refused_naming_the_gap(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """The v10 case: an assembly.yaml that migrate's rules refuse. A step's retained_by written as one step id is
    such a shape (`migrate.retained_by_scalar`)."""
    record = _built_as_prototype(lamp_arm)
    _replace(
        record / "assembly.yaml",
        "  - id: heat_set_base_bushing\n",
        "  - id: heat_set_base_bushing\n    retained_by: press_base_pin\n",
    )
    _reseal(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer, f.subject) for f in result.findings] == [
        ("approval.evidence_unavailable", "design/decisions", "/version", None),
        (
            "migrate.retained_by_scalar",
            "hw/versions/v1/record/assembly.yaml",
            "/operations/0/retained_by",
            "heat_set_base_bushing",
        ),
    ]
    assert result.findings[0].message == (
        "an approval needs the evidence digest of a built version, and the record snapshot of the version the call "
        "names doesn't upgrade to the current record version, so it forms none; the findings after this one name "
        "each upgrade gap"
    )
    assert (
        result.findings[1].action
        == "Write retained_by as a list: retained_by: [press_base_pin]. Then migrate again."
    )
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The frozen marker, read through spec 003's sealed-version reader (spec 001, FR-065; 003 FR-016;
`activation.frozen_sealed`). A freeze stands only on a version published under `.benchhand/sealed/versions/` whose
manifest has the sha256 the marker names: a build only staged, a version only under the prototype's hw/ (the
owner's cut of 2026-12-16 deletes it with no migration) and a collided label are no freeze. Each case is on the
reference lamp-arm record."""

from __future__ import annotations

import json
from pathlib import Path

from benchhand_core.flow.activation import frozen_sealed, gate_activation
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.transition import _loaded_context
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import build, build_legacy, stage_results
from record.test_record_commitments import set_flow, write_freeze_decision

from .transition_support import _record, _state
from .transition_support import flow as flow  # noqa: F401 - the fixture

DECISION = "DR-031"
OTHER = "ab" * 32


def _frozen(root: Path, manifest_sha256: str) -> bool:
    """Whether the freeze of v1 with `manifest_sha256`, which an approved design_freeze decision records, stands."""
    write_freeze_decision(root, DECISION)
    set_flow(root, frozen={"version": "v1", "manifest_sha256": manifest_sha256, "decision": DECISION})
    read = read_evaluation_record(root)
    assert read.record is not None, read.findings
    return frozen_sealed(root, read.record)


def _collide(root: Path, label: str) -> None:
    """A second seal of `label`: a claim file naming another manifest than its folder's."""
    claim = {"version": label, "manifest_sha256": "c" * 64, "build_digest": "d" * 64}
    path = root / f".benchhand/sealed/versions/{label}.{'c' * 12}.claim.json"
    path.write_text(json.dumps(claim), encoding="utf-8")


def test_a_freeze_on_a_version_published_under_benchhand_sealed_reads_frozen(lamp_arm: Path) -> None:
    assert _frozen(lamp_arm, build(lamp_arm)) is True


def test_a_freeze_naming_another_manifest_sha256_than_the_sealed_versions_is_not_frozen(
    lamp_arm: Path,
) -> None:
    build(lamp_arm)

    assert _frozen(lamp_arm, OTHER) is False


def test_a_freeze_on_a_build_only_staged_is_not_frozen(lamp_arm: Path) -> None:
    stage_results(lamp_arm, {})

    assert not (lamp_arm / ".benchhand/sealed/versions/v1").exists()
    assert _frozen(lamp_arm, OTHER) is False


def test_a_freeze_on_a_version_only_under_hw_is_not_frozen(lamp_arm: Path) -> None:
    assert _frozen(lamp_arm, build_legacy(lamp_arm)) is False


def test_a_freeze_on_a_collided_label_is_not_frozen(lamp_arm: Path) -> None:
    sha = build(lamp_arm)
    _collide(lamp_arm, "v1")

    assert _frozen(lamp_arm, sha) is False


def test_the_release_gate_reads_the_freeze_as_the_sealed_reader_gives_it(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The transition's own context: the release gate's `record.frozen` is the sealed reader's, so a version only
    under hw/ freezes nothing even with the record-migration flag on."""
    sealed = build(lamp_arm)
    assert _frozen(lamp_arm, sealed) is True
    state = _state(lamp_arm, flow)  # the record-migration flag on
    context = _loaded_context(state, None)
    assert context is not None
    assert gate_activation(context, "release").record.frozen.present is True

    set_flow(
        lamp_arm,
        frozen={"version": "v2", "manifest_sha256": build_legacy(lamp_arm, "v2"), "decision": DECISION},
    )
    assert _record(lamp_arm).product.flow.frozen is not None
    context = _loaded_context(_state(lamp_arm, flow), None)
    assert context is not None
    assert gate_activation(context, "release").record.frozen.present is False

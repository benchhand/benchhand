# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sealed bundles and outputs of a version, as the gate facts read them (spec 001, FR-017, FR-072; spec 003,
FR-016; `sealed_bundles`, `activation.sealed_version`). Each check bundle's manifest is read and validated, and the
bundle is credited to the check that produced it (`expected.credited_check`), never to the one its folder names
alone: the manifest's recorded check decides, and a bundle whose check can't be told leaves the fast checks
incomplete. The failed checks and the outputs are derived from the bundles and spec 003's reader. Each case is on
the reference lamp-arm record, read through `read_sealed_version` as the transition reads it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.flow.activation_schema import OutputFacts
from benchhand_core.flow.activation import FAILED_NOT_DERIVED, read_sealed_version
from record.evidence.conftest import build, seal, seal_check, sha256

from .test_transition import _packet, _record

INCOMPLETE = [{"id": "fast_checks.incomplete", "status": "fail", "current": False}]
TST = "TST producer 1.0"
ANALYSIS = "cad-analysis 2.1"


def _check_bundle(root: Path, name: str, result: str, producer: str = TST, **manifest: Any) -> None:
    """v1, which carries the check bundle `name`, and that bundle with a packet of `result` by `producer`, its
    manifest bound to v1's and recording `manifest`'s fields, such as the check the run ran as."""
    sha = build(root, carried=(name,))
    data = _packet(_record(root), result) | {"producer": producer}
    bundle = root / ".benchhand/sealed/checks/v1" / name
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha, **manifest)


def _fast_checks(root: Path) -> list[dict[str, Any]]:
    """The fast checks of v1, every bundle of which the evidence reader read: none is stale, so only its
    attribution can leave them incomplete."""
    sealed = read_sealed_version(root, _record(root), "v1")
    assert sealed is not None
    assert (sealed.stale, len(sealed.packets)) == (frozenset(), 1)
    return [check.model_dump(mode="json") for check in sealed.version.fast_checks]


def _failed(root: Path) -> list[str]:
    sealed = read_sealed_version(root, _record(root), "v1")
    assert sealed is not None
    return [str(check) for check in sealed.version.failed]


def test_a_bundle_is_the_fast_check_whose_identity_it_has(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "validate", "pass")

    assert _fast_checks(lamp_arm) == [{"id": "validate", "status": "pass", "current": True}]


def test_an_analysis_bundle_is_the_check_its_manifest_records(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "fea.all_cases", "pass", ANALYSIS, check="fea.all_cases")

    assert _fast_checks(lamp_arm) == [{"id": "fea.all_cases", "status": "pass", "current": True}]


@pytest.mark.parametrize(
    "manifest",
    [pytest.param({}, id="no-check-recorded"), pytest.param({"check": "fea.all_cases"}, id="check-recorded")],
)
def test_a_bundle_in_a_check_ids_folder_that_another_producer_made_is_not_credited(
    lamp_arm: Path, manifest: dict[str, Any]
) -> None:
    """A bundle under fea.all_cases/ that the analysis producer didn't make lacks the check's pinned identity, so
    its folder alone credits it with nothing, whatever the manifest records (FR-072)."""
    _check_bundle(lamp_arm, "fea.all_cases", "pass", TST, **manifest)

    assert _fast_checks(lamp_arm) == INCOMPLETE


def test_a_bundle_that_matches_several_checks_and_records_none_leaves_the_fast_checks_incomplete(
    lamp_arm: Path,
) -> None:
    """The analysis producer's bundle has the identity of both fea.all_cases and fea.stale_cases, and its manifest
    records neither: its check, and so its failure, can be told for none."""
    _check_bundle(lamp_arm, "fea.all_cases", "fail", ANALYSIS)

    assert _fast_checks(lamp_arm) == INCOMPLETE
    assert _failed(lamp_arm) == [FAILED_NOT_DERIVED]


def test_a_bundle_of_no_pinned_check_leaves_the_fast_checks_incomplete(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "LMP-0001", "pass")

    assert _fast_checks(lamp_arm) == INCOMPLETE


@pytest.mark.parametrize(
    ("manifest", "failed"),
    [
        pytest.param({}, ["validate"], id="expected-by-default"),
        pytest.param({"expected_when_run": True}, ["validate"], id="expected-when-run"),
        pytest.param({"expected_when_run": False}, [], id="a-diagnostic"),
    ],
)
def test_a_failed_bundle_fails_the_check_that_produced_it_unless_it_was_a_diagnostic(
    lamp_arm: Path, manifest: dict[str, Any], failed: list[str]
) -> None:
    _check_bundle(lamp_arm, "validate", "fail", **manifest)

    assert _failed(lamp_arm) == failed


def test_a_passing_bundle_fails_no_check(lamp_arm: Path) -> None:
    _check_bundle(lamp_arm, "validate", "pass")

    assert _failed(lamp_arm) == []


def test_the_outputs_are_each_parts_sealed_outputs(lamp_arm: Path) -> None:
    """v1 lists one built output of LMP-0001 in its manifest; spec 003's reader verifies it against the manifest."""
    build(lamp_arm)
    folder = lamp_arm / ".benchhand/sealed/versions/v1"
    (folder / "build").mkdir()
    (folder / "build/LMP-0001.step").write_text("ISO-10303-21;\n", encoding="utf-8")
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    published["parts"]["LMP-0001"]["outputs"] = ["LMP-0001.step"]
    seal(folder, **{key: value for key, value in published.items() if key != "files"})

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert sealed.version.outputs == [
        OutputFacts(
            part="LMP-0001",
            path="build/LMP-0001.step",
            sha256=sha256(folder / "build/LMP-0001.step"),
            sealed=True,
        )
    ]


def test_a_version_with_no_output_lists_none(lamp_arm: Path) -> None:
    build(lamp_arm)

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert (sealed.version.outputs, sealed.version.fast_checks) == ([], [])

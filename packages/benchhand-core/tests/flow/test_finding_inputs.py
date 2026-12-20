# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs digest of a finding (spec 001, FR-070). A finding on a part or on an operation the sealed record
holds is checked against the phase replay's `Replay.fingerprint` (`tools/replay/phase_replay/replay.py`), the
oracle. The replay reads the prototype's version folder, so each such case writes one, and reads the same inputs
through `Seal` for the builder; the prototype names a finding's part `part` where the record names it `PN`. A
finding on the whole design leaves the replay on purpose: nothing sealed states which record files its run read, so
it hashes its run's explicitly recorded inputs only, never the seal nor the record (lead ruling 5 on review fix6 of
PR #782)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.flow.finding_inputs import Assembly, Seal, finding_inputs_sha256
from phase_replay.profile import load_profile
from phase_replay.record import Finding as ReplayFinding
from phase_replay.record import sha256_file
from phase_replay.replay import Replay

from .test_routing import _bundle

_PART, _OTHER = "LMP-0001", "LMP-0002"
_SHA, _OTHER_SHA = "a" * 64, "b" * 64
_GEOMETRY, _OTHER_GEOMETRY = "c" * 64, "d" * 64
_OPERATION = {"id": "fit-arm", "kind": "press_fit", "part": "@arm", "into": _OTHER}
_RESOLVED = {"@arm": _PART, _OTHER: _OTHER}
_DEPENDENCIES = {"geometry": _GEOMETRY, "assembly_yaml": "e" * 64}
_INSTALL = {"id": "arm_install", "kind": "place", "part": "arm_sub", "into": _OTHER}


def _folder(root: Path) -> str:
    """A prototype version folder v1 under `root` that seals the parts and the operation of the cases, and the
    version manifest's sha256."""
    folder = root / "versions" / "v1"
    (folder / "record").mkdir(parents=True)
    parts = {_PART: {"source_sha256": _SHA}, _OTHER: {"source_sha256": _OTHER_SHA}}
    (folder / "manifest.json").write_text(json.dumps({"parts": parts}), encoding="utf-8")
    (folder / "record" / "product.yaml").write_text(yaml.safe_dump({"flow": {"stage": "parts"}}))
    assembly = {
        "operations": [_OPERATION],
        "occurrences": [{"id": "arm", "PN": _PART}],
    }
    (folder / "record" / "assembly.yaml").write_text(yaml.safe_dump(assembly))
    return sha256_file(folder / "manifest.json")


def _seal(*, readable: bool = True) -> Seal:
    assembly = Assembly({"fit-arm": _OPERATION}, _RESOLVED.get)
    return Seal(
        {_PART: _SHA, _OTHER: _OTHER_SHA} if readable else None, lambda: assembly if readable else None
    )


def _assembly(operations: Mapping[str, Mapping[str, Any]], resolved: Mapping[str, str]) -> Seal:
    """A seal of the cases' parts whose sealed record holds `operations` and resolves the names of `resolved`."""
    found = Assembly(operations, resolved.get)
    return Seal({_PART: _SHA, _OTHER: _OTHER_SHA}, lambda: found)


def _oracle(tmp_path: Path, subject: dict[str, str], dependencies: Mapping[str, str]) -> tuple[str, Seal]:
    """The replay's fingerprint of a finding on `subject` and the seal to derive the same digest from."""
    _folder(tmp_path)
    replay = Replay(tmp_path, load_profile())
    bundle = _bundle("route", "unused")
    bundle = replace(bundle, dependencies=dict(dependencies))
    finding = ReplayFinding("route.consistency", subject, "", "fail")
    return replay.fingerprint("v1", finding, bundle), _seal()


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        pytest.param({"PN": _PART}, {"part": _PART}, id="a-part"),
        pytest.param({"assembly_operation": "fit-arm"}, {"assembly_operation": "fit-arm"}, id="an-operation"),
    ],
)
def test_the_digest_is_the_replays_fingerprint(
    tmp_path: Path, ours: dict[str, Any], theirs: dict[str, str]
) -> None:
    expected, seal = _oracle(tmp_path, theirs, _DEPENDENCIES)

    assert finding_inputs_sha256(seal, _DEPENDENCIES, ours) == expected


_WHOLE = [
    pytest.param({"product": True}, id="the-product"),
    pytest.param({"interface": "IF-001"}, id="an-interface"),
]


@pytest.mark.parametrize("subject", _WHOLE)
def test_a_finding_on_the_whole_design_reads_only_its_runs_explicit_inputs(subject: dict[str, Any]) -> None:
    # The staged build's inputs are every record file, workflow state among them, so nothing sealed says what the
    # run read: the digest is the run's own dependencies and its manifest's inputs, never the seal or the record.
    before = finding_inputs_sha256(_seal(), _DEPENDENCIES, subject)
    resealed = {**_DEPENDENCIES, "version_manifest": "9" * 64, "assembly_yaml": "0" * 64}
    own = {**_DEPENDENCIES, "geometry": _OTHER_GEOMETRY}
    expected = {"run": {"geometry": _GEOMETRY}}

    assert before == hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    assert finding_inputs_sha256(_seal(), resealed, subject) == before
    assert finding_inputs_sha256(_seal(), own, subject) != before


@pytest.mark.parametrize("subject", _WHOLE)
def test_a_finding_on_the_whole_design_whose_run_records_no_input_has_no_digest(
    subject: dict[str, Any],
) -> None:
    whole = {"version_manifest": "9" * 64, "assembly_yaml": "e" * 64}
    recorded = {"design/manufacturing/selection.yaml": "1" * 64}

    assert finding_inputs_sha256(_seal(), whole, subject) is None
    assert finding_inputs_sha256(_seal(), {}, subject, {}) is None
    assert finding_inputs_sha256(_seal(), whole, subject, recorded) is not None


def test_a_change_of_the_inputs_the_bundle_manifest_records_changes_the_digest() -> None:
    seal = _seal()
    recorded = {"design/manufacturing/selection.yaml": "1" * 64}
    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART}, recorded)
    changed = {"design/manufacturing/selection.yaml": "2" * 64}

    assert before == "38f02cd9eae9bc7f89d68102951089a95d58c7423d682b567034005073c30f95"
    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART}, changed) != before
    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART}, recorded) == before


def test_the_digest_of_a_part_is_this_literal_value(tmp_path: Path) -> None:
    expected, seal = _oracle(tmp_path, {"part": _PART}, _DEPENDENCIES)

    assert expected == "e6db8690828cee259068f9499af9df1952a7034be240a016bde638f9ed650bad"
    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART}) == expected


def test_a_change_of_the_subjects_part_changes_the_digest_and_another_part_does_not() -> None:
    before = finding_inputs_sha256(_seal(), _DEPENDENCIES, {"PN": _PART})
    moved = Seal({_PART: _OTHER_SHA, _OTHER: _OTHER_SHA}, _seal().assembly)
    elsewhere = Seal({_PART: _SHA, _OTHER: "9" * 64}, _seal().assembly)

    assert finding_inputs_sha256(moved, _DEPENDENCIES, {"PN": _PART}) != before
    assert finding_inputs_sha256(elsewhere, _DEPENDENCIES, {"PN": _PART}) == before


def test_a_change_of_the_runs_own_inputs_changes_the_digest_and_a_whole_record_one_does_not() -> None:
    seal = _seal()
    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART})

    own = {**_DEPENDENCIES, "geometry": _OTHER_GEOMETRY}
    whole = {**_DEPENDENCIES, "assembly_yaml": "0" * 64}

    assert finding_inputs_sha256(seal, own, {"PN": _PART}) != before
    assert finding_inputs_sha256(seal, whole, {"PN": _PART}) == before


@pytest.mark.parametrize(
    ("seal", "subject"),
    [
        pytest.param(_seal(readable=False), {"PN": _PART}, id="parts-unread"),
        pytest.param(_seal(), {"PN": "LMP-0009"}, id="part-not-sealed"),
        pytest.param(
            Seal({_PART: None}, _seal().assembly),
            {"PN": _PART},
            id="part-without-source-sha",
        ),
        pytest.param(_seal(readable=False), {"assembly_operation": "fit-arm"}, id="record-unread"),
        pytest.param(
            Seal({_PART: _SHA, _OTHER: None}, _seal().assembly),
            {"assembly_operation": "fit-arm"},
            id="operation-part-without-source-sha",
        ),
        pytest.param(
            _assembly({"fit-arm": _OPERATION}, {}),
            {"assembly_operation": "fit-arm"},
            id="operation-occurrence-not-placed",
        ),
        pytest.param(
            _assembly({"fit-arm": _OPERATION}, {"@arm": _PART}),
            {"assembly_operation": "fit-arm"},
            id="operation-receiver-not-resolved",
        ),
        pytest.param(
            _assembly({"fit-arm": {**_OPERATION, "closes": ["@missing"]}}, _RESOLVED),
            {"assembly_operation": "fit-arm"},
            id="operation-closed-part-not-resolved",
        ),
        pytest.param(
            _assembly({"arm_install": _INSTALL}, _RESOLVED),
            {"PN": _PART, "assembly_operation": "arm_install"},
            id="part-with-an-unresolved-operation",
        ),
        pytest.param(
            _assembly({"place-arm": {"id": "place-arm", "kind": "place", "part": "@arm"}}, _RESOLVED),
            {"PN": _OTHER, "assembly_operation": "place-arm"},
            id="part-the-operation-lacks",
        ),
        pytest.param(
            _seal(), {"PN": _PART, "assembly_operation": "gone"}, id="part-with-a-missing-operation"
        ),
        # Review fix8 of PR #782, rule 2: an operation the sealed list lacks is unknown, never the whole design.
        pytest.param(_seal(), {"assembly_operation": "gone"}, id="a-missing-operation"),
    ],
)
def test_a_digest_that_cannot_be_derived_is_none(seal: Seal, subject: dict[str, Any]) -> None:
    assert finding_inputs_sha256(seal, _DEPENDENCIES, subject) is None


def test_an_operation_that_names_one_part_reads_that_part() -> None:
    place = {"id": "place-arm", "kind": "place", "part": "@arm"}
    seal = _assembly({"place-arm": place}, _RESOLVED)
    moved = Seal({_PART: _OTHER_SHA, _OTHER: _OTHER_SHA}, seal.assembly)

    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "place-arm"})

    assert before == "9bd262217843e3b163989479c31c4565a6f3b94559e29f5b54696ca9fe53f1d2"
    assert finding_inputs_sha256(moved, _DEPENDENCIES, {"assembly_operation": "place-arm"}) != before


def test_a_part_and_an_operation_that_names_it_read_the_operation() -> None:
    seal = _seal()
    operation = finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "fit-arm"})

    assert (
        finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART, "assembly_operation": "fit-arm"})
        == operation
    )


def test_a_part_an_operation_closes_is_one_of_its_inputs() -> None:
    closing = {**_OPERATION, "closes": ["LMP-0003"]}
    seal = Seal(
        {_PART: _SHA, _OTHER: _OTHER_SHA, "LMP-0003": "8" * 64},
        _assembly({"fit-arm": closing}, {**_RESOLVED, "LMP-0003": "LMP-0003"}).assembly,
    )
    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "fit-arm"})
    moved = Seal({_PART: _SHA, _OTHER: _OTHER_SHA, "LMP-0003": "9" * 64}, seal.assembly)

    assert before is not None
    assert finding_inputs_sha256(moved, _DEPENDENCIES, {"assembly_operation": "fit-arm"}) != before


def test_an_operation_that_installs_a_sub_build_has_no_digest() -> None:
    # `part: arm_sub` names a sub-build, which no occurrence resolves: nothing sealed states which members' sources
    # the install read, so its count is absent rather than counted (review fix6, rule 5).
    seal = _assembly({"arm_install": _INSTALL}, _RESOLVED)

    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "arm_install"}) is None

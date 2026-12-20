# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs digest of a finding (spec 001, FR-070). A finding on a part or on an operation the sealed record
holds is checked against the phase replay's `Replay.fingerprint` (`tools/replay/phase_replay/replay.py`), the
oracle. The replay reads the prototype's version folder, so each such case writes one, and reads the same inputs
through `Seal` for the builder; the prototype names a finding's part `part` where the record names it `PN`. A
finding on the whole design leaves the replay on purpose: it hashes the sealed design, never the seal's identity,
so an unchanged rerun on another seal is no attempt (lead ruling 1 on review fix1 of PR #782)."""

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
_OCCURRENCES = {"arm": _PART}
_DEPENDENCIES = {"geometry": _GEOMETRY, "assembly_yaml": "e" * 64}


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


def _seal(design: str | None, *, readable: bool = True) -> Seal:
    assembly = Assembly({"fit-arm": _OPERATION}, _OCCURRENCES)
    return Seal(
        lambda: design,
        {_PART: _SHA, _OTHER: _OTHER_SHA} if readable else None,
        lambda: assembly if readable else None,
    )


def _assembly(operations: Mapping[str, Mapping[str, Any]], occurrences: Mapping[str, str]) -> Seal:
    """A seal of the cases' parts whose sealed record holds `operations` and places `occurrences`."""
    found = Assembly(operations, occurrences)
    return Seal(lambda: "f" * 64, {_PART: _SHA, _OTHER: _OTHER_SHA}, lambda: found)


def _oracle(tmp_path: Path, subject: dict[str, str], dependencies: Mapping[str, str]) -> tuple[str, Seal]:
    """The replay's fingerprint of a finding on `subject` and the seal to derive the same digest from."""
    manifest = _folder(tmp_path)
    replay = Replay(tmp_path, load_profile())
    bundle = _bundle("route", "unused")
    bundle = replace(bundle, dependencies=dict(dependencies))
    finding = ReplayFinding("route.consistency", subject, "", "fail")
    return replay.fingerprint("v1", finding, bundle), _seal(manifest)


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
    pytest.param({"assembly_operation": "gone"}, id="a-missing-operation"),
]


@pytest.mark.parametrize("subject", _WHOLE)
def test_a_finding_on_the_whole_design_reads_the_sealed_design_and_not_the_seal(
    subject: dict[str, Any],
) -> None:
    # The replay hashes the version manifest's bytes, which hold the version label, so each seal was a change.
    before = finding_inputs_sha256(_seal("f" * 64), _DEPENDENCIES, subject)
    resealed = {**_DEPENDENCIES, "version_manifest": "9" * 64}

    assert before == "c9f336fcc99f956f15ae49e4f6e55012611126a322bb92af5eb7349cd734d23c"
    assert finding_inputs_sha256(_seal("f" * 64), resealed, subject) == before
    assert finding_inputs_sha256(_seal("1" * 64), _DEPENDENCIES, subject) != before


def test_a_change_of_the_inputs_the_bundle_manifest_records_changes_the_digest() -> None:
    seal = _seal("f" * 64)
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
    before = finding_inputs_sha256(_seal("f" * 64), _DEPENDENCIES, {"PN": _PART})
    moved = Seal(lambda: "1" * 64, {_PART: _OTHER_SHA, _OTHER: _OTHER_SHA}, _seal("f" * 64).assembly)
    elsewhere = Seal(lambda: "1" * 64, {_PART: _SHA, _OTHER: "9" * 64}, _seal("f" * 64).assembly)

    assert finding_inputs_sha256(moved, _DEPENDENCIES, {"PN": _PART}) != before
    assert finding_inputs_sha256(elsewhere, _DEPENDENCIES, {"PN": _PART}) == before


def test_a_change_of_the_runs_own_inputs_changes_the_digest_and_a_whole_record_one_does_not() -> None:
    seal = _seal("f" * 64)
    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART})

    own = {**_DEPENDENCIES, "geometry": _OTHER_GEOMETRY}
    whole = {**_DEPENDENCIES, "assembly_yaml": "0" * 64}

    assert finding_inputs_sha256(seal, own, {"PN": _PART}) != before
    assert finding_inputs_sha256(seal, whole, {"PN": _PART}) == before


@pytest.mark.parametrize(
    ("seal", "subject"),
    [
        pytest.param(_seal("f" * 64, readable=False), {"PN": _PART}, id="parts-unread"),
        pytest.param(_seal("f" * 64), {"PN": "LMP-0009"}, id="part-not-sealed"),
        pytest.param(
            Seal(lambda: "f" * 64, {_PART: None}, _seal("f" * 64).assembly),
            {"PN": _PART},
            id="part-without-source-sha",
        ),
        pytest.param(_seal("f" * 64, readable=False), {"assembly_operation": "fit-arm"}, id="record-unread"),
        pytest.param(
            Seal(lambda: "f" * 64, {_PART: _SHA, _OTHER: None}, _seal("f" * 64).assembly),
            {"assembly_operation": "fit-arm"},
            id="operation-part-without-source-sha",
        ),
        pytest.param(
            _assembly({"fit-arm": _OPERATION}, {}),
            {"assembly_operation": "fit-arm"},
            id="operation-occurrence-not-placed",
        ),
        pytest.param(_seal(None), {"product": True}, id="no-manifest"),
    ],
)
def test_a_digest_that_cannot_be_derived_is_none(seal: Seal, subject: dict[str, Any]) -> None:
    assert finding_inputs_sha256(seal, _DEPENDENCIES, subject) is None


def test_an_operation_that_names_one_part_reads_that_part() -> None:
    place = {"id": "place-arm", "kind": "place", "part": "@arm"}
    seal = _assembly({"place-arm": place}, _OCCURRENCES)
    moved = Seal(lambda: "f" * 64, {_PART: _OTHER_SHA, _OTHER: _OTHER_SHA}, seal.assembly)

    before = finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "place-arm"})

    assert before == "9bd262217843e3b163989479c31c4565a6f3b94559e29f5b54696ca9fe53f1d2"
    assert finding_inputs_sha256(moved, _DEPENDENCIES, {"assembly_operation": "place-arm"}) != before


_INSTALL = {"id": "arm_install", "kind": "place", "part": "arm_sub", "into": _OTHER}
_PLACED = {"geometry": "5" * 64}
"""The access fingerprints of the install step, as the assembly checker places the unit's members."""


def _unit(
    members: tuple[str | None, ...],
    parts: Mapping[str, str | None],
    access: Mapping[str, str] | None = _PLACED,
) -> Seal:
    """A seal of `parts` whose sealed record installs the sub-build arm_sub, of `members`, into the other part, and
    whose assembly checker gives the step `access`."""
    found = Assembly({"arm_install": _INSTALL}, {}, {"arm_sub": members}, lambda _operation: access)
    return Seal(lambda: "f" * 64, parts, lambda: found)


def test_an_operation_that_installs_a_sub_build_reads_the_sub_builds_members() -> None:
    # The contract's `part: arm_sub` names a sub-build, not a PN: its members' source sha256 and the step's access
    # fingerprints are the inputs (review fix2 P1, fix3 P2), so an unchanged rerun keeps its digest and a changed
    # member changes it.
    subject = {"assembly_operation": "arm_install"}
    parts = {_PART: _SHA, _OTHER: _OTHER_SHA}
    before = finding_inputs_sha256(_unit((_PART,), parts), _DEPENDENCIES, subject)
    changed = finding_inputs_sha256(_unit((_PART,), {**parts, _PART: "9" * 64}), _DEPENDENCIES, subject)

    members = {"operation": _INSTALL, "parts": {_PART: _SHA, _OTHER: _OTHER_SHA}, "access": _PLACED}
    expected = {"subject": members, "run": {"geometry": _GEOMETRY}}

    assert before == hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    assert finding_inputs_sha256(_unit((_PART,), parts), _DEPENDENCIES, subject) == before
    assert changed is not None
    assert changed != before


def test_a_moved_member_of_an_installed_sub_build_changes_the_digest() -> None:
    # fix3 P2: a member's placement changes the step's access fingerprints and no member's source sha256.
    subject = {"assembly_operation": "arm_install"}
    parts = {_PART: _SHA, _OTHER: _OTHER_SHA}
    before = finding_inputs_sha256(_unit((_PART,), parts), _DEPENDENCIES, subject)
    moved = finding_inputs_sha256(_unit((_PART,), parts, {"geometry": "6" * 64}), _DEPENDENCIES, subject)

    assert moved is not None
    assert moved != before


@pytest.mark.parametrize(
    "members",
    [
        pytest.param((_PART, None), id="an-occurrence-not-listed"),
        pytest.param((_PART, "LMP-0009"), id="a-member-not-sealed"),
    ],
)
def test_a_sub_build_with_a_member_that_cannot_be_read_has_no_digest(members: tuple[str | None, ...]) -> None:
    seal = _unit(members, {_PART: _SHA, _OTHER: _OTHER_SHA})

    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "arm_install"}) is None


def test_a_sub_build_install_whose_access_cannot_be_formed_has_no_digest() -> None:
    seal = _unit((_PART,), {_PART: _SHA, _OTHER: _OTHER_SHA}, None)

    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"assembly_operation": "arm_install"}) is None

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inputs digest of a finding (spec 001, FR-070), against the phase replay's `Replay.fingerprint`
(`tools/replay/phase_replay/replay.py`), which is the oracle. The replay reads the prototype's version folder, so
each case writes one, and reads the same inputs through `Seal` for the builder; the prototype names a finding's
part `part` where the record names it `PN`."""

from __future__ import annotations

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


def _seal(manifest: str | None, *, readable: bool = True) -> Seal:
    assembly: Assembly = ({"fit-arm": _OPERATION}, _OCCURRENCES)
    return Seal(
        manifest,
        {_PART: _SHA, _OTHER: _OTHER_SHA} if readable else None,
        lambda: assembly if readable else None,
    )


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
        pytest.param(
            {"assembly_operation": "gone"}, {"assembly_operation": "gone"}, id="a-missing-operation"
        ),
        pytest.param({"product": True}, {"product": "true"}, id="the-product"),
    ],
)
def test_the_digest_is_the_replays_fingerprint(
    tmp_path: Path, ours: dict[str, Any], theirs: dict[str, str]
) -> None:
    expected, seal = _oracle(tmp_path, theirs, _DEPENDENCIES)

    assert finding_inputs_sha256(seal, _DEPENDENCIES, ours) == expected


def test_the_digest_of_a_part_is_this_literal_value(tmp_path: Path) -> None:
    expected, seal = _oracle(tmp_path, {"part": _PART}, _DEPENDENCIES)

    assert expected == "e6db8690828cee259068f9499af9df1952a7034be240a016bde638f9ed650bad"
    assert finding_inputs_sha256(seal, _DEPENDENCIES, {"PN": _PART}) == expected


def test_a_change_of_the_subjects_part_changes_the_digest_and_another_part_does_not() -> None:
    before = finding_inputs_sha256(_seal("f" * 64), _DEPENDENCIES, {"PN": _PART})
    moved = Seal("1" * 64, {_PART: _OTHER_SHA, _OTHER: _OTHER_SHA}, _seal("f" * 64).assembly)
    elsewhere = Seal("1" * 64, {_PART: _SHA, _OTHER: "9" * 64}, _seal("f" * 64).assembly)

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
        pytest.param(_seal(None), {"PN": _PART}, id="no-manifest"),
        pytest.param(_seal("f" * 64, readable=False), {"PN": _PART}, id="parts-unread"),
        pytest.param(_seal("f" * 64), {"PN": "LMP-0009"}, id="part-not-sealed"),
        pytest.param(
            Seal("f" * 64, {_PART: None}, _seal("f" * 64).assembly),
            {"PN": _PART},
            id="part-without-source-sha",
        ),
        pytest.param(_seal("f" * 64, readable=False), {"assembly_operation": "fit-arm"}, id="record-unread"),
    ],
)
def test_a_digest_that_cannot_be_derived_is_none(seal: Seal, subject: dict[str, Any]) -> None:
    assert finding_inputs_sha256(seal, _DEPENDENCIES, subject) is None

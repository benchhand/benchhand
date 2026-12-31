# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/manufacturing-findings.schema.json 1.2.0 (spec 001, FR-070 and FR-071; flow-hybrid-delta): the
accepted_not_verified disposition, which names one requirement, one version, the result bundle with its manifest
sha256, one obligation in that bundle and the owner's decision, and the optional version, requirement and
obligation it adds to every disposition. That scope names the row, so the disposition needs no finding id; every
other status still names its finding. The producer bundle is a sealed bundle (spec 003) or a legacy hw/ path.
That the named row reads unknown needs the bundle, so the schema can't say it. 1.2.0 names producer_bundle and
finding_status as definitions, so flow/activation's finding facts refer to them.

The record store that read the file went in M5.7 slice f3 (bead bhn-dvcjf.7.2), and its reader test with it. The
contract still ships, so these checks stay: an accepted_not_verified disposition is the shipped example's, and each
part of its scope it lacks is refused by both validators."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

import pytest
from ajv_support import VALIDATORS, ajv_verdicts, needs_ajv
from benchhand_contracts import violations

FINDINGS_ID = "https://benchhand.dev/contracts/record/manufacturing-findings.schema.json"
FINDINGS_VALIDATOR = VALIDATORS / "record/manufacturing-findings.validate.js"
SCHEMA = json.loads(
    files("benchhand_contracts")
    .joinpath("schemas/record/manufacturing-findings.schema.json")
    .read_text(encoding="utf-8")
)
EXAMPLES = json.loads(
    files("benchhand_contracts")
    .joinpath("examples/record/manufacturing-findings.examples.json")
    .read_text(encoding="utf-8")
)
ACCEPTED: dict[str, Any] = next(
    disposition
    for case in EXAMPLES["cases"]
    if case["schema_id"] == FINDINGS_ID
    for document in case["valid"]
    for disposition in document["dispositions"]
    if disposition["status"] == "accepted_not_verified"
)
"""The accepted_not_verified disposition of the shipped examples, which names its row by its scope and no finding."""
SEALED_BUNDLE = ACCEPTED["producer"]["bundle"]
SCOPE = ("requirement", "version", "obligation", "decision")
OPEN = {
    "finding": "access_op_1",
    "producer": {"bundle": "hw/checks/v3/assembly-access", "manifest_sha256": "b" * 64},
    "status": "open",
    "reason": "not looked at yet",
}


def _findings(*dispositions: dict[str, Any]) -> dict[str, Any]:
    return {"dispositions": list(dispositions)}


def _without(name: str) -> dict[str, Any]:
    return {key: value for key, value in ACCEPTED.items() if key != name}


def _pointers(document: dict[str, Any]) -> list[str]:
    return [violation.pointer for violation in violations(FINDINGS_ID, document)]


def test_a_disposition_refers_to_the_named_producer_bundle() -> None:
    definitions = SCHEMA["$defs"]
    assert definitions["disposition"]["properties"]["producer"] == {"$ref": "#/$defs/producer_bundle"}
    assert definitions["producer_bundle"]["required"] == ["bundle", "manifest_sha256"]


def test_the_finding_statuses_are_the_disposition_statuses_but_accepted_not_verified() -> None:
    # disposition.status stays one flat enum, so a CEL scope over a disposition types it as a string (ADR-0020).
    # finding_status narrows it by exactly the status that names a result row, never a finding (FR-071).
    definitions = SCHEMA["$defs"]
    statuses = definitions["disposition"]["properties"]["status"]["enum"]
    assert definitions["finding_status"]["enum"] == [s for s in statuses if s != "accepted_not_verified"]
    assert "accepted_not_verified" in statuses


def _on_bundle(disposition: dict[str, Any], bundle: str) -> dict[str, Any]:
    return disposition | {"producer": disposition["producer"] | {"bundle": bundle}}


def test_an_accepted_not_verified_disposition_with_its_scope_validates() -> None:
    assert _pointers(_findings(ACCEPTED)) == []


def test_an_accepted_not_verified_disposition_may_also_name_a_finding() -> None:
    assert _pointers(_findings(ACCEPTED | {"finding": "access_op_1"})) == []


@pytest.mark.parametrize(
    "disposition",
    [
        pytest.param(OPEN, id="open"),
        pytest.param(OPEN | {"status": "declined", "decision": "DR-020"}, id="declined"),
        pytest.param(OPEN | {"status": "resolved", "decision": "DR-020"}, id="resolved"),
    ],
)
def test_every_other_status_still_names_its_finding(disposition: dict[str, Any]) -> None:
    assert _pointers(_findings(disposition)) == []
    without = {key: value for key, value in disposition.items() if key != "finding"}
    assert _pointers(_findings(without)) == ["/dispositions/0"]


@pytest.mark.parametrize(
    "disposition",
    [pytest.param(ACCEPTED, id="accepted_not_verified"), pytest.param(OPEN, id="open")],
)
def test_the_producer_bundle_is_a_sealed_or_a_legacy_path(disposition: dict[str, Any]) -> None:
    assert _pointers(_findings(_on_bundle(disposition, SEALED_BUNDLE))) == []
    assert _pointers(_findings(_on_bundle(disposition, "hw/checks/v3/assembly-access"))) == []


@pytest.mark.parametrize(
    "bundle",
    [".benchhand/staged/checks/v3/assembly-access", ".benchhand/sealed/checks/../v3", "build/checks/v3"],
)
def test_a_producer_bundle_outside_both_forms_is_refused(bundle: str) -> None:
    assert _pointers(_findings(_on_bundle(ACCEPTED, bundle))) == ["/dispositions/0/producer/bundle"]


def test_the_shipped_accepted_example_names_its_whole_scope_and_no_finding() -> None:
    assert {name: name in ACCEPTED for name in (*SCOPE, "finding")} == {
        **dict.fromkeys(SCOPE, True),
        "finding": False,
    }


@pytest.mark.parametrize("name", SCOPE)
def test_an_accepted_not_verified_disposition_without_each_part_of_its_scope_is_refused(name: str) -> None:
    assert _pointers(_findings(_without(name))) == ["/dispositions/0"]


@needs_ajv
def test_the_ajv_validator_refuses_an_accepted_not_verified_disposition_without_each_part_of_its_scope() -> (
    None
):
    instances = [_findings(ACCEPTED), *(_findings(_without(name)) for name in SCOPE)]
    assert ajv_verdicts(FINDINGS_VALIDATOR, instances) == [True, *(False for _ in SCOPE)]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("version", "2"),
        ("requirement", "REQ-1"),
        ("obligation", "assembly.access"),
        ("decision", "DR-20"),
    ],
)
def test_a_scope_value_of_the_wrong_kind_is_refused(name: str, value: str) -> None:
    assert _pointers(_findings(ACCEPTED | {name: value})) == [f"/dispositions/0/{name}"]


@pytest.mark.parametrize(
    "disposition",
    [
        pytest.param(OPEN, id="a-1.0.0-open-disposition"),
        pytest.param(OPEN | {"version": "v3"}, id="an-open-disposition-on-its-version"),
        pytest.param(
            OPEN | {"status": "declined", "decision": "DR-020"}, id="a-declined-disposition-needs-no-scope"
        ),
    ],
)
def test_another_status_needs_no_scope(disposition: dict[str, Any]) -> None:
    assert _pointers(_findings(disposition)) == []


@needs_ajv
def test_the_ajv_validator_agrees() -> None:
    instances = [
        _findings(ACCEPTED),
        _findings(_on_bundle(ACCEPTED, "hw/checks/v3/assembly-access")),
        _findings(OPEN),
        _findings(_on_bundle(OPEN, SEALED_BUNDLE)),
        *(_findings(_without(name)) for name in SCOPE),
        _findings({key: value for key, value in OPEN.items() if key != "finding"}),
        _findings(_on_bundle(ACCEPTED, ".benchhand/staged/checks/v3/assembly-access")),
    ]
    assert ajv_verdicts(FINDINGS_VALIDATOR, instances) == [
        True,
        True,
        True,
        True,
        False,
        False,
        False,
        False,
        False,
        False,
    ]

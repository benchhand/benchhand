# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/product.schema.json's storage block: the sealed-binaries choice (spec 003 FR-028) and the main line
(FR-023, lead decision 003-Q2); and 1.2.0's flow additions (spec 001): the owner's commitments with their basis
hashes and invalidations (FR-068, FR-069), the profile identity (FR-075), the Make and test opt-in (FR-066), the
release purpose (FR-073) and the project owner."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_contracts.models.record.product_schema import (
    BenchhandProductRecordDesignProductYaml,
    SealedBinaries,
)
from jsonschema import Draft202012Validator
from pydantic import ValidationError

PRODUCT_ID = "https://benchhand.github.io/benchhand/contracts/record/product.schema.json"
PRODUCT_VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/product.validate.js"


def _product_schema() -> dict[str, Any]:
    return json.loads(files("benchhand_contracts").joinpath("schemas/record/product.schema.json").read_text())


def _product_without_storage() -> dict[str, Any]:
    product = copy.deepcopy(_product_schema()["examples"][0])
    assert "storage" not in product
    return product


def _with_storage(**storage: Any) -> dict[str, Any]:
    return {**_product_without_storage(), "storage": storage}


def test_a_product_record_without_the_storage_block_is_valid() -> None:
    assert violations(PRODUCT_ID, _product_without_storage()) == []


@pytest.mark.parametrize("choice", ["ignored", "lfs", "git"])
def test_a_product_records_its_sealed_binaries_choice_and_main_line(choice: str) -> None:
    product = _with_storage(sealed_binaries=choice, main_line="main")
    assert violations(PRODUCT_ID, product) == []
    storage = BenchhandProductRecordDesignProductYaml.model_validate(product).storage
    assert storage is not None
    assert (storage.sealed_binaries, storage.main_line) == (SealedBinaries(choice), "main")


def test_the_prototype_results_in_git_stays_beside_the_new_fields() -> None:
    product = _with_storage(results_in_git=True, sealed_binaries="git", main_line="trunk")
    assert violations(PRODUCT_ID, product) == []


def test_a_sealed_binaries_choice_outside_ignored_lfs_and_git_is_refused() -> None:
    found = violations(PRODUCT_ID, _with_storage(sealed_binaries="other"))
    assert [violation.pointer for violation in found] == ["/storage/sealed_binaries"]


def test_an_empty_main_line_is_refused() -> None:
    found = violations(PRODUCT_ID, _with_storage(main_line=""))
    assert [violation.pointer for violation in found] == ["/storage/main_line"]


@pytest.mark.parametrize(
    "branch",
    ["main", "feature/x", "release/1.2/rc.1", "a./b", "@", "a{b", "wip@home", "résumé", "HEAD/x", "a.locked"],
)
def test_a_git_branch_name_is_a_main_line(branch: str) -> None:
    assert violations(PRODUCT_ID, _with_storage(main_line=branch)) == []


# Each is refused by `git check-ref-format --branch`.
@pytest.mark.parametrize(
    "branch",
    [
        "release candidate",
        "a..b",
        "-x",
        "/main",
        "main/",
        "feature//x",
        ".hidden",
        "feature/.x",
        "main.",
        "a@{b",
        "tab\there",
        "del\x7f",
        "HEAD",
        "a.lock/b",
        *(f"a{character}b" for character in "~^:?*[\\"),
    ],
)
def test_a_main_line_git_refuses_as_a_branch_name_is_refused(branch: str) -> None:
    found = violations(PRODUCT_ID, _with_storage(main_line=branch))
    assert {violation.pointer for violation in found} == {"/storage/main_line"}


def test_the_generated_model_refuses_a_main_line_that_is_not_a_branch_name() -> None:
    with pytest.raises(ValidationError, match="main_line"):
        BenchhandProductRecordDesignProductYaml.model_validate(_with_storage(main_line="a..b"))


# Python's re.search, which the jsonschema library uses for `pattern`, lets `$` match before a final newline.
def test_the_python_jsonschema_library_refuses_a_main_line_with_a_trailing_newline() -> None:
    main_line = _product_schema()["properties"]["storage"]["properties"]["main_line"]
    assert not Draft202012Validator(main_line).is_valid("main\n")


def test_the_published_schema_refuses_a_main_line_with_a_trailing_newline() -> None:
    found = violations(PRODUCT_ID, _with_storage(main_line="main\n"))
    assert {violation.pointer for violation in found} == {"/storage/main_line"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_refuses_a_main_line_with_a_trailing_newline() -> None:
    instances = [_with_storage(main_line="main"), _with_storage(main_line="main\n")]
    script = (
        f"const {{ validate }} = await import({json.dumps(PRODUCT_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False]


SHA_A = "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae"
SHA_B = "fcde2b2edba56bf408601fb721fe9b5c338d10ee429ea04fae5511b68fbf8fb9"


def _commitment(**fields: Any) -> dict[str, Any]:
    basis = [
        {"item": "requirement:REQ-001", "sha256": SHA_A},
        {"item": "verification:REQ-001", "sha256": SHA_B},
    ]
    return {"kind": "brief", "version": "v1", "decision": "DR-006", "basis": basis} | fields


def _with_flow(**flow: Any) -> dict[str, Any]:
    product = _product_without_storage()
    return {**product, "flow": {**product["flow"], **flow}}


def _freeze(**fields: Any) -> dict[str, Any]:
    basis = [
        {"item": ".benchhand/sealed/versions/v4/manifest.json", "sha256": SHA_A},
        {"item": "hw/checks/v4/assembly-access/result.json", "sha256": SHA_B},
    ]
    return _commitment(kind="freeze", version="v4", decision="DR-030", basis=basis) | fields


def test_a_product_without_the_hybrid_fields_stays_valid() -> None:
    product = _product_without_storage()
    assert not {"definition", "commitments", "make_and_test", "release_purpose"} & product["flow"].keys()
    assert "owner" not in product
    assert violations(PRODUCT_ID, product) == []


def test_a_product_records_its_commitments_with_the_sha256_of_each_basis_item() -> None:
    product = _with_flow(commitments=[_commitment(), _freeze()]) | {"owner": "A. Owner"}
    assert violations(PRODUCT_ID, product) == []
    flow = BenchhandProductRecordDesignProductYaml.model_validate(product).flow
    assert flow.commitments is not None
    brief, freeze = flow.commitments
    assert (brief.kind, freeze.kind) == (CommitmentKind.brief, CommitmentKind.freeze)
    assert {item.item: item.sha256 for item in brief.basis} == {
        "requirement:REQ-001": SHA_A,
        "verification:REQ-001": SHA_B,
    }


@pytest.mark.parametrize(
    "item",
    [
        "requirement:REQ-001",
        "verification:REQ-012",
        "variant:chosen",
        "scores:fdm_petg",
        "interface:IF-002",
        ".benchhand/sealed/versions/v4/manifest.json",
        "hw/checks/v4/assembly-access/result.json",
    ],
)
def test_a_named_item_or_a_sealed_file_is_a_basis_item(item: str) -> None:
    commitment = _commitment(basis=[{"item": item, "sha256": SHA_A}])
    assert violations(PRODUCT_ID, _with_flow(commitments=[commitment])) == []


# The brief never binds the INTENT route (FR-068), and a basis item names one item of a known kind or a file.
@pytest.mark.parametrize(
    "item",
    [
        "intent:route",
        "variant:latest",
        "requirement:REQ-1",
        "interface:",
        "scores:Fdm",
        "hw/../x",
        "/etc/passwd",
    ],
)
def test_a_basis_item_of_another_kind_or_outside_the_project_is_refused(item: str) -> None:
    commitment = _commitment(basis=[{"item": item, "sha256": SHA_A}])
    found = violations(PRODUCT_ID, _with_flow(commitments=[commitment]))
    assert found and all(v.pointer.startswith("/flow/commitments/0/basis/0/item") for v in found)


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"kind": "intent"}, "/flow/commitments/0/kind"),
        ({"version": "1"}, "/flow/commitments/0/version"),
        ({"decision": "DR-6"}, "/flow/commitments/0/decision"),
        ({"basis": []}, "/flow/commitments/0/basis"),
        (
            {"basis": [{"item": "requirement:REQ-001", "sha256": "0" * 63}]},
            "/flow/commitments/0/basis/0/sha256",
        ),
        ({"migrated_from": "DR-2"}, "/flow/commitments/0/migrated_from"),
        ({"invalidations": []}, "/flow/commitments/0/invalidations"),
    ],
)
def test_a_malformed_commitment_is_refused(change: dict[str, Any], pointer: str) -> None:
    found = violations(PRODUCT_ID, _with_flow(commitments=[_commitment(**change)]))
    assert pointer in {violation.pointer for violation in found}


def test_the_stale_state_is_derived_and_never_stored() -> None:
    for stale in ({"stale": True}, {"state": "stale"}, {"changed": ["requirement:REQ-001"]}):
        found = violations(PRODUCT_ID, _with_flow(commitments=[_commitment(**stale)]))
        assert {violation.pointer for violation in found} == {"/flow/commitments/0"}


def test_a_migrated_commitment_names_the_legacy_approval_it_came_from() -> None:
    commitment = _commitment(kind="approach", decision="DR-002", migrated_from="DR-002")
    commitment["basis"] = [{"item": "variant:chosen", "sha256": SHA_A}]
    assert violations(PRODUCT_ID, _with_flow(commitments=[commitment])) == []


def test_a_freeze_records_its_invalidations_append_only() -> None:
    invalidations = [
        {"observed_on": "v5", "changed": ["hw/checks/v4/assembly-access/result.json"]},
        {"observed_on": "v6", "changed": [".benchhand/sealed/versions/v4/manifest.json"]},
    ]
    product = _with_flow(commitments=[_freeze(invalidations=invalidations)])
    assert violations(PRODUCT_ID, product) == []
    flow = BenchhandProductRecordDesignProductYaml.model_validate(product).flow
    assert flow.commitments is not None and flow.commitments[0].invalidations is not None
    assert [inv.observed_on for inv in flow.commitments[0].invalidations] == ["v5", "v6"]


@pytest.mark.parametrize(
    "invalidation",
    [
        {"observed_on": "v5", "changed": []},
        {"observed_on": "v5", "changed": ["hw/x.json", "hw/x.json"]},
        {"observed_on": "v5", "changed": ["not a path"]},
        {"changed": ["hw/x.json"]},
    ],
)
def test_an_invalidation_without_an_observed_version_or_changed_items_is_refused(
    invalidation: dict[str, Any],
) -> None:
    found = violations(PRODUCT_ID, _with_flow(commitments=[_freeze(invalidations=[invalidation])]))
    assert found and all(v.pointer.startswith("/flow/commitments/0/invalidations/0") for v in found)


def test_a_product_names_its_profile_its_make_and_test_opt_in_and_its_release_purpose() -> None:
    product = _with_flow(
        definition={"id": "hybrid", "revision": 1},
        make_and_test=True,
        release_purpose={"revision": "A", "claims_trial_evidence": True},
    )
    assert violations(PRODUCT_ID, product) == []


@pytest.mark.parametrize(
    ("flow", "pointer"),
    [
        ({"definition": {"id": "hybrid", "revision": 0}}, "/flow/definition/revision"),
        ({"definition": {"id": "Hybrid", "revision": 1}}, "/flow/definition/id"),
        ({"definition": {"id": "hybrid"}}, "/flow/definition"),
        ({"make_and_test": "yes"}, "/flow/make_and_test"),
        (
            {"release_purpose": {"revision": "I", "claims_trial_evidence": False}},
            "/flow/release_purpose/revision",
        ),
        ({"release_purpose": {"revision": "A"}}, "/flow/release_purpose"),
    ],
)
def test_a_malformed_profile_opt_in_or_release_purpose_is_refused(flow: dict[str, Any], pointer: str) -> None:
    assert pointer in {violation.pointer for violation in violations(PRODUCT_ID, _with_flow(**flow))}


@pytest.mark.parametrize("owner", ["", " ", "\u00a0\t"])
def test_a_blank_owner_is_refused(owner: str) -> None:
    found = violations(PRODUCT_ID, _product_without_storage() | {"owner": owner})
    assert {violation.pointer for violation in found} == {"/owner"}

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/bundle-manifest.schema.json 2.1.0 (spec 003, plan Contracts, Changed 1): the bundle's path, kind,
version, build digest, inputs and binaries (FR-006, FR-007, FR-015, FR-055), each part's rev and outputs
(FR-054), and the version digest kept apart from the build digest (FR-059). A prototype manifest still
validates."""

from __future__ import annotations

import copy
import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from jsonschema import Draft202012Validator

BUNDLE_MANIFEST_ID = "https://benchhand.github.io/benchhand/contracts/record/bundle-manifest.schema.json"
REPO = Path(__file__).resolve().parents[1]
BUNDLE_MANIFEST_VALIDATOR = REPO / "ui/shared/contracts/record/bundle-manifest.validate.js"
# A version manifest the prototype wrote (hw/versions/v1/), kept as a fixture of its cad-recheck tests.
PROTOTYPE_VERSION_MANIFEST = (
    REPO / "reference/skills/cad-recheck/tests/fixtures/verify-project/hw/versions/v1/manifest.json"
)
# The schema the prototype's publisher (layout.py publish()) checks each bundle manifest against.
PROTOTYPE_BUNDLE_SCHEMA = REPO / "reference/skills/cad-record/schemas/bundle-manifest.schema.json"
DIGEST = "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a"
# FR-006's nine kinds, the directories under .benchhand/sealed/.
SEALED_KINDS = [
    "versions",
    "checks",
    "analysis",
    "motion",
    "drawings",
    "renders",
    "captures",
    "concept",
    "docsets",
]


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/bundle-manifest.schema.json").read_text()
    )


def _version_example() -> dict[str, Any]:
    (version,) = [example for example in _schema()["examples"] if example.get("kind") == "versions"]
    return copy.deepcopy(version)


def _with_outputs(*outputs: str) -> dict[str, Any]:
    manifest = _version_example()
    manifest["parts"]["LMP-0001"]["outputs"] = list(outputs)
    return manifest


def _prototype_render_bundle() -> dict[str, Any]:
    """A bundle manifest as the prototype publishes one: reference/skills/cad-record/tests/test_layout.py:281-287,
    publish(hw, "bundle.renders", {"V": "v1", "S": "assembly"}, {"iso.png": ...})."""
    return {
        "schema_version": 1,
        "layout": "bundle.renders",
        "path": "hw/renders/v1/assembly",
        "params": {"V": "v1", "S": "assembly"},
        "version_manifest_sha256": DIGEST,
        "producer": "cad-render 0.1.0",
        "recipe": {"size": 800},
        "recipe_sha256": "1" * 64,
        "files": {"iso.png": "2" * 64},
        "replaces": None,
    }


def _prototype_concept_screenshot_bundle() -> dict[str, Any]:
    """A bundle manifest as the prototype publishes a concept screenshot, bound to no version: reference's
    publish(hw, "concept.screenshot", {"SCENE_SHA": ..., "CAPTURE_SHA": ...}, ...) writes
    version_manifest_sha256 null (cad-agent 412b5d9, skills/cad-record/scripts/layout.py:982-984 and :1071)."""
    scene_sha, capture_sha = "3" * 64, "4" * 64
    return {
        "schema_version": 1,
        "layout": "concept.screenshot",
        "path": f"hw/concept/screenshots/{scene_sha}/{capture_sha}",
        "params": {"CAPTURE_SHA": capture_sha, "SCENE_SHA": scene_sha},
        "version_manifest_sha256": None,
        "producer": "cad-concept serve.py screenshot",
        "recipe": {"scene_sha256": scene_sha, "capture_sha256": capture_sha},
        "files": {"preview.png": "5" * 64},
    }


def _kinded_unbound_bundle() -> dict[str, Any]:
    """The same bundle once it names its kind and its .benchhand/sealed/ path: it may not be unbound."""
    return {
        **_prototype_concept_screenshot_bundle(),
        "kind": "concept",
        "path": ".benchhand/sealed/concept/screenshots/x",
    }


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(BUNDLE_MANIFEST_ID, instance)}


def test_a_version_manifest_the_prototype_wrote_validates() -> None:
    manifest = json.loads(PROTOTYPE_VERSION_MANIFEST.read_text(encoding="utf-8"))
    assert "path" not in manifest
    assert violations(BUNDLE_MANIFEST_ID, manifest) == []


def test_a_bundle_manifest_the_prototype_published_under_hw_validates() -> None:
    manifest = _prototype_render_bundle()
    prototype = json.loads(PROTOTYPE_BUNDLE_SCHEMA.read_text(encoding="utf-8"))
    assert [error.message for error in Draft202012Validator(prototype).iter_errors(manifest)] == []
    assert violations(BUNDLE_MANIFEST_ID, manifest) == []


def test_a_manifest_that_names_its_kind_is_refused_a_prototype_hw_path() -> None:
    assert _pointers({**_prototype_render_bundle(), "kind": "renders"}) == {"/path"}


@pytest.mark.parametrize("path", ["design/renders/v1/assembly", "design/versions/v1", "hw/../design/x"])
def test_a_manifest_without_kind_is_refused_a_path_outside_the_prototype_hw_folder(path: str) -> None:
    """The kindless arm is a prototype bundle, which lies under hw/ only: widening Common.project_path to
    design/ (spec 003, FR-001) leaves it accepting what it accepted before, and benchhand writes no bundle
    under design/."""
    assert _pointers({**_prototype_render_bundle(), "path": path}) == {"/path"}


def test_an_unbound_bundle_the_prototype_published_validates_with_a_null_version_binding() -> None:
    manifest = _prototype_concept_screenshot_bundle()
    assert "kind" not in manifest
    assert violations(BUNDLE_MANIFEST_ID, manifest) == []
    model = BundleManifest.model_validate(manifest)
    assert model.version_manifest_sha256 is None


def test_a_manifest_that_names_its_kind_is_refused_a_null_version_binding() -> None:
    assert _pointers(_kinded_unbound_bundle()) == {"/version_manifest_sha256"}


@pytest.mark.parametrize("value", ["not-a-digest", 7, False])
def test_a_version_binding_that_is_neither_a_digest_nor_null_is_refused(value: object) -> None:
    manifest = {**_prototype_concept_screenshot_bundle(), "version_manifest_sha256": value}
    assert _pointers(manifest) == {"/version_manifest_sha256"}


def test_the_version_example_lists_one_parts_outputs_and_one_assembly_wide_output() -> None:
    manifest = _version_example()
    builds = {key.removeprefix("build/") for key in manifest["files"] if key.startswith("build/")}
    owned = {output for part in manifest["parts"].values() for output in part.get("outputs", [])}
    assert owned == {"parts/LMP-0001.step"}
    assert builds == owned | {"assembly.step"}


def test_a_sealed_version_records_its_path_kind_version_build_digest_binaries_and_part_revisions() -> None:
    manifest = _version_example()
    assert violations(BUNDLE_MANIFEST_ID, manifest) == []
    model = BundleManifest.model_validate(manifest)
    assert (model.path, model.kind, model.version) == (
        ".benchhand/sealed/versions/v4",
        BundleKind.versions,
        "v4",
    )
    assert model.build_digest == manifest["build_digest"]
    assert model.binaries == ["build/parts/LMP-0001.step", "build/assembly.step"]
    assert model.parts is not None
    part = model.parts["LMP-0001"]
    assert (part.rev, part.outputs) == ("X2", ["parts/LMP-0001.step"])


@pytest.mark.parametrize("kind", SEALED_KINDS)
def test_each_sealed_kind_is_a_bundle_kind(kind: str) -> None:
    assert violations(BUNDLE_MANIFEST_ID, {**_version_example(), "kind": kind}) == []


def test_a_kind_outside_the_nine_is_refused() -> None:
    assert _pointers({**_version_example(), "kind": "results"}) == {"/kind"}


@pytest.mark.parametrize(
    "path",
    [
        "hw/versions/v4",
        ".benchhand/staging/build-1/build",
        ".benchhand/sealed/checks/../versions/v4",
        ".benchhand/sealed/",
    ],
)
def test_a_kinded_path_outside_benchhand_sealed_is_refused(path: str) -> None:
    assert _pointers({**_version_example(), "path": path}) == {"/path"}


@pytest.mark.parametrize(
    "output",
    [
        "build/parts/LMP-0001.step",
        "../parts/LMP-0001.step",
        "parts/../LMP-0001.step",
        "parts/gear..rev.step",
        "/parts/LMP-0001.step",
        "",
    ],
)
def test_a_part_output_that_is_not_a_path_relative_to_build_is_refused(output: str) -> None:
    assert _pointers(_with_outputs(output)) == {"/parts/LMP-0001/outputs/0"}


def test_a_version_label_that_is_not_v_and_a_number_is_refused() -> None:
    assert _pointers({**_version_example(), "version": "4"}) == {"/version"}


def test_a_binaries_entry_that_is_not_a_files_key_is_left_to_the_tool() -> None:
    manifest = {**_version_example(), "binaries": ["build/missing.step", "record/parts/LMP-0001/model.py"]}
    assert violations(BUNDLE_MANIFEST_ID, manifest) == []
    assert "a tool rule, not a schema rule" in _schema()["properties"]["binaries"]["description"]


def test_the_descriptions_keep_the_version_digest_apart_from_the_build_digest() -> None:
    schema = _schema()
    properties = schema["properties"]
    assert "raw bytes" in properties["version_manifest_sha256"]["description"]
    assert "never the build digest" in properties["version_manifest_sha256"]["description"]
    assert "RFC 8785" in properties["build_digest"]["description"]
    assert "never the version digest" in properties["build_digest"]["description"]
    assert "different value" in schema["description"]


def test_a_bundle_records_whether_its_check_was_expected_when_it_ran_as_a_boolean() -> None:
    # spec 001, FR-017 H-4 and FR-072: the record is true, false or absent, and absent counts as expected.
    bound = {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST}
    for recorded in (True, False):
        manifest = BundleManifest.model_validate({**bound, "expected_when_run": recorded})
        assert manifest.expected_when_run is recorded
    assert BundleManifest.model_validate(bound).expected_when_run is None
    assert _pointers({**bound, "expected_when_run": "yes"}) == {"/expected_when_run"}


def test_a_bundle_records_the_check_its_run_ran_as_by_the_common_check_id() -> None:
    # spec 001, FR-017 and FR-072: the check id decides between checks whose identities the bundle matches.
    bound = {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST}
    assert _schema()["properties"]["check"]["$ref"] == "../common/check.schema.json#/$defs/check_id"
    for check in ("fea.all_cases", "fea.stale_cases"):
        assert BundleManifest.model_validate({**bound, "check": check}).check == check
    assert BundleManifest.model_validate(bound).check is None
    assert _pointers({**bound, "check": "FEA.all_cases"}) == {"/check"}


def test_a_version_manifest_lists_the_check_bundles_it_carries_by_kind_and_subject() -> None:
    # bhn-grlr9: the durable list `version.verify` checks against; a version is never a carried check.
    manifest = BundleManifest.model_validate(
        {**_version_example(), "carried": [{"kind": "analysis", "subject": "assembly"}]}
    )
    assert manifest.carried is not None
    assert [(item.kind.value, item.subject) for item in manifest.carried] == [("analysis", "assembly")]
    assert BundleManifest.model_validate({**_version_example(), "carried": []}).carried == []
    assert BundleManifest.model_validate(_prototype_render_bundle()).carried is None
    assert _schema()["x-version"] == "2.1.0"
    for bad in (
        {"kind": "versions", "subject": "v1"},
        {"kind": "checks", "subject": ".."},
        {"kind": "checks", "subject": "a/b"},
        {"kind": "checks"},
        {"subject": "LMP-0001"},
    ):
        assert _pointers({**_version_example(), "carried": [bad]}), bad
    twice = {"kind": "checks", "subject": "LMP-0001"}
    assert _pointers({**_version_example(), "carried": [twice, twice]}) == {"/carried"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_on_the_new_fields() -> None:
    instances = [
        _version_example(),
        _with_outputs("build/parts/LMP-0001.step"),
        _with_outputs("../parts/LMP-0001.step"),
        {**_version_example(), "kind": "results"},
        {**_version_example(), "path": "hw/versions/v4"},
        {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST},
        _prototype_render_bundle(),
        {**_prototype_render_bundle(), "kind": "renders"},
        _with_outputs("parts/gear..rev.step"),
        {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST, "expected_when_run": False},
        {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST, "expected_when_run": "yes"},
        {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST, "check": "fea.stale_cases"},
        {"files": {"result.json": DIGEST}, "version_manifest_sha256": DIGEST, "check": "fea stale"},
        _prototype_concept_screenshot_bundle(),
        _kinded_unbound_bundle(),
        {**_version_example(), "carried": [{"kind": "checks", "subject": "LMP-0001"}]},
        {**_version_example(), "carried": [{"kind": "versions", "subject": "v1"}]},
    ]
    assert ajv_verdicts(BUNDLE_MANIFEST_VALIDATOR, instances) == [
        True,
        False,
        False,
        False,
        False,
        True,
        True,
        False,
        False,
        True,
        False,
        True,
        False,
        True,
        False,
        True,
        False,
    ]

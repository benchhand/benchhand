# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every published contract is a valid JSON Schema 2020-12, every $ref resolves, and every example validates.
The provider/manifest section checks the FreeCAD addon pins and the lock (spec 005, FR-031 to FR-033, FR-082).
The record/decision section checks approval.manifest_sha256 on a gate decision (spec 005, FR-027, FR-028).
The record/manufacturing-capabilities section checks a calibration's samples and revision rule (spec 005, FR-018).

The published schemas are generated from contracts/*.tsp into the benchhand_contracts package (ADR-0017)."""

from __future__ import annotations

import copy
import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import pytest
import regress
from ajv_support import ajv_verdicts
from benchhand_contracts.models.record.decision_schema import (
    DecisionFrontMatter as DecisionFront,
)
from benchhand_contracts.models.record.product_schema import Product
from benchhand_contracts.validation import ContractValidator, violations
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordSchemaError
from benchhand_core.record.store import check_document, decision_from_text
from jsonschema import Draft202012Validator
from pydantic import Field, TypeAdapter, ValidationError
from referencing import Registry, Resource

CONTRACTS = (
    Path(__file__).resolve().parents[1] / "packages/benchhand-contracts/src/benchhand_contracts/schemas"
)
SCHEMAS = sorted(CONTRACTS.rglob("*.schema.json"))
ROOT = Path(__file__).resolve().parents[1]
ID_PREFIX = "https://benchhand.dev/contracts/"


def _registry() -> Registry:
    resources = []
    for path in SCHEMAS:
        doc = json.loads(path.read_text())
        resources.append((doc["$id"], Resource.from_contents(doc)))
    return Registry().with_resources(resources)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: str(p.relative_to(CONTRACTS)))
def test_schema_is_valid_and_versioned(path: Path) -> None:
    doc = json.loads(path.read_text())
    Draft202012Validator.check_schema(doc)
    assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert doc["$id"] == f"{ID_PREFIX}{path.relative_to(CONTRACTS).as_posix()}"
    assert "x-version" in doc


def test_no_schema_id_names_the_old_github_io_host() -> None:
    """Every `$id` moved to the project's own domain (ADR-0017, amendment of 2026-12-21): the published
    contracts, the tool schemas of both registries and the repository's own tooling schemas."""
    files = sorted((ROOT / "packages/benchhand-contracts/src").rglob("*.schema.json"))
    files += sorted(
        path for path in (ROOT / "tools").rglob("*.schema.json") if "node_modules" not in path.parts
    )
    ids = {str(path.relative_to(ROOT)): json.loads(path.read_text())["$id"] for path in files}
    assert len(ids) > 100
    assert {path: schema_id for path, schema_id in ids.items() if "benchhand.github.io" in schema_id} == {}
    assert {
        path: schema_id
        for path, schema_id in ids.items()
        if path.startswith("packages/") and not schema_id.startswith(ID_PREFIX)
    } == {}


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: str(p.relative_to(CONTRACTS)))
def test_examples_validate(path: Path) -> None:
    doc = json.loads(path.read_text())
    validator = ContractValidator(doc, registry=_registry())
    assert doc.get("examples"), "each contract carries at least one example"
    for example in doc["examples"]:
        validator.validate(example)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: str(p.relative_to(CONTRACTS)))
def test_every_def_resolves(path: Path) -> None:
    doc = json.loads(path.read_text())
    registry = _registry()
    for name in doc.get("$defs", {}):
        resolver = registry.resolver(base_uri=doc["$id"])
        resolver.lookup(f"#/$defs/{name}")


def test_every_protocol_message_shape_has_examples() -> None:
    """Each object shape gets valid and invalid conformance fixtures from its examples, which the
    TypeScript validators are checked against; a $def that is only a $ref is covered by its target."""
    doc = json.loads((CONTRACTS / "provider" / "protocol.schema.json").read_text())
    missing = [
        name
        for name, definition in doc["$defs"].items()
        if definition.get("type") == "object" and not definition.get("examples")
    ]
    assert missing == []


# --- portable patterns (docs/contract/versioning.md) -------------------------------------------------------

_SYNTAX_ESCAPES = frozenset("^$\\.*+?()[]{}|/") | frozenset("nrtfv")
_QUANTIFIER = re.compile(r"\{[0-9]+(,[0-9]*)?\}")
_CODE_POINT = re.compile(r"u[0-9A-Fa-f]{4}")


def _escape_end(pattern: str, start: int, in_class: bool) -> int:
    """The index after the escape at `start`, or ValueError for one the engines read differently."""
    escaped = pattern[start + 1 : start + 2]
    if escaped in _SYNTAX_ESCAPES or (in_class and escaped == "-"):
        return start + 2
    if _CODE_POINT.match(pattern, start + 1):
        return start + 6
    raise ValueError(f"escape \\{escaped} at {start}")


def _class_end(pattern: str, start: int) -> int:
    index = start + 2 if pattern.startswith("[^", start) else start + 1
    first = index
    while index < len(pattern) and pattern[index] != "]":
        if pattern[index] == "\\":
            index = _escape_end(pattern, index, in_class=True)
        elif pattern[index] == "[" or pattern[index : index + 2] in ("&&", "--", "~~"):
            raise ValueError(f"class set syntax {pattern[index : index + 2]!r} at {index}")
        else:
            index += 1
    if index == first or index == len(pattern):
        raise ValueError(f"empty or unterminated class at {start}")
    return index + 1


def portable_pattern_problem(pattern: str) -> str | None:
    """Why `pattern` is outside the portable dialect, or None: it means the same in ECMAScript with the u flag
    (Ajv, regress) and in the Rust regex engine pydantic uses for the generated models."""
    index = 0
    try:
        while index < len(pattern):
            char = pattern[index]
            if char == "\\":
                index = _escape_end(pattern, index, in_class=False)
            elif char == "[":
                index = _class_end(pattern, index)
            elif char == "(" and pattern.startswith("(?", index):
                if not pattern.startswith("(?:", index):
                    raise ValueError(f"group {pattern[index : index + 3]!r} at {index}")
                index += 3
            elif char == "{":
                quantifier = _QUANTIFIER.match(pattern, index)
                if quantifier is None:
                    raise ValueError(f"unescaped {{ at {index}")
                index = quantifier.end()
            elif char in ".}]":
                raise ValueError(f"unescaped {char} at {index}")
            else:
                index += 1
    except ValueError as error:
        return str(error)
    return None


def _patterns(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("pattern"), str):
            yield node["pattern"]
        yield from node.get("patternProperties", {})
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return
    for child in children:
        yield from _patterns(child)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: str(p.relative_to(CONTRACTS)))
def test_every_pattern_is_in_the_portable_dialect(path: Path) -> None:
    for pattern in _patterns(json.loads(path.read_text())):
        assert portable_pattern_problem(pattern) is None, (pattern, portable_pattern_problem(pattern))
        regress.Regex(pattern, "u")
        TypeAdapter(Annotated[str, Field(pattern=pattern)])  # compiles on pydantic's Rust regex engine


@pytest.mark.parametrize(
    "pattern", [r"^\S+$", r"^a.b$", r"^(?!/).+$", r"^(?<n>a)$", r"^[a[b]]$", r"^\-$", r"^a{$", r"^[]$"]
)
def test_a_pattern_the_engines_read_differently_is_outside_the_dialect(pattern: str) -> None:
    assert portable_pattern_problem(pattern) is not None


# --- provider/manifest 1.1.0: FreeCAD addon pins and the lock (spec 005, FR-031 to FR-033, FR-082) ----------

MANIFEST = "https://benchhand.dev/contracts/provider/manifest.schema.json"
VALIDATORS = Path(__file__).resolve().parents[1] / "ui/shared/contracts"


def _manifest_examples() -> list[dict[str, Any]]:
    return json.loads((CONTRACTS / "provider/manifest.schema.json").read_text())["examples"]


def _freecad_manifest(**environment: Any) -> dict[str, Any]:
    (example,) = (example for example in _manifest_examples() if example["environment"]["kind"] == "freecad")
    manifest = copy.deepcopy(example)
    manifest["environment"].update(environment)
    return manifest


def _freecad_addon(index: int, **fields: Any) -> dict[str, Any]:
    manifest = _freecad_manifest()
    manifest["environment"]["addons"][index].update(fields)
    return manifest


def _freecad_lock(**fields: Any) -> dict[str, Any]:
    manifest = _freecad_manifest()
    manifest["environment"]["lock"].update(fields)
    return manifest


def _without_lock_sha256() -> dict[str, Any]:
    manifest = _freecad_manifest()
    del manifest["environment"]["lock"]["sha256"]
    return manifest


def test_the_freecad_lock_is_the_named_environment_lock() -> None:
    published = json.loads((CONTRACTS / "provider/manifest.schema.json").read_text())
    freecad = published["properties"]["environment"]["oneOf"][1]["properties"]
    assert freecad["lock"]["$ref"] == "#/$defs/EnvironmentLock"
    assert published["$defs"]["EnvironmentLock"]["required"] == ["path", "sha256"]


def test_the_manifest_examples_are_the_build123d_kernel_and_a_freecad_app_with_two_addons_and_a_lock() -> (
    None
):
    examples = {example["name"]: example for example in _manifest_examples()}
    kernel, freecad = examples["kernel-build123d"], examples["cad-app-freecad"]
    assert kernel["environment"]["kind"] == "uv"
    assert len(freecad["environment"]["addons"]) == 2
    assert set(freecad["environment"]["lock"]) == {"path", "sha256"}


COMMIT = "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c"

MANIFEST_ACCEPTED = {
    "freecad-without-addons-or-lock": {**_freecad_manifest(), "environment": {"kind": "freecad"}},
    "freecad-with-a-lock-only": {
        **_freecad_manifest(),
        "environment": {"kind": "freecad", "lock": _freecad_manifest()["environment"]["lock"]},
    },
    "addon-url-with-a-port-query-and-an-at-in-the-path": _freecad_addon(
        0, url="https://git.example.org:8443/addons/sheet@metal?ref=x"
    ),
    "lock-path-in-the-package-root": _freecad_lock(path="requirements.txt"),
}


@pytest.mark.parametrize("instance", MANIFEST_ACCEPTED.values(), ids=MANIFEST_ACCEPTED.keys())
def test_the_manifest_schema_accepts(instance: dict[str, Any]) -> None:
    assert violations(MANIFEST, instance) == []


ADDON = f"{MANIFEST}#/$defs/FreecadAddon"
ADDON_COMMIT = f"{MANIFEST}#/$defs/GitCommitId/pattern"
# HttpsUrl is a bare $ref to common/url's https_url, so a violation names that definition.
URL_SHAPE = "https://benchhand.dev/contracts/common/url.schema.json#/$defs/https_url"
HTTPS_URL = f"{URL_SHAPE}/pattern"
HTTPS_URL_CONTROL = f"{URL_SHAPE}/not"
LOCK_PATH = "https://benchhand.dev/contracts/common/finding.schema.json#/$defs/ProjectPath"
FREECAD = f"{MANIFEST}#/properties/environment/oneOf/1/properties"
URL_WITH_CREDENTIALS = (
    "https://user:secret@github.com/shaise/FreeCAD_SheetMetal"  # gitleaks:allow (fake credential)
)

MANIFEST_REFUSED = {
    "addon-commit-of-a-branch": (
        _freecad_addon(1, commit="main"),
        "/environment/addons/1/commit",
        ADDON_COMMIT,
    ),
    "addon-commit-of-a-tag": (
        _freecad_addon(0, commit="v1.4.2"),
        "/environment/addons/0/commit",
        ADDON_COMMIT,
    ),
    "addon-commit-of-7-hex": (
        _freecad_addon(0, commit="5c2a6d3"),
        "/environment/addons/0/commit",
        ADDON_COMMIT,
    ),
    "addon-commit-in-uppercase": (
        _freecad_addon(0, commit="5C2A6D3E9F0B1A4C7D8E2F3A6B9C0D1E4F5A7B8C"),
        "/environment/addons/0/commit",
        ADDON_COMMIT,
    ),
    "addon-url-over-http": (
        _freecad_addon(0, url="http://github.com/shaise/FreeCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    "addon-url-with-a-user": (
        _freecad_addon(0, url="https://token@github.com/shaise/FreeCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    "addon-url-with-a-user-and-password": (
        _freecad_addon(0, url=URL_WITH_CREDENTIALS),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    # The ECMAScript pattern refuses it first; the not is for a stock validator (see the test below).
    "addon-commit-with-a-final-newline": (
        _freecad_addon(0, commit=f"{COMMIT}\n"),
        "/environment/addons/0/commit",
        ADDON_COMMIT,
    ),
    "addon-url-with-a-nul": (
        _freecad_addon(0, url="https://github.com/shaise/FreeCAD_SheetMetal\u0000"),
        "/environment/addons/0/url",
        HTTPS_URL_CONTROL,
    ),
    "addon-url-with-a-del": (
        _freecad_addon(0, url="https://github.com/shaise/Free\u007fCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL_CONTROL,
    ),
    "addon-url-with-a-c1-next-line": (
        _freecad_addon(0, url="https://github.com/shaise/FreeCAD_SheetMetal\u0085"),
        "/environment/addons/0/url",
        HTTPS_URL_CONTROL,
    ),
    "addon-url-with-a-final-newline": (
        _freecad_addon(0, url="https://github.com/shaise/FreeCAD_SheetMetal\n"),
        "/environment/addons/0/url",
        HTTPS_URL_CONTROL,
    ),
    "addon-url-with-a-backslash-in-the-authority": (
        _freecad_addon(0, url="https://github.com\\@evil.example/shaise/FreeCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    # A URL parser reads https:\/ as https:// and then finds the userinfo token@.
    "addon-url-with-userinfo-behind-a-backslash-and-a-slash": (
        _freecad_addon(0, url="https://\\/token@github.com/shaise/FreeCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    "addon-url-with-a-backslash-in-the-path": (
        _freecad_addon(0, url="https://github.com/shaise\\FreeCAD_SheetMetal"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    "addon-url-with-a-port-and-no-host": (
        _freecad_addon(0, url="https://:443/"),
        "/environment/addons/0/url",
        HTTPS_URL,
    ),
    "addon-with-a-branch-field": (
        _freecad_addon(0, branch="main"),
        "/environment/addons/0",
        f"{ADDON}/additionalProperties",
    ),
    "no-addons": (_freecad_manifest(addons=[]), "/environment/addons", f"{FREECAD}/addons/minItems"),
    "the-same-addon-twice": (
        _freecad_manifest(addons=[_freecad_manifest()["environment"]["addons"][0]] * 2),
        "/environment/addons",
        f"{FREECAD}/addons/uniqueItems",
    ),
    "lock-path-above-the-package": (
        _freecad_lock(path="../requirements.txt"),
        "/environment/lock/path",
        f"{LOCK_PATH}/not",
    ),
    "lock-path-with-an-inner-dot-dot": (
        _freecad_lock(path="locks/../../requirements.txt"),
        "/environment/lock/path",
        f"{LOCK_PATH}/not",
    ),
    "lock-path-with-a-leading-slash": (
        _freecad_lock(path="/etc/requirements.txt"),
        "/environment/lock/path",
        f"{LOCK_PATH}/pattern",
    ),
    "lock-sha256-too-short": (
        _freecad_lock(sha256="9f2b6c1e"),
        "/environment/lock/sha256",
        "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/Sha256/pattern",
    ),
    "lock-without-sha256": (
        _without_lock_sha256(),
        "/environment/lock",
        f"{MANIFEST}#/$defs/EnvironmentLock/required",
    ),
}


@pytest.mark.parametrize(
    ("instance", "pointer", "schema_path"), MANIFEST_REFUSED.values(), ids=MANIFEST_REFUSED.keys()
)
def test_the_manifest_schema_refuses(instance: dict[str, Any], pointer: str, schema_path: str) -> None:
    assert [(found.pointer, found.schema_path) for found in violations(MANIFEST, instance)] == [
        (pointer, schema_path)
    ]


@pytest.mark.parametrize("field", ["commit", "url"])
def test_a_stock_jsonschema_validator_refuses_a_final_newline_through_the_not(field: str) -> None:
    """Python's re lets a pattern's $ match before a final newline, so for a stock validator only the not refuses."""
    manifest = _freecad_manifest()
    manifest["environment"]["addons"][0][field] += "\n"
    stock = Draft202012Validator({"$ref": MANIFEST}, registry=_registry())
    (refused,) = stock.iter_errors(manifest)
    (in_freecad,) = (error for error in refused.context if error.relative_schema_path[0] == 1)
    assert (list(in_freecad.absolute_path), in_freecad.validator) == (
        ["environment", "addons", 0, field],
        "not",
    )


def test_an_environment_lock_without_sha256_is_refused_as_a_missing_field() -> None:
    lock = {"path": "locks/addons.requirements.txt"}
    assert [
        (found.pointer, found.schema_path) for found in violations(f"{MANIFEST}#/$defs/EnvironmentLock", lock)
    ] == [("", f"{MANIFEST}#/$defs/EnvironmentLock/required")]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_manifest_validator_agrees_with_the_schema() -> None:
    valid = [*_manifest_examples(), *MANIFEST_ACCEPTED.values()]
    instances = [*valid, *(instance for instance, _, _ in MANIFEST_REFUSED.values())]
    assert ajv_verdicts(VALIDATORS / "provider/manifest.validate.js", instances) == [True] * len(valid) + [
        False
    ] * len(MANIFEST_REFUSED)


PARTS = "https://benchhand.dev/contracts/version/parts.schema.json"
SEAL = "https://benchhand.dev/contracts/version/seal.schema.json"
PARTS_PAYLOAD = f"{PARTS}#/$defs/VersionPartsPayload"
SEAL_PAYLOAD = f"{SEAL}#/$defs/VersionSealPayload"
NOT_CARRIED_REASONS = {"other_build", "changed_input", "manifest_unverified", "writer_unverified"}
RECOVERY_STEPS = {"claim", "carried_checks", "managed_files", "staging_cleanup"}


def _payload_example(contract: str, definition: str, index: int = 0) -> dict[str, Any]:
    doc = json.loads((CONTRACTS / "version" / f"{contract}.schema.json").read_text())
    return copy.deepcopy(doc["$defs"][definition]["examples"][index])


def _prototype_parts_payload() -> dict[str, Any]:
    """The sealed v1 example as version.parts would read a prototype v1 where it lies: hw/versions/v1, whose
    manifest names no build digest. Built here, not taken from the published examples, so a narrowed path
    pattern fails this test even with the prototype example gone."""
    payload = _payload_example("parts", "VersionPartsPayload", 1)
    assert payload["path"] == ".benchhand/sealed/versions/v1"
    payload["path"] = "hw/versions/v1"
    del payload["build_digest"]
    return payload


def test_a_parts_payload_with_per_part_and_assembly_wide_outputs_validates() -> None:
    payload = _payload_example("parts", "VersionPartsPayload")
    assert payload["parts"][0]["outputs"], "the example lists an output built for a part"
    assert payload["assembly_outputs"], "the example lists an assembly-wide output"
    assert {output["present"] for part in payload["parts"] for output in part["outputs"]} | {
        output["present"] for output in payload["assembly_outputs"]
    } == {True, False}
    assert list(violations(PARTS_PAYLOAD, payload)) == []


def test_a_seal_payload_with_every_not_carried_reason_validates() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    assert sorted(entry["reason"] for entry in payload["not_carried"]) == sorted(NOT_CARRIED_REASONS)
    assert list(violations(SEAL_PAYLOAD, payload)) == []


def test_an_unknown_not_carried_reason_is_refused() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["not_carried"][0]["reason"] = "stale_build"
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        ("/not_carried/0/reason", f"{SEAL}#/$defs/not_carried_reason/enum")
    ]


def test_a_changed_input_reason_without_its_changed_inputs_is_refused() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    (entry,) = (entry for entry in payload["not_carried"] if entry["reason"] == "changed_input")
    del entry["changed_inputs"]
    index = payload["not_carried"].index(entry)
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        (f"/not_carried/{index}", f"{SEAL}#/$defs/not_carried_entry/then/required")
    ]


def test_the_not_carried_reasons_are_exactly_the_four_the_spec_names() -> None:
    doc = json.loads((CONTRACTS / "version" / "seal.schema.json").read_text())
    assert set(doc["$defs"]["not_carried_reason"]["enum"]) == NOT_CARRIED_REASONS


def test_a_recovered_seal_lists_the_recovery_steps_it_completed() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    assert payload["recovered"]["completed"] == [
        "claim",
        "carried_checks",
        "managed_files",
        "staging_cleanup",
    ]
    payload["recovered"]["completed"] = ["claim", "staging_cleanup"]
    assert list(violations(SEAL_PAYLOAD, payload)) == []


def test_a_recovery_that_completed_no_step_reports_an_empty_list() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["recovered"]["completed"] = []
    assert list(violations(SEAL_PAYLOAD, payload)) == []


def test_a_recovered_seal_without_its_completed_list_is_refused() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["recovered"].pop("completed", None)
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        ("/recovered", f"{SEAL}#/$defs/recovered_seal/required")
    ]


def test_a_recovery_step_outside_the_closed_set_is_refused() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["recovered"]["completed"] = ["claim", "gc"]
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        ("/recovered/completed/1", f"{SEAL}#/$defs/recovery_step/enum")
    ]


def test_a_recovery_step_is_never_listed_twice() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["recovered"]["completed"] = ["claim", "claim"]
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        ("/recovered/completed", f"{SEAL}#/$defs/recovered_seal/properties/completed/uniqueItems")
    ]


def test_the_recovery_steps_are_exactly_the_four_the_data_model_names() -> None:
    doc = json.loads((CONTRACTS / "version" / "seal.schema.json").read_text())
    assert set(doc["$defs"]["recovery_step"]["enum"]) == RECOVERY_STEPS
    data_model = (Path(__file__).resolve().parents[1] / "specs/003-project-storage/data-model.md").read_text()
    for step in RECOVERY_STEPS:
        assert f"| `{step}` |" in data_model


def test_a_prototype_version_read_where_it_lies_gives_its_parts_with_no_outputs() -> None:
    """FR-005 and FR-050: with record-migration on, version.parts reads a prototype version under hw/versions/,
    whose manifest lists no outputs per part and names no build digest."""
    payload = _prototype_parts_payload()
    assert payload["parts"], "the example lists a part"
    assert all(part["outputs"] == [] for part in payload["parts"])
    assert "build_digest" not in payload
    assert list(violations(PARTS_PAYLOAD, payload)) == []


def test_a_sealed_parts_payload_without_its_build_digest_is_refused() -> None:
    payload = _payload_example("parts", "VersionPartsPayload")
    del payload["build_digest"]
    assert [(found.pointer, found.schema_path) for found in violations(PARTS_PAYLOAD, payload)] == [
        ("", f"{PARTS}#/$defs/VersionPartsPayload/then/required")
    ]


def test_a_prototype_parts_payload_with_a_build_digest_is_refused() -> None:
    payload = _prototype_parts_payload()
    payload["build_digest"] = "f" * 64
    assert [(found.pointer, found.schema_path) for found in violations(PARTS_PAYLOAD, payload)] == [
        ("", f"{PARTS}#/$defs/VersionPartsPayload/else/not")
    ]


def test_version_parts_is_registered_with_the_data_model_descriptor_and_its_payload() -> None:
    """Spec 003 data-model.md, version.parts descriptor: read, no stage gate, sync, no key, phase 3, no flag,
    read-only annotations; the payload is VersionPartsPayload, and the published input carries no x-tool."""
    registry = json.loads((CONTRACTS.parent / "tools" / "registry.json").read_text())
    [entry] = [tool for tool in registry["tools"] if tool["descriptor"]["name"] == "version.parts"]
    descriptor = entry["descriptor"]
    published = json.loads((CONTRACTS / "version" / "parts.schema.json").read_text())

    assert {key: value for key, value in descriptor.items() if key != "description"} == {
        "name": "version.parts",
        "title": "Parts of a sealed version",
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
        "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
    }
    assert descriptor["description"].startswith("Lists the parts of a sealed version")
    assert (entry["input"]["id"], entry["payload"]["id"]) == (PARTS, PARTS_PAYLOAD)
    assert entry["input"]["version"] == entry["payload"]["version"] == published["x-version"]
    assert not {"x-tool", "x-tool-payload"} & set(published)


def test_version_seal_is_registered_with_the_data_model_descriptor_its_key_and_its_payload() -> None:
    """Spec 003 data-model.md, version.seal descriptor: write, seal class, sync-or-job, key field
    idempotency_key, phase 3, no flag, every hint false; the payload is VersionSealPayload (plan-review C6)."""
    registry = json.loads((CONTRACTS.parent / "tools" / "registry.json").read_text())
    [entry] = [tool for tool in registry["tools"] if tool["descriptor"]["name"] == "version.seal"]
    descriptor = entry["descriptor"]
    published = json.loads((CONTRACTS / "version" / "seal.schema.json").read_text())

    assert {key: value for key, value in descriptor.items() if key != "description"} == {
        "name": "version.seal",
        "title": "Seal a version",
        "access": "write",
        "stage_gate_class": "seal",
        "execution_mode": "sync-or-job",
        "idempotency_key": "idempotency_key",
        "phase": 3,
        "annotations": {"read_only": False, "destructive": False, "idempotent": False, "open_world": False},
    }
    assert descriptor["description"].startswith("Seals the latest completed staged build")
    assert (entry["input"]["id"], entry["payload"]["id"]) == (SEAL, SEAL_PAYLOAD)
    assert entry["input"]["version"] == entry["payload"]["version"] == published["x-version"]
    assert not {"x-tool", "x-tool-payload"} & set(published)


def test_the_seal_key_field_is_spec_004_s_idempotency_key_by_reference_alone() -> None:
    """Spec 004 FR-026: the key field takes the jobs contract's IdempotencyKey by $ref, with no copied rule."""
    published = json.loads((CONTRACTS / "version" / "seal.schema.json").read_text())
    key = published["properties"]["idempotency_key"]
    assert {name: value for name, value in key.items() if name != "description"} == {
        "$ref": "../jobs/job.schema.json#/$defs/IdempotencyKey"
    }
    assert "idempotency_key" not in published.get("required", [])


@pytest.mark.parametrize(
    ("key", "accepted"), [("seal:2026-03-02:01", True), (".seal", False), ("k" * 129, False)]
)
def test_a_seal_key_is_checked_by_the_idempotency_key_rules(key: str, accepted: bool) -> None:
    assert (list(violations(SEAL, {"idempotency_key": key})) == []) is accepted


def test_a_seal_never_writes_a_prototype_version_folder() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload["path"] = "hw/versions/v4"
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        ("/path", f"{PARTS}#/$defs/version_folder/pattern")
    ]


def test_an_output_path_with_a_nul_is_refused() -> None:
    payload = _payload_example("parts", "VersionPartsPayload")
    payload["parts"][0]["outputs"][0]["path"] = "build/parts/LMP-0001\u0000.step"
    assert [(found.pointer, found.schema_path) for found in violations(PARTS_PAYLOAD, payload)] == [
        ("/parts/0/outputs/0/path", f"{PARTS}#/$defs/version_output_path/pattern")
    ]


def test_a_changed_input_path_with_a_nul_is_refused() -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    (index,) = (i for i, entry in enumerate(payload["not_carried"]) if entry["reason"] == "changed_input")
    payload["not_carried"][index]["changed_inputs"] = ["design/parts/LMP-0002/part\u0000.yaml"]
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        (
            f"/not_carried/{index}/changed_inputs",
            f"{SEAL}#/$defs/not_carried_entry/properties/changed_inputs/not",
        )
    ]


@pytest.mark.parametrize(
    ("field", "rule"),
    [("carried", "carried_entry/then"), ("not_carried", "not_carried_entry/allOf/0/then")],
)
def test_a_version_is_never_a_staged_check_the_seal_carries_or_leaves(field: str, rule: str) -> None:
    payload = _payload_example("seal", "VersionSealPayload")
    payload[field][0]["kind"] = "versions"
    assert [(found.pointer, found.schema_path) for found in violations(SEAL_PAYLOAD, payload)] == [
        (f"/{field}/0/kind", f"{SEAL}#/$defs/{rule}/properties/kind/not")
    ]


# --- record/decision 2.0.0: approval.manifest_sha256 on a gate decision (spec 005, FR-027, FR-028) ----------

DECISION = "https://benchhand.dev/contracts/record/decision.schema.json"
MANIFEST_SHA256 = "3f" * 32
# The examples record/decision 1.2.1 published, at the stack base of this change (FR-027).
DECISION_EXAMPLES_BEFORE = ("DR-012", "DR-013", "DR-014", "DR-020", "DR-021", "DR-024", "DR-003", "DR-005")


def _decision_examples() -> dict[str, dict[str, Any]]:
    examples = json.loads((CONTRACTS / "record/decision.schema.json").read_text())["examples"]
    return {example["id"]: example for example in examples}


def _approved_gate(**approval: Any) -> dict[str, Any]:
    decision = copy.deepcopy(_decision_examples()["DR-013"])
    decision["approval"].update(approval)
    return decision


def _without_version(decision: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in decision.items() if key != "version"}


def _read_front(front: dict[str, Any]) -> Any:
    text = f"---\n{json.dumps(front)}\n---\n"
    return decision_from_text(f"{front['id']}-layout-freeze.md", text)


@pytest.mark.parametrize("decision_id", DECISION_EXAMPLES_BEFORE)
def test_a_decision_example_without_the_manifest_hash_still_validates(decision_id: str) -> None:
    example = _decision_examples()[decision_id]
    assert "manifest_sha256" not in example.get("approval", {})
    assert violations(DECISION, example) == []


def test_the_decision_examples_hold_a_gate_decision_with_the_manifest_hash() -> None:
    hashed = [
        example
        for example in _decision_examples().values()
        if "manifest_sha256" in example.get("approval", {})
    ]
    assert [(example["kind"], "version" in example) for example in hashed] == [("gate", True)]


def test_a_gate_decision_with_the_manifest_hash_and_a_version_validates() -> None:
    decision = _approved_gate(manifest_sha256=MANIFEST_SHA256)
    assert violations(DECISION, decision) == []
    assert _read_front(decision).id == "DR-013"


def test_a_gate_decision_with_the_manifest_hash_and_no_version_is_refused_as_record_schema() -> None:
    decision = _without_version(_approved_gate(manifest_sha256=MANIFEST_SHA256))
    # The rule is the contrapositive, a gate decision without a version carries no hash, so the refusal points
    # at the approval that holds the hash, not at the root, where the design branch's /kind would win.
    with pytest.raises(RecordSchemaError) as refused:
        _read_front(decision)
    assert [(finding.code, finding.pointer) for finding in refused.value.findings()] == [
        ("record.schema", "/approval")
    ]


@pytest.mark.parametrize("title", ["", "   ", "line one\nline two"])
def test_a_gate_decision_with_an_invalid_title_is_refused_as_record_schema_at_the_title(title: str) -> None:
    # Both oneOf branches pin kind: the gate branch's title error is the one to report, not the design branch's /kind.
    decision = {**_approved_gate(), "title": title}
    assert [violation.pointer for violation in violations(DECISION, decision)] == ["/title"]
    with pytest.raises(RecordSchemaError) as refused:
        _read_front(decision)
    assert [(finding.code, finding.pointer) for finding in refused.value.findings()] == [
        ("record.schema", "/title")
    ]


def test_a_gate_decision_without_the_manifest_hash_needs_no_version() -> None:
    assert violations(DECISION, _without_version(_approved_gate())) == []


@pytest.mark.parametrize("digest", ["3F" * 32, "3f" * 31, "3f" * 33, f"sha256:{'3f' * 32}"])
def test_a_decision_manifest_hash_that_is_not_a_sha256_is_refused(digest: str) -> None:
    decision = _approved_gate(manifest_sha256=digest)
    assert [(found.pointer, found.schema_path) for found in violations(DECISION, decision)] == [
        (
            "/approval/manifest_sha256",
            "https://benchhand.dev/contracts/record/common.schema.json#/$defs/sha256/pattern",
        )
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_decision_validator_agrees_on_the_manifest_hash() -> None:
    hashed = _approved_gate(manifest_sha256=MANIFEST_SHA256)
    instances = [
        _approved_gate(),
        hashed,
        _without_version(_approved_gate()),
        _without_version(hashed),
        _approved_gate(manifest_sha256="3F" * 32),
    ]
    assert ajv_verdicts(VALIDATORS / "record/decision.validate.js", instances) == [
        True,
        True,
        True,
        False,
        False,
    ]


# --- record/decision 2.0.0: a title is one line and refuses every line break (#204 review r2) --------------

# The characters str.splitlines breaks a line at: LF, VT, FF, CR, U+001C to U+001E, NEL, LS and PS.
LINE_BREAKS = "\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029"
TITLE_TEXTS = [
    (f"U+{ord(char):04X}-{where}", text)
    for char in LINE_BREAKS
    for where, text in (
        ("trailing", f"Layout freeze{char}"),
        ("embedded", f"Layout{char}freeze"),
        ("leading", f"{char}Layout freeze"),
    )
] + [("CRLF-trailing", "Layout freeze\r\n")]
TITLE_PROBES = [pytest.param(text, id=label) for label, text in TITLE_TEXTS]
TITLE_KEPT = [
    "Layout\tfreeze of v3",
    "Layout\u00a0freeze of v3",
    "Gelöste Größe für Ünterteil",
    "版本三的布局冻结",
]


def _decision_title_schema() -> dict[str, Any]:
    return json.loads((CONTRACTS / "record/decision.schema.json").read_text())["$defs"]["title"]


def _decision_with_title(title: str) -> dict[str, Any]:
    return copy.deepcopy(_decision_examples()["DR-013"]) | {"title": title}


def _decision_with_person(person: str) -> dict[str, Any]:
    return copy.deepcopy(_decision_examples()["DR-020"]) | {"decision_makers": [person]}


def test_the_decision_title_refuses_exactly_the_line_breaks_of_str_splitlines() -> None:
    # The schema-level prohibition and the pattern's padding classes name one set, the set str.splitlines uses.
    title = _decision_title_schema()
    breaks = re.compile(title["not"]["pattern"])
    refused = {chr(code) for code in range(0x110000) if breaks.search(chr(code))}
    splits = {chr(code) for code in range(0x110000) if len(f"a{chr(code)}a".splitlines()) > 1}
    assert refused == splits == set(LINE_BREAKS)
    padding = f"[^{title['not']['pattern'][1:-1]}]*"
    assert title["pattern"].startswith(f"^{padding}[^") and title["pattern"].endswith(f"]{padding}$")


@pytest.mark.parametrize("text", TITLE_PROBES)
def test_a_gate_decision_title_holding_a_line_break_is_refused_as_record_schema(text: str) -> None:
    decision = _decision_with_title(text)
    # The root oneOf's best match names /kind for any refused gate field (best_match ranks the design branch's
    # kind const first), so the field's pointer is read from the gate branch, where pattern and not both refuse.
    gate = ContractValidator({"$ref": f"{DECISION}#/$defs/gate_decision"}, registry=_registry())
    found = {
        ("/".join(["", *map(str, error.absolute_path)]), error.validator)
        for error in gate.iter_errors(decision)
    }
    assert found == {("/title", "pattern"), ("/title", "not")}
    assert violations(DECISION, decision) != []
    with pytest.raises(RecordSchemaError) as refused:
        _read_front(decision)
    assert {finding.code for finding in refused.value.findings()} == {"record.schema"}
    with pytest.raises(ValidationError):
        DecisionFront.model_validate(decision)


@pytest.mark.parametrize("char", list(LINE_BREAKS))
def test_a_design_decision_person_holding_a_line_break_is_refused(char: str) -> None:
    decision = _decision_with_person(f"A.{char}Owner")
    assert {violation.pointer for violation in violations(DECISION, decision)} == {"/decision_makers/0"}
    with pytest.raises(ValidationError):
        DecisionFront.model_validate(decision)


@pytest.mark.parametrize("text", TITLE_KEPT)
def test_a_decision_title_with_a_tab_a_no_break_space_or_unicode_letters_still_validates(text: str) -> None:
    assert violations(DECISION, _decision_with_title(text)) == []
    assert violations(DECISION, _decision_with_person(text)) == []
    DecisionFront.model_validate(_decision_with_title(text))
    DecisionFront.model_validate(_decision_with_person(text))


@pytest.mark.parametrize("decision_id", sorted(_decision_examples()))
def test_every_decision_example_still_validates_under_the_one_line_title(decision_id: str) -> None:
    assert violations(DECISION, _decision_examples()[decision_id]) == []


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the generated Ajv validator")
def test_the_ajv_decision_validator_refuses_every_line_break_in_a_title_or_a_person() -> None:
    refused = [_decision_with_title(text) for _, text in TITLE_TEXTS]
    refused += [_decision_with_person(f"A.{char}Owner") for char in LINE_BREAKS]
    kept = [_decision_with_title(text) for text in TITLE_KEPT] + [
        _decision_with_person(text) for text in TITLE_KEPT
    ]
    verdicts = ajv_verdicts(VALIDATORS / "record/decision.validate.js", refused + kept)
    labels = [label for label, _ in TITLE_TEXTS] + [f"person-U+{ord(char):04X}" for char in LINE_BREAKS]
    assert [label for label, ok in zip(labels, verdicts, strict=False) if ok] == []
    assert verdicts == [False] * len(refused) + [True] * len(kept)


# --- record/manufacturing-capabilities: a calibration's samples and revision (spec 005, FR-018, FR-046) ----

CAPABILITIES = documents.manufacturing("capabilities")
CAPABILITIES_ID = "https://benchhand.dev/contracts/record/manufacturing-capabilities.schema.json"
CAPABILITY_EXAMPLES = CONTRACTS.parent / "examples/record/manufacturing-capabilities.examples.json"
DATASHEET = "https://example.invalid/tst-datasheet.pdf"


def _calibration(
    source: dict[str, Any],
    *,
    samples: int | None = None,
    characteristic: str = "min_wall",
    limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A calibration of the example profile's material, min_wall unless given, with `samples` only when it is
    given."""
    result: dict[str, Any] = {"limits": limits or {"lower": 0.8, "upper": 1.0, "units": "mm"}}
    if samples is not None:
        result["samples"] = samples
    return {
        "id": f"{characteristic}_calibration",
        "characteristic": characteristic,
        "scope": {"material": "petg"},
        "result": result,
        "source": source,
        "date": "2026-01-01",
    }


def _supplier(**fields: Any) -> dict[str, Any]:
    return {"kind": "supplier", "reference": "TST supplier design guide", **fields}


def _published(**fields: Any) -> dict[str, Any]:
    return {"url": DATASHEET, "accessed": "2026-01-01", **fields}


def _capabilities(*calibrations: dict[str, Any]) -> dict[str, Any]:
    """The contract's root example, a Bambu Lab H2D profile, holding `calibrations` in its first profile."""
    cases = json.loads(CAPABILITY_EXAMPLES.read_text())["cases"]
    document = copy.deepcopy(next(case for case in cases if case["schema_id"] == CAPABILITIES_ID)["valid"][0])
    document["profiles"][0]["calibrations"] = list(calibrations)
    return document


def _schema_findings(document: dict[str, Any]) -> list[tuple[str, str | None]]:
    """The record service's findings on capabilities.yaml holding `document`: each code and pointer."""
    try:
        check_document(CAPABILITIES, document)
    except RecordSchemaError as error:
        return [(finding.code, finding.pointer) for finding in error.findings()]
    return []


COUPON = {
    "kind": "calibration",
    "reference": "TST calibration coupon",
    "url": DATASHEET,
    "accessed": "2026-01-01",
}
MEASURED = _calibration(COUPON, samples=5)


def test_a_supplier_calibration_with_a_url_a_revision_and_a_date_and_no_samples_validates() -> None:
    """FR-018: a supplier's published figure needs no sample count and no uncertainty."""
    calibration = _calibration(_supplier(**_published(revision="rev C")))
    assert "uncertainty" not in calibration["result"]
    assert _schema_findings(_capabilities(MEASURED, calibration)) == []


def test_a_supplier_calibration_with_a_frozen_artifact_and_no_samples_validates() -> None:
    """FR-018: the published document may be a frozen artifact in place of a url."""
    source = _supplier(revision="2026-03", artifact="manufacturing/sources/guide.pdf", sha256="a" * 64)
    assert _schema_findings(_capabilities(_calibration(source))) == []


def test_a_supplier_calibration_without_samples_or_revision_is_refused_at_that_calibration() -> None:
    """A calibration without samples must name the document's revision; the finding points into the second
    calibration, the one that breaks the rule, at its source."""
    document = _capabilities(MEASURED, _calibration(_supplier(**_published())))
    assert _schema_findings(document) == [("record.schema", "/profiles/0/calibrations/1/source")]
    assert [(found.pointer, found.schema_path) for found in violations(CAPABILITIES_ID, document)] == [
        (
            "/profiles/0/calibrations/1/source",
            f"{CAPABILITIES_ID}#/$defs/calibration/allOf/8/then/properties/source/required",
        )
    ]


MEASURED_KINDS = {
    "calibration": _published(),
    "test": _published(),
    "datasheet": _published(),
    "estimate": {"reason": "TST scaled from a similar machine"},
    "user": {"origin": "TST operator"},
}


@pytest.mark.parametrize("kind", MEASURED_KINDS, ids=MEASURED_KINDS.keys())
def test_a_non_supplier_calibration_without_samples_is_refused_even_with_a_revision(kind: str) -> None:
    """Only a supplier calibration may omit its sample count; a revision doesn't stand in for one."""
    source = {"kind": kind, "reference": "TST source", "revision": "rev C", **MEASURED_KINDS[kind]}
    document = _capabilities(_calibration(source))
    assert _schema_findings(document) == [("record.schema", "/profiles/0/calibrations/0/result")]


def test_a_supplier_calibration_with_samples_and_no_revision_validates_as_before() -> None:
    """FR-018 and FR-046: the legacy supplier calibration, with a sample count and no revision, stays valid."""
    calibration = _calibration(_supplier(**_published()), samples=3)
    assert _schema_findings(_capabilities(calibration)) == []


PRIOR_CALIBRATIONS = {
    "overhang_coupon": ("overhang_angle", {"lower": 45.0, "upper": 50.0, "units": "deg"}),
    "bridge_coupon": ("bridge_span", {"lower": 5.0, "upper": 6.0, "units": "mm"}),
    "wall_coupon": ("min_wall", {"lower": 1.2, "upper": 1.6, "units": "mm"}),
    "pin_coupon": ("min_feature", {"lower": 2.0, "upper": 2.4, "units": "mm"}),
    "bed_contact_coupon": ("min_bed_contact_area", {"lower": 20.0, "upper": 25.0, "units": "mm2"}),
}
"""The oracle's calibrations (reference/skills/cad-design/tests/mfg_corpus/fixtures/test_capabilities.yaml):
each id, its characteristic and its limits; every one has 5 samples and a calibration source."""


def test_every_calibration_that_validated_before_still_validates() -> None:
    """FR-046: the oracle's measured calibrations, and the contract's own examples, keep their verdict."""
    calibrations = [
        {
            **_calibration(COUPON, samples=5, characteristic=characteristic, limits=limits),
            "id": identifier,
        }
        for identifier, (characteristic, limits) in PRIOR_CALIBRATIONS.items()
    ]
    assert _schema_findings(_capabilities(*calibrations)) == []
    for case in json.loads(CAPABILITY_EXAMPLES.read_text())["cases"]:
        for instance in case["valid"]:
            assert violations(case["schema_id"], instance) == [], case["schema_id"]


CALIBRATION_VERDICTS = [
    (_calibration(_supplier(**_published(revision="rev C"))), True),
    (_calibration(_supplier(**_published()), samples=3), True),
    (MEASURED, True),
    (_calibration(_supplier(**_published())), False),
    (_calibration({**COUPON, "revision": "rev C"}), False),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_capabilities_validator_agrees_on_each_calibration() -> None:
    instances = [_capabilities(calibration) for calibration, _ in CALIBRATION_VERDICTS]
    assert [violations(CAPABILITIES_ID, instance) == [] for instance in instances] == [
        valid for _, valid in CALIBRATION_VERDICTS
    ]
    assert ajv_verdicts(VALIDATORS / "record/manufacturing-capabilities.validate.js", instances) == [
        valid for _, valid in CALIBRATION_VERDICTS
    ]


# --- record/product: the identity group (spec 005, FR-023 to FR-026) and the storage booleans (FR-087) -------

PRODUCT = "https://benchhand.dev/contracts/record/product.schema.json"
LINE_PATTERN = "https://benchhand.dev/contracts/record/common.schema.json#/$defs/line/pattern"
LINE_NOT = "https://benchhand.dev/contracts/record/common.schema.json#/$defs/line/not"
IDENTITY = {
    "title": "TST bracket",
    "maker": "TST Works",
    "contact": "tst@example.invalid",
    "licensor": "TST Foundation",
}


def _product_example(identifier: str) -> dict[str, Any]:
    examples = json.loads((CONTRACTS / "record/product.schema.json").read_text())["examples"]
    return copy.deepcopy(next(example for example in examples if example["id"] == identifier))


def _product(**identity: Any) -> dict[str, Any]:
    """The contract's minimal example, holding `identity` as given."""
    return {**_product_example("example-product"), "identity": identity}


def _product_violations(instance: dict[str, Any]) -> list[tuple[str, str]]:
    return [(found.pointer, found.schema_path) for found in violations(PRODUCT, instance)]


def test_a_product_with_the_four_identity_fields_validates() -> None:
    assert _product_violations(_product(**IDENTITY)) == []


def test_a_product_without_identity_validates() -> None:
    """FR-024: an absent identity means unknown, not invalid."""
    product = _product_example("example-product")
    assert "identity" not in product
    assert _product_violations(product) == []


IDENTITY_REFUSED = {
    **{
        f"blank-{field}": ({**IDENTITY, field: " \t\u00a0"}, f"/identity/{field}", (LINE_PATTERN,))
        for field in IDENTITY
    },
    "empty-maker": ({**IDENTITY, "maker": ""}, "/identity/maker", (LINE_PATTERN,)),
    "two-line-maker": (
        {**IDENTITY, "maker": "TST Works\nTST Labs"},
        "/identity/maker",
        (LINE_PATTERN, LINE_NOT),
    ),
    "maker-with-a-final-newline": (
        {**IDENTITY, "maker": "TST Works\n"},
        "/identity/maker",
        (LINE_PATTERN, LINE_NOT),
    ),
    "unknown-key": (
        {**IDENTITY, "website": "https://example.invalid"},
        "/identity",
        (f"{PRODUCT}#/properties/identity/additionalProperties",),
    ),
}


@pytest.mark.parametrize(
    ("identity", "pointer", "schema_paths"), IDENTITY_REFUSED.values(), ids=IDENTITY_REFUSED.keys()
)
def test_the_product_schema_refuses_an_identity(
    identity: dict[str, Any], pointer: str, schema_paths: tuple[str, ...]
) -> None:
    assert _product_violations(_product(**identity)) == [(pointer, path) for path in schema_paths]


# --- record/product 1.4.0: identity.legal_owner, the ISO 7200 title block's legal owner (bhn-aq7de) --------------


def test_the_product_schema_is_1_4_0_for_the_legal_owner() -> None:
    assert json.loads((CONTRACTS / "record/product.schema.json").read_text())["x-version"] == "2.0.0"


def test_a_product_identity_takes_a_legal_owner() -> None:
    assert _product_violations(_product(**IDENTITY, legal_owner="TST Holdings B.V.")) == []


def test_a_product_identity_takes_a_legal_owner_alone() -> None:
    assert _product_violations(_product(legal_owner="TST Holdings B.V.")) == []


LEGAL_OWNER_REFUSED = {
    "blank": (" \t\u00a0", (LINE_PATTERN,)),
    "empty": ("", (LINE_PATTERN,)),
    "two-lines": ("TST Holdings\nTST Labs", (LINE_PATTERN, LINE_NOT)),
}


@pytest.mark.parametrize(
    ("legal_owner", "schema_paths"), LEGAL_OWNER_REFUSED.values(), ids=LEGAL_OWNER_REFUSED.keys()
)
def test_the_product_schema_refuses_a_legal_owner_that_is_not_one_line(
    legal_owner: str, schema_paths: tuple[str, ...]
) -> None:
    assert _product_violations(_product(**IDENTITY, legal_owner=legal_owner)) == [
        ("/identity/legal_owner", path) for path in schema_paths
    ]


def test_the_product_model_reads_the_legal_owner() -> None:
    product = Product.model_validate(_product(legal_owner="TST Holdings B.V."))
    assert product.identity is not None
    assert product.identity.legal_owner == "TST Holdings B.V."


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_product_validator_agrees_on_the_legal_owner() -> None:
    valid = [_product(**IDENTITY, legal_owner="TST Holdings B.V."), _product(legal_owner="TST Holdings B.V.")]
    refused = [_product(**IDENTITY, legal_owner=value) for value, _ in LEGAL_OWNER_REFUSED.values()]
    assert ajv_verdicts(VALIDATORS / "record/product.validate.js", [*valid, *refused]) == [
        True,
        True,
        False,
        False,
        False,
    ]


# Every line break str.splitlines splits on: LF, VT, FF, CR, U+001C to U+001E, NEL, LS and PS. Common.line refuses
# each one wherever it stands (spec 005, FR-025).
LINE_BREAKS = "\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029"
LINE_BREAK_PLACES = {"trailing": "TST Works{}", "embedded": "TST{}Works", "leading": "{}TST Works"}
LINE_BREAK_CASES = {
    f"{field}-{place}-U+{ord(char):04X}": (field, value.format(char))
    for field in ("maker", "contact")
    for place, value in LINE_BREAK_PLACES.items()
    for char in LINE_BREAKS
} | {"maker-trailing-CRLF": ("maker", "TST Works\r\n")}
LINE_KEPT = {
    "tab-inside": "TST\tWorks",
    "no-break-space-inside": "TST\u00a0Works",
    "unicode-letters": "Ærø Værksted",
}


def test_the_product_line_break_set_is_the_one_str_splitlines_splits_on() -> None:
    assert {chr(code) for code in range(0x110000) if len(f"a{chr(code)}a".splitlines()) == 2} == set(
        LINE_BREAKS
    )


def _line_break_class(pattern: str) -> set[str]:
    """The characters of [...] or [^...] `pattern` holds, read by the Python engine over the break candidates."""
    return {char for char in LINE_BREAKS + "a \t" if re.fullmatch(pattern, char)}


def test_the_product_line_pattern_and_its_prohibition_read_the_same_break_set() -> None:
    line = json.loads((CONTRACTS / "record/common.schema.json").read_text())["$defs"]["line"]
    padding = re.fullmatch(r"\^(\[\^[^]]*\])\*(\[\^[^]]*\])(\[\^[^]]*\])\*\$", line["pattern"])
    assert padding is not None, line["pattern"]
    leading, nonblank, trailing = padding.groups()
    assert leading == trailing
    assert _line_break_class(leading) == {"a", " ", "\t"}
    assert _line_break_class(nonblank) == {"a"}
    assert _line_break_class(line["not"]["pattern"]) == set(LINE_BREAKS)


def _product_schema_findings(product: dict[str, Any]) -> list[tuple[str, str | None]]:
    """The record service's findings on product.yaml holding `product`: each code and pointer."""
    try:
        check_document(documents.PRODUCT, product)
    except RecordSchemaError as error:
        return [(finding.code, finding.pointer) for finding in error.findings()]
    return []


@pytest.mark.parametrize(("field", "value"), LINE_BREAK_CASES.values(), ids=LINE_BREAK_CASES.keys())
def test_a_product_identity_field_holding_a_line_break_is_refused(field: str, value: str) -> None:
    product = _product(**{**IDENTITY, field: value})
    assert {pointer for pointer, _ in _product_violations(product)} == {f"/identity/{field}"}
    assert set(_product_schema_findings(product)) == {("record.schema", f"/identity/{field}")}


@pytest.mark.parametrize("value", LINE_KEPT.values(), ids=LINE_KEPT.keys())
def test_a_product_identity_field_of_one_line_validates(value: str) -> None:
    product = _product(**{**IDENTITY, "maker": value})
    assert _product_violations(product) == []
    assert _product_schema_findings(product) == []


def test_a_product_profile_without_storage_results_in_git_validates() -> None:
    """FR-087: recording no longer writes the boolean, so a profile without it is a valid profile."""
    product = _product_example("lamp-arm")
    product["flow"]["profile"].pop("storage_results_in_git", None)
    product["flow"]["profile"]["asked"].pop("storage_results_in_git", None)
    assert _product_violations(product) == []


def test_the_product_profile_example_no_longer_carries_the_storage_booleans() -> None:
    product = _product_example("lamp-arm")
    assert "storage_results_in_git" not in product["flow"]["profile"]
    assert "results_in_git" not in product["storage"]


def test_the_legacy_product_example_with_both_storage_booleans_validates() -> None:
    product = _product_example("legacy-storage-booleans")
    assert product["flow"]["profile"]["storage_results_in_git"] is True
    assert product["storage"] == {"results_in_git": True}
    assert _product_violations(product) == []


def _as_published_at_the_stack_base(lamp_arm: dict[str, Any]) -> dict[str, Any]:
    """The lamp-arm example as record/product 1.2.1 published it: no identity, and both storage booleans false."""
    product = copy.deepcopy(lamp_arm)
    del product["identity"]
    product["flow"]["profile"]["storage_results_in_git"] = False
    product["flow"]["profile"]["asked"]["storage_results_in_git"] = "user"
    product["storage"] = {"results_in_git": False, **product["storage"]}
    return product


def test_every_product_example_published_before_still_validates() -> None:
    """FR-046: the two examples record/product published before this change keep their verdict."""
    before = [
        _product_example("example-product"),
        _as_published_at_the_stack_base(_product_example("lamp-arm")),
    ]
    assert [_product_violations(product) for product in before] == [[], []]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_product_validator_agrees_on_each_identity() -> None:
    valid = [
        _product(**IDENTITY),
        _product_example("example-product"),
        *(_product(**{**IDENTITY, "maker": value}) for value in LINE_KEPT.values()),
    ]
    refused = [
        *(_product(**identity) for identity, _, _ in IDENTITY_REFUSED.values()),
        *(_product(**{**IDENTITY, field: value}) for field, value in LINE_BREAK_CASES.values()),
    ]
    assert ajv_verdicts(VALIDATORS / "record/product.validate.js", [*valid, *refused]) == [True] * len(
        valid
    ) + [False] * len(refused)

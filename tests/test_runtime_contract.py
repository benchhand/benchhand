# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report: common/runtime's RuntimeReport and tool/provenance 0.3.0's ProvenanceProvider.runtime
(spec 015, FR-033 and FR-050; research R13; bead bhn-jo67)."""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import ProvenanceStamp, violations
from benchhand_contracts.models.common.runtime_schema import RuntimeReport

BASE = "https://benchhand.dev/contracts"
PROVENANCE_ID = f"{BASE}/tool/provenance.schema.json"
RUNTIME_REPORT_ID = f"{BASE}/common/runtime.schema.json#/$defs/RuntimeReport"
RUNTIME_REPORT_REF = "../common/runtime.schema.json#/$defs/RuntimeReport"
SCHEMAS = files("benchhand_contracts") / "schemas"
REPO_ROOT = Path(__file__).resolve().parents[1]
PROVENANCE_AJV_VALIDATOR = REPO_ROOT / "ui" / "shared" / "contracts" / "tool" / "provenance.validate.js"
AJV_READY = (
    shutil.which("node") is not None and (REPO_ROOT / "ui" / "shared" / "node_modules" / "ajv").is_dir()
)

FREECAD_REPORT: dict[str, Any] = {
    "name": "freecad",
    "version": "1.0.2",
    "addons": [
        {
            "url": "https://github.com/shaise/FreeCAD_FastenersWB",
            "commit": "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
        },
        {
            "url": "https://github.com/shaise/FreeCAD_SheetMetal",
            "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
        },
    ],
}

STAMP: dict[str, Any] = {
    "unknown_tool": True,
    "benchhand_version": "0.3.0",
    "inputs": [],
    "providers": [
        {
            "name": "cad-app-freecad",
            "version": "1.0.0",
            "code_sha256": "a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8",
            "runtime": FREECAD_REPORT,
        }
    ],
    "cached": False,
}


def _schema(path: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / f"{path}.schema.json").read_text())


def _stamp() -> dict[str, Any]:
    return copy.deepcopy(STAMP)


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def test_a_stamp_round_trips_freecads_version_and_addon_commits() -> None:
    assert _schema("tool/provenance")["x-version"] == "0.4.0"
    assert violations(PROVENANCE_ID, _stamp()) == []

    stamp = ProvenanceStamp.model_validate(_stamp())
    runtime = stamp.root.providers[0].runtime
    assert runtime is not None
    assert (runtime.name, runtime.version) == ("freecad", "1.0.2")
    assert [(str(addon.url), str(addon.commit)) for addon in runtime.addons] == [
        ("https://github.com/shaise/FreeCAD_FastenersWB", "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382"),
        ("https://github.com/shaise/FreeCAD_SheetMetal", "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c"),
    ]
    assert stamp.model_dump(mode="json", by_alias=True, exclude_none=True) == STAMP


def test_the_runtime_report_round_trips_on_its_own() -> None:
    assert _schema("common/runtime")["x-version"] == "0.2.0"
    assert violations(RUNTIME_REPORT_ID, FREECAD_REPORT) == []
    report = RuntimeReport.model_validate(FREECAD_REPORT)
    assert report.model_dump(mode="json", by_alias=True, exclude_none=True) == FREECAD_REPORT


def test_the_ajv_validator_accepts_a_stamp_with_a_runtime_report() -> None:
    if not AJV_READY:
        pytest.skip("needs node and `pnpm install` in ui/")
    bad = _stamp()
    bad["providers"][0]["runtime"]["addons"][0]["commit"] = "e1f0d9c"
    assert ajv_verdicts(PROVENANCE_AJV_VALIDATOR, [STAMP, bad]) == [True, False]


def test_a_provider_without_a_runtime_report_is_still_valid() -> None:
    stamp = _stamp()
    del stamp["providers"][0]["runtime"]
    assert violations(PROVENANCE_ID, stamp) == []


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        (lambda r: r.update(version=""), "/providers/0/runtime/version"),
        (lambda r: r.pop("version"), "/providers/0/runtime"),
        (lambda r: r.pop("addons"), "/providers/0/runtime"),
        (lambda r: r.update(pins=["1.0.2"]), "/providers/0/runtime"),
        (lambda r: r["addons"][0].update(commit="e1f0d9c"), "/providers/0/runtime/addons/0/commit"),
        (lambda r: r["addons"][0].update(commit="main"), "/providers/0/runtime/addons/0/commit"),
        (
            lambda r: r["addons"][1].update(url="https://token@github.com/shaise/FreeCAD_SheetMetal"),
            "/providers/0/runtime/addons/1/url",
        ),
    ],
    ids=["empty version", "no version", "no addons", "extra field", "short commit", "branch", "userinfo url"],
)
def test_a_broken_runtime_report_is_refused(change: Any, pointer: str) -> None:
    stamp = _stamp()
    change(stamp["providers"][0]["runtime"])
    assert set(_pointers(PROVENANCE_ID, stamp)) == {pointer}


def _properties_named(node: Any, name: str) -> Iterator[Any]:
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict) and name in properties:
            yield properties[name]
        for value in node.values():
            yield from _properties_named(value, name)
    elif isinstance(node, list):
        for value in node:
            yield from _properties_named(value, name)


def test_every_runtime_field_refers_to_the_one_runtime_report() -> None:
    schema_files = sorted(Path(str(SCHEMAS)).rglob("*.schema.json"))
    defining = sorted(
        str(path.relative_to(Path(str(SCHEMAS))))
        for path in schema_files
        if "RuntimeReport" in json.loads(path.read_text()).get("$defs", {})
    )
    assert defining == ["common/runtime.schema.json"]

    runtime_fields = {
        str(path.relative_to(Path(str(SCHEMAS)))): [field.get("$ref") for field in fields]
        for path in schema_files
        if (fields := list(_properties_named(json.loads(path.read_text()), "runtime")))
    }
    assert runtime_fields == {
        "provider/protocol.schema.json": [RUNTIME_REPORT_REF],
        # The part key's `runtime` is the provider's environment key (a digest of its runtime report), not a copy
        # of the report, so it refers to the digest type and never defines the report's shape.
        "store/part-key.schema.json": ["../provider/protocol.schema.json#/$defs/Sha256"],
        "tool/provenance.schema.json": [RUNTIME_REPORT_REF],
    }
    assert _schema("common/runtime")["$defs"]["RuntimeReport"]["properties"]["addons"]["items"] == {
        "$ref": "#/$defs/RuntimeAddon"
    }


ANNOTATIONS = {"description", "title", "$comment", "examples", "x-version"}


def _dereferenced(node: Any, base: str) -> Any:
    """`node` with every `$ref` replaced by its target and every annotation removed: what is left is the
    validation rules, which is what two shapes must share to be equal."""
    if isinstance(node, list):
        return [_dereferenced(each, base) for each in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        file, _, fragment = node["$ref"].partition("#")
        target_file = (Path(base).parent / file).resolve() if file else Path(base)
        target: Any = json.loads(target_file.read_text())
        for part in fragment.strip("/").split("/") if fragment else ():
            target = target[part]
        siblings = {key: value for key, value in node.items() if key != "$ref"}
        return _dereferenced({**target, **siblings}, str(target_file))
    return {key: _dereferenced(value, base) for key, value in node.items() if key not in ANNOTATIONS}


def _addon_rules(file: str, name: str) -> Any:
    path = Path(str(SCHEMAS / f"{file}.schema.json"))
    return _dereferenced({"$ref": f"{path.name}#/$defs/{name}"}, str(path))


def test_the_runtime_addon_is_the_manifests_freecad_addon() -> None:
    """RuntimeAddon is declared in common/runtime because the manifest refers to the protocol, which refers to the
    runtime report: a reference back to the manifest would close a cycle. The two shapes stay equal in every
    validation rule, through the references each reaches its url and commit by."""
    runtime = _addon_rules("common/runtime", "RuntimeAddon")
    manifest = _addon_rules("provider/manifest", "FreecadAddon")
    assert runtime == manifest
    # The comparison is not vacuous: the url and the commit are the rules, not bare references.
    assert runtime["required"] == ["url", "commit"]
    assert runtime["additionalProperties"] is False
    assert runtime["properties"]["commit"]["pattern"] == "^[0-9a-f]{40}$"
    assert runtime["properties"]["url"] == _dereferenced(
        {"$ref": "url.schema.json#/$defs/https_url"}, str(Path(str(SCHEMAS / "common" / "x")))
    )

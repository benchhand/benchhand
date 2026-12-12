# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow/migration 0.1.0: the arguments of flow.migrate and its result, the preview of the move to the hybrid
profile (spec 001, FR-075). A section the engine can't show holds no value, never an empty list, and an apply
names the digest of the preview it applies."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations

BASE = "https://benchhand.github.io/benchhand/contracts"
MIGRATION_ID = f"{BASE}/flow/migration.schema.json"
RESULT_ID = f"{MIGRATION_ID}#/$defs/MigrationResult"
SECTIONS = ("phase", "commitments", "states", "failed_versions", "expected_checks")


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/migration.schema.json").read_text())


def _ready() -> dict[str, Any]:
    return copy.deepcopy(_schema()["$defs"]["MigrationResult"]["examples"][0])


def _incomplete() -> dict[str, Any]:
    return copy.deepcopy(_schema()["$defs"]["MigrationResult"]["examples"][1])


def _tool() -> dict[str, Any]:
    registry = json.loads((files("benchhand_contracts") / "tools" / "registry.json").read_text())
    [entry] = [entry for entry in registry["tools"] if entry["descriptor"]["name"] == "flow.migrate"]
    return entry


@pytest.mark.parametrize("section", SECTIONS)
def test_an_unavailable_section_holds_no_value_and_an_available_one_holds_its_value(section: str) -> None:
    result = _incomplete()
    result["preview"][section] = {"available": False, "value": []}
    assert violations(RESULT_ID, result) != []
    result["preview"][section] = {"available": True}
    assert violations(RESULT_ID, result) != []
    result["preview"][section] = {"available": False}
    assert violations(RESULT_ID, result) == []


@pytest.mark.parametrize("section", SECTIONS)
def test_a_ready_preview_shows_every_section(section: str) -> None:
    result = _ready()
    assert violations(RESULT_ID, result) == []
    result["preview"][section] = {"available": False}
    assert violations(RESULT_ID, result) != []
    result["preview"]["status"] = "incomplete"
    assert violations(RESULT_ID, result) == []


def test_an_apply_needs_the_previews_digest() -> None:
    assert violations(MIGRATION_ID, {"apply": True}) != []
    assert violations(MIGRATION_ID, {"apply": True, "preview_sha256": "a" * 64}) == []
    assert violations(MIGRATION_ID, {}) == []


def test_the_shared_shapes_are_refs_to_their_owners() -> None:
    defs = _schema()["$defs"]
    assert defs["MigrationPreview"]["properties"]["findings"]["items"] == {
        "$ref": "../common/finding.schema.json"
    }
    assert defs["PhaseSection"]["properties"]["value"] == {"$ref": "flow.schema.json#/$defs/FlowPhase"}
    assert defs["CommitmentsSection"]["properties"]["value"]["items"] == {
        "$ref": "../record/product.schema.json#/$defs/commitment"
    }
    assert defs["JudgedCommitments"]["properties"]["states"]["items"] == {
        "$ref": "activation.schema.json#/$defs/CommitmentFacts"
    }


def test_the_descriptor_is_a_write_tool_behind_its_flag() -> None:
    entry = _tool()
    descriptor = entry["descriptor"]
    assert (descriptor["access"], descriptor["stage_gate_class"], descriptor["execution_mode"]) == (
        "write",
        "none",
        "sync",
    )
    assert descriptor["flag"] == "flow-migration"
    assert descriptor["annotations"] == {
        "read_only": False,
        "destructive": False,
        "idempotent": True,
        "open_world": False,
    }
    assert entry["input"] == {"id": MIGRATION_ID, "version": "0.1.1"}
    assert entry["payload"] == {"id": RESULT_ID, "version": "0.1.1"}

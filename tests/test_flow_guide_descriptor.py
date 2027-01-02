# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow.guide's descriptor, the flowGuideTool const on flow/guide's GuideRequest, as the generated registry and the
capability catalogue hold it (spec 008, B7; data-model.md, "The two tool descriptors"; spec 001 FR-052; lead
decision 001-Q2 / 008-Q1)."""

from __future__ import annotations

import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.checks import check_catalogue
from capability_catalogue.cli import CATALOGUE_FILE

CONTRACTS = "https://benchhand.dev/contracts/"
TOOLS = files("benchhand_contracts") / "tools"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"
TYPESPEC = REPO_ROOT / "contracts" / "flow" / "guide.tsp"
"""The one source of the descriptor and the request: the registry and the input schema are generated from it."""
_DESCRIPTION = re.compile(
    r'^const flowGuideTool\b.*?^  description: ("(?:[^"\\\n]|\\.)*"),$', re.MULTILINE | re.DOTALL
)
_REQUEST = re.compile(r"^model GuideRequest \{\n(.*?)^\}", re.MULTILINE | re.DOTALL)
_FIELD = re.compile(r"^  ([a-z_]+)\??:", re.MULTILINE)


def _declared_description() -> str:
    """The description ``flowGuideTool`` declares in the TypeSpec, a JSON-compatible string literal."""
    found = _DESCRIPTION.search(TYPESPEC.read_text(encoding="utf-8"))
    assert found is not None, "the TypeSpec declares no flowGuideTool description"
    return str(json.loads(found[1]))


def _declared_fields() -> list[str]:
    """The fields of ``GuideRequest`` in the TypeSpec, in declaration order."""
    found = _REQUEST.search(TYPESPEC.read_text(encoding="utf-8"))
    assert found is not None, "the TypeSpec declares no GuideRequest"
    return _FIELD.findall(found[1])


def _entry() -> dict[str, Any]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    [entry] = [tool for tool in registry["tools"] if tool["descriptor"]["name"] == "flow.guide"]
    return entry


def test_the_registry_holds_flow_guide_as_a_sync_read_tool_of_phase_3_with_no_flag_or_key() -> None:
    descriptor = _entry()["descriptor"]

    assert {key: value for key, value in descriptor.items() if key not in ("description", "annotations")} == {
        "name": "flow.guide",
        "title": "Guide for the current stage",
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
        "v8_layout": True,
    }


def test_flow_guide_is_read_only_not_destructive_idempotent_and_closed_world() -> None:
    assert _entry()["descriptor"]["annotations"] == {
        "read_only": True,
        "destructive": False,
        "idempotent": True,
        "open_world": False,
    }


def test_flow_guide_takes_the_guide_request_and_returns_the_guide_payload() -> None:
    entry = _entry()
    # The version is the generated schema's own x-version, so a contract bump needs no edit here.
    version = json.loads(
        (files("benchhand_contracts") / "schemas" / "flow" / "guide.schema.json").read_text()
    )["x-version"]

    assert entry["input"] == {"id": f"{CONTRACTS}flow/guide.schema.json", "version": version}
    assert entry["payload"] == {
        "id": f"{CONTRACTS}flow/guide.schema.json#/$defs/GuidePayload",
        "version": version,
    }
    assert (entry["input_schema"], entry["output_schema"]) == (
        "flow.guide.input.schema.json",
        "flow.guide.output.schema.json",
    )


def test_the_description_is_the_data_models_and_states_no_record_precondition() -> None:
    # Lead decision 001-Q2 / 008-Q1: the guide answers without an open project (FR-020), so FR-052's
    # "Needs a valid record" is gone.
    description = _entry()["descriptor"]["description"]

    assert description == _declared_description()
    assert "Needs a valid record" not in description


def test_the_flow_guide_descriptor_passes_spec_011s_descriptor_check() -> None:
    entry = _entry()
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema["properties"]),
        entry["payload"]["id"],
    )

    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


def test_the_input_schema_holds_each_field_the_typespec_declares_and_describes_it() -> None:
    """The request's fields are the TypeSpec model's, in its order, and each one tells the agent what it is for."""
    input_schema = json.loads((TOOLS / _entry()["input_schema"]).read_text())
    fields = _declared_fields()

    assert fields, "no field parsed from the TypeSpec"
    assert list(input_schema["properties"]) == fields
    assert input_schema["additionalProperties"] is False
    assert [name for name, each in input_schema["properties"].items() if not each.get("description")] == []


def test_the_catalogue_names_flow_guides_input_and_output_and_agrees_with_the_registry() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    [tool] = [tool for tool in catalogue.tools if tool["name"] == "flow.guide"]
    entry = _entry()

    assert (tool["input"], tool["output"]) == (
        "flow/guide.schema.json",
        "flow/guide.schema.json#/$defs/GuidePayload",
    )
    assert (CONTRACTS + tool["input"], CONTRACTS + tool["output"]) == (
        entry["input"]["id"],
        entry["payload"]["id"],
    )
    assert tool["source"]["kind"] == "contract"
    assert tool["source"]["ref"].startswith("contracts/flow/guide.tsp")
    assert check_catalogue(catalogue, REPO_ROOT) == []

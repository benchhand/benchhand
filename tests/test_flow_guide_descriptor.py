# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""flow.guide's descriptor, the flowGuideTool const on flow/guide's GuideRequest, as the generated registry and the
capability catalogue hold it (spec 008, B7; data-model.md, "The two tool descriptors"; spec 001 FR-052; lead
decision 001-Q2 / 008-Q1)."""

from __future__ import annotations

import json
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
DESCRIPTION = (
    "Returns the guidance of a stage, which is the project's current one unless a stage is asked for. For the"
    " current stage it gives the stage and its goal, the steps for a role, the tools relevant now, the open"
    " gates with what each needs, the stages flow.advance may move to, and the next action. For another stage,"
    " or with no project open, it gives reference guidance, marked reference: the stage's goal, the steps for a"
    " role and the tools its guide lists, with no open gates and no next action. compact leaves out the steps"
    " and the tools once you have read them. overview returns the agent map instead: the stages in order, their"
    " transitions, what each tool family is for, where the examples are and the topics. topic returns one topic"
    " to read before a task, such as requirements, fits or a stage's id. A role must be an agent profile"
    " that the flow names, and a unit an item of the record. Without an open project and with no stage, returns"
    " the steps to open or start one."
)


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

    assert description == DESCRIPTION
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

    assert list(input_schema["properties"]) == ["role", "unit", "stage", "compact", "overview", "topic"]
    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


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

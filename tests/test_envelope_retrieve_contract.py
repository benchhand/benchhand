# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""envelope/retrieve.schema.json: the input and the payload of result.retrieve, and its descriptor in the generated
tool registry (spec 008, FR-039, FR-049, FR-053 and FR-054; data-model.md, "Retrieve request and retrieved part"
and "The two tool descriptors")."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations

BASE = "https://benchhand.github.io/benchhand/contracts"
REQUEST_ID = f"{BASE}/envelope/retrieve.schema.json"
PART_ID = f"{REQUEST_ID}#/$defs/RetrievedPart"
STAMP_ID = f"{BASE}/tool/provenance.schema.json"
HANDLE = "5d41402abc4b2a76b9719d911017c592"


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/envelope/retrieve.schema.json").read_text())


def _part(field: str) -> dict[str, Any]:
    examples = _schema()["$defs"]["RetrievedPart"]["examples"]
    return copy.deepcopy(next(example for example in examples if field in example))


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def test_retrieve_is_at_0_1_0_provisional() -> None:
    schema = _schema()
    assert (schema["x-version"], schema["x-status"]) == ("0.1.0", "provisional")


def test_the_request_example_validates() -> None:
    assert _schema()["examples"] == [{"handle": HANDLE}]
    assert violations(REQUEST_ID, {"handle": HANDLE}) == []


@pytest.mark.parametrize(
    ("request_", "pointer"),
    [
        ({"handle": HANDLE.upper()}, "/handle"),
        ({"handle": HANDLE[:-1]}, "/handle"),
        ({"handle": HANDLE, "tool": "flow.guide"}, ""),
        ({}, ""),
    ],
)
def test_a_request_is_one_handle_in_a_closed_object(request_: dict[str, Any], pointer: str) -> None:
    assert _pointers(REQUEST_ID, request_) == [pointer]


@pytest.mark.parametrize("field", ["lossy", "metadata_continues"])
def test_a_part_example_validates_with_its_flag_true(field: str) -> None:
    part = _part(field)
    assert part[field] is True
    assert violations(PART_ID, part) == []


def test_a_part_example_carries_a_stamp_that_validates_as_a_provenance_stamp() -> None:
    part = _part("stamp")
    assert part["stamp"]["tool"] == "version.seal"
    assert violations(STAMP_ID, part["stamp"]) == []
    assert violations(PART_ID, part) == []


@pytest.mark.parametrize("field", ["guidance", "reason", "next_actions", "artifacts"])
def test_a_leading_part_after_a_fallback_carries_the_saved_metadata(field: str) -> None:
    part = _part(field)
    assert part[field]
    assert part["metadata_continues"] is True
    assert violations(PART_ID, part) == []


@pytest.mark.parametrize("field", ["lossy", "metadata_continues"])
def test_a_flag_set_to_false_is_refused(field: str) -> None:
    assert _pointers(PART_ID, {**_part(field), field: False}) == [f"/{field}"]


def test_a_stamp_that_isnt_a_provenance_stamp_is_refused() -> None:
    part = _part("stamp")
    part["stamp"]["unknown_tool"] = True
    pointers = _pointers(PART_ID, part)
    assert pointers
    assert all(pointer.startswith("/stamp") for pointer in pointers)


def test_the_part_names_the_whole_results_status_and_verdict() -> None:
    part = _part("lossy")
    assert (part["whole_status"], part["whole_verdict"], part["part"]) == ("ok", "fail", 2)


@pytest.mark.parametrize("status", ["refused", "pending", "error"])
def test_a_whole_verdict_belongs_only_to_an_ok_whole(status: str) -> None:
    part = {**_part("lossy"), "whole_status": status}
    assert violations(PART_ID, part)
    del part["whole_verdict"]
    assert violations(PART_ID, part) == []


@pytest.mark.parametrize(
    ("field", "value", "pointer"),
    [
        ("part", 1, "/part"),
        ("whole_status", "partial", "/whole_status"),
        ("whole_verdict", "passed", "/whole_verdict"),
        ("tool", "Flow.Guide", "/tool"),
        ("guidance", "", "/guidance"),
    ],
)
def test_a_part_refuses_a_value_outside_its_field(field: str, value: Any, pointer: str) -> None:
    part = _part("lossy")
    del part["whole_verdict"]
    assert _pointers(PART_ID, {**part, field: value}) == [pointer]


def _registry_entry(name: str) -> dict[str, Any]:
    registry = json.loads((files("benchhand_contracts") / "tools" / "registry.json").read_text())
    return next(entry for entry in registry["tools"] if entry["descriptor"]["name"] == name)


def test_the_generated_registry_holds_result_retrieve() -> None:
    entry = _registry_entry("result.retrieve")
    assert entry["descriptor"] == {
        "name": "result.retrieve",
        "title": "Fetch the rest of a cut result",
        "description": (
            "Returns the next part of a result that was cut short, in the result's order, for the handle that the "
            "result carried. The handle is valid until the server session ends."
        ),
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
        # The MCP hints readOnlyHint, destructiveHint, idempotentHint and openWorldHint.
        "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
    }
    assert entry["input"] == {"id": REQUEST_ID, "version": "0.1.0"}
    assert entry["payload"] == {"id": PART_ID, "version": "0.1.0"}

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""envelope/retrieve.schema.json: the input and the payload of result.retrieve, and its descriptor in the generated
tool registry (spec 008, FR-039, FR-049, FR-053 and FR-054; data-model.md, "Retrieve request and retrieved part"
and "The two tool descriptors")."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any, ClassVar

import pytest
from ajv_support import AJV_READY, IN_CI, ajv_verdicts
from ajv_support import VALIDATORS as AJV_VALIDATORS
from benchhand_contracts import ContractRefusal, SchemaCheckedModel, violations
from benchhand_contracts.models.envelope.retrieve_schema import (
    RetrievedPart,
    RetrieveRequest,
)
from pydantic import BaseModel, ValidationError

BASE = "https://benchhand.dev/contracts"
REQUEST_ID = f"{BASE}/envelope/retrieve.schema.json"
PART_ID = f"{REQUEST_ID}#/$defs/RetrievedPart"
STAMP_ID = f"{BASE}/tool/provenance.schema.json"
HANDLE = "eba87e3dd6a4d2e8fa53a34834c0fcf3"  # the handle of the captured release.prepare reply, the request example
REPO_ROOT = Path(__file__).resolve().parents[1]
AJV_VALIDATOR = AJV_VALIDATORS / "envelope" / "retrieve.validate.js"


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/envelope/retrieve.schema.json").read_text())


def _part(field: str) -> dict[str, Any]:
    """The first example with ``field``. No published example is lossy or has a verdict, because each one is a part
    that a live run returned (bead bhn-frwtm), and a live run of the lamp copy shows no stand-in; ``lossy`` is the
    captured part with the flag that FR-049 allows and the verdict of an ok whole that the schema admits."""
    examples = _schema()["$defs"]["RetrievedPart"]["examples"]
    if field == "lossy":
        captured = next(example for example in examples if "payload" in example)
        return {**copy.deepcopy(captured), "whole_verdict": "fail", "lossy": True}
    return copy.deepcopy(next(example for example in examples if field in example))


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def test_retrieve_is_at_0_1_0_provisional() -> None:
    schema = _schema()
    assert (schema["x-version"], schema["x-status"]) == ("0.2.2", "provisional")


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
    assert part["stamp"]["tool"] == "release.compose"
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


@pytest.mark.parametrize("status", ["ok", "pending", "error"])
def test_a_reason_belongs_only_to_a_refused_whole(status: str) -> None:
    part = {
        "tool": "version.seal",
        "whole_status": status,
        "part": 2,
        "reason": "the staged build is still running",
    }
    assert _pointers(PART_ID, part) == [""]
    assert violations(PART_ID, {**part, "whole_status": "refused"}) == []


def test_a_part_that_continues_the_metadata_carries_no_payload() -> None:
    part = {"tool": "version.seal", "whole_status": "refused", "part": 2, "metadata_continues": True}
    assert violations(PART_ID, part) == []
    assert _pointers(PART_ID, {**part, "payload": {"pairs": 30}}) == [""]
    del part["metadata_continues"]
    assert violations(PART_ID, {**part, "payload": {"pairs": 30}}) == []


# The three validators judge the same literal documents, written here rather than taken from the schema's
# examples, so a wrong example can't make them agree. The pydantic validator builds the generated model through a
# SchemaCheckedModel wrapper, as a boundary would. A wrapper runs the published schema first, so a refused document
# never reaches the model; the generated models' own model_validate is held to each case separately below.

STAMP: dict[str, Any] = {
    "tool": "version.seal",
    "benchhand_version": "0.3.0",
    "contracts": {
        "input": {"id": f"{BASE}/version/seal.schema.json", "version": "0.3.0"},
        "payload": {"id": f"{BASE}/version/seal.schema.json#/$defs/VersionSealPayload", "version": "0.3.0"},
    },
    "arguments_sha256": "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
    "inputs": [
        {
            "path": "design/product.yaml",
            "sha256": "c4e7a1d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6",
        }
    ],
    "providers": [],
    "cached": False,
}
OK_PART: dict[str, Any] = {
    "tool": "collision.check",
    "whole_status": "ok",
    "whole_verdict": "pass",
    "part": 3,
    "payload": {"pairs": 30},
    "lossy": True,
}
LEADING_PART: dict[str, Any] = {
    "tool": "version.seal",
    "whole_status": "refused",
    "part": 2,
    "reason": "version.seal needs a completed staged build",
    "metadata_continues": True,
}
LAST_LEADING_PART: dict[str, Any] = {
    "tool": "version.seal",
    "whole_status": "refused",
    "part": 3,
    "stamp": STAMP,
    "payload": {"sealed": False},
}

ACCEPTED_REQUESTS: list[Any] = [{"handle": HANDLE}]
# Each refused document, and whether the generated model refuses it by itself.
REFUSED_REQUESTS: list[tuple[Any, bool]] = [
    ({"handle": "5D41402ABC4B2A76B9719D911017C592"}, True),
    ({"handle": "5d41402abc4b2a76b9719d911017c59"}, True),
    ({"handle": HANDLE, "tool": "flow.guide"}, True),
    ({}, True),
]
ACCEPTED_PARTS: list[Any] = [OK_PART, LEADING_PART, LAST_LEADING_PART]
REFUSED_PARTS: list[tuple[Any, bool]] = [
    # A flag set to false.
    ({**OK_PART, "lossy": False}, True),
    ({**LEADING_PART, "metadata_continues": False}, True),
    # A stamp that isn't a provenance stamp: a digest in capitals, and a known tool marked unknown.
    (
        {**LAST_LEADING_PART, "stamp": {**STAMP, "inputs": [{**STAMP["inputs"][0], "sha256": "C4E7" * 16}]}},
        True,
    ),
    ({**LAST_LEADING_PART, "stamp": {**STAMP, "unknown_tool": True}}, False),
    # Contradictory metadata: a verdict or a reason on the wrong whole, and a payload before the metadata ends.
    ({**OK_PART, "whole_status": "error"}, False),
    ({**OK_PART, "reason": "the staged build is still running"}, False),
    ({**LEADING_PART, "whole_status": "pending"}, False),
    ({**LEADING_PART, "payload": {"sealed": False}}, False),
]


class _CheckedRequest(SchemaCheckedModel, RetrieveRequest):
    published_schema_id: ClassVar[str] = REQUEST_ID


class _CheckedPart(SchemaCheckedModel, RetrievedPart):
    published_schema_id: ClassVar[str] = PART_ID


def _schema_accepts(schema_id: str, documents: list[Any]) -> list[bool]:
    return [violations(schema_id, document) == [] for document in documents]


def _model_accepts(model: type[BaseModel], documents: list[Any]) -> list[bool]:
    accepted = []
    for document in documents:
        try:
            model.model_validate(document)
        except (ValidationError, ContractRefusal):
            accepted.append(False)
        else:
            accepted.append(True)
    return accepted


def _pydantic_accepts(schema_id: str, documents: list[Any]) -> list[bool]:
    return _model_accepts(_CheckedRequest if schema_id == REQUEST_ID else _CheckedPart, documents)


def _ajv_accepts(schema_id: str, documents: list[Any]) -> list[bool]:
    if not (AJV_READY or IN_CI):
        pytest.skip("needs node and `pnpm install` in ui/")
    name = "validate" if schema_id == REQUEST_ID else "validateRetrievedPart"
    return ajv_verdicts(AJV_VALIDATOR, documents, name)


VALIDATORS: dict[str, Callable[[str, list[Any]], list[bool]]] = {
    "json schema": _schema_accepts,
    "pydantic": _pydantic_accepts,
    "ajv": _ajv_accepts,
}
CASES = [
    pytest.param(REQUEST_ID, ACCEPTED_REQUESTS, REFUSED_REQUESTS, id="request"),
    pytest.param(PART_ID, ACCEPTED_PARTS, REFUSED_PARTS, id="part"),
]


@pytest.mark.parametrize("validator", VALIDATORS.keys())
@pytest.mark.parametrize(("schema_id", "accepted", "refused"), CASES)
def test_every_validator_holds_the_request_and_the_part(
    validator: str, schema_id: str, accepted: list[Any], refused: list[tuple[Any, bool]]
) -> None:
    accepts = VALIDATORS[validator]
    assert accepts(schema_id, accepted) == [True] * len(accepted)
    assert accepts(schema_id, [document for document, _ in refused]) == [False] * len(refused)


@pytest.mark.parametrize(
    ("model", "accepted", "refused"),
    [
        pytest.param(RetrieveRequest, ACCEPTED_REQUESTS, REFUSED_REQUESTS, id="request"),
        pytest.param(RetrievedPart, ACCEPTED_PARTS, REFUSED_PARTS, id="part"),
    ],
)
def test_the_generated_model_alone_refuses_each_break_it_can_express(
    model: type[BaseModel], accepted: list[Any], refused: list[tuple[Any, bool]]
) -> None:
    # datamodel-codegen drops the schema's allOf, its conditionals and its not, and the stamp's rule that tool and
    # unknown_tool exclude each other. The model accepts those breaks, which is why a boundary wraps it.
    assert _model_accepts(model, accepted) == [True] * len(accepted)
    assert _model_accepts(model, [document for document, _ in refused]) == [
        not enforced for _, enforced in refused
    ]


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
        "v8_layout": True,
        # The MCP hints readOnlyHint, destructiveHint, idempotentHint and openWorldHint.
        "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
    }
    assert entry["input"] == {"id": REQUEST_ID, "version": "0.2.2"}
    assert entry["payload"] == {"id": PART_ID, "version": "0.2.2"}

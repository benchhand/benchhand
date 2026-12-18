# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 014's two contracts, C1 and C2: server/project-open and server/contracts-describe, new at 0.1.0 (plan.md,
Contracts and B1; data-model.md, Contracts; FR-027 to FR-029, FR-048). Each carries its tool's descriptor, which
the generator lifts into the shipped registry."""

from __future__ import annotations

import ast
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.server import contracts_describe_schema, project_open_schema

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
PACKAGE = files("benchhand_contracts")
REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_OPEN = f"{CONTRACTS}server/project-open.schema.json"
DESCRIBE = f"{CONTRACTS}server/contracts-describe.schema.json"
OPEN_PAYLOAD = f"{PROJECT_OPEN}#/$defs/ProjectOpenPayload"
DESCRIBE_PAYLOAD = f"{DESCRIBE}#/$defs/DescribePayload"
PRODUCT_ID = f"{CONTRACTS}record/product.schema.json"
DIGEST = "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7"
READ_HINTS = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}
SHAPES = ("ProjectOpenInput", "ProjectOpenPayload", "DescribeInput", "DescribePayload")


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((PACKAGE / "tools" / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _published(path: str) -> dict[str, Any]:
    return json.loads((PACKAGE / "schemas" / "server" / path).read_text())


@pytest.mark.parametrize(
    ("tool", "input_id", "payload_id"),
    [("project.open", PROJECT_OPEN, OPEN_PAYLOAD), ("contracts.describe", DESCRIBE, DESCRIBE_PAYLOAD)],
)
def test_the_registry_holds_each_tool_as_a_read_sync_phase_3_tool_with_no_flag(
    tool: str, input_id: str, payload_id: str
) -> None:
    entry = _entries()[tool]
    descriptor = entry["descriptor"]

    assert {
        key: descriptor.get(key) for key in ("access", "stage_gate_class", "execution_mode", "phase")
    } == {
        "access": "read",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
    }
    assert "flag" not in descriptor
    assert "idempotency_key" not in descriptor
    assert descriptor["annotations"] == READ_HINTS
    assert entry["input"] == {"id": input_id, "version": "0.1.0"}
    assert entry["payload"] == {"id": payload_id, "version": "0.1.0"}
    assert (entry["input_schema"], entry["output_schema"]) == (
        f"{tool}.input.schema.json",
        f"{tool}.output.schema.json",
    )


@pytest.mark.parametrize("path", ["project-open.schema.json", "contracts-describe.schema.json"])
def test_each_contract_is_new_at_0_1_0_and_provisional(path: str) -> None:
    schema = _published(path)
    assert (schema["x-version"], schema["x-status"]) == ("0.1.0", "provisional")


# C1: project.open


@pytest.mark.parametrize("arguments", [{}, {"folder": "/home/dev/lamp"}, {"folder": "C:\\Users\\dev\\lamp"}])
def test_project_open_takes_no_argument_or_an_absolute_folder(arguments: dict[str, Any]) -> None:
    assert violations(PROJECT_OPEN, arguments) == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"folder": "lamp"},
        {"folder": "./lamp"},
        {"folder": ""},
        {"folder": "/home/dev/la\nmp"},
        {"folder": 3},
        {"folder": "/home/dev/lamp", "create": True},
    ],
    ids=["relative", "dot-relative", "empty", "control-character", "not-a-string", "unknown-key"],
)
def test_project_open_refuses_a_relative_folder_and_any_other_key(arguments: dict[str, Any]) -> None:
    assert violations(PROJECT_OPEN, arguments) != []


def test_project_open_payload_names_the_root_and_its_source_or_neither() -> None:
    assert violations(OPEN_PAYLOAD, {"read_only": False}) == []
    for source in ("option", "root", "working_directory", "project_open"):
        bound = {"root": "/home/dev/lamp", "source": source, "read_only": True}
        assert violations(OPEN_PAYLOAD, bound) == [], source


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"root": "/home/dev/lamp", "read_only": False},
        {"source": "option", "read_only": False},
        {"root": "/home/dev/lamp", "source": "cwd", "read_only": False},
        {"root": "lamp", "source": "option", "read_only": False},
        {"read_only": "no"},
        {"read_only": False, "project": "lamp"},
    ],
    ids=[
        "no-read-only",
        "root-alone",
        "source-alone",
        "unknown-source",
        "relative-root",
        "read-only-not-boolean",
        "unknown-key",
    ],
)
def test_project_open_payload_refuses_a_broken_binding(payload: dict[str, Any]) -> None:
    assert violations(OPEN_PAYLOAD, payload) != []


def test_the_generated_binding_source_has_the_four_sources_of_data_model() -> None:
    assert [member.value for member in project_open_schema.BindingSource] == [
        "option",
        "root",
        "working_directory",
        "project_open",
    ]


# C2: contracts.describe


@pytest.mark.parametrize(
    "arguments",
    [{"schema_id": PRODUCT_ID}, {"schema_id": PRODUCT_ID, "field": "/properties/stage"}],
)
def test_contracts_describe_takes_a_published_id_and_an_optional_pointer(arguments: dict[str, Any]) -> None:
    assert violations(DESCRIBE, arguments) == []


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"field": "/properties/stage"},
        {"schema_id": f"{PRODUCT_ID}#/$defs/Product"},
        {"schema_id": "https://example.com/contracts/record/product.schema.json"},
        {"schema_id": "record/product.schema.json"},
        {"schema_id": PRODUCT_ID, "field": "properties/stage"},
        {"schema_id": PRODUCT_ID, "field": "/a~2b"},
        {"schema_id": PRODUCT_ID, "depth": 1},
    ],
    ids=[
        "no-id",
        "pointer-alone",
        "fragment",
        "foreign-host",
        "relative-id",
        "pointer-without-slash",
        "bad-escape",
        "unknown-key",
    ],
)
def test_contracts_describe_refuses_an_id_that_isnt_a_published_one(arguments: dict[str, Any]) -> None:
    assert violations(DESCRIBE, arguments) != []


def _described(**part: Any) -> dict[str, Any]:
    return {"schema_id": PRODUCT_ID, "version": "0.4.0", "digest": DIGEST, **part}


def test_contracts_describe_payload_holds_the_schema_or_the_values() -> None:
    assert violations(DESCRIBE_PAYLOAD, _described(schema={"type": "object"})) == []
    assert violations(DESCRIBE_PAYLOAD, _described(values=["discover", "design"])) == []


@pytest.mark.parametrize(
    "payload",
    [
        _described(),
        _described(schema={"type": "object"}, values=["discover"]),
        {**_described(values=[]), "digest": "sha256:" + DIGEST[:57]},
        {**_described(values=[]), "version": "v0.4"},
        {"version": "0.4.0", "digest": DIGEST, "values": []},
        _described(values=[], field="/properties/stage"),
    ],
    ids=["neither", "both", "bad-digest", "bad-version", "no-id", "unknown-key"],
)
def test_contracts_describe_payload_refuses_neither_or_both_and_a_bad_digest(payload: dict[str, Any]) -> None:
    assert violations(DESCRIBE_PAYLOAD, payload) != []


def test_the_generated_models_hold_both_contracts_shapes() -> None:
    assert project_open_schema.ProjectOpenInput.model_validate({"folder": "/home/dev/lamp"}).folder == (
        "/home/dev/lamp"
    )
    assert project_open_schema.ProjectOpenPayload.model_validate({"read_only": True}).root is None
    assert contracts_describe_schema.DescribeInput.model_validate({"schema_id": PRODUCT_ID}).field is None
    assert contracts_describe_schema.DescribePayload.model_validate(_described(values=[1, 2])).values == [
        1,
        2,
    ]


def _hand_written_shapes() -> list[str]:
    """Each class named for one of the four shapes in a Python source file outside the generated models."""
    generated = REPO_ROOT / "packages" / "benchhand-contracts" / "src" / "benchhand_contracts" / "models"
    found: list[str] = []
    for path in sorted(REPO_ROOT.glob("packages/*/src/**/*.py")):
        if path.is_relative_to(generated):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found += [
            f"{path.relative_to(REPO_ROOT)}: {node.name}"
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name.startswith(SHAPES)
        ]
    return found


def test_no_python_source_declares_either_contracts_shapes_by_hand() -> None:
    """ADR-0017: the shapes come from contracts/server alone."""
    assert _hand_written_shapes() == []

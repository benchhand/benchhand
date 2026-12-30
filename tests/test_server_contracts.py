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
from benchhand_core.middleware.digest import sorted_json_sha256 as digest

CONTRACTS = "https://benchhand.dev/contracts/"
PACKAGE = files("benchhand_contracts")
REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_OPEN = f"{CONTRACTS}server/project-open.schema.json"
DESCRIBE = f"{CONTRACTS}server/contracts-describe.schema.json"
OPEN_PAYLOAD = f"{PROJECT_OPEN}#/$defs/ProjectOpenPayload"
DESCRIBE_PAYLOAD = f"{DESCRIBE}#/$defs/DescribePayload"
PRODUCT_ID = f"{CONTRACTS}record/product.schema.json"
COMMON_ID = f"{CONTRACTS}record/common.schema.json"
DIGEST = "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7"
READ_HINTS = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}
WRITE_HINTS = {"read_only": False, "destructive": False, "idempotent": True, "open_world": False}
PROJECT_ID = "01KDFZ8Q3M6V0R5T2N7XWJ4C9B"
SHAPES = ("ProjectOpenInput", "ProjectOpenPayload", "DescribeInput", "DescribePayload")


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((PACKAGE / "tools" / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _published(path: str) -> dict[str, Any]:
    return json.loads((PACKAGE / "schemas" / "server" / path).read_text())


def _bundled(schema_id: str) -> dict[str, Any]:
    """The schema the installed package bundles under `schema_id`."""
    return json.loads((PACKAGE / "schemas" / schema_id.removeprefix(CONTRACTS)).read_text())


def _pointed(schema: dict[str, Any], pointer: str) -> Any:
    """The node `pointer`, a JSON Pointer (RFC 6901), names in `schema`; KeyError when it names none."""
    node: Any = schema
    for token in pointer.split("/")[1:]:
        node = node[token.replace("~1", "/").replace("~0", "~")]
    return node


_REGISTERED = {
    "project.open": (PROJECT_OPEN, OPEN_PAYLOAD, "write", WRITE_HINTS, "0.4.0"),
    "contracts.describe": (DESCRIBE, DESCRIBE_PAYLOAD, "read", READ_HINTS, "0.2.0"),
}


@pytest.mark.parametrize("tool", list(_REGISTERED))
def test_the_registry_holds_each_tool_as_a_sync_phase_3_tool_with_no_flag(tool: str) -> None:
    """project.open writes from 0.3.0: the worktree id, the location ref and, with init, benchhand.toml
    (design-v8.7 §5 Open); contracts.describe stays a read tool."""
    input_id, payload_id, access, hints, version = _REGISTERED[tool]
    entry = _entries()[tool]
    descriptor = entry["descriptor"]

    assert {
        key: descriptor.get(key) for key in ("access", "stage_gate_class", "execution_mode", "phase")
    } == {
        "access": access,
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "phase": 3,
    }
    assert "flag" not in descriptor
    assert "idempotency_key" not in descriptor
    assert descriptor["annotations"] == hints
    assert entry["input"] == {"id": input_id, "version": version}
    assert entry["payload"] == {"id": payload_id, "version": version}
    assert (entry["input_schema"], entry["output_schema"]) == (
        f"{tool}.input.schema.json",
        f"{tool}.output.schema.json",
    )


@pytest.mark.parametrize(
    ("path", "version"), [("project-open.schema.json", "0.4.0"), ("contracts-describe.schema.json", "0.2.0")]
)
def test_each_contract_is_provisional_at_its_version(path: str, version: str) -> None:
    schema = _published(path)
    assert (schema["x-version"], schema["x-status"]) == (version, "provisional")


# C1: project.open


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"folder": "/home/dev/lamp"},
        {"folder": "C:\\Users\\dev\\lamp"},
        {"folder": "/home/dev/lamp", "init": True},
        {"init": False},
        {"folder": "/home/dev/repo/hw/lamp", "init": True, "adopt_repository": True},
    ],
)
def test_project_open_takes_no_argument_or_an_absolute_folder_and_init(arguments: dict[str, Any]) -> None:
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
        {"folder": "/home/dev/lamp", "init": "yes"},
    ],
    ids=[
        "relative",
        "dot-relative",
        "empty",
        "control-character",
        "not-a-string",
        "unknown-key",
        "init-not-boolean",
    ],
)
def test_project_open_refuses_a_relative_folder_and_any_other_key(arguments: dict[str, Any]) -> None:
    assert violations(PROJECT_OPEN, arguments) != []


def test_project_open_refuses_adopt_repository_that_is_not_a_boolean_as_a_type_violation() -> None:
    found = violations(PROJECT_OPEN, {"folder": "/home/dev/lamp", "adopt_repository": "yes"})

    assert [(each.pointer, each.schema_path) for each in found] == [
        ("/adopt_repository", f"{PROJECT_OPEN}#/properties/adopt_repository/type")
    ]


def test_project_open_payload_names_the_root_and_its_source_or_neither() -> None:
    assert violations(OPEN_PAYLOAD, {"read_only": False}) == []
    for source in ("option", "root", "working_directory", "project_open"):
        bound = {"root": "/home/dev/lamp", "source": source, "project_id": PROJECT_ID, "read_only": True}
        assert violations(OPEN_PAYLOAD, bound) == [], source


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"root": "/home/dev/lamp", "read_only": False},
        {"root": "/home/dev/lamp", "source": "option", "read_only": False},
        {"project_id": PROJECT_ID, "read_only": False},
        {"root": "/home/dev/lamp", "source": "option", "project_id": "lamp", "read_only": False},
        {"source": "option", "read_only": False},
        {"root": "/home/dev/lamp", "source": "cwd", "read_only": False},
        {"root": "lamp", "source": "option", "read_only": False},
        {"read_only": "no"},
        {"read_only": False, "project": "lamp"},
    ],
    ids=[
        "no-read-only",
        "root-alone",
        "no-project-id",
        "project-id-alone",
        "project-id-not-a-ulid",
        "source-alone",
        "unknown-source",
        "relative-root",
        "read-only-not-boolean",
        "unknown-key",
    ],
)
def test_project_open_payload_refuses_a_broken_binding(payload: dict[str, Any]) -> None:
    assert violations(OPEN_PAYLOAD, payload) != []


def test_project_open_describes_read_only_as_the_calling_client_s_sandbox_state() -> None:
    """FR-029: read_only is the calling client's sandbox state, never the project's or another client's."""
    payload = _published("project-open.schema.json")["$defs"]["ProjectOpenPayload"]
    described = [
        _entries()["project.open"]["descriptor"]["description"],
        payload["description"],
        payload["properties"]["read_only"]["description"],
    ]

    assert all("calling client" in text for text in described), described
    assert "for the session" not in payload["properties"]["read_only"]["description"]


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
    [{"schema_id": PRODUCT_ID}, {"schema_id": COMMON_ID, "field": "/$defs/stage"}],
)
def test_contracts_describe_input_accepts_an_id_and_a_pointer_by_syntax_alone(
    arguments: dict[str, Any],
) -> None:
    """The schema checks the id's and the pointer's form only; that the pointer resolves is a tool rule, which
    the next test holds the published examples to."""
    assert violations(DESCRIBE, arguments) == []


def test_each_published_describe_example_resolves_against_the_bundled_schemas() -> None:
    """Each example field names an enumerated property of its bundled schema, and each example payload carries
    that schema's x-version, its digest from the shared helper and the enum in schema order (FR-048). When the
    named schema changes, update contracts/server/contracts-describe.tsp's examples and run `task contracts`."""
    describe = _published("contracts-describe.schema.json")
    asked = [example for example in describe["examples"] if "field" in example]
    payloads = describe["$defs"]["DescribePayload"]["examples"]
    assert asked and payloads

    for example in asked:
        assert "enum" in _pointed(_bundled(example["schema_id"]), example["field"]), example
    for payload in payloads:
        schema = _bundled(payload["schema_id"])
        enums = [
            _pointed(schema, ask["field"])["enum"]
            for ask in asked
            if ask["schema_id"] == payload["schema_id"]
        ]
        assert (payload["version"], payload["digest"]) == (schema["x-version"], digest(schema))
        assert "values" not in payload or payload["values"] in enums, payload


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"field": "/$defs/stage"},
        {"schema_id": f"{PRODUCT_ID}#/$defs/Product"},
        {"schema_id": "https://example.com/contracts/record/product.schema.json"},
        {"schema_id": "record/product.schema.json"},
        {"schema_id": PRODUCT_ID, "field": "$defs/stage"},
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
    return {"schema_id": COMMON_ID, "version": "1.6.0", "digest": DIGEST, **part}


def test_contracts_describe_payload_holds_the_schema_or_the_values() -> None:
    assert violations(DESCRIBE_PAYLOAD, _described(schema={"type": "object"})) == []
    assert violations(DESCRIBE_PAYLOAD, _described(values=["ground", "intent"])) == []


@pytest.mark.parametrize(
    "payload",
    [
        _described(),
        _described(schema={"type": "object"}, values=["ground"]),
        {**_described(values=[]), "digest": "sha256:" + DIGEST[:57]},
        {**_described(values=[]), "version": "v0.4"},
        {"version": "1.6.0", "digest": DIGEST, "values": []},
        _described(values=[], field="/$defs/stage"),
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

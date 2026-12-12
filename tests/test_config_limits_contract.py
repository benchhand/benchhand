# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The config/limits contract and its three tool descriptors (spec 009, plan Contracts 6 and FR-054, FR-056,
FR-071 to FR-075; data-model.md, "Limit list"; ADR-0024)."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.config import limits_schema
from benchhand_core.config.limits import LimitSource, LimitUnit
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from registry_bodies import shipped_bodies

LIMITS_ID = "https://benchhand.github.io/benchhand/contracts/config/limits.schema.json"
LIST_INPUT_ID = f"{LIMITS_ID}#/$defs/LimitListInput"
GET_INPUT_ID = f"{LIMITS_ID}#/$defs/LimitGetInput"
SET_INPUT_ID = f"{LIMITS_ID}#/$defs/LimitSetInput"
REPORT_ID = f"{LIMITS_ID}#/$defs/LimitReport"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
PLAN = REPO_ROOT / "specs" / "009-cli-setup-doctor" / "plan.md"
TOOLS = files("benchhand_contracts") / "tools"
INPUTS = {"config.list": LIST_INPUT_ID, "config.get": GET_INPUT_ID, "config.set": SET_INPUT_ID}
READ_ONLY = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}
WRITES = READ_ONLY | {"read_only": False}
HINTS = {"config.list": READ_ONLY, "config.get": READ_ONLY, "config.set": WRITES}
USER_FILE = "~/.config/benchhand/benchhand.toml"
FILE_RULE = "/$defs/LimitReport/allOf/0/then/required"
NO_FILE_RULE = "/$defs/LimitReport/allOf/1/then/not"


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/config/limits.schema.json").read_text())


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _examples(definition: str | None = None) -> list[dict[str, Any]]:
    schema = _schema()
    node = schema if definition is None else schema["$defs"][definition]
    return copy.deepcopy(node["examples"])


def _report(source: str, **fields: Any) -> dict[str, Any]:
    report = {
        "name": "providers.hook_timeout_s",
        "owner": "010",
        "value": 300,
        "default": 300,
        "minimum": 1,
        "ceiling": 4800,
        "unit": "seconds",
        "source": source,
    }
    return report | fields


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def _schema_paths(schema_id: str, instance: Any) -> list[str]:
    """The fragment of each violation's schema path, in the contract that holds the rule."""
    return [violation.schema_path.rsplit("#", 1)[1] for violation in violations(schema_id, instance)]


def _plan_text() -> str:
    """plan.md with each run of whitespace folded to one space, so a description wrapped there reads whole."""
    return " ".join(PLAN.read_text().split())


# The inputs


@pytest.mark.parametrize(
    ("definition", "schema_id"),
    [("LimitListInput", LIST_INPUT_ID), ("LimitGetInput", GET_INPUT_ID), ("LimitSetInput", SET_INPUT_ID)],
)
def test_each_input_example_validates(definition: str, schema_id: str) -> None:
    examples = _examples(definition)

    assert examples
    assert [violations(schema_id, example) for example in examples] == [[] for _ in examples]


def test_list_takes_no_argument() -> None:
    paths = _schema_paths(LIST_INPUT_ID, {"name": "providers.hook_timeout_s"})

    assert paths == ["/$defs/LimitListInput/additionalProperties"]


@pytest.mark.parametrize("name", ["doctor", "Doctor.probe", "doctor.probe.timeout", "doctor.1probe", ""])
def test_a_name_that_is_not_table_dot_field_is_refused(name: str) -> None:
    assert _pointers(GET_INPUT_ID, {"name": name}) == ["/name"]
    assert _pointers(REPORT_ID, _report("default", name=name)) == ["/name"]


def test_set_needs_its_name_value_and_target() -> None:
    assert _pointers(SET_INPUT_ID, {}) == ["", "", ""]


@pytest.mark.parametrize("target", ["user", "project"])
def test_set_writes_the_users_or_the_projects_file(target: str) -> None:
    assert _pointers(SET_INPUT_ID, {"name": "providers.hook_timeout_s", "value": 3, "target": target}) == []


@pytest.mark.parametrize("target", ["cli", "default", "system"])
def test_set_writes_no_other_layer(target: str) -> None:
    instance = {"name": "providers.hook_timeout_s", "value": 3, "target": target}

    assert _pointers(SET_INPUT_ID, instance) == ["/target"]


@pytest.mark.parametrize("value", [3.5, "3", None])
def test_a_limit_value_is_an_integer(value: Any) -> None:
    instance = {"name": "providers.hook_timeout_s", "value": value, "target": "user"}

    assert _pointers(SET_INPUT_ID, instance) == ["/value"]
    assert _pointers(REPORT_ID, _report("default", value=value)) == ["/value"]


# The payload


def test_the_limit_list_example_validates_and_covers_every_source() -> None:
    (example,) = _examples()

    assert violations(LIMITS_ID, example) == []
    assert {report["source"] for report in example["limits"]} == {"default", "user", "project", "cli"}


def test_the_limit_list_example_is_sorted_by_name() -> None:
    (example,) = _examples()
    names = [report["name"] for report in example["limits"]]

    assert names == sorted(names)


def test_a_default_source_with_a_file_is_refused() -> None:
    assert _schema_paths(REPORT_ID, _report("default", file=USER_FILE)) == [NO_FILE_RULE]


def test_a_cli_source_with_a_file_is_refused() -> None:
    assert _schema_paths(REPORT_ID, _report("cli", file=USER_FILE)) == [NO_FILE_RULE]


@pytest.mark.parametrize("source", ["user", "project"])
def test_a_file_source_names_its_file(source: str) -> None:
    assert _pointers(REPORT_ID, _report(source, file=USER_FILE)) == []
    assert _schema_paths(REPORT_ID, _report(source)) == [FILE_RULE]


def test_the_report_refuses_a_source_the_registry_has_not() -> None:
    assert _pointers(REPORT_ID, _report("environment")) == ["/source"]


def test_the_registry_uses_the_contract_units_and_sources() -> None:
    report = limits_schema.LimitReport.model_fields

    assert report["unit"].annotation is LimitUnit
    assert report["source"].annotation is LimitSource


def test_the_payload_of_each_tool_is_the_limit_list() -> None:
    entries = _entries()

    for name, input_id in INPUTS.items():
        assert entries[name]["input"] == {"id": input_id, "version": "0.3.1"}
        assert entries[name]["payload"] == {"id": LIMITS_ID, "version": "0.3.1"}


# The descriptors


@pytest.mark.parametrize("name", list(INPUTS))
def test_each_descriptor_has_the_conformance_values_of_fr_054(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert descriptor["access"] == "admin"
    assert descriptor["stage_gate_class"] == "none"
    assert descriptor["execution_mode"] == "sync"
    assert descriptor["phase"] == 3
    assert descriptor["annotations"] == HINTS[name]
    assert {"idempotency_key", "flag"}.isdisjoint(descriptor)


@pytest.mark.parametrize("name", list(INPUTS))
def test_each_description_is_the_one_plan_md_records(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert f'`{name}`: "{descriptor["description"]}"' in _plan_text()


@pytest.mark.parametrize("name", list(INPUTS))
def test_each_descriptor_passes_spec_011s_descriptor_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


def test_the_config_tools_are_offered_on_the_cli_only() -> None:
    flags = defined_flags(FLAGS_FILE)
    registry = ToolRegistry.load(shipped_bodies(), defined_flags=flags, enabled_flags=flags)

    assert set(registry.view(Surface.cli)) >= set(INPUTS)
    for surface in (Surface.mcp, Surface.debug):
        assert set(registry.view(surface)).isdisjoint(INPUTS)

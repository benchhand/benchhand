# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool registry target of the generator (spec 011, research R2 and R3; FR-001, FR-003, FR-009)."""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from contracts_gen.emit import TSP, TypeSpecError, compile_bundle, write_published_schemas
from contracts_gen.generate import generate_from_schemas
from contracts_gen.normalise import LiftedTool, NormaliseError, lift_tools
from contracts_gen.sources import (
    CONTRACTS_DIR,
    MODELS_OUT,
    REPO_ROOT,
    SCHEMAS_OUT,
    TOOLS_OUT,
    Contract,
    load_contracts,
)
from contracts_gen.tools import ToolRegistryError, write_tool_registry

needs_tsp = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / CONTRACTS_DIR / TSP).is_file(),
    reason="needs node and `pnpm install` in contracts/",
)

BASE = "https://benchhand.dev/contracts"
REGISTRY_ID = f"{BASE}/tool/registry.schema.json"
# A directory no real contract uses, so the copied contracts tree can never already have it.
TOOL_DIR = "generator-tool-test"
TOOL_ID = f"{BASE}/{TOOL_DIR}/widget.schema.json"

WIDGET_GET = """#{
  name: "widget.get",
  title: "Read a widget",
  description: "Returns the widget.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{ read_only: true, destructive: false, idempotent: true, open_world: false },
}"""

# Two tools in one contract: widget.set's input model is the contract's root and its payload a local $def;
# widget.get's input is a $def and its payload another contract's. widget.set comes first, so the registry
# has to sort them.
TOOL_TYPESPEC = f"""import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("{BASE}/{TOOL_DIR}/widget/")
@extension("x-history", #[#{{ version: "0.2.0", note: "The first version." }}])
namespace GeneratorToolTest.Widget;

const widgetSet: Tool.Descriptor.ToolDescriptor = #{{
  name: "widget.set",
  title: "Change a widget",
  description: "Sets the widget's size.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  idempotency_key: "key",
  phase: 3,
  annotations: #{{ read_only: false, destructive: true, idempotent: false, open_world: false }},
}};

const widgetGet: Tool.Descriptor.ToolDescriptor = {WIDGET_GET};

/** The arguments of widget.set */
@summary("widget arguments")
@id("{TOOL_ID}")
@extension("x-version", "0.2.0")
@extension("x-tool", widgetSet)
@extension("x-tool-payload", WidgetPayload)
model WidgetSetArguments {{
  key: string;
  size: integer;
}}

@extension("x-tool", widgetGet)
@extension("x-tool-payload", Tool.Descriptor.NoPayload)
model WidgetGetArguments {{
  part: string;
}}

model WidgetPayload {{
  size: integer;
}}
"""


@pytest.fixture
def contracts_dir(tmp_path: Path) -> Path:
    """The repository's TypeSpec contracts plus the two-tool contract.

    PR-justified: a test that uses this compiles the whole contract set (about 10 s), because a tool's schemas
    refer to the envelope, registry and common types. It guards the TypeSpec-to-registry path of every new tool,
    which nightly would report a day late. A smaller contract set doesn't compile.
    """
    target = tmp_path / CONTRACTS_DIR
    source = REPO_ROOT / CONTRACTS_DIR
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("node_modules", "tsp-output"))
    (target / "node_modules").symlink_to(source / "node_modules")
    (target / TOOL_DIR).mkdir()
    _write_tool(target, TOOL_TYPESPEC)
    main = target / "main.tsp"
    main.write_text(main.read_text() + f'import "./{TOOL_DIR}/widget.tsp";\n')
    return target


@pytest.fixture(autouse=True)
def _without_typescript_and_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry reads the generated models, not the TypeScript or the reference docs, which need the UI and
    diagram toolchains."""
    for writer in ("write_typescript", "write_docs"):
        monkeypatch.setattr(f"contracts_gen.generate.{writer}", lambda *_args, **_kwargs: None)


def _generate(tree: Path, contracts_dir: Path) -> None:
    """Compile ``contracts_dir`` and generate the models and the tool registry into ``tree``."""
    schemas_dir = tree / SCHEMAS_OUT
    emitted = write_published_schemas(contracts_dir, schemas_dir)
    generate_from_schemas(schemas_dir, tree, emitted.tools, emitted.root_names)


def _write_tool(contracts_dir: Path, source: str) -> None:
    (contracts_dir / TOOL_DIR / "widget.tsp").write_text(source)


def _widgets(registry: dict[str, Any]) -> list[dict[str, Any]]:
    """The registry entries of the two test tools, in registry order, beside the tools the repository declares."""
    return [entry for entry in registry["tools"] if entry["descriptor"]["name"].startswith("widget.")]


def _keys(node: Any) -> set[str]:
    if isinstance(node, list):
        return {key for item in node for key in _keys(item)}
    if not isinstance(node, dict):
        return set()
    return set(node) | {key for value in node.values() for key in _keys(value)}


def _descriptor_version() -> str:
    schema = json.loads((REPO_ROOT / SCHEMAS_OUT / "tool/descriptor.schema.json").read_text())
    return schema["x-version"]


@needs_tsp
def test_a_tool_declared_in_typespec_gets_a_registry_entry(contracts_dir: Path, tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _generate(tree, contracts_dir)
    registry_file = tree / TOOLS_OUT / "registry.json"
    registry = json.loads(registry_file.read_text())
    widgets = _widgets(registry)
    descriptors = [entry.pop("descriptor") for entry in widgets]
    assert [descriptor["name"] for descriptor in descriptors] == ["widget.get", "widget.set"]
    assert descriptors[1] == {
        "name": "widget.set",
        "title": "Change a widget",
        "description": "Sets the widget's size.",
        "access": "write",
        "stage_gate_class": "none",
        "execution_mode": "sync",
        "idempotency_key": "key",
        "phase": 3,
        "annotations": {"read_only": False, "destructive": True, "idempotent": False, "open_world": False},
    }
    assert widgets == [
        {
            "input": {"id": f"{TOOL_ID}#/$defs/WidgetGetArguments", "version": "0.2.0"},
            "payload": {
                "id": f"{BASE}/tool/descriptor.schema.json#/$defs/NoPayload",
                "version": _descriptor_version(),
            },
            "input_schema": "widget.get.input.schema.json",
            "output_schema": "widget.get.output.schema.json",
        },
        {
            "input": {"id": TOOL_ID, "version": "0.2.0"},
            "payload": {"id": f"{TOOL_ID}#/$defs/WidgetPayload", "version": "0.2.0"},
            "input_schema": "widget.set.input.schema.json",
            "output_schema": "widget.set.output.schema.json",
        },
    ]
    assert violations(REGISTRY_ID, json.loads(registry_file.read_text())) == []

    # No published schema keeps the extensions; the payload model stays published for the registry to name.
    published = {path: json.loads(path.read_text()) for path in (tree / SCHEMAS_OUT).rglob("*.schema.json")}
    assert not any({"x-tool", "x-tool-payload"} & _keys(schema) for schema in published.values())
    widget = published[tree / SCHEMAS_OUT / TOOL_DIR / "widget.schema.json"]
    assert set(widget["$defs"]) == {"WidgetGetArguments", "WidgetPayload"}


@needs_tsp
@pytest.mark.parametrize(
    ("change", "code"),
    [
        (('access: "read"', 'access: "dev"'), "unassignable"),
        (("phase: 3,\n  annotations", 'phase: 3,\n  colour: "red",\n  annotations'), "unexpected-property"),
    ],
)
def test_a_descriptor_const_that_breaks_its_model_does_not_compile(
    contracts_dir: Path, tmp_path: Path, change: tuple[str, str], code: str
) -> None:
    broken = WIDGET_GET.replace(*change)
    assert broken != WIDGET_GET
    _write_tool(contracts_dir, TOOL_TYPESPEC.replace(WIDGET_GET, broken))
    with pytest.raises(TypeSpecError, match=code):
        compile_bundle(contracts_dir, tmp_path / "out")


@needs_tsp
def test_a_descriptor_failing_its_checks_fails_generation(contracts_dir: Path, tmp_path: Path) -> None:
    _write_tool(contracts_dir, TOOL_TYPESPEC.replace("destructive: false", "destructive: true"))
    tree = tmp_path / "tree"
    with pytest.raises(
        ToolRegistryError, match=r"tool\.read_destructive contracts/generator-tool-test/widget"
    ):
        _generate(tree, contracts_dir)
    assert not (tree / TOOLS_OUT).exists()


@needs_tsp
def test_a_new_descriptor_field_is_checked_in_the_run_that_adds_it(
    contracts_dir: Path, tmp_path: Path
) -> None:
    # The committed descriptor model has no such field; the model generated in the same run has it.
    descriptor_tsp = contracts_dir / "tool" / "descriptor.tsp"
    source = descriptor_tsp.read_text()
    field = '  flag?: string;\n\n  /** Who the tool is for */\n  audience?: "agent" | "user";\n'
    descriptor_tsp.write_text(source.replace("  flag?: string;\n", field, 1))
    assert descriptor_tsp.read_text() != source
    _write_tool(
        contracts_dir,
        TOOL_TYPESPEC.replace(WIDGET_GET, WIDGET_GET.replace("phase: 3,", 'phase: 3,\n  audience: "agent",')),
    )
    tree = tmp_path / "tree"
    _generate(tree, contracts_dir)
    registry = json.loads((tree / TOOLS_OUT / "registry.json").read_text())
    assert _widgets(registry)[0]["descriptor"]["audience"] == "agent"
    assert not list(tree.rglob("__pycache__"))


@needs_tsp
def test_a_renamed_descriptor_model_is_found_in_the_run_that_renames_it(
    contracts_dir: Path, tmp_path: Path
) -> None:
    # The root's TypeSpec name names the model, so the committed name is gone from the models generated in the
    # same run.
    sources = [path for path in contracts_dir.rglob("*.tsp") if "node_modules" not in path.parts]
    for path in sources:
        path.write_text(re.sub(r"\bToolDescriptor\b", "RenamedDescriptor", path.read_text()))
    tree = tmp_path / "tree"
    _generate(tree, contracts_dir)
    model = (tree / MODELS_OUT / "tool" / "descriptor_schema.py").read_text()
    assert "class RenamedDescriptor(" in model
    assert "ToolDescriptor" not in model
    registry = json.loads((tree / TOOLS_OUT / "registry.json").read_text())
    assert [entry["descriptor"]["name"] for entry in _widgets(registry)] == ["widget.get", "widget.set"]


# --- without the compiler: the lift, and the target on the repository's published schemas ------------------

DESCRIPTOR = {
    "name": "widget.get",
    "title": "Read a widget",
    "description": "Returns the widget.",
    "access": "read",
    "stage_gate_class": "none",
    "execution_mode": "sync",
    "phase": 3,
    "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
}
PAYLOAD = {"$ref": "#/$defs/WidgetPayload"}
RESULT = {"if": {"properties": {"status": {"const": "ok"}}}, "then": {"required": ["verdict"]}}
INPUT_REL = f"{TOOL_DIR}/widget.schema.json"


def _input_schema(**extensions: Any) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": TOOL_ID,
        "x-version": "0.2.0",
        "type": "object",
        "properties": {"part": {"type": "string"}},
        "$defs": {"WidgetPayload": {"type": "object"}, "Other": {"type": "object", **extensions}},
    }


def test_lift_tools_takes_the_extensions_off_a_root_and_a_def() -> None:
    root = {**_input_schema(**{"x-tool": {**DESCRIPTOR, "name": "widget.other"}}), "x-tool": DESCRIPTOR}
    root["x-tool-payload"] = PAYLOAD
    published = {INPUT_REL: root}
    assert lift_tools(published) == [
        LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload"),
        LiftedTool(INPUT_REL, "Other", {**DESCRIPTOR, "name": "widget.other"}, None),
    ]
    assert published == {INPUT_REL: _input_schema()}


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        (
            {**_input_schema(), "properties": {"part": {"type": "string", "x-tool": DESCRIPTOR}}},
            r"widget\.schema\.json#/properties/part: x-tool, x-tool-payload, x-tool-registry and x-tool-result belong on a model",
        ),
        (
            {**_input_schema(), "properties": {"part": {"type": "string", "x-tool-registry": "internal"}}},
            r"widget\.schema\.json#/properties/part: x-tool, x-tool-payload, x-tool-registry and x-tool-result belong on a model",
        ),
        ({**_input_schema(), "x-tool-payload": PAYLOAD}, "x-tool-payload without x-tool"),
        ({**_input_schema(), "x-tool-registry": "internal"}, "x-tool-registry without x-tool"),
        ({**_input_schema(), "x-tool-result": RESULT}, "x-tool-result without x-tool"),
        (
            {**_input_schema(), "properties": {"part": {"type": "string", "x-tool-result": RESULT}}},
            r"widget\.schema\.json#/properties/part: x-tool, x-tool-payload, x-tool-registry and x-tool-result belong",
        ),
        (
            {**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-result": []},
            "x-tool-result must be a schema object",
        ),
        (
            {**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-result": {}},
            "x-tool-result must be a schema object",
        ),
        ({**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-payload": "WidgetPayload"}, "must name a model"),
        (
            {**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-payload": PAYLOAD, "x-tool-registry": "public"},
            "x-tool-registry must be 'internal', not 'public'",
        ),
    ],
)
def test_lift_tools_refuses_an_extension_it_cant_lift(schema: dict[str, Any], message: str) -> None:
    with pytest.raises(NormaliseError, match=message):
        lift_tools({INPUT_REL: copy.deepcopy(schema)})


def test_lift_tools_marks_a_tool_whose_registry_is_internal_and_takes_the_key_off() -> None:
    root = {**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-payload": PAYLOAD, "x-tool-registry": "internal"}
    published = {INPUT_REL: root}
    assert lift_tools(published) == [LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload", True)]
    assert published == {INPUT_REL: _input_schema()}


def test_lift_tools_takes_a_result_rule_off_its_tool() -> None:
    root = {**_input_schema(), "x-tool": DESCRIPTOR, "x-tool-payload": PAYLOAD, "x-tool-result": RESULT}
    published = {INPUT_REL: root}
    assert lift_tools(published) == [
        LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload", result=RESULT)
    ]
    assert published == {INPUT_REL: _input_schema()}


def _contracts(input_schema: dict[str, Any]) -> list[Contract]:
    return [*load_contracts(REPO_ROOT / SCHEMAS_OUT), Contract(INPUT_REL, input_schema)]


def _write_registry(tool: LiftedTool, input_schema: dict[str, Any], out_dir: Path) -> None:
    write_tool_registry([tool], _contracts(input_schema), REPO_ROOT / MODELS_OUT, out_dir)


def test_an_internal_tool_goes_into_the_internal_registry_only(tmp_path: Path) -> None:
    public = LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload")
    internal = LiftedTool(
        INPUT_REL, "Other", {**DESCRIPTOR, "name": "widget.other"}, "#/$defs/WidgetPayload", True
    )
    schema = _input_schema()
    write_tool_registry(
        [public, internal],
        _contracts(schema),
        REPO_ROOT / MODELS_OUT,
        tmp_path / "public",
        internal_dir=tmp_path / "internal",
    )
    for folder, name in (("public", "widget.get"), ("internal", "widget.other")):
        registry = json.loads((tmp_path / folder / "registry.json").read_text())
        assert [entry["descriptor"]["name"] for entry in registry["tools"]] == [name], folder
        assert sorted(path.name for path in (tmp_path / folder).iterdir()) == [
            "registry.json",
            f"{name}.input.schema.json",
            f"{name}.output.schema.json",
        ]


def test_an_internal_tool_without_an_internal_folder_is_refused_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    internal = LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload", True)
    with pytest.raises(
        ToolRegistryError, match=r"no folder for the internal registry, which holds widget\.get"
    ):
        _write_registry(internal, _input_schema(), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_descriptor_that_fails_the_descriptor_contract_fails_the_registry(tmp_path: Path) -> None:
    tool = LiftedTool(INPUT_REL, None, {**DESCRIPTOR, "colour": "red"}, "#/$defs/WidgetPayload")
    match = rf"contracts/{TOOL_DIR}/widget\.tsp fails .*/tool/descriptor\.schema\.json:\n  /: .*'colour'"
    with pytest.raises(ToolRegistryError, match=match):
        _write_registry(tool, _input_schema(), tmp_path)


def test_a_tool_without_a_payload_contract_fails_the_registry(tmp_path: Path) -> None:
    tool = LiftedTool(INPUT_REL, None, DESCRIPTOR, None)
    with pytest.raises(ToolRegistryError, match=r"tool\.payload_missing"):
        _write_registry(tool, _input_schema(), tmp_path)
    assert not (tmp_path / "registry.json").exists()


def test_a_registry_that_fails_its_contract_fails_generation(tmp_path: Path) -> None:
    # tool/registry refuses a reference to a contract without x-version.
    input_schema = {key: value for key, value in _input_schema().items() if key != "x-version"}
    tool = LiftedTool(INPUT_REL, None, DESCRIPTOR, "#/$defs/WidgetPayload")
    with pytest.raises(ToolRegistryError, match=r"registry\.json fails .*\n  /tools/0/input/version: None"):
        _write_registry(tool, input_schema, tmp_path)

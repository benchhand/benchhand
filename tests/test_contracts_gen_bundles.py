# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bundled input and output schemas of each tool (spec 011, research R3; FR-010, FR-070).

A bundle must give the same verdict as the published contracts it was built from, with nothing to fetch.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.validation import ContractValidator
from contracts_gen.emit import TSP, write_published_schemas
from contracts_gen.examples import contract_registry
from contracts_gen.generate import generate_from_schemas
from contracts_gen.normalise import LiftedTool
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
from referencing import Registry, Resource

needs_tsp = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / CONTRACTS_DIR / TSP).is_file(),
    reason="needs node and `pnpm install` in contracts/",
)

BASE = "https://benchhand.dev/contracts"
# A directory no real contract uses, so it can never shadow one.
TOOL_DIR = "generator-bundle-test"
TOOL_REL = f"{TOOL_DIR}/widget.schema.json"
TOOL_ID = f"{BASE}/{TOOL_REL}"
ENVELOPE_ID = f"{BASE}/envelope/envelope.schema.json"
NO_PAYLOAD_REF = "../tool/descriptor.schema.json#/$defs/NoPayload"

ANNOTATIONS = {"read_only": False, "destructive": True, "idempotent": False, "open_world": False}
WIDGET_SET = {
    "name": "widget.set",
    "title": "Change a widget",
    "description": "Sets the widget.",
    "access": "write",
    "stage_gate_class": "none",
    "execution_mode": "sync",
    "idempotency_key": "key",
    "phase": 3,
    "annotations": ANNOTATIONS,
}
WIDGET_GET = {
    **WIDGET_SET,
    "name": "widget.get",
    "title": "Read a widget",
    "description": "Returns the widget.",
    "access": "read",
    "annotations": {**ANNOTATIONS, "read_only": True, "destructive": False, "idempotent": True},
}
del WIDGET_GET["idempotency_key"]

# widget.set's input is the contract's root and reaches a local $def, a recursive $def and another contract;
# its payload reaches a $def of a third contract. widget.get's input is a $def, and its payload is NoPayload.
# part resolves only against the widget's $id: the part contract's file lies in another directory.
# framed has keywords beside its $ref, and odd reaches a $def whose name needs escaping and percent-encoding.
WIDGET_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": TOOL_ID,
    "x-version": "0.3.0",
    "type": "object",
    "additionalProperties": False,
    "required": ["key", "size"],
    "properties": {
        "key": {"type": "string", "minLength": 1},
        "size": {"type": "integer", "minimum": 1},
        "shape": {"$ref": "#/$defs/Shape"},
        "tree": {"$ref": "#/$defs/Node"},
        "finding": {"$ref": "../common/finding.schema.json"},
        "part": {"$ref": "../generator-bundle-part/part.schema.json"},
        "framed": {
            "$ref": "#/$defs/Shape",
            "properties": {"width": {"type": "integer"}},
            "unevaluatedProperties": False,
        },
        "odd": {"$ref": "#/$defs/odd%20name~150%25"},
    },
    "$defs": {
        "odd name/50%": {"type": "string", "maxLength": 3},
        "Shape": {
            "type": "object",
            "required": ["kind"],
            "properties": {"kind": {"enum": ["round", "flat"]}},
        },
        "Node": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"children": {"type": "array", "items": {"$ref": "#/$defs/Node"}}},
        },
        "WidgetPayload": {
            "type": "object",
            "additionalProperties": False,
            "required": ["size"],
            "properties": {
                "size": {"type": "integer"},
                "job": {"$ref": "../jobs/job.schema.json#/$defs/JobHandle"},
            },
        },
        "WidgetGetArguments": {
            "type": "object",
            "additionalProperties": False,
            "required": ["part"],
            "properties": {"part": {"$ref": "#/$defs/Shape"}},
        },
    },
}
TOOLS = [
    LiftedTool(TOOL_REL, None, WIDGET_SET, "#/$defs/WidgetPayload"),
    LiftedTool(TOOL_REL, "WidgetGetArguments", WIDGET_GET, NO_PAYLOAD_REF),
]


def _published() -> list[Contract]:
    return load_contracts(REPO_ROOT / SCHEMAS_OUT)


# Its file lies beside the widget's, but its $id is in a directory of its own.
PART_REL = f"{TOOL_DIR}/part.schema.json"
PART_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": f"{BASE}/generator-bundle-part/part.schema.json",
    "x-version": "0.1.0",
    "type": "object",
    "additionalProperties": False,
    "required": ["code"],
    "properties": {"code": {"type": "string", "pattern": "^[A-Z]+$"}},
}


def _contracts(widget: dict[str, Any] = WIDGET_SCHEMA) -> list[Contract]:
    return [
        *_published(),
        Contract(TOOL_REL, copy.deepcopy(widget)),
        Contract(PART_REL, copy.deepcopy(PART_SCHEMA)),
    ]


def _example(rel_path: str, index: int = 0) -> Any:
    schema = json.loads((REPO_ROOT / SCHEMAS_OUT / rel_path).read_text())
    return copy.deepcopy(schema["examples"][index])


def _envelope(status: str) -> dict[str, Any]:
    """The envelope contract's own example of a ``status`` result."""
    examples = json.loads((REPO_ROOT / SCHEMAS_OUT / "envelope/envelope.schema.json").read_text())["examples"]
    return copy.deepcopy(next(example for example in examples if example["status"] == status))


@pytest.fixture
def bundles(tmp_path: Path) -> dict[str, Any]:
    """Every file the registry target writes for ``TOOLS``, by name."""
    contracts = _contracts()
    write_tool_registry(TOOLS, contracts, REPO_ROOT / MODELS_OUT, tmp_path)
    return {path.name: json.loads(path.read_text()) for path in tmp_path.iterdir()}


def _unbundled(schema_id: str) -> ContractValidator:
    return ContractValidator({"$ref": schema_id}, registry=contract_registry(_contracts()))


def _bundled(bundle: dict[str, Any]) -> ContractValidator:
    """A validator for ``bundle`` alone: any $ref out of it would fail to resolve."""
    return ContractValidator(bundle, registry=Registry())


def _refs(node: Any) -> list[str]:
    if isinstance(node, list):
        return [ref for item in node for ref in _refs(item)]
    if not isinstance(node, dict):
        return []
    own = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
    return own + [
        ref for key, value in node.items() if key not in ("examples", "const", "enum") for ref in _refs(value)
    ]


def test_the_registry_target_writes_two_self_contained_bundles_per_tool(bundles: dict[str, Any]) -> None:
    assert sorted(bundles) == [
        "registry.json",
        "widget.get.input.schema.json",
        "widget.get.output.schema.json",
        "widget.set.input.schema.json",
        "widget.set.output.schema.json",
    ]
    entries = {entry["descriptor"]["name"]: entry for entry in bundles["registry.json"]["tools"]}
    for name, entry in entries.items():
        given = bundles[entry["input_schema"]]
        result = bundles[entry["output_schema"]]
        assert given["$id"] == f"{BASE}/tools/{name}.input.schema.json"
        assert (given["x-contract"], given["x-version"]) == (entry["input"], entry["input"]["version"])
        assert result["$id"] == f"{BASE}/tools/{name}.output.schema.json"
        assert result["x-contract"] == {"id": ENVELOPE_ID, "version": _example_version("envelope")}
        assert (result["x-payload"], result["x-version"]) == (entry["payload"], entry["payload"]["version"])
        for bundle in (given, result):
            assert all(ref.startswith("#") for ref in _refs(bundle)), bundle["$id"]
            ContractValidator.check_schema(bundle)
    assert set(bundles["widget.set.input.schema.json"]["$defs"]) == {
        "common.finding",
        "common.finding.FindingArgument",
        "common.finding.FindingCode",
        "common.finding.ProjectPath",
        "common.quantity.quantity",
        "common.quantity.units",
        "generator-bundle-test.part",
        "generator-bundle-test.widget.Node",
        "generator-bundle-test.widget.Shape",
        "generator-bundle-test.widget.odd name/50%",
    }
    # The JSON pointer token is escaped (~1 for /), then percent-encoded (RFC 3986).
    odd = bundles["widget.set.input.schema.json"]["properties"]["odd"]
    assert odd == {"$ref": "#/$defs/generator-bundle-test.widget.odd%20name~150%25"}
    # The input of widget.get is a $def; the bundle is that definition, not the contract's root.
    assert bundles["widget.get.input.schema.json"]["required"] == ["part"]


def _example_version(area: str) -> str:
    return json.loads((REPO_ROOT / SCHEMAS_OUT / f"{area}/{area}.schema.json").read_text())["x-version"]


def _set_arguments() -> dict[str, Any]:
    return {
        "key": "k1",
        "size": 2,
        "shape": {"kind": "round"},
        "tree": {"children": [{"children": [{}]}]},
        "finding": _example("common/finding.schema.json"),
        "part": {"code": "AB"},
        "framed": {"kind": "round"},
        "odd": "abc",
    }


def _broken_finding() -> dict[str, Any]:
    arguments = _set_arguments()
    del arguments["finding"]["severity"]
    return arguments


VALID_SET_ARGUMENTS = {
    "every property": _set_arguments,
    "a framed shape with a width beside its $ref": lambda: {
        **_set_arguments(),
        "framed": {"kind": "flat", "width": 2},
    },
}
INVALID_SET_ARGUMENTS = {
    "missing key": lambda: {key: value for key, value in _set_arguments().items() if key != "key"},
    "size below its minimum": lambda: {**_set_arguments(), "size": 0},
    "an unknown property": lambda: {**_set_arguments(), "colour": "red"},
    "a shape outside its enum": lambda: {**_set_arguments(), "shape": {"kind": "square"}},
    "a recursive node with a stray key": lambda: {**_set_arguments(), "tree": {"children": [{"leaf": 1}]}},
    "a finding of another contract without its severity": _broken_finding,
    "a part, by a ref relative to the widget's $id, off its pattern": lambda: {
        **_set_arguments(),
        "part": {"code": "ab"},
    },
    "a framed shape with a property neither it nor its $ref evaluates": lambda: {
        **_set_arguments(),
        "framed": {"kind": "flat", "depth": 1},
    },
    "a framed shape with a width of the wrong type": lambda: {
        **_set_arguments(),
        "framed": {"kind": "flat", "width": "wide"},
    },
    "a framed shape without the kind its $ref requires": lambda: {**_set_arguments(), "framed": {"width": 2}},
    "an odd value over its percent-encoded $def's maxLength": lambda: {**_set_arguments(), "odd": "abcd"},
}


def test_the_input_bundle_gives_the_input_contracts_verdict(bundles: dict[str, Any]) -> None:
    published = _unbundled(TOOL_ID)
    bundled = _bundled(bundles["widget.set.input.schema.json"])
    for reason, make in VALID_SET_ARGUMENTS.items():
        assert published.is_valid(make()), reason
        assert bundled.is_valid(make()), reason
    for reason, make in INVALID_SET_ARGUMENTS.items():
        assert not published.is_valid(make()), reason
        assert not bundled.is_valid(make()), reason


def test_the_input_bundle_of_a_def_gives_that_defs_verdict(bundles: dict[str, Any]) -> None:
    published = _unbundled(f"{TOOL_ID}#/$defs/WidgetGetArguments")
    bundled = _bundled(bundles["widget.get.input.schema.json"])
    for instance, valid in [
        ({"part": {"kind": "flat"}}, True),
        ({"part": {"kind": "square"}}, False),
        ({}, False),
    ]:
        assert published.is_valid(instance) is valid
        assert bundled.is_valid(instance) is valid


def _output_verdict(envelope: dict[str, Any], payload_id: str) -> bool:
    """The unbundled verdict: the envelope contract, and the payload contract on a payload that is there."""
    if not _unbundled(ENVELOPE_ID).is_valid(envelope):
        return False
    return "payload" not in envelope or _unbundled(payload_id).is_valid(envelope["payload"])


def _ok(payload: Any) -> dict[str, Any]:
    return {**_envelope("ok"), "payload": payload}


def _without_payload(status: str) -> dict[str, Any]:
    envelope = _envelope(status)
    envelope.pop("payload", None)
    return envelope


def test_the_output_bundle_is_the_envelope_with_an_optional_narrowed_payload(bundles: dict[str, Any]) -> None:
    payload_id = f"{TOOL_ID}#/$defs/WidgetPayload"
    bundled = _bundled(bundles["widget.set.output.schema.json"])
    job = _envelope("pending")["job"]
    cases = {
        "an ok result with its payload": (_ok({"size": 3}), True),
        "an ok result whose payload holds a job handle": (_ok({"size": 3, "job": job}), True),
        "an ok result without a payload": (_without_payload("ok"), True),
        "a refused result without a payload": (_without_payload("refused"), True),
        "an error result without a payload": (_without_payload("error"), True),
        "a pending result without a payload": (_without_payload("pending"), True),
        "an ok result with a wrong payload": (_ok({"size": "big"}), False),
        "an ok result with another tool's payload": (_ok({"part": "x"}), False),
        "a refused result without its reason": (
            {key: value for key, value in _without_payload("refused").items() if key != "reason"},
            False,
        ),
    }
    for reason, (envelope, valid) in cases.items():
        assert _output_verdict(envelope, payload_id) is valid, reason
        assert bundled.is_valid(envelope) is valid, reason
    # The unnarrowed envelope takes any payload; the bundle doesn't.
    assert _unbundled(ENVELOPE_ID).is_valid(_ok({"size": "big"}))


def test_the_output_bundle_of_a_tool_without_a_payload_takes_only_an_empty_one(
    bundles: dict[str, Any],
) -> None:
    bundled = _bundled(bundles["widget.get.output.schema.json"])
    assert bundled.is_valid(_ok({}))
    assert bundled.is_valid(_without_payload("refused"))
    assert not bundled.is_valid(_ok({"size": 3}))


def test_every_bundle_resolves_beside_the_published_contracts_without_an_id_clash(
    bundles: dict[str, Any],
) -> None:
    published = _published()
    files = {name: bundle for name, bundle in bundles.items() if name != "registry.json"}
    bundle_ids = {bundle["$id"] for bundle in files.values()}
    assert len(bundle_ids) == len(files)
    assert not bundle_ids & {contract.schema_id for contract in published}
    registry = contract_registry(published).with_resources(
        (bundle["$id"], Resource.from_contents(bundle)) for bundle in files.values()
    )
    instances = {
        "widget.set.input.schema.json": _set_arguments(),
        "widget.get.input.schema.json": {"part": {"kind": "flat"}},
        "widget.set.output.schema.json": _ok({"size": 3}),
        "widget.get.output.schema.json": _ok({}),
    }
    for name, instance in instances.items():
        validator = ContractValidator({"$ref": files[name]["$id"]}, registry=registry)
        assert validator.is_valid(instance), name


def _write(schema: dict[str, Any], out_dir: Path, part: dict[str, Any] = PART_SCHEMA) -> None:
    contracts = [*_published(), Contract(TOOL_REL, schema), Contract(PART_REL, copy.deepcopy(part))]
    write_tool_registry(TOOLS[:1], contracts, REPO_ROOT / MODELS_OUT, out_dir)


def test_a_def_with_its_own_id_fails_the_bundle(tmp_path: Path) -> None:
    # Its relative $ref resolves against its own $id, not the contract's; the bundler refuses rather than guess.
    schema = copy.deepcopy(WIDGET_SCHEMA)
    schema["$defs"]["Shape"] = {
        "$id": f"{BASE}/generator-bundle-part/shape.schema.json",
        "$ref": "part.schema.json",
    }
    match = r"generator-bundle-test/widget\.schema\.json#/\$defs/Shape: a \$id below the contract's root"
    with pytest.raises(ToolRegistryError, match=match):
        _write(schema, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ({"$dynamicRef": "#meta"}, r"\$dynamicRef is not supported"),
        ({"$dynamicAnchor": "meta"}, r"\$dynamicAnchor is not supported"),
        ({"$recursiveRef": "#"}, r"\$recursiveRef is not supported"),
        ({"$anchor": "kind"}, r"\$anchor is not supported"),
        ({"$ref": "#kind"}, r"the \$ref fragment 'kind' is not a JSON pointer"),
    ],
)
def test_a_keyword_outside_the_bundlers_subset_fails_the_bundle(
    tmp_path: Path, kind: dict[str, Any], reason: str
) -> None:
    schema = copy.deepcopy(WIDGET_SCHEMA)
    schema["$defs"]["Shape"]["properties"]["kind"] = kind
    match = rf"generator-bundle-test/widget\.schema\.json#/\$defs/Shape/properties/kind: {reason}"
    with pytest.raises(ToolRegistryError, match=match):
        _write(schema, tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_keyword_outside_the_subset_in_an_inlined_contract_names_that_contract(tmp_path: Path) -> None:
    part = {**PART_SCHEMA, "properties": {"code": {"$anchor": "code", "type": "string"}}}
    match = r"generator-bundle-test/part\.schema\.json#/properties/code: \$anchor is not supported"
    with pytest.raises(ToolRegistryError, match=match):
        _write(copy.deepcopy(WIDGET_SCHEMA), tmp_path, part)


# widget.set's own rule over its whole result: an ok result carries a verdict and a payload, the rule's $ref is
# inlined as the payload's is, and its example is an ok result.
RESULT_RULE: dict[str, Any] = {
    "if": {"properties": {"status": {"const": "ok"}}},
    "then": {
        "required": ["verdict", "payload"],
        "properties": {"payload": {"$ref": "#/$defs/WidgetPayload"}},
    },
}


def _with_result(result: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    tools = [dataclasses.replace(TOOLS[0], result=result), TOOLS[1]]
    write_tool_registry(tools, _contracts(), REPO_ROOT / MODELS_OUT, out_dir)
    return {path.name: json.loads(path.read_text()) for path in out_dir.iterdir()}


def _ok_without_verdict(payload: Any) -> dict[str, Any]:
    return {key: value for key, value in _ok(payload).items() if key != "verdict"}


def test_a_tools_result_rule_and_examples_join_its_output_bundle_and_no_other(
    bundles: dict[str, Any], tmp_path: Path
) -> None:
    example = _ok({"size": 3})
    assert example["verdict"] == "pass"
    written = _with_result({**RESULT_RULE, "examples": [example]}, tmp_path)
    output = written["widget.set.output.schema.json"]
    before = bundles["widget.set.output.schema.json"]
    bundled = _bundled(output)

    assert output["allOf"] == [
        *before["allOf"],
        {
            **RESULT_RULE,
            "then": {
                **RESULT_RULE["then"],
                "properties": {"payload": {"$ref": "#/$defs/generator-bundle-test.widget.WidgetPayload"}},
            },
        },
    ]
    assert output["examples"] == [example]
    assert {key: value for key, value in output.items() if key not in ("allOf", "examples")} == {
        key: value for key, value in before.items() if key != "allOf"
    }
    assert "examples" not in before
    assert written["widget.get.output.schema.json"] == bundles["widget.get.output.schema.json"]
    assert [
        bundled.is_valid(envelope)
        for envelope in (example, _ok_without_verdict({"size": 3}), _without_payload("error"))
    ] == [
        True,
        False,
        True,
    ]


def test_a_result_example_its_output_bundle_refuses_fails_the_bundle(tmp_path: Path) -> None:
    with pytest.raises(
        ToolRegistryError, match=r"widget\.set\.output\.schema\.json: example 0 of the tool's result"
    ):
        _with_result({**RESULT_RULE, "examples": [_ok_without_verdict({"size": 3})]}, tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_ref_to_no_published_contract_fails_the_bundle(tmp_path: Path) -> None:
    schema = copy.deepcopy(WIDGET_SCHEMA)
    schema["$defs"]["Shape"] = {"$ref": "../common/gone.schema.json"}
    with pytest.raises(
        ToolRegistryError, match=r"'\.\./common/gone\.schema\.json' names no published contract"
    ):
        _write(schema, tmp_path)
    assert not list(tmp_path.iterdir())


# --- through the compiler: the files the generator writes --------------------------------------------------

WIDGET_TYPESPEC = f"""import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("{BASE}/{TOOL_DIR}/widget/")
@extension("x-history", #[#{{ version: "0.3.0", note: "The first version." }}])
namespace GeneratorBundleTest.Widget;

const widgetGet: Tool.Descriptor.ToolDescriptor = #{{
  name: "widget.get",
  title: "Read a widget",
  description: "Returns the widget.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{{ read_only: true, destructive: false, idempotent: true, open_world: false }},
}};

/** The arguments of widget.get */
@summary("widget arguments")
@id("{TOOL_ID}")
@extension("x-version", "0.3.0")
@extension("x-tool", widgetGet)
@extension("x-tool-payload", WidgetPayload)
model WidgetGetArguments {{
  part: string;
}}

model WidgetPayload {{
  size: integer;
}}
"""


@pytest.fixture
def contracts_dir(tmp_path: Path) -> Path:
    """The repository's TypeSpec contracts plus the widget tool.

    PR-justified: a test that uses this compiles the whole contract set (about 10 s), because a tool's schemas
    refer to the envelope, registry and common types. It guards the TypeSpec-to-registry path of every new tool,
    which nightly would report a day late. A smaller contract set doesn't compile.
    """
    target = tmp_path / CONTRACTS_DIR
    source = REPO_ROOT / CONTRACTS_DIR
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("node_modules", "tsp-output"))
    (target / "node_modules").symlink_to(source / "node_modules")
    (target / TOOL_DIR).mkdir()
    (target / TOOL_DIR / "widget.tsp").write_text(WIDGET_TYPESPEC)
    main = target / "main.tsp"
    main.write_text(main.read_text() + f'import "./{TOOL_DIR}/widget.tsp";\n')
    return target


@needs_tsp
def test_the_compiler_output_writes_the_tool_bundles(
    contracts_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The TypeScript and the reference docs need the UI and diagram toolchains and write nothing the bundles read.
    for writer in ("write_typescript", "write_docs"):
        monkeypatch.setattr(f"contracts_gen.generate.{writer}", lambda *_args, **_kwargs: None)
    tree = tmp_path / "tree"
    schemas_dir = tmp_path / "schemas"
    emitted = write_published_schemas(contracts_dir, schemas_dir)
    generate_from_schemas(schemas_dir, tree, emitted.tools, emitted.root_names)
    tools_dir = tree / TOOLS_OUT
    output_file = tools_dir / "widget.get.output.schema.json"
    output = json.loads(output_file.read_text())
    assert output["properties"]["payload"]["$ref"] == "#/$defs/generator-bundle-test.widget.WidgetPayload"
    assert _bundled(output).is_valid(_ok({"size": 3}))
    assert not _bundled(output).is_valid(_ok({"size": "big"}))
    given = json.loads((tools_dir / "widget.get.input.schema.json").read_text())
    assert _bundled(given).is_valid({"part": "a"})
    assert not _bundled(given).is_valid({"part": 1})

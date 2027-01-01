# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The contract generator in tools/gen (ADR-0017): TypeSpec to the published schemas, then the models,
fixtures, TypeScript and docs generated from those, and drift."""

from __future__ import annotations

import copy
import fcntl
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, get_args

import pytest
from ajv_support import VALIDATORS, ajv_calls, needs_ajv, run_ajv
from benchhand_contracts import ContractViolation, validate, validation, violations
from benchhand_contracts.models.jobs.job_schema import JobSettings
from benchhand_contracts.validation import ContractValidator
from contracts_gen import keep_file_roots
from contracts_gen.docs import type_expr, write_docs
from contracts_gen.emit import TSP, TypeSpecError, read_source, write_published_schemas
from contracts_gen.examples import ExampleError, contract_registry, write_examples
from contracts_gen.generate import compare, drift, generate, generate_from_schemas, publish
from contracts_gen.history import HistoryEntry, HistoryError, check_history
from contracts_gen.indexes import IndexSourceError, write_indexes
from contracts_gen.normalise import Source
from contracts_gen.python_models import PythonGenerationError, write_python
from contracts_gen.sources import (
    CONTRACTS_DIR,
    EXAMPLES_OUT,
    OUTPUT_DIRS,
    REPO_ROOT,
    SCHEMAS_OUT,
    Contract,
    ContractSourceError,
    load_contracts,
    markdown_prose,
    write_class_named,
)
from contracts_gen.typescript import write_typescript, write_validators
from contracts_gen.versions import render_history_page, render_versions_index
from datamodel_code_generator import _paths as datamodel_paths
from pydantic import RootModel

NODE_READY = (
    shutil.which("node") is not None
    and all(
        (REPO_ROOT / "ui" / "shared" / "node_modules" / name).is_dir()
        for name in ("ajv", "json-schema-to-typescript")
    )
    and (REPO_ROOT / CONTRACTS_DIR / TSP).is_file()
)
needs_node = pytest.mark.skipif(not NODE_READY, reason="needs node and `pnpm install` in ui/ and contracts/")

# A directory no real contract uses, so the copied contracts tree can never already have it.
SYNTHETIC_DIR = "generator-test"
SYNTHETIC_PACKAGE = "generator_test"  # datamodel-codegen's module name for SYNTHETIC_DIR
NEW_ID = f"https://benchhand.dev/contracts/{SYNTHETIC_DIR}/widget.schema.json"
NEW_SOURCE = f"contracts/{SYNTHETIC_DIR}/widget.tsp"
NEW_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": NEW_ID,
    "title": "widget",
    "x-version": "1.0.0",
    "type": "object",
    "properties": {
        "part": {"$ref": "#/$defs/PartNumber"},
        "kind": {"$ref": "../provider/protocol.schema.json#/$defs/HookKind"},
        "notes": {"type": "object", "properties": {"text": {"type": "string"}}},
    },
    "required": ["part"],
    "additionalProperties": False,
    "allOf": [{"if": {"required": ["kind"]}, "then": {"required": ["part"]}}],
    "$defs": {
        "PartNumber": {"type": "string", "pattern": "^[A-Z]{3}-[0-9]{4}$", "examples": ["LMP-0003"]},
        "PartAlias": {"$ref": "#/$defs/PartNumber"},
        "semantic_id": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"},
        "route_kind": {"$ref": "#/$defs/semantic_id"},
        "Unused": {"type": "integer"},
    },
    "examples": [{"part": "LMP-0003", "kind": "kernel"}],
}


# NEW_SCHEMA's core, as TypeSpec: a closed root with a local and a cross-contract $ref, a condition, an open
# nested object, and examples.
NEW_TYPESPEC = f"""import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/{SYNTHETIC_DIR}/widget/")
@extension("x-history", #[#{{ version: "1.0.0", note: "The first version." }}])
namespace GeneratorTest.Widget;

/** A widget. */
@summary("widget")
@id("{NEW_ID}")
@extension("x-version", "1.0.0")
@extension("allOf", #[#{{ `if`: #{{ required: #["kind"] }}, `then`: #{{ required: #["part"] }} }}])
model Widget {{
  part: PartNumber;
  kind?: Provider.Protocol.HookKind;
  notes?: {{
    text?: string;
    ...Record<unknown>;
  }};
}}

@example("LMP-0003")
@pattern("^[A-Z]{{3}}-[0-9]{{4}}$")
scalar PartNumber extends string;

@@example(Widget, #{{ part: "LMP-0003", kind: "kernel" }});
"""


@pytest.fixture
def schemas_dir(tmp_path: Path) -> Path:
    """The published schemas plus a new one in a new directory: the input of every generator after emit."""
    target = tmp_path / "schemas"
    shutil.copytree(REPO_ROOT / SCHEMAS_OUT, target)
    (target / SYNTHETIC_DIR).mkdir()
    (target / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(NEW_SCHEMA, indent=2))
    return target


@pytest.fixture
def contracts_dir(tmp_path: Path) -> Path:
    """The repository's TypeSpec contracts plus a new contract in a new directory."""
    target = tmp_path / CONTRACTS_DIR
    source = REPO_ROOT / CONTRACTS_DIR
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("node_modules", "tsp-output"))
    (target / "node_modules").symlink_to(source / "node_modules")
    (target / SYNTHETIC_DIR).mkdir()
    _write_widget(target, NEW_TYPESPEC)
    main = target / "main.tsp"
    main.write_text(main.read_text() + f'import "./{SYNTHETIC_DIR}/widget.tsp";\n')
    return target


def _write_widget(contracts_dir: Path, source: str) -> None:
    (contracts_dir / SYNTHETIC_DIR / "widget.tsp").write_text(source)


def test_load_contracts_discovers_every_schema_file(schemas_dir: Path) -> None:
    rel_paths = [contract.rel_path for contract in load_contracts(schemas_dir)]
    assert rel_paths == sorted(rel_paths)
    assert {
        "provider/protocol.schema.json",
        "provider/manifest.schema.json",
        f"{SYNTHETIC_DIR}/widget.schema.json",
    } <= set(rel_paths)


def test_the_versions_index_lists_each_contract_with_its_history_page_and_each_removed_contract(
    schemas_dir: Path, tmp_path: Path
) -> None:
    # bhn-nmbtp: the history is the contract's x-history; a removed contract keeps its hand-written page
    removed = tmp_path / "versions"
    (removed / "config").mkdir(parents=True)
    (removed / "config" / "trust.md").write_text("# `config/trust` version history\n")
    history = {f"{SYNTHETIC_DIR}/widget.schema.json": (HistoryEntry("1.0.0", "The first version."),)}
    rows = {
        line.split(" | ")[0].removeprefix("| "): line
        for line in render_versions_index(load_contracts(schemas_dir), history, removed).splitlines()
        if line.startswith("| `")
    }
    assert rows[f"`{SYNTHETIC_DIR}/widget`"] == (
        f"| `{SYNTHETIC_DIR}/widget` | `1.0.0` | [{SYNTHETIC_DIR}/widget](versions/{SYNTHETIC_DIR}/widget.md) |"
    )
    assert (
        rows["`config/trust`"]
        == "| `config/trust` | not published | [config/trust](../versions/config/trust.md) |"
    )
    assert rows["`cel/bundle`"] == f"| `cel/bundle` | `{_published_version('cel/bundle')}` | none |"


def _published_version(name: str) -> str:
    return json.loads((REPO_ROOT / SCHEMAS_OUT / f"{name}.schema.json").read_text())["x-version"]


def test_a_history_page_lists_the_entries_newest_first_under_their_versions() -> None:
    page = render_history_page(
        "record/widget",
        (HistoryEntry("1.1.0", "Adds `colour`.\n\nMigration note: none."), HistoryEntry("1.0.0", "First.")),
    )
    assert page.split("\n")[4:] == [
        "## 1.1.0",
        "",
        "Adds `colour`.",
        "",
        "Migration note: none.",
        "",
        "## 1.0.0",
        "",
        "First.",
        "",
    ]


def _namespace(history: Any) -> dict[str, Any]:
    return {"baseUri": "https://benchhand.dev/contracts/demo/widget/", "extensions": {"x-history": history}}


def test_the_source_takes_x_history_off_the_namespace_keyed_by_the_contract() -> None:
    source = Source.from_json(
        {
            "declarations": [],
            "namespaces": [
                _namespace([{"version": "1.1.0", "note": "B"}, {"version": "1.0.0", "note": "A"}])
            ],
        },
        "https://benchhand.dev/contracts/",
    )
    assert source.history == {
        "demo/widget.schema.json": (HistoryEntry("1.1.0", "B"), HistoryEntry("1.0.0", "A"))
    }


@pytest.mark.parametrize(
    ("history", "message"),
    [
        ([], "must list at least one entry"),
        ([{"version": "1.0", "note": "A"}], "'1.0' is not MAJOR.MINOR.PATCH"),
        ([{"version": "01.0.0", "note": "A"}], "is not MAJOR.MINOR.PATCH"),
        ([{"version": "1.0.0", "note": " "}], "a nonempty note"),
        ([{"version": "1.0.0", "note": "A", "bead": "x"}], "an entry is #{ version, note }"),
        ([{"version": "1.0.0", "note": "A"}, {"version": "1.0.0", "note": "B"}], "1.0.0 follows a version"),
        ([{"version": "1.0.0", "note": "A"}, {"version": "1.1.0", "note": "B"}], "newest first"),
    ],
    ids=["empty", "short", "leading-zero", "blank-note", "extra-key", "twice", "oldest-first"],
)
def test_an_x_history_that_is_not_versioned_notes_newest_first_is_refused(history: Any, message: str) -> None:
    with pytest.raises(HistoryError, match=re.escape(message)):
        Source.from_json(
            {"declarations": [], "namespaces": [_namespace(history)]}, "https://benchhand.dev/contracts/"
        )


@pytest.mark.parametrize(
    ("history", "message"),
    [
        ({}, "demo/widget.schema.json: no x-history on its namespace; add an entry for 1.1.0"),
        (
            {"demo/widget.schema.json": (HistoryEntry("1.0.0", "A"),)},
            "demo/widget.schema.json: the newest x-history entry is 1.0.0, but x-version is 1.1.0",
        ),
        (
            {
                "demo/widget.schema.json": (HistoryEntry("1.1.0", "A"),),
                "demo/gone.schema.json": (HistoryEntry("1.0.0", "A"),),
            },
            "demo/gone.schema.json: x-history on a namespace that publishes no contract",
        ),
    ],
    ids=["missing", "behind-x-version", "no-contract"],
)
def test_a_contract_whose_newest_history_entry_is_not_its_x_version_is_refused(
    history: dict[str, Any], message: str
) -> None:
    with pytest.raises(HistoryError, match=re.escape(message)):
        check_history({"demo/widget.schema.json": {"x-version": "1.1.0"}}, history)


def _write_files(schemas_dir: Path, bodies: dict[str, dict[str, Any]]) -> None:
    """One ``generator-test/<name>.schema.json`` per entry; the body adds to an empty object schema."""
    for name, body in bodies.items():
        schema = {
            **NEW_SCHEMA,
            "$id": NEW_ID.replace("widget", name),
            "properties": {},
            "required": [],
            **body,
        }
        (schemas_dir / SYNTHETIC_DIR / f"{name}.schema.json").write_text(json.dumps(schema))


def _write_pair(schemas_dir: Path, *, second_ref: str) -> None:
    """``generator-test/first`` refers to ``second``'s ``Other``; ``second`` refers to ``second_ref``."""
    _write_files(
        schemas_dir,
        {
            "first": {
                "$defs": {"Mine": {"$ref": "second.schema.json#/$defs/Other"}, "Plain": {"type": "string"}}
            },
            "second": {"$defs": {"Other": {"$ref": second_ref}, "Plain": {"type": "string"}}},
        },
    )


def _file(name: str) -> str:
    return f"{SYNTHETIC_DIR}/{name}.schema.json"


def test_load_contracts_refuses_a_cross_file_ref_cycle_and_names_both_schemas(schemas_dir: Path) -> None:
    _write_pair(schemas_dir, second_ref="first.schema.json#/$defs/Mine")
    first, second = _file("first"), _file("second")
    with pytest.raises(ContractSourceError) as exc:
        load_contracts(schemas_dir)
    assert str(exc.value) == (
        f"{first} and {second} refer to each other in a $ref cycle "
        f"({first}#/$defs/Mine -> {second}#/$defs/Other -> {first}#/$defs/Mine)"
    )


def test_a_three_file_ref_cycle_is_printed_as_its_path(schemas_dir: Path) -> None:
    _write_files(
        schemas_dir,
        {
            "a": {"$defs": {"A": {"$ref": "b.schema.json#/$defs/B"}}},
            "b": {"$defs": {"B": {"$ref": "c.schema.json#/$defs/C"}}},
            "c": {"$defs": {"C": {"$ref": "a.schema.json#/$defs/A"}}},
        },
    )
    a, b, c = _file("a"), _file("b"), _file("c")
    with pytest.raises(ContractSourceError) as exc:
        load_contracts(schemas_dir)
    assert str(exc.value) == (
        f"{a}, {b} and {c} refer to each other in a $ref cycle "
        f"({a}#/$defs/A -> {b}#/$defs/B -> {c}#/$defs/C -> {a}#/$defs/A)"
    )


def test_a_cross_file_ref_cycle_through_a_property_pointer_is_refused(schemas_dir: Path) -> None:
    _write_files(
        schemas_dir,
        {
            "a": {"properties": {"x": {"$ref": "b.schema.json#/properties/y"}}},
            "b": {"properties": {"y": {"$ref": "a.schema.json#/properties/x"}}},
        },
    )
    with pytest.raises(ContractSourceError, match="refer to each other in a .ref cycle"):
        load_contracts(schemas_dir)


def test_refs_to_terminal_leaves_in_each_other_are_not_a_cycle(schemas_dir: Path) -> None:
    _write_files(
        schemas_dir,
        {
            "a": {
                "properties": {"leaf": {"type": "string"}, "use": {"$ref": "b.schema.json#/properties/leaf"}}
            },
            "b": {
                "properties": {"leaf": {"type": "string"}, "use": {"$ref": "a.schema.json#/properties/leaf"}}
            },
        },
    )
    assert {_file("a"), _file("b")} <= {c.rel_path for c in load_contracts(schemas_dir)}


def test_a_ref_string_inside_instance_data_is_not_an_edge(schemas_dir: Path) -> None:
    back = {"$ref": "a.schema.json#/$defs/A"}
    _write_files(
        schemas_dir,
        {
            "a": {"$defs": {"A": {"$ref": "b.schema.json#/$defs/B"}}},
            "b": {
                "$defs": {
                    "B": {
                        "type": "object",
                        "examples": [back],
                        "default": back,
                        "const": back,
                        "enum": [back],
                    }
                }
            },
        },
    )
    assert {_file("a"), _file("b")} <= {c.rel_path for c in load_contracts(schemas_dir)}


def test_a_cross_file_ref_cycle_fails_before_datamodel_codegen_runs(
    schemas_dir: Path, tmp_path: Path
) -> None:
    _write_pair(schemas_dir, second_ref="first.schema.json#/$defs/Mine")
    out_root = tmp_path / "out"
    with pytest.raises(ContractSourceError, match="refer to each other in a .ref cycle"):
        generate_from_schemas(schemas_dir, out_root)
    assert not out_root.exists()


def test_files_that_refer_to_each_other_without_a_definition_cycle_load(schemas_dir: Path) -> None:
    _write_pair(schemas_dir, second_ref="first.schema.json#/$defs/Plain")
    assert f"{SYNTHETIC_DIR}/second.schema.json" in [c.rel_path for c in load_contracts(schemas_dir)]


def test_a_definition_that_refers_to_itself_within_one_file_loads(schemas_dir: Path) -> None:
    _write_pair(schemas_dir, second_ref="#/$defs/Other")
    assert f"{SYNTHETIC_DIR}/second.schema.json" in [c.rel_path for c in load_contracts(schemas_dir)]


def test_load_contracts_refuses_an_absolute_ref(schemas_dir: Path) -> None:
    schema = {**NEW_SCHEMA, "properties": {"part": {"$ref": "https://example.com/other.schema.json"}}}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    with pytest.raises(ContractSourceError, match="must be relative"):
        load_contracts(schemas_dir)


@pytest.mark.parametrize(
    "prop",
    [
        {"type": "string", "description": "A CEL guard"},
        {"type": "array", "description": "CEL requirements", "items": {"type": "string"}},
    ],
)
def test_load_contracts_refuses_a_cel_expression_that_is_a_plain_string(schemas_dir: Path, prop: Any) -> None:
    schema = {**NEW_SCHEMA, "properties": {"guard": prop}}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    with pytest.raises(ContractSourceError, match="#/properties/guard: a CEL expression is a plain string"):
        load_contracts(schemas_dir)


def test_load_contracts_takes_a_cel_expression_that_refers_to_the_cel_type(schemas_dir: Path) -> None:
    prop = {"description": "A CEL guard", "$ref": "../common/cel.schema.json#/$defs/CelExpression"}
    schema = {**NEW_SCHEMA, "properties": {"guard": prop}}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    assert f"{SYNTHETIC_DIR}/widget.schema.json" in [
        contract.rel_path for contract in load_contracts(schemas_dir)
    ]


@pytest.mark.parametrize("keyword", ["examples", "default", "const", "enum", "x-payload"])
def test_load_contracts_does_not_lint_instance_data_that_looks_like_a_cel_schema(
    schemas_dir: Path, keyword: str
) -> None:
    payload = {"description": "CEL output", "type": "string"}
    data = [payload] if keyword in ("examples", "enum") else payload
    schema = {**NEW_SCHEMA, "properties": {"payload": {"type": "object", keyword: data}}}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    assert f"{SYNTHETIC_DIR}/widget.schema.json" in [
        contract.rel_path for contract in load_contracts(schemas_dir)
    ]


def test_load_contracts_lints_a_property_named_like_a_data_keyword(schemas_dir: Path) -> None:
    schema = {**NEW_SCHEMA, "properties": {"default": {"type": "string", "description": "A CEL guard"}}}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    with pytest.raises(ContractSourceError, match="#/properties/default: a CEL expression is a plain string"):
        load_contracts(schemas_dir)


@needs_node
def test_a_typespec_contract_is_published_under_its_id_with_file_relative_refs(
    contracts_dir: Path, tmp_path: Path
) -> None:
    write_published_schemas(contracts_dir, tmp_path)
    published = json.loads((tmp_path / SYNTHETIC_DIR / "widget.schema.json").read_text())
    assert published == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": NEW_ID,
        "title": "widget",
        "description": "A widget.",
        "x-version": "1.0.0",
        "type": "object",
        "properties": {
            "part": {"$ref": "#/$defs/PartNumber"},
            "kind": {"$ref": "../provider/protocol.schema.json#/$defs/HookKind"},
            "notes": {"type": "object", "properties": {"text": {"type": "string"}}},
        },
        "required": ["part"],
        "additionalProperties": False,
        "allOf": NEW_SCHEMA["allOf"],
        "examples": NEW_SCHEMA["examples"],
        "$defs": {"PartNumber": NEW_SCHEMA["$defs"]["PartNumber"]},
    }


@needs_node
def test_the_compiler_lists_the_declarations_in_source_order(contracts_dir: Path) -> None:
    # The TypeSpec compiler reads the names, so a backticked name, an @id and a template need no parser of
    # our own; a template isn't a declaration until it is instantiated, and its instance is inlined. A
    # relative @id resolves against the namespace's @baseUri, as the emitter resolves it.
    extra = (
        "\nmodel Box<T> {\n  value: T;\n}\n\n"
        '@id("https://benchhand.dev/contracts/generator-test/widget/renamed.json")\n'
        "model Original {\n  box: Box<string>;\n}\n\nscalar `then` extends string;\n"
        '\n@id("relative.json")\nscalar Relative extends string;\n'
    )
    _write_widget(contracts_dir, NEW_TYPESPEC + extra)
    widget = f"{NEW_ID.removesuffix('.schema.json')}/"
    ids = [schema_id for schema_id in read_source(contracts_dir).ids if schema_id.startswith(widget[:-1])]
    assert ids == [
        NEW_ID,
        f"{widget}PartNumber.json",
        f"{widget}renamed.json",
        f"{widget}then.json",
        f"{widget}relative.json",
    ]


@needs_node
def test_a_typespec_warning_fails_the_compile(contracts_dir: Path, tmp_path: Path) -> None:
    # The JSON Schema emitter warns about a scalar it can't map; --warn-as-error makes that a failure.
    _write_widget(
        contracts_dir, NEW_TYPESPEC + "\nscalar Unmapped;\n\nmodel Holder {\n  value: Unmapped;\n}\n"
    )
    with pytest.raises(TypeSpecError, match="unknown-scalar"):
        write_published_schemas(contracts_dir, tmp_path)


def test_python_models_cover_a_new_schema_without_generator_changes(
    schemas_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contracts = load_contracts(schemas_dir)
    out = tmp_path / "out" / "generated_models"
    write_python(contracts, schemas_dir, out)
    header = (out / SYNTHETIC_PACKAGE / "widget_schema.py").read_text().splitlines()[:2]
    assert header[1] == f"# Source: {NEW_SOURCE}"
    # The module imports, so its $ref into ../provider/protocol became a working cross-package import.
    monkeypatch.syspath_prepend(str(out.parent))
    try:
        widget = importlib.import_module(f"generated_models.{SYNTHETIC_PACKAGE}.widget_schema").Widget
        # An object the schema leaves open keeps the keys it doesn't name; a closed one refuses them.
        notes = {"text": "keep", "author": "sjors"}
        assert widget.model_validate({"part": "LMP-0003", "notes": notes}).model_dump(
            mode="json", exclude_unset=True
        ) == {"part": "LMP-0003", "notes": notes}
        with pytest.raises(ValueError, match="Extra inputs"):
            widget.model_validate({"part": "LMP-0003", "colour": "red"})
    finally:
        for name in [name for name in sys.modules if name.startswith("generated_models")]:
            del sys.modules[name]


# A provisional root of the synthetic contract, whose prose title differs from its TypeSpec name.
GADGET_TYPESPEC = f"""import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/{SYNTHETIC_DIR}/widget/")
@extension("x-history", #[#{{ version: "0.1.0", note: "The first version." }}])
namespace GeneratorTest.Widget;

/** Provisional: a gadget. */
@summary("benchhand gadget, provisional")
@id("https://benchhand.dev/contracts/{SYNTHETIC_DIR}/widget.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model Gadget {{
  part: PartNumber;
}}

@pattern("^[A-Z]{{3}}-[0-9]{{4}}$")
scalar PartNumber extends string;

@@example(Gadget, #{{ part: "LMP-0003" }});
"""
WIDGET_PATH = f"{SYNTHETIC_DIR}/widget.schema.json"


@needs_node
def test_a_generated_root_class_takes_the_typespec_name_and_the_schema_keeps_its_title(
    contracts_dir: Path, tmp_path: Path
) -> None:
    _write_widget(contracts_dir, GADGET_TYPESPEC)
    schemas, named = tmp_path / "schemas", tmp_path / "named"
    emitted = write_published_schemas(contracts_dir, schemas)
    assert emitted.root_names[WIDGET_PATH] == "Gadget"
    widget = [contract for contract in load_contracts(schemas) if contract.rel_path == WIDGET_PATH]
    write_class_named(widget, emitted.root_names, named)
    write_python(widget, named, tmp_path / "models")
    write_typescript(widget, schemas, tmp_path / "ts", named)
    write_validators(widget, schemas, tmp_path / "validators")

    python = (tmp_path / "models" / "generator_test" / "widget_schema.py").read_text()
    types = (tmp_path / "ts" / SYNTHETIC_DIR / "widget.ts").read_text()
    assert re.findall(r"^class (\w+)\(", python, re.M) == ["Gadget"]
    assert re.findall(r"^export (?:type|interface|enum) (\w+)\b", types, re.M) == ["PartNumber", "Gadget"]
    published = json.loads((schemas / WIDGET_PATH).read_text())
    assert (published["title"], published["x-status"]) == ("benchhand gadget, provisional", "provisional")
    # The validator is compiled from the published schema, so it keeps the published title.
    assert (
        '"title":"benchhand gadget, provisional"'
        in (tmp_path / "validators" / SYNTHETIC_DIR / "widget.validate.js").read_text()
    )


def test_a_root_name_that_a_defs_class_would_also_take_is_refused(tmp_path: Path) -> None:
    schema = {
        "$id": "https://benchhand.dev/contracts/demo/size.schema.json",
        "$defs": {"size_unit": {}},
    }
    with pytest.raises(ContractSourceError, match="SizeUnit would name the same class as \\$defs/size_unit"):
        write_class_named(
            [Contract("demo/size.schema.json", schema)], {"demo/size.schema.json": "SizeUnit"}, tmp_path
        )


def test_a_root_class_the_generator_numbers_against_a_class_of_another_file_is_refused(
    tmp_path: Path,
) -> None:
    # The case of record/decision's root named Decision: common's $defs/decision takes the class name Decision,
    # so datamodel-codegen numbers the oneOf root (Decision3). No local $defs name collides with it.
    base = "https://benchhand.dev/contracts/demo"
    common = {
        "$id": f"{base}/common.schema.json",
        "title": "DemoCommon",
        "$defs": {"decision": {"type": "string"}},
    }
    decision = {
        "$id": f"{base}/decision.schema.json",
        "title": "benchhand decision, provisional",
        "type": "object",
        "properties": {"id": {"$ref": "common.schema.json#/$defs/decision"}},
        "oneOf": [{"$ref": "#/$defs/gate"}, {"$ref": "#/$defs/design"}],
        "$defs": {
            "gate": {"type": "object", "properties": {"g": {"type": "string"}}},
            "design": {"type": "object", "properties": {"d": {"type": "string"}}},
        },
    }
    contracts = [Contract("demo/common.schema.json", common), Contract("demo/decision.schema.json", decision)]
    names = {"demo/common.schema.json": "DemoCommon", "demo/decision.schema.json": "Decision"}
    write_class_named(contracts, names, tmp_path / "named")

    with pytest.raises(PythonGenerationError, match=r"class is Decision\d+, not its TypeSpec name Decision"):
        write_python(contracts, tmp_path / "named", tmp_path / "models", names)


def _synthetic_schema(name: str, body: dict[str, Any]) -> dict[str, Any]:
    base = f"https://benchhand.dev/contracts/{SYNTHETIC_DIR}/{name}.schema.json"
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": base,
        "x-version": "1.0.0",
        **body,
    }


# A contract whose own root is a oneOf, so datamodel-codegen gives it a root model, and a $defs scalar beside it.
STAMP_SCHEMA = _synthetic_schema(
    "stamp",
    {
        "title": "synthetic stamp",
        "type": "object",
        "additionalProperties": False,
        "properties": {"tool": {"type": "string"}, "digest": {"$ref": "#/$defs/Digest"}},
        "oneOf": [{"required": ["tool"]}, {"required": ["digest"]}],
        "$defs": {"Digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
    },
)
# A contract that references the stamp's file root and its $defs scalar.
HOLDER_SCHEMA = _synthetic_schema(
    "holder",
    {
        "title": "synthetic holder",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "stamp": {"$ref": "stamp.schema.json"},
            "digest": {"$ref": "stamp.schema.json#/$defs/Digest"},
        },
    },
)


def test_python_models_keep_a_contract_root_that_another_contract_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    schemas = tmp_path / "schemas"
    (schemas / SYNTHETIC_DIR).mkdir(parents=True)
    for name, schema in (("stamp", STAMP_SCHEMA), ("holder", HOLDER_SCHEMA)):
        (schemas / SYNTHETIC_DIR / f"{name}.schema.json").write_text(json.dumps(schema, indent=2))
    out = tmp_path / "out" / "generated_models"
    write_python(load_contracts(schemas), schemas, out)
    monkeypatch.syspath_prepend(str(out.parent))
    try:
        stamp = importlib.import_module(f"generated_models.{SYNTHETIC_PACKAGE}.stamp_schema")
        holder = importlib.import_module(
            f"generated_models.{SYNTHETIC_PACKAGE}.holder_schema"
        ).SyntheticHolder
        branches = (stamp.SyntheticStamp1, stamp.SyntheticStamp2)
        # The referenced file root stays written in its own module, as it is when nothing references it.
        assert issubclass(stamp.SyntheticStamp, RootModel)
        assert get_args(stamp.SyntheticStamp.model_fields["root"].annotation) == branches
        # The holder still inlines it, and the $defs scalar still collapses to a plain str, with no RootModel.
        assert get_args(holder.model_fields["stamp"].annotation) == (*branches, type(None))
        assert holder.model_fields["digest"].annotation == str | None
        assert not hasattr(stamp, "Digest")
    finally:
        for name in [name for name in sys.modules if name.startswith("generated_models")]:
            del sys.modules[name]


def test_python_models_read_same_named_inputs_in_path_order_whatever_the_file_system_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The generator sorts its inputs by file name and keeps files of one name in the file system's order; the
    runner orders them by path, so ``project/drawing`` and ``record/drawing`` number their shared classes the same
    way in every scratch directory (a fresh generation on CI once numbered them the other way round)."""
    for folder in ("record", "project"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "drawing.schema.json").write_text("{}")
    (tmp_path / "project" / "aaa.schema.json").write_text("{}")
    listed = [tmp_path / "record/drawing.schema.json", tmp_path / "project/aaa.schema.json"]
    listed.append(tmp_path / "project/drawing.schema.json")
    monkeypatch.setattr(keep_file_roots, "_iter_input_files", lambda *_: iter(listed))
    monkeypatch.setattr(datamodel_paths, "iter_input_files", keep_file_roots._input_files_in_path_order)
    ordered = datamodel_paths.input_files_under(tmp_path, order="name")
    assert [path.relative_to(tmp_path).as_posix() for path in ordered] == [
        "project/aaa.schema.json",
        "project/drawing.schema.json",
        "record/drawing.schema.json",
    ]


def test_fixtures_hold_valid_examples_and_rejected_mutations(schemas_dir: Path, tmp_path: Path) -> None:
    contracts = load_contracts(schemas_dir)
    write_examples(contracts, tmp_path)
    registry = contract_registry(contracts)
    document = json.loads((tmp_path / SYNTHETIC_DIR / "widget.examples.json").read_text())
    assert document["$comment"].endswith(f"Source: {NEW_SOURCE}")
    cases = {case["schema_id"]: case for case in document["cases"]}
    assert set(cases) == {NEW_ID, f"{NEW_ID}#/$defs/PartNumber"}
    for schema_id, case in cases.items():
        validator = ContractValidator({"$ref": schema_id}, registry=registry)
        assert case["valid"] and all(validator.is_valid(example) for example in case["valid"])
        assert case["invalid"] and not any(
            validator.is_valid(fixture["instance"]) for fixture in case["invalid"]
        )
    root_mutations = {(fixture["mutation"], fixture["pointer"]) for fixture in cases[NEW_ID]["invalid"]}
    assert root_mutations == {
        ("remove-property", "/part"),
        ("add-unknown-property", "/x-conformance-unknown"),
        ("wrong-type", "/part"),
    }
    assert cases[f"{NEW_ID}#/$defs/PartNumber"]["invalid"] == [
        {"example": 0, "mutation": "wrong-type", "pointer": "", "instance": 12345}
    ]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"examples": [{"part": "lowercase"}]}, r"widget\.schema\.json: examples\[0\] doesn't validate"),
        (
            {"properties": {**NEW_SCHEMA["properties"], "note": {"type": "string", "examples": [3]}}},
            r"widget\.schema\.json#/properties/note: examples\[0\] doesn't validate",
        ),
        (
            {
                "$defs": {
                    **NEW_SCHEMA["$defs"],
                    "Loose": {"anyOf": [{"type": "string"}, {}], "examples": ["x"]},
                }
            },
            r"#/\$defs/Loose: no mutation of its examples is rejected",
        ),
    ],
    ids=["invalid-root-example", "invalid-nested-example", "no-invalid-fixture"],
)
def test_examples_that_cant_be_fixtures_fail_generation(
    schemas_dir: Path, tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    schema = {**NEW_SCHEMA, **changes}
    (schemas_dir / SYNTHETIC_DIR / "widget.schema.json").write_text(json.dumps(schema))
    with pytest.raises(ExampleError, match=message):
        write_examples(load_contracts(schemas_dir), tmp_path)


def test_docs_render_each_contract_and_an_index(schemas_dir: Path, tmp_path: Path) -> None:
    write_docs(load_contracts(schemas_dir), tmp_path)
    page = (tmp_path / SYNTHETIC_DIR / "widget.md").read_text()
    assert page.startswith("# widget\n\nGenerated by tools/gen (`task contracts`). Do not edit.")
    assert f"](../../../../{NEW_SOURCE})" in page
    assert "| `part` | [`PartNumber`](#partnumber) | yes |" in page
    assert "| `kind` | [`HookKind`](../provider/protocol.md#hookkind) | no |" in page
    assert "### `Unused`" in page
    assert "Type: object\n" in page  # the allOf of conditions doesn't hide the type
    assert 'Condition:\n\n```json\n{\n  "if": {\n    "required": [\n      "kind"' in page
    assert f"[widget]({SYNTHETIC_DIR}/widget.md)" in (tmp_path / "README.md").read_text()


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("common.schema.json#/$defs/Decision", "[`Decision`](common.md#decision)"),
        # A property has a table row, not a heading, so its link has no anchor.
        ("part.schema.json#/properties/transparency", "[`part.transparency`](part.md)"),
        ("#/properties/transparency", "`transparency`"),
        # The same holds for a property of a definition.
        ("decision.schema.json#/$defs/approval/properties/channel", "[`decision.channel`](decision.md)"),
    ],
)
def test_docs_link_a_ref_only_to_an_anchor_that_exists(ref: str, expected: str) -> None:
    assert type_expr({"$ref": ref}, None) == expected  # pyright: ignore[reportArgumentType]


def _descriptions(node: Any, pointer: str = "") -> list[tuple[str, str]]:
    if isinstance(node, list):
        return [
            found for index, item in enumerate(node) for found in _descriptions(item, f"{pointer}/{index}")
        ]
    if not isinstance(node, dict):
        return []
    found = [(pointer, node["description"])] if isinstance(node.get("description"), str) else []
    for key, value in node.items():
        if key not in ("description", "examples", "const", "enum", "default"):
            found += _descriptions(value, f"{pointer}/{key}")
    return found


def test_docs_show_every_description(tmp_path: Path) -> None:
    """Some generators drop descriptions (ADR-0017); the reference docs carry every one of them."""
    contracts = load_contracts(REPO_ROOT / SCHEMAS_OUT)
    write_docs(contracts, tmp_path)
    missing = []
    for contract in contracts:
        page = (tmp_path / f"{contract.stem}.md").read_text()
        for pointer, text in _descriptions(contract.schema):
            prose = markdown_prose(text)
            shown = (
                prose,
                prose.replace("|", "\\|").replace("\n", " "),
                json.dumps(text, ensure_ascii=False),
            )
            if not any(form in page for form in shown):
                missing.append(f"{contract.rel_path}#{pointer}")
    assert missing == []


def test_markdown_prose_escapes_a_tag_opener_outside_code_spans_only() -> None:
    assert (
        markdown_prose("One part's record, hw/parts/<PN>/part.yaml.")
        == r"One part's record, hw/parts/\<PN>/part.yaml."
    )
    assert markdown_prose('one of `"<="` or `<PN>`, and a <= b') == 'one of `"<="` or `<PN>`, and a <= b'
    assert markdown_prose("hw/checks/<V>/<S>/ and <!-- x -->") == r"hw/checks/\<V>/\<S>/ and \<!-- x -->"


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_UNESCAPED_TAG = re.compile(r"(?<!\\)<[A-Za-z/!?]")


def _unescaped_tags(markdown: str) -> list[str]:
    """The lines of ``markdown`` with a ``<`` that opens an HTML tag in prose: outside fences and code spans."""
    found, fence = [], ""
    for line in markdown.splitlines():
        opener = _FENCE.match(line)
        if opener and (not fence or opener.group(1).startswith(fence)):
            fence = "" if fence else opener.group(1)
            continue
        if not fence and any(_UNESCAPED_TAG.search(part) for part in re.split(r"`[^`]*`", line)):
            found.append(line)
    return found


def test_docs_keep_every_placeholder_in_a_path_visible(tmp_path: Path) -> None:
    """A placeholder such as <PN> in a path is not an HTML tag on any page (bhn-vi9)."""
    write_docs(load_contracts(REPO_ROOT / SCHEMAS_OUT), tmp_path)
    pages = sorted(tmp_path.rglob("*.md"))
    assert len(pages) > 40
    assert [
        f"{page.relative_to(tmp_path)}: {line}"
        for page in pages
        for line in _unescaped_tags(page.read_text())
    ] == []
    part = (tmp_path / "record" / "part.md").read_text()
    assert part.startswith(r"# benchhand part record (design/parts/\<PN>/part.yaml)")
    assert r"design/parts/\<PN>/part.yaml" in (tmp_path / "domain-model" / "record" / "part.md").read_text()


def test_docs_say_which_branch_requires_a_property(tmp_path: Path) -> None:
    """A drawing's coordinate_frame origin is one of two objects, each requiring its own property; the table
    says which, so a reader doesn't take both as required."""
    contracts = load_contracts(REPO_ROOT / SCHEMAS_OUT)
    write_docs(contracts, tmp_path)
    rows = {
        row.split(" | ")[0].strip("| `"): row.split(" | ")[2]
        for row in (tmp_path / "record" / "drawing.md").read_text().splitlines()
        if row.startswith("| `coordinate_frame")
    }
    assert rows["coordinate_frame.origin"] == "yes"
    assert rows["coordinate_frame.origin.intersection"] == "yes (oneOf branch 1 of 2)"
    assert rows["coordinate_frame.origin.at"] == "yes (oneOf branch 2 of 2)"
    assert rows["coordinate_frame.x"] == "no"


@needs_node
def test_typescript_exports_a_type_and_a_validator_per_def(schemas_dir: Path, tmp_path: Path) -> None:
    """The generator fails on a $def without a type; the types it writes compile, aliases included."""
    out = tmp_path / "contracts"
    contracts = load_contracts(schemas_dir)
    write_typescript(contracts, schemas_dir, out)
    for contract in contracts:
        types = (out / f"{contract.stem}.ts").read_text()
        validators = (out / f"{contract.stem}.validate.d.ts").read_text()
        assert types.startswith(
            f"// Generated by tools/gen (`task contracts`). Do not edit.\n// Source: {contract.source}\n"
        )
        for name in contract.schema.get("$defs", {}):
            assert f"export declare const validate{name}: ValidateFunction;" in validators
    widget = (out / SYNTHETIC_DIR / "widget.ts").read_text()
    # The compiler names snake_case $defs in PascalCase; an alias must use those names too.
    for name in ("PartNumber", "PartAlias", "SemanticId", "RouteKind"):
        assert re.search(rf"^export (type|interface) {name}\b", widget, re.M), name
    tsconfig = {
        "compilerOptions": {"module": "NodeNext", "strict": True, "noEmit": True, "skipLibCheck": True},
        "include": ["contracts/**/*.ts"],
    }
    (tmp_path / "tsconfig.json").write_text(json.dumps(tsconfig))
    tsc = REPO_ROOT / "ui" / "shared" / "node_modules" / ".bin" / "tsc"
    result = subprocess.run([str(tsc), "-p", str(tmp_path)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_node
def test_adding_a_schema_leaves_the_other_validators_unchanged(schemas_dir: Path, tmp_path: Path) -> None:
    """Each validator is compiled on its own, so a new contract doesn't renumber the others' functions and
    two contract changes don't conflict on every generated file. Nor does sharing the work between node
    processes change a validator."""
    published = REPO_ROOT / SCHEMAS_OUT
    before, after = tmp_path / "before", tmp_path / "after"
    write_validators(load_contracts(published), published, before, parts=2)
    write_validators(load_contracts(schemas_dir), schemas_dir, after)
    validators = sorted(before.rglob("*.validate.js"))
    assert validators
    changed = [
        path.relative_to(before).as_posix()
        for path in validators
        if path.read_bytes() != (after / path.relative_to(before)).read_bytes()
    ]
    assert changed == []
    assert (after / SYNTHETIC_DIR / "widget.validate.js").is_file()


@needs_ajv
def test_ajv_validators_accept_examples_and_reject_fixtures() -> None:
    """The generated ESM validators load in Node and agree with the Python fixtures."""
    examples_root = REPO_ROOT / EXAMPLES_OUT
    script = """
const validators = await import(cases.module);
const results = [];
for (const testCase of JSON.parse(readFileSync(cases.fixture, "utf8")).cases) {
  const name = "validate" + (testCase.schema_id.split("#/$defs/")[1] ?? "");
  const check = validators[name];
  results.push({
    name,
    valid: testCase.valid.map((instance) => check(instance)),
    invalid: testCase.invalid.map((fixture) => check(fixture.instance)),
  });
}
console.log(JSON.stringify(results));
"""
    fixtures = sorted(examples_root.rglob("*.examples.json"))
    assert fixtures
    for fixture in fixtures:
        stem = fixture.relative_to(examples_root).as_posix().removesuffix(".examples.json")
        module = VALIDATORS / f"{stem}.validate.js"
        for result in run_ajv(script, {"module": module.as_uri(), "fixture": str(fixture)}):
            assert all(result["valid"]), result
            assert not any(result["invalid"]), result


CONTRACTS_BASE = "https://benchhand.dev/contracts/"
JOB_CONTRACT = f"{CONTRACTS_BASE}jobs/job.schema.json"


def _job_examples(name: str) -> list[Any]:
    fixture = json.loads((REPO_ROOT / EXAMPLES_OUT / "jobs" / "job.examples.json").read_text())
    schema_id = JOB_CONTRACT if name == "Job" else f"{JOB_CONTRACT}#/$defs/{name}"
    return next(case["valid"] for case in fixture["cases"] if case["schema_id"] == schema_id)


_JOB_ENTRY = next(entry for entry in _job_examples("JobJournalEntry") if entry["recoveryAction"] is None)
_JOB_HANDLE = next(job for job in _job_examples("Job") if "progress" in job and job["idempotencyKey"] is None)
_SHA256 = "e5dcba957637c82e896d977f8942b2ba5bf8bb79884eea97ae9400b3239af5f0"
_JOB_CASES: list[tuple[str, str, Any, bool]] = [
    # jobs/job 1.1.0 (spec 004 FR-026): an idempotency key is at most 128 characters and starts alphanumeric.
    ("jobs/job", "IdempotencyKey", "seal:2026-03-02:01", True),
    ("jobs/job", "IdempotencyKey", "k" * 128, True),
    ("jobs/job", "IdempotencyKey", "k" * 129, False),
    ("jobs/job", "IdempotencyKey", ".seal", False),
    ("jobs/job", "IdempotencyKey", "seal key", False),
    # Spec 004 FR-048: only a tool's own kind starts it, and spec 016 FR-061 adds a build's parent and child kinds.
    # version/seal and release/package named tools the v8 registry lacks, so 6.0.0 dropped them (bead bhn-frwtm).
    ("jobs/job", "OwnToolJobKind", "version/seal", False),
    ("jobs/job", "OwnToolJobKind", "release/package", False),
    ("jobs/job", "OwnToolJobKind", "model/build", True),
    ("jobs/job", "OwnToolJobKind", "kernel/build_parts", True),
    ("jobs/job", "OwnToolJobKind", "kernel/build_assemble", True),
    ("jobs/job", "OwnToolJobKind", "kernel/build-parts", False),
    ("jobs/job", "OwnToolJobKind", "collision/sweep", False),
    ("jobs/job", "OwnToolJobKind", "version.seal", False),
    # The two child kinds hold an underscore, so JobKind admits one (spec 016 FR-061; #716 r1 P2 1).
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "kind": "kernel/build_parts"}, True),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "kind": "kernel/build_assemble"}, True),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "kind": "_kernel/build"}, False),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "kind": "Kernel/build_parts"}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "kind": "kernel/build_parts"}, True),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "kind": "kernel/build_assemble"}, True),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "kind": "kernel/build parts"}, False),
    ("jobs/tools", "JobStartInput", {"kind": "kernel/build_parts", "arguments": {}}, True),
    ("jobs/tools", "JobStartInput", {"kind": "kernel/build_assemble", "arguments": {}}, True),
    ("jobs/tools", "JobStartInput", {"kind": "kernel/build parts", "arguments": {}}, False),
    ("jobs/job", "ReRunCall", {"tool": "version.parts", "arguments": {"version": "v3"}}, True),
    ("jobs/job", "ReRunCall", {"tool": "Version.Parts", "arguments": {}}, False),
    ("jobs/job", "ReRunCall", {"tool": "version.parts", "arguments": []}, False),
    ("jobs/job", "JobSettings", {}, True),
    # Every setting is at least 1 (spec 004 data-model.md, Job settings); the ceilings are spec 009's registry's.
    *[
        ("jobs/job", "JobSettings", {field: value}, value >= 1)
        for field in JobSettings.model_fields
        for value in (1, 0, -1)
    ],
    # The journal entry: a non-empty host, a ReRunCall or null recovery action, sha256 digests.
    ("jobs/job", "JobJournalEntry", _JOB_ENTRY, True),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "host": ""}, False),
    (
        "jobs/job",
        "JobJournalEntry",
        {**_JOB_ENTRY, "recoveryAction": {"tool": "version.parts", "arguments": {}}},
        True,
    ),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "recoveryAction": {"tool": "version.parts"}}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "recoveryAction": {"arguments": {}}}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "recoveryAction": "version.parts"}, False),
    (
        "jobs/job",
        "JobJournalEntry",
        {**_JOB_ENTRY, "recoveryAction": {"tool": "Bad Tool", "arguments": {}}},
        False,
    ),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "inputsDigest": _SHA256.upper()}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "inputsDigest": _SHA256[:-1]}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "resultSha256": _SHA256 + "0"}, False),
    ("jobs/job", "JobJournalEntry", {**_JOB_ENTRY, "resultSha256": None}, True),
    ("jobs/job", "JobHandle", _JOB_HANDLE, True),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "idempotencyKey": None, "inputsDigest": _SHA256}, True),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "inputsDigest": "sha256:" + _SHA256}, False),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "idempotencyKey": ".seal"}, False),
    # jobs/job 4.0.0 (bhn-5qa): the handle's key and digest are required.
    ("jobs/job", "JobHandle", {k: v for k, v in _JOB_HANDLE.items() if k != "idempotencyKey"}, False),
    ("jobs/job", "JobHandle", {k: v for k, v in _JOB_HANDLE.items() if k != "inputsDigest"}, False),
]
EDGE_CASES: list[tuple[str, str, Any, bool]] = [
    ("provider/protocol", "HookId", "kernel", True),
    # Python's re lets $ match before a final newline; ECMAScript doesn't
    ("provider/protocol", "HookId", "kernel\n", False),
    # C-63: a hook id takes a hyphen and no dot.
    ("provider/protocol", "HookId", "document-export", True),
    ("provider/protocol", "HookId", "document.export", False),
    ("provider/protocol", "ProgressParams", {"id": 1, "fraction": 0.5}, True),
    ("provider/protocol", "ProgressParams", {"id": 1, "fraction": 2}, False),
    ("provider/protocol", "ProgressParams", {"id": 1, "fraction": float("nan")}, False),
    ("provider/protocol", "ProgressParams", {"id": 1, "fraction": float("inf")}, False),
    # A date-time has an uppercase T and an explicit offset (ADR-0017): some parsers refuse t and z.
    ("jobs/job", "Timestamp", "2026-11-25T05:08:13Z", True),
    ("jobs/job", "Timestamp", "2026-11-25T05:08:13.134+01:00", True),
    ("jobs/job", "Timestamp", "2026-11-25t05:08:13Z", False),
    ("jobs/job", "Timestamp", "2026-11-25T05:08:13z", False),
    ("jobs/job", "Timestamp", "2026-11-25 05:08:13Z", False),
    # A job's date-time is UTC, with at most three fractional digits and Z (spec 004 FR-058).
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13Z", True),
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13.134Z", True),
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13.1345Z", False),
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13.134+01:00", False),
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13+00:00", False),
    ("jobs/job", "UtcTimestamp", "2026-11-25T05:08:13z", False),
    ("jobs/job", "JobFilePath", "/work/\U0001f600" + "a" * 505, True),
    ("jobs/job", "JobFilePath", "/work/\U0001f600" + "a" * 506, False),
    ("jobs/job", "JobFilePath", "/work/lamp/x\n.log", False),
    ("jobs/job", "JobFilePath", "/work/lamp/x\u0085.log", False),
    ("jobs/job", "JobFilePath", "work/lamp/x.log", False),
    ("jobs/job", "JobText", "\U0001f600" * 500, True),
    ("jobs/job", "JobText", "\U0001f600" * 501, False),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "exitCode": -255}, True),
    ("jobs/job", "JobHandle", {**_JOB_HANDLE, "exitCode": 256}, False),
    *_JOB_CASES,
]


def _python_accepts(stem: str, name: str, instance: Any) -> bool:
    try:
        validate(f"{CONTRACTS_BASE}{stem}.schema.json#/$defs/{name}", instance)
    except ContractViolation:
        return False
    return True


@needs_ajv
def test_python_and_ajv_validators_agree_on_edge_cases() -> None:
    # The cases hold NaN and Infinity, which the helper carries across.
    calls = [
        (VALIDATORS / f"{stem}.validate.js", f"validate{name}", instance)
        for stem, name, instance, _ in EDGE_CASES
    ]
    expected = [valid for *_, valid in EDGE_CASES]
    assert ajv_calls(calls) == expected
    assert [_python_accepts(stem, name, instance) for stem, name, instance, _ in EDGE_CASES] == expected


def _manifest_with_source(path: str) -> dict[str, Any]:
    schema = json.loads((REPO_ROOT / SCHEMAS_OUT / "store" / "manifest.schema.json").read_text())
    manifest = copy.deepcopy(schema["examples"][0])
    manifest["source"][path] = "1" * 64
    return manifest


# A lone surrogate isn't I-JSON (RFC 7493), so RFC 8785 can't write it: a string or key holding one is refused
# before the schema runs, with the rule i-json, by both validators, wherever it is (docs/contract/versioning.md).
LONE_SURROGATE_CASES: list[tuple[str, str, Any, str]] = [
    ("jobs/job", "#/$defs/JobText", "no \ud800 here", ""),
    ("jobs/job", "#/$defs/JobFilePath", "/work/\udfff.log", ""),
    ("jobs/job", "#/$defs/JobHandle", {**_JOB_HANDLE, "error": "\ud83d"}, "/error"),
    ("store/manifest", "", _manifest_with_source("parts/\ud800.yaml"), "/source/parts~1\ud800.yaml"),
]


@needs_ajv
def test_both_validators_refuse_a_lone_surrogate_at_the_same_place() -> None:
    cases = []
    for stem, fragment, instance, _ in LONE_SURROGATE_CASES:
        name = "validate" + fragment.removeprefix("#/$defs/")
        cases.append([(VALIDATORS / f"{stem}.validate.js").as_uri(), name, instance])
    script = """
const results = [];
for (const [module, name, value] of cases) {
  const check = (await import(module))[name];
  results.push([check(value), check.errors.map((e) => [e.keyword, e.instancePath])]);
}
console.log(JSON.stringify(results));
"""
    assert run_ajv(script, cases) == [[False, [["i-json", pointer]]] for *_, pointer in LONE_SURROGATE_CASES]
    # Python ends the pointer at the object that holds a key with a lone surrogate, so the pointer is text a
    # finding can carry and names no member the instance lacks.
    for stem, fragment, instance, pointer in LONE_SURROGATE_CASES:
        found = violations(f"{CONTRACTS_BASE}{stem}.schema.json{fragment}", instance)
        written = (
            pointer[: pointer.rindex("/", 0, pointer.index("\ud800"))] if "\ud800" in pointer else pointer
        )
        assert [(violation.pointer, violation.message) for violation in found] == [(written, "i-json")]


def test_a_lone_surrogate_in_a_patterned_field_is_a_violation_not_a_crash() -> None:
    """regress, the pattern engine, raised UnicodeEncodeError on a string that UTF-8 can't encode."""
    path_id = f"{CONTRACTS_BASE}jobs/job.schema.json#/$defs/JobFilePath"
    assert [violation.message for violation in violations(path_id, "/a\ud800")] == ["i-json"]
    assert violations(path_id, "/a\U0001f600") == []
    with pytest.raises(ContractViolation, match="i-json"):
        validate(path_id, "/a\ud800")


DEEP = 100_000
"""Levels of a nested array, past the default call-stack depth of Python and of node."""


def _deep_array(innermost: list[Any]) -> list[Any]:
    """DEEP nested arrays around `innermost`, built in code, since Python's json refuses that depth."""
    root: list[Any] = []
    level = root
    for _ in range(DEEP - 1):
        inner: list[Any] = []
        level.append(inner)
        level = inner
    level.extend(innermost)
    return root


def test_the_python_scan_walks_a_deep_array_without_recursing() -> None:
    common = f"{CONTRACTS_BASE}record/common.schema.json"  # its root accepts any JSON value
    assert violations(common, _deep_array(["fine"])) == []
    (found,) = violations(common, _deep_array(["x", "\ud800"]))
    assert (found.pointer, found.message) == ("/0" * (DEEP - 1) + "/1", "i-json")
    assert violations(common, _deep_array([1.5])) == []
    (nan,) = violations(common, _deep_array([float("nan")]))
    assert nan.pointer == "/0" * DEEP


@needs_ajv
def test_the_ajv_scan_walks_a_deep_array_and_keeps_the_callers_path() -> None:
    script = """
const { validate } = await import(cases.common);
const { validateJobHandle, validateJobText } = await import(cases.job);
const handle = cases.handle;
function deep(innermost) {
  const root = [];
  let level = root;
  for (let i = 0; i < cases.depth - 1; i += 1) { const inner = []; level.push(inner); level = inner; }
  level.push(...innermost);
  return root;
}
const out = {};
out.deepValid = validate(deep(['fine']));
out.deepInvalid = [validate(deep(['x', '\\ud800'])), validate.errors[0].instancePath.length];
const cxt = (instancePath) => ({ instancePath, parentData: {}, parentDataProperty: 'job', rootData: {} });
out.prefixed = [validateJobHandle({ ...handle, error: '\\ud800' }, cxt('/job')), validateJobHandle.errors];
out.cleared = [validateJobHandle(handle, cxt('/job')), validateJobHandle.errors];
out.text = [validateJobText('\\ud800', cxt('/job/error')), validateJobText.errors[0].instancePath];
out.textCleared = [validateJobText('ok', cxt('/job/error')), validateJobText.errors];
console.log(JSON.stringify(out));
"""
    cases = {
        "common": (VALIDATORS / "record/common.validate.js").as_uri(),
        "job": (VALIDATORS / "jobs/job.validate.js").as_uri(),
        "handle": _JOB_HANDLE,
        "depth": DEEP,
    }
    output = run_ajv(script, cases)
    surrogate_error = {
        "instancePath": "/job/error",
        "schemaPath": "",
        "keyword": "i-json",
        "params": {},
        "message": "must not hold a lone surrogate",
    }
    assert output == {
        "deepValid": True,
        "deepInvalid": [False, len("/0" * (DEEP - 1) + "/1")],
        "prefixed": [False, [surrogate_error]],
        "cleared": [True, None],
        "text": [False, "/job/error"],
        "textCleared": [True, None],
    }


def test_jobs_job_4_0_0_puts_the_journal_entry_in_place_of_the_run_record() -> None:
    """jobs/job 1.1.0 (spec 004 B1) added the journal entry, 2.0.0 bounds the fields (FR-058) and 3.0.0 drops the
    two retired settings. 4.0.0 removes JobRecord, puts the entry in the root union and requires the handle's key
    and digest (bhn-5qa). 4.1.0 adds spec 016's three build kinds to OwnToolJobKind and changes none of this."""
    schema = json.loads((REPO_ROOT / SCHEMAS_OUT / "jobs" / "job.schema.json").read_text())
    defs = schema["$defs"]
    assert schema["oneOf"] == [{"$ref": "#/$defs/JobJournalEntry"}, {"$ref": "#/$defs/JobHandle"}]
    assert "JobRecord" not in defs
    assert {"idempotencyKey", "inputsDigest"} <= set(defs["JobHandle"]["required"])
    assert "interrupted" in defs["JobStatus"]["enum"]
    tool_name = "../tool/descriptor.schema.json#/$defs/ToolName"
    assert defs["JobJournalEntry"]["properties"]["tool"]["$ref"] == tool_name
    assert defs["ReRunCall"]["properties"]["tool"]["$ref"] == tool_name

    # Research R6: an interrupted job has finishedAt set at the judgement.
    interrupted = [handle for handle in _job_examples("Job") if handle["status"] == "interrupted"]
    assert interrupted
    assert all(handle["finishedAt"] is not None for handle in interrupted)
    entries = _job_examples("JobJournalEntry")
    # A model.build parent journals no recovery action, and each captured entry is one (bead bhn-frwtm). A recovery
    # action is the other value the schema allows: a test-only variant of a captured entry names one.
    assert {entry["recoveryAction"] is None for entry in entries} == {True}
    recoverable = {**entries[0], "recoveryAction": {"tool": "model.build", "arguments": {"version": "0.1.0"}}}
    assert violations(f"{JOB_CONTRACT}#/$defs/JobJournalEntry", recoverable) == []
    assert len(JobSettings.model_fields) == 6


def test_jobs_job_settings_have_the_data_model_defaults() -> None:
    """The six JobSettings fields and their defaults, from spec 004 data-model.md, Job settings."""
    assert JobSettings().model_dump() == {
        "journal_retention_days": 30,
        "journal_max_rows": 20_000,
        "max_running_jobs": 8,
        "log_max_bytes": 16 * 1024 * 1024,
        "writer_wait_ms": 5_000,
        "writer_hold_ms": 2_000,
    }


def test_publish_reports_an_output_folder_it_cannot_delete(tmp_path: Path) -> None:
    fresh, tree = tmp_path / "fresh", tmp_path / "tree"
    (tree / OUTPUT_DIRS[0]).parent.mkdir(parents=True)
    (tree / OUTPUT_DIRS[0]).write_text("old")  # a file where the folder goes: rmtree refuses it, as any user
    (fresh / OUTPUT_DIRS[0]).mkdir(parents=True)
    (fresh / OUTPUT_DIRS[0] / "new.txt").write_text("new")
    with pytest.raises(NotADirectoryError):
        publish(fresh, tree)
    assert (tree / OUTPUT_DIRS[0]).read_text() == "old"


def test_publish_waits_for_another_publication_of_the_same_tree(tmp_path: Path) -> None:
    fresh, tree = tmp_path / "fresh", tmp_path / "tree"
    (fresh / OUTPUT_DIRS[0]).mkdir(parents=True)
    (fresh / OUTPUT_DIRS[0] / "new.txt").write_text("new")
    tree.mkdir()
    other = os.open(tree, os.O_RDONLY)
    fcntl.flock(other, fcntl.LOCK_EX)
    second = threading.Thread(target=publish, args=(fresh, tree))
    try:
        second.start()
        second.join(timeout=0.5)
        assert second.is_alive()
        assert not (tree / OUTPUT_DIRS[0]).exists()
    finally:
        os.close(other)
    second.join(timeout=10)
    assert not second.is_alive()
    assert (tree / OUTPUT_DIRS[0] / "new.txt").read_text() == "new"


def test_examples_are_judged_against_the_fresh_schemas_without_the_packaged_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The generator judges the schemas it has just written against their own registry, so packaged schemas that
    are missing or malformed, as they are when they are being regenerated, don't stop it."""
    packaged = tmp_path / "packaged"
    (packaged / "schemas").mkdir(parents=True)
    (packaged / "schemas" / "broken.schema.json").write_text("{ not json")
    monkeypatch.setattr(validation, "files", lambda _package: packaged)
    monkeypatch.setattr(validation, "_packaged_catalog", None)
    monkeypatch.setattr(validation, "_compiled", {})
    schema = {k: v for k, v in NEW_SCHEMA.items() if k != "allOf"}
    tiny = Contract(
        f"{SYNTHETIC_DIR}/tiny.schema.json",
        {
            **schema,
            "$id": NEW_ID.replace("widget", "tiny"),
            "properties": {"part": {"$ref": "#/$defs/PartNumber"}},
            "examples": [{"part": "LMP-0003"}],
        },
    )
    write_examples([tiny], tmp_path / "examples")
    assert (tmp_path / "examples" / SYNTHETIC_DIR / "tiny.examples.json").is_file()


def test_a_failed_regeneration_leaves_the_previous_outputs_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = tmp_path / "tree"
    kept = tree / OUTPUT_DIRS[0] / "kept.txt"
    kept.parent.mkdir(parents=True)
    kept.write_text("previous")

    def fail(out_root: Path, _contracts_dir: Path) -> None:
        (out_root / OUTPUT_DIRS[0]).mkdir(parents=True, exist_ok=True)
        (out_root / OUTPUT_DIRS[0] / "kept.txt").write_text("partial")
        raise ExampleError("a rejected example")

    monkeypatch.setattr("contracts_gen.generate._generate_into", fail)
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "main.tsp").write_text("// the root index\n")
    with pytest.raises(ExampleError):
        generate(tree, tmp_path / "contracts")
    assert kept.read_text() == "previous"


def _typespec_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


ROOT_INDEX = '// Conventions, kept.\n\nimport "./old/main.tsp";\n'


def test_a_new_contract_file_is_imported_by_its_area_index_and_the_area_by_the_root(tmp_path: Path) -> None:
    # bhn-nmbtp: adding a .tsp needs no hand import; a part below an area is its contract's to import
    contracts = _typespec_tree(
        tmp_path,
        {
            "main.tsp": ROOT_INDEX,
            "gadget/widget.tsp": "",
            "gadget/bolt.tsp": "",
            "gadget/widget/part.tsp": "",
            "store/slot.tsp": "",
            "node_modules/lib/x.tsp": "",
        },
    )
    write_indexes(contracts)
    assert (contracts / "main.tsp").read_text() == (
        '// Conventions, kept.\n\nimport "./gadget/main.tsp";\nimport "./store/main.tsp";\n'
    )
    assert (
        (contracts / "gadget" / "main.tsp")
        .read_text()
        .endswith(
            '// Generated by tools/gen (`task contracts`). Do not edit.\n\nimport "./bolt.tsp";\nimport "./widget.tsp";\n'
        )
    )
    assert not (contracts / "gadget" / "widget" / "main.tsp").exists()
    assert not (contracts / "node_modules" / "main.tsp").exists()


def test_the_index_of_a_folder_with_no_contract_left_is_deleted(tmp_path: Path) -> None:
    contracts = _typespec_tree(tmp_path, {"main.tsp": ROOT_INDEX, "old/main.tsp": "", "store/slot.tsp": ""})
    write_indexes(contracts)
    assert not (contracts / "old" / "main.tsp").exists()
    assert (contracts / "main.tsp").read_text().endswith('import "./store/main.tsp";\n')


def test_a_hand_line_after_the_root_import_block_is_refused_not_dropped(tmp_path: Path) -> None:
    contracts = _typespec_tree(tmp_path, {"main.tsp": ROOT_INDEX + "model Stray {}\n", "store/slot.tsp": ""})
    with pytest.raises(IndexSourceError, match="model Stray"):
        write_indexes(contracts)
    assert (contracts / "main.tsp").read_text() == ROOT_INDEX + "model Stray {}\n"


def test_the_drift_check_names_a_stale_index_before_it_compiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contracts = _typespec_tree(
        tmp_path / "tree" / "contracts",
        {"main.tsp": ROOT_INDEX, "store/slot.tsp": "", "store/main.tsp": "", "old/main.tsp": ""},
    )
    monkeypatch.setattr("contracts_gen.generate._generate_into", lambda *_args, **_kwargs: None)
    assert drift(tmp_path / "tree", contracts) == [
        "extra    contracts/old/main.tsp",
        "changed  contracts/main.tsp",
        "changed  contracts/store/main.tsp",
    ]


def test_compare_sees_a_change_of_the_same_size_and_mtime_between_two_calls(tmp_path: Path) -> None:
    """The comparison reads the bytes on every call: a verdict cached by path, size and mtime would still say the
    trees match after a file is rewritten with other bytes of its length and its mtime put back."""
    rel_dir = OUTPUT_DIRS[0]
    committed = tmp_path / "committed" / rel_dir / "file.txt"
    fresh = tmp_path / "fresh" / rel_dir / "file.txt"
    for each in (committed, fresh):
        each.parent.mkdir(parents=True)
        each.write_bytes(b"same bytes")
    assert compare(tmp_path / "committed", tmp_path / "fresh") == []
    stat = committed.stat()
    committed.write_bytes(b"SAME BYTES")
    os.utime(committed, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert committed.stat().st_size == stat.st_size
    assert committed.stat().st_mtime_ns == stat.st_mtime_ns
    assert compare(tmp_path / "committed", tmp_path / "fresh") == [f"changed  {rel_dir}/file.txt"]


def _id_prefix_tree(tmp_path: Path, text: str) -> Path:
    """A contracts directory that holds only ``id-prefix.tsp`` with ``text``."""
    (tmp_path / "id-prefix.tsp").write_text(text, encoding="utf-8")
    return tmp_path


def _prefix_file(prefix: str, pattern: str) -> str:
    """``id-prefix.tsp`` text for ``prefix``, whose pattern is written as TypeSpec does, a doubled backslash for each one."""
    return f'const ID_PREFIX = "{prefix}";\nconst ID_PREFIX_PATTERN = "{pattern}";\n'


def test_id_prefix_is_read_from_the_tree_being_compiled_not_the_checkout(tmp_path):
    from contracts_gen.id_prefix import read_id_prefix

    tree = _id_prefix_tree(tmp_path, _prefix_file("https://other.example/c/", "https://other\\\\.example/c/"))
    assert read_id_prefix(tree) == "https://other.example/c/"
    assert read_id_prefix(REPO_ROOT / CONTRACTS_DIR) == "https://benchhand.dev/contracts/"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('const ID_PREFIX_PATTERN = "https://a\\\\.example/c/";\n', "no line `const ID_PREFIX"),
        (_prefix_file("https://a.example/c", "https://a\\\\.example/c"), "ends in a slash"),
        (_prefix_file("https://a.example/c/", "https://a.example/c/"), "regular expression"),
        (_prefix_file("http://a.example/c/", "http://a\\\\.example/c/"), "https URL"),
        # `re.escape` writes a hyphen as `\-`, which Ajv's Unicode-mode patterns refuse outside a class.
        (_prefix_file("https://a-b.example/c/", "https://a\\\\-b\\\\.example/c/"), "regular expression"),
    ],
)
def test_id_prefix_refuses_a_file_that_is_not_one_prefix_and_its_ecmascript_pattern(tmp_path, text, message):
    from contracts_gen.id_prefix import IdPrefixError, read_id_prefix

    with pytest.raises(IdPrefixError, match=re.escape(message)):
        read_id_prefix(_id_prefix_tree(tmp_path, text))


@pytest.mark.parametrize(
    ("prefix", "pattern"),
    [
        ("https://a.example/c/", "https://a\\\\.example/c/"),
        ("https://benchhand-next.dev/contracts/", "https://benchhand-next\\\\.dev/contracts/"),
        ("https://a.example:8443/c/d/", "https://a\\\\.example:8443/c/d/"),
    ],
)
def test_id_prefix_accepts_a_prefix_whose_pattern_is_its_ecmascript_escape(tmp_path, prefix, pattern):
    from contracts_gen.id_prefix import read_id_prefix

    assert read_id_prefix(_id_prefix_tree(tmp_path, _prefix_file(prefix, pattern))) == prefix


@pytest.mark.parametrize("prefix", ["https://a.example/c/", "https://benchhand-next.dev/contracts/"])
def test_the_pattern_for_a_prefix_compiles_in_ecmascript_unicode_mode_and_python_and_matches_only_it(prefix):
    """The pattern is what Ajv (ECMAScript, Unicode mode) and Python's ``re`` both compile, and it is the prefix."""
    from contracts_gen.id_prefix import ecma_pattern

    pattern = ecma_pattern(prefix)
    assert re.fullmatch(pattern, prefix)
    assert not re.fullmatch(pattern, prefix.replace(".", "x"))
    node = shutil.which("node")
    assert node is not None
    script = "const r = new RegExp(process.argv[1], 'u'); process.exit(r.test(process.argv[2]) ? 0 : 1)"
    assert subprocess.run([node, "-e", script, f"^{pattern}$", prefix], check=False).returncode == 0
    assert (
        subprocess.run([node, "-e", script, f"^{pattern}$", prefix.replace(".", "x")], check=False).returncode
        == 1
    )


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else []
    return [text for child in children for text in _strings(child)]


def test_a_published_pattern_that_names_the_prefix_is_the_prefix_as_a_pattern() -> None:
    """The three contracts that name the prefix in a ``pattern`` hold ``ecma_pattern`` of it, so that the
    ``$id`` a schema names is the one the generator compiled."""
    from contracts_gen.id_prefix import ecma_pattern, read_id_prefix

    pattern = ecma_pattern(read_id_prefix(REPO_ROOT / CONTRACTS_DIR))
    held = [
        path.relative_to(REPO_ROOT / SCHEMAS_OUT).as_posix()
        for path in sorted((REPO_ROOT / SCHEMAS_OUT).rglob("*.schema.json"))
        if any(pattern in text for text in _strings(json.loads(path.read_text(encoding="utf-8"))))
    ]
    assert held == [
        "cel/scope.schema.json",
        "server/contracts-describe.schema.json",
        "tool/registry.schema.json",
    ]

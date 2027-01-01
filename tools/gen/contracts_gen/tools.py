# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool registry, ``tools/registry.json``, and each tool's bundled schemas, from the tools the normaliser lifted
(spec 011, research R3; FR-010). An internal tool goes into the internal registry, ``internal_tools/registry.json``,
with its bundles beside it, and never into the public one, which every surface loads (spec 016, FR-060).

Each tool's descriptor must validate against the ``tool/descriptor`` schema of the same run, and then passes the
descriptor checks of ``benchhand_core.middleware.descriptors`` as an instance of the model generated in that run,
so a contract change takes effect in one run. Any finding fails generation. The registry then holds one entry
per tool, sorted by name, and must validate against the published ``tool/registry`` contract. An entry names the
paths of the tool's bundled input and output schemas, which are written beside the registry.

A bundled schema is one self-contained document for a host: every ``$ref`` of the published contracts of the same
run is inlined into its local ``$defs``. The input schema is the input contract; the output schema is the result
envelope with ``payload`` narrowed to the payload contract and still optional, since a refused or failed result
carries none. A tool whose input model carries ``x-tool-result`` adds that schema to the output schema's
``allOf``, so its whole result must match it too, and its ``examples``, examples of the tool's result, become the
output schema's own; each must validate against the output schema. No other tool's output schema changes. ``x-contract`` (and
``x-payload`` on the output schema) name the published contracts a bundle was
built from, and ``x-version`` is the version of the input or payload contract, as in the tool's registry entry.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import sys
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote, unquote, urljoin

from benchhand_contracts.validation import ContractValidator
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    check_descriptors,
    defined_flags,
)
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ValidationError
from referencing import Registry

from .examples import contract_registry
from .normalise import DATA_KEYWORDS, SCHEMA_DIALECT, SCHEMA_MAPS, LiftedTool
from .sources import REPO_ROOT, Contract, id_prefix_of

REGISTRY_FILE = "registry.json"
REGISTRY_CONTRACT = "tool/registry.schema.json"
DESCRIPTOR_CONTRACT = "tool/descriptor.schema.json"
DESCRIPTOR_MODULE = "tool.descriptor_schema"
ENVELOPE_CONTRACT = "envelope/envelope.schema.json"
UNSUPPORTED_KEYWORDS = ("$anchor", "$dynamicAnchor", "$dynamicRef", "$recursiveAnchor", "$recursiveRef")
FRAGMENT_SAFE = "/!$&'()*+,;=:@?"
"""The characters RFC 3986 allows in a fragment besides the unreserved ones; any other is percent-encoded."""
TOOLS_DIR = "tools/"
"""The ``$id`` of a bundled schema is its file name below this directory of the contracts' ``$id`` prefix, so it
never collides with a contract's."""
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"


class ToolRegistryError(Exception):
    """A tool fails the descriptor checks, the registry fails its contract, or a tool's schemas can't be bundled."""


def write_tool_registry(  # noqa: PLR0913 - the public and the internal folder, and what both are checked against
    tools: Sequence[LiftedTool],
    contracts: list[Contract],
    models_dir: Path,
    out_dir: Path,
    flags_file: Path = FLAGS_FILE,
    *,
    internal_dir: Path | None = None,
) -> None:
    """Check ``tools`` against the contracts and models generated with them (``models_dir``) and the flags
    ``flags_file`` defines, all together so no two share a name, and write ``registry.json`` and each tool's bundled
    input and output schemas: the public tools' into ``out_dir``, and the internal ones' into ``internal_dir`` when
    it is given. An internal tool without an ``internal_dir`` is refused, never put in the public registry."""
    internal = [tool.descriptor.get("name") for tool in tools if tool.internal]
    if internal and internal_dir is None:
        raise ToolRegistryError(
            f"no folder for the internal registry, which holds {', '.join(map(str, internal))}"
        )
    by_path = {contract.rel_path: contract for contract in contracts}
    tools_base = f"{id_prefix_of([by_path[REGISTRY_CONTRACT]])}{TOOLS_DIR}"
    schemas = contract_registry(contracts)
    for tool in tools:
        _check_contract(tool.descriptor, by_path[DESCRIPTOR_CONTRACT], schemas, by_path[tool.rel_path].source)
    with _generated_descriptor_model(models_dir, by_path[DESCRIPTOR_CONTRACT]) as model:
        declared = [_declared(tool, model, by_path) for tool in tools]
        findings = check_descriptors(declared, defined_flags(flags_file))
    if findings:
        lines = [f"  {finding.code} {finding.path}: {finding.message}" for finding in findings]
        raise ToolRegistryError("the tool descriptors fail their checks:\n" + "\n".join(lines))
    _write_registry([tool for tool in tools if not tool.internal], by_path, schemas, out_dir, tools_base)
    if internal_dir is not None:
        _write_registry([tool for tool in tools if tool.internal], by_path, schemas, internal_dir, tools_base)


def _write_registry(
    tools: Sequence[LiftedTool],
    by_path: dict[str, Contract],
    schemas: Registry,
    out_dir: Path,
    tools_base: str,
) -> None:
    entries = [_entry(tool, by_path) for tool in tools]
    registry = {"tools": sorted(entries, key=lambda entry: entry["descriptor"]["name"])}
    _check_contract(registry, by_path[REGISTRY_CONTRACT], schemas, REGISTRY_FILE)
    bundles = {
        file: bundle
        for tool, entry in zip(tools, entries, strict=True)
        for file, bundle in _bundles(tool, entry, by_path, tools_base)
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_json(out_dir / REGISTRY_FILE, registry)
    for file, bundle in sorted(bundles.items()):
        _write_json(out_dir / file, bundle)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


@contextmanager
def _generated_descriptor_model(models_dir: Path, contract: Contract) -> Iterator[type[Any]]:
    """The root model of ``contract`` in the models package at ``models_dir``, imported under a name of its own,
    so the committed ``benchhand_contracts.models`` stays as it is."""
    package = f"_contracts_gen_models_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(
        package, models_dir / "__init__.py", submodule_search_locations=[str(models_dir)]
    )
    if spec is None or spec.loader is None:
        raise ToolRegistryError(f"{models_dir} is not a generated models package")
    writes_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # no __pycache__ among the generated files
    try:
        sys.modules[package] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[package])
        module = importlib.import_module(f"{package}.{DESCRIPTOR_MODULE}")
        yield _root_model(module, contract)
    finally:
        sys.dont_write_bytecode = writes_bytecode
        for name in [name for name in sys.modules if name == package or name.startswith(f"{package}.")]:
            del sys.modules[name]


def _root_model(module: ModuleType, contract: Contract) -> type[Any]:
    """The one model ``module`` defines for the root of ``contract``, not for one of its ``$defs``. Its name comes
    from the schema's title, which the run may have changed."""
    defs = set(contract.schema.get("$defs", {}))
    roots = [
        value
        for name, value in vars(module).items()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == module.__name__
        and name not in defs
    ]
    if len(roots) != 1:
        names = ", ".join(sorted(root.__name__ for root in roots)) or "none"
        raise ToolRegistryError(f"{contract.source}: expected one root model in its models, found {names}")
    return roots[0]


def _declared(tool: LiftedTool, model: type[Any], by_path: dict[str, Contract]) -> DeclaredTool:
    contract = by_path[tool.rel_path]
    try:
        descriptor = model.model_validate(tool.descriptor)
    except ValidationError as error:
        raise ToolRegistryError(
            f"{contract.source}: its x-tool is not a tool descriptor:\n{error}"
        ) from error
    payload = None if tool.payload_ref is None else _reference(tool.rel_path, tool.payload_ref, by_path)["id"]
    return DeclaredTool(descriptor, contract.source, _input_fields(tool, contract), payload)


def _input_fields(tool: LiftedTool, contract: Contract) -> list[str]:
    schema = contract.schema if tool.name is None else contract.schema["$defs"][tool.name]
    return list(schema.get("properties", {}))


def _entry(tool: LiftedTool, by_path: dict[str, Contract]) -> dict[str, Any]:
    name = tool.descriptor["name"]
    input_ref = "#" if tool.name is None else f"#/$defs/{tool.name}"
    if tool.payload_ref is None:  # the descriptor checks refuse it first
        raise ToolRegistryError(f"tool {name}: it names no payload contract")
    return {
        "descriptor": tool.descriptor,
        "input": _reference(tool.rel_path, input_ref, by_path),
        "payload": _reference(tool.rel_path, tool.payload_ref, by_path),
        "input_schema": f"{name}.input.schema.json",
        "output_schema": f"{name}.output.schema.json",
    }


def _reference(rel_path: str, ref: str, by_path: dict[str, Contract]) -> dict[str, Any]:
    """The published ``$id`` and ``x-version`` of the schema that ``ref``, relative to ``rel_path``, names."""
    target, fragment = _resolve(rel_path, ref, by_path)
    schema_id = f"{by_path[target].schema_id}#{fragment}" if fragment else by_path[target].schema_id
    return {"id": schema_id, "version": by_path[target].schema.get("x-version")}


def _resolve(rel_path: str, ref: str, by_path: dict[str, Contract]) -> tuple[str, str]:
    """The contract (its path below schemas/) and the fragment that ``ref`` names, resolved against the ``$id``
    of the contract at ``rel_path``, as a validator resolves it."""
    file, _, fragment = ref.partition("#")
    target_id = urljoin(by_path[rel_path].schema_id, file)
    targets = [path for path, contract in by_path.items() if contract.schema_id == target_id]
    if not targets:
        raise ToolRegistryError(f"{rel_path}: $ref {ref!r} names no published contract")
    return targets[0], fragment


def _check_contract(instance: Any, contract: Contract, schemas: Registry, what: str) -> None:
    validator = ContractValidator({"$ref": contract.schema_id}, registry=schemas)
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.absolute_path))
    if errors:
        lines = [f"  /{'/'.join(map(str, error.absolute_path))}: {error.message}" for error in errors]
        raise ToolRegistryError(f"{what} fails {contract.schema_id}:\n" + "\n".join(lines))


# --- the bundled schemas -----------------------------------------------------------------------------------


def _bundles(
    tool: LiftedTool, entry: dict[str, Any], by_path: dict[str, Contract], tools_base: str
) -> list[tuple[str, Any]]:
    """The file name and contents of the tool's bundled input schema and bundled output schema."""
    if tool.payload_ref is None:  # _entry refuses it first
        raise ToolRegistryError(f"tool {entry['descriptor']['name']}: it names no payload contract")
    input_ref = "#" if tool.name is None else f"#/$defs/{tool.name}"
    input_path, input_fragment = _resolve(tool.rel_path, input_ref, by_path)
    inputs = _Bundler(by_path, (input_path, unquote(input_fragment)))
    input_header = {"x-version": entry["input"]["version"], "x-contract": entry["input"]}
    input_bundle = _finish(entry["input_schema"], input_header, inputs.root_body(), inputs, tools_base)

    outputs = _Bundler(by_path, (ENVELOPE_CONTRACT, ""))
    envelope = outputs.root_body()
    envelope.pop("examples", None)  # the envelope's own examples carry other tools' payloads
    payload = envelope.get("properties", {}).get("payload")
    if not isinstance(payload, dict):
        raise ToolRegistryError(f"{ENVELOPE_CONTRACT}: the envelope has no payload property to narrow")
    # Only the property's schema changes: payload stays out of required, so a refused or failed result is valid.
    envelope["properties"]["payload"] = {**payload, "$ref": outputs.ref(tool.rel_path, tool.payload_ref)}
    examples = _add_result_rule(envelope, tool, outputs)
    output_header = {
        "x-version": entry["payload"]["version"],
        "x-contract": _reference(ENVELOPE_CONTRACT, "#", by_path),
        "x-payload": entry["payload"],
    }
    output_bundle = _finish(entry["output_schema"], output_header, envelope, outputs, tools_base)
    _check_examples(entry["output_schema"], output_bundle, examples)
    return [(entry["input_schema"], input_bundle), (entry["output_schema"], output_bundle)]


def _add_result_rule(envelope: dict[str, Any], tool: LiftedTool, outputs: _Bundler) -> list[Any]:
    """Add the tool's ``x-tool-result`` to ``envelope``: its rule over the whole result as one more ``allOf``
    branch, beside the envelope's own rules, and its ``examples`` as the envelope's. The examples it added."""
    if tool.result is None:
        return []
    rule = outputs.inline(tool.rel_path, tool.result)
    examples = rule.pop("examples", [])
    if not isinstance(examples, list):
        raise ToolRegistryError(f"{tool.rel_path}: a tool's x-tool-result examples must be a list")
    if rule:
        envelope["allOf"] = [*envelope.get("allOf", []), rule]
    if examples:
        envelope["examples"] = examples
    return examples


def _check_examples(file: str, bundle: dict[str, Any], examples: list[Any]) -> None:
    """Refuse an example of a tool's result that its bundled output schema refuses."""
    validator = ContractValidator(bundle, registry=Registry())
    for index, example in enumerate(examples):
        if not validator.is_valid(example):
            raise ToolRegistryError(f"{file}: example {index} of the tool's result fails the output schema")


def _finish(
    file: str, header: dict[str, Any], body: dict[str, Any], bundler: _Bundler, tools_base: str
) -> dict[str, Any]:
    """The bundle written as ``file``: its own ``$id``, ``header``, ``body`` and the inlined ``$defs``. It must
    hold no ``$ref`` that leaves the document, and must be a valid schema."""
    bundle: dict[str, Any] = {
        "$schema": SCHEMA_DIALECT,
        "$id": f"{tools_base}{file}",
        **copy.deepcopy(header),
    }
    bundle |= {key: value for key, value in body.items() if key not in bundle}
    if bundler.defs:
        bundle["$defs"] = dict(sorted(bundler.defs.items()))
    non_local = _non_local(bundle, "")
    if non_local:
        raise ToolRegistryError(
            f"{file}: the bundled schema refers outside itself at " + ", ".join(non_local)
        )
    try:
        ContractValidator.check_schema(bundle)
    except SchemaError as error:
        raise ToolRegistryError(
            f"{file}: the bundled schema is not a valid schema: {error.message}"
        ) from error
    return bundle


class _Bundler:
    """Copies a schema of the published contracts with every ``$ref`` it reaches inlined into local ``$defs``.

    A target is a contract's path below schemas/ and a JSON pointer into it. ``root`` is the target the bundle
    is, so a ``$ref`` to it becomes ``#``. Any other target becomes the ``$defs`` entry ``<area>.<contract>`` for
    a whole contract, ``<area>.<contract>.<Name>`` for its ``$defs/<Name>``, and the contract followed by the
    pointer's segments, joined with dots, for any other schema in it.

    It supports a narrow subset of JSON Schema: each contract it reaches must pass ``_unsupported`` first.
    """

    def __init__(self, by_path: dict[str, Contract], root: tuple[str, str]) -> None:
        self._by_path = by_path
        self._root = root
        self._keys: dict[tuple[str, str], str] = {}
        self._checked: set[str] = set()
        self.defs: dict[str, Any] = {}

    def root_body(self) -> dict[str, Any]:
        return self._body(self._root)

    def inline(self, rel_path: str, node: dict[str, Any]) -> dict[str, Any]:
        """``node``, a schema written in the contract ``rel_path`` but not part of it, with each ``$ref`` it
        reaches inlined. It must stay inside the subset ``_unsupported`` allows."""
        unsupported = _unsupported(node, "")
        if unsupported:
            raise ToolRegistryError(
                "the bundler can't inline this:\n"
                + "\n".join(
                    f"  {rel_path}, a tool's result rule, at {where}: {why}" for where, why in unsupported
                )
            )
        return self._inline(rel_path, node)

    def ref(self, rel_path: str, ref: str) -> str:
        """The local ``$ref`` for ``ref``, relative to ``rel_path``, inlining its target on first use."""
        target_path, fragment = _resolve(rel_path, ref, self._by_path)
        target = (target_path, unquote(fragment))
        if target == self._root:
            return "#"
        if target not in self._keys:
            key = _def_key(self._by_path[target_path], target[1])
            if key in self._keys.values():
                raise ToolRegistryError(f"{target_path}#{target[1]}: its $defs name {key} is already taken")
            self._keys[target] = key  # before the body, so a recursive $ref finds it
            self.defs[key] = self._body(target)
        return "#" + quote(f"/$defs/{_escape(self._keys[target])}", safe=FRAGMENT_SAFE)

    def _body(self, target: tuple[str, str]) -> dict[str, Any]:
        rel_path, pointer = target
        if rel_path not in self._checked:
            unsupported = _unsupported(self._by_path[rel_path].schema, "")
            if unsupported:
                raise ToolRegistryError(
                    "the bundler can't inline this:\n"
                    + "\n".join(f"  {rel_path}#{where}: {why}" for where, why in unsupported)
                )
            self._checked.add(rel_path)
        node = _at_pointer(self._by_path[rel_path].schema, pointer, rel_path)
        if not pointer:  # a whole contract: its $defs are inlined one by one, as $refs reach them
            node = {key: value for key, value in node.items() if key not in ("$id", "$schema", "$defs")}
        return self._inline(rel_path, node)

    def _inline(self, rel_path: str, node: Any) -> Any:
        if isinstance(node, list):
            return [self._inline(rel_path, item) for item in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                out[key] = self.ref(rel_path, value)
            elif key in DATA_KEYWORDS or key.startswith("x-"):
                out[key] = copy.deepcopy(value)
            elif key in SCHEMA_MAPS and isinstance(value, dict):
                out[key] = {name: self._inline(rel_path, item) for name, item in value.items()}
            else:
                out[key] = self._inline(rel_path, value)
        return out


def _escape(segment: str) -> str:
    return segment.replace("~", "~0").replace("/", "~1")


def _unsupported_here(node: dict[str, Any], pointer: str) -> list[tuple[str, str]]:
    found = [(pointer or "/", f"{key} is not supported") for key in UNSUPPORTED_KEYWORDS if key in node]
    if pointer and "$id" in node:
        found.append((pointer, "a $id below the contract's root is not supported"))
    fragment = str(node.get("$ref", "")).partition("#")[2]
    if fragment and not fragment.startswith("/"):
        found.append((pointer or "/", f"the $ref fragment {fragment!r} is not a JSON pointer"))
    return found


def _unsupported(node: Any, pointer: str) -> list[tuple[str, str]]:
    """``(pointer, reason)`` for each place in a contract outside the subset the bundler inlines: a ``$id`` other
    than the contract's own, an anchor or a dynamic or recursive reference, or a ``$ref`` whose fragment is not
    a JSON pointer."""
    if isinstance(node, list):
        return [
            found for index, item in enumerate(node) for found in _unsupported(item, f"{pointer}/{index}")
        ]
    if not isinstance(node, dict):
        return []
    found = _unsupported_here(node, pointer)
    for key, value in node.items():
        if key in DATA_KEYWORDS or key.startswith("x-"):
            continue
        if key in SCHEMA_MAPS and isinstance(value, dict):
            for name, item in value.items():
                found += _unsupported(item, f"{pointer}/{_escape(key)}/{_escape(name)}")
        else:
            found += _unsupported(value, f"{pointer}/{_escape(key)}")
    return found


def _segments(pointer: str) -> list[str]:
    return [segment.replace("~1", "/").replace("~0", "~") for segment in pointer.split("/")[1:]]


def _at_pointer(schema: dict[str, Any], pointer: str, rel_path: str) -> dict[str, Any]:
    if pointer and not pointer.startswith("/"):
        raise ToolRegistryError(f"{rel_path}#{pointer}: the bundler follows JSON pointers only")
    node: Any = schema
    for segment in _segments(pointer):
        if isinstance(node, list) and segment.isdigit() and int(segment) < len(node):
            node = node[int(segment)]
        elif isinstance(node, dict) and segment in node:
            node = node[segment]
        else:
            raise ToolRegistryError(f"{rel_path}#{pointer}: no such schema")
    if not isinstance(node, dict):
        raise ToolRegistryError(f"{rel_path}#{pointer}: not a schema object")
    return node


def _def_key(contract: Contract, pointer: str) -> str:
    segments = _segments(pointer)
    if len(segments) == 2 and segments[0] == "$defs":
        segments = segments[1:]
    return ".".join([contract.stem.replace("/", "."), *segments])


def _non_local(node: Any, pointer: str) -> list[str]:
    """The pointer of each ``$ref`` below ``node`` that leaves the document, and of each nested ``$id``, which
    would change what a local ``$ref`` below it means."""
    if isinstance(node, list):
        return [found for index, item in enumerate(node) for found in _non_local(item, f"{pointer}/{index}")]
    if not isinstance(node, dict):
        return []
    found = []
    if not str(node.get("$ref", "#")).startswith("#") or (pointer and "$id" in node):
        found.append(pointer or "/")
    return found + _keyword_non_local(node, pointer)


def _keyword_non_local(node: dict[str, Any], pointer: str) -> list[str]:
    """The non-local pointers below each schema keyword of ``node``, a map of schemas by each of its schemas."""
    found: list[str] = []
    for key, value in node.items():
        if key in DATA_KEYWORDS or key.startswith("x-"):
            continue
        if key in SCHEMA_MAPS and isinstance(value, dict):
            for name, item in value.items():
                found += _non_local(item, f"{pointer}/{_escape(key)}/{_escape(name)}")
        else:
            found += _non_local(value, f"{pointer}/{_escape(key)}")
    return found

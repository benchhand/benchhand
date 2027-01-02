# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime tool registry (spec 011, FR-001, FR-007, FR-013, FR-064; data-model.md, "ToolRegistry
(runtime)").

It loads the generated ``registry.json`` and the bundled schemas beside it, runs the descriptor checks again, and
binds each tool body to its descriptor. A body with no descriptor is refused, and so is an entry with no body.
Each surface has its own view: ``mcp`` and ``debug`` leave out admin descriptors, ``cli`` includes them, and every
view leaves out a tool whose flag is off, from the set of enabled flags the edge passes in once (research R15).
Every view and every schema it hands out is a copy, so no caller changes what the registry holds.

Two limits of the load checks. If the installed shared contract catalogue is so damaged that the refusal finding
itself can't be built, loading raises and no chain starts: that fails closed, but without a fixed finding.
Another process replacing installed files while the registry loads is outside the single-user threat model
(spec 003, FR-063)."""

from __future__ import annotations

import copy
import errno
import json
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from benchhand_contracts import schema_at, violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_contracts.models.tool import registry_schema
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_contracts.models.tool.registry_schema import ContractReference, ToolRegistryEntry
from benchhand_contracts.schema_ids import contract_id
from referencing.exceptions import CannotDetermineSpecification, Unresolvable
from referencing.jsonschema import UnknownDialect

from benchhand_core.middleware.chain import BoundTool, Chain, ChainSlots, PlaceholderBody, ToolBody
from benchhand_core.middleware.descriptors import DeclaredTool, ToolDescriptor, check_descriptors
from benchhand_core.middleware.dispatch import surface_admits
from benchhand_core.middleware.step import JsonObject, Surface
from benchhand_core.record.finding import Finding, error, pointer

REGISTRY_FILE = "registry.json"
REGISTRY_FOLDER: Traversable = files("benchhand_contracts") / "tools"
"""The folder of the generated ``registry.json`` and the bundled schemas in the installed contracts package."""
REGISTRY_SCHEMA_ID = contract_id("tool/registry.schema.json")
TOOLS_BASE_URI = contract_id("tools/")
"""The ``$id`` of a bundled schema is its file name below this base, as the generator writes it."""
PUBLISHED_FAILURES = (
    OSError,
    LookupError,
    ValueError,
    TypeError,
    RecursionError,
    CannotDetermineSpecification,
    UnknownDialect,
    Unresolvable,
)
"""What loading or decoding the published contracts raises when the install is partial or damaged: a missing
contract is a ``LookupError``, a file that isn't JSON a ``ValueError``, a contract naming a dialect the
validator doesn't know an ``UnknownDialect``, and a reference to a contract that isn't there, followed while
validating, an ``Unresolvable``."""
ENVELOPE_CONTRACT = "common/envelope"
REGISTRY_CONTRACT = "tool/registry"

BODY_WITHOUT_DESCRIPTOR = "tool.body_without_descriptor"
ENTRY_WITHOUT_BODY = "tool.entry_without_body"
REGISTRY_INVALID = "tool.registry_invalid"
CONTRACT_UNAVAILABLE = "tool.contract_unavailable"
SCHEMA_MISSING = "tool.schema_missing"
SCHEMA_OUTSIDE_PACKAGE = "tool.schema_outside_package"
SCHEMA_UNREADABLE = "tool.schema_unreadable"
SCHEMA_ID_MISMATCH = "tool.schema_id_mismatch"
SCHEMA_ID_FRAGMENT = "tool.schema_id_fragment"
SCHEMA_VERSION_MISMATCH = "tool.schema_version_mismatch"
SCHEMA_CONTRACT_MISMATCH = "tool.schema_contract_mismatch"


class RegistryRefused(Exception):
    """The registry refused to load; ``findings`` names each tool that failed."""

    def __init__(self, findings: Iterable[Finding]) -> None:
        self.findings = [finding.model_copy(deep=True) for finding in findings]
        lines = [f"  {finding.code} {finding.path}: {finding.message}" for finding in self.findings]
        super().__init__("the tool registry refused to load:\n" + "\n".join(lines))


@dataclass(frozen=True)
class ToolSchemas:
    """A tool's contracts as its registry entry names them, with the bundled schemas generated for the host."""

    input: ContractReference
    """The input contract's ``$id`` and ``x-version``."""
    payload: ContractReference
    """The payload contract's ``$id`` and ``x-version``."""
    input_schema: JsonObject
    """The bundled input schema, which validates the whole arguments object."""
    output_schema: JsonObject
    """The bundled output schema: the envelope with its payload narrowed."""


@dataclass(frozen=True)
class _Loaded:
    entry: ToolRegistryEntry
    schemas: ToolSchemas


class ToolRegistry:
    """The built tools, each bound to its body, with a view per surface."""

    def __init__(self, tools: Mapping[str, BoundTool], schemas: Mapping[str, ToolSchemas]) -> None:
        self._tools = {name: _copied(tool) for name, tool in tools.items()}
        self._schemas = copy.deepcopy(dict(schemas))

    @classmethod
    def load(
        cls,
        bodies: Mapping[str, ToolBody],
        *,
        defined_flags: Collection[str],
        enabled_flags: Collection[str],
        folder: Traversable = REGISTRY_FOLDER,
        v8_only: bool = False,
    ) -> ToolRegistry:
        """The registry in ``folder`` with ``bodies`` bound by tool name, checked against the flags flags.json
        defines and viewed through the flags the edge turned on. Raises ``RegistryRefused`` on a failed
        descriptor check, a body with no descriptor, an entry with no body, or a registry or bundled schema that
        fails the startup integrity checks (FR-001, FR-070, SC-001). A body that is a ``PlaceholderBody`` passes
        the body check but its tool is never listed or dispatched. With ``v8_only``, the registry of ``benchhand
        mcp``, which binds only a v8 project, a non-admin tool whose descriptor doesn't set ``v8_layout`` is held
        like a placeholder, so it is neither listed nor dispatched and a call to it is an unknown tool (design-v8.7
        §14, M1.7; spec 014, FR-062). An admin tool stays, so the chain refuses it with the command that runs it."""
        registry = _registry(folder)
        loaded, findings = _bundled(folder, registry.tools)
        findings.extend(check_descriptors((_declared(tool) for tool in loaded), defined_flags))
        names = {entry.descriptor.name for entry in registry.tools}
        findings.extend(_body_without_descriptor(name) for name in sorted(set(bodies) - names))
        findings.extend(_entry_without_body(name) for name in sorted(names - set(bodies)))
        if findings:
            raise RegistryRefused(findings)
        tools = {
            name: BoundTool(tool.entry.descriptor, bodies[name])
            for tool in loaded
            if (name := tool.entry.descriptor.name) in bodies
            and not isinstance(bodies[name], PlaceholderBody)
            and _flag_on(tool.entry, enabled_flags)
            and _layout_admits(tool.entry, v8_only=v8_only)
        }
        return cls(tools, {tool.entry.descriptor.name: tool.schemas for tool in loaded})

    def _tools_for_chain(self) -> dict[str, BoundTool]:
        """Copies of every flag-on tool, admin tools included, by name: what the chain is built over. Private:
        the registry hands a body only to the chain (FR-060). Dispatch, not this set, keeps an admin tool off
        ``mcp`` and ``debug`` (FR-064)."""
        return {name: _copied(tool) for name, tool in self._tools.items()}

    def view(self, surface: Surface) -> dict[str, ToolDescriptor]:
        """The descriptors ``surface`` may dispatch, by name, for listing them (an MCP ``tools/list``): ``mcp``
        and ``debug`` leave out admin descriptors. A view holds no body (FR-060)."""
        return {
            name: tool.descriptor.model_copy(deep=True)
            for name, tool in self._tools.items()
            if surface_admits(tool.descriptor, surface)
        }

    def schemas(self, tool_name: str) -> ToolSchemas:
        """A copy of the contracts and bundled schemas of the tool ``tool_name``."""
        return copy.deepcopy(self._schemas[tool_name])

    def chain(self, slots: ChainSlots | None = None) -> Chain:
        """The chain over the tools, whose validation step checks each tool against its schemas here. Raises
        ``InputModelMissing`` when no generated model answers a tool's input contract."""
        return Chain(self._tools_for_chain(), slots, schemas=self._schemas)


def _copied(tool: BoundTool) -> BoundTool:
    return BoundTool(tool.descriptor.model_copy(deep=True), tool.body)


def _registry(folder: Traversable) -> registry_schema.ToolRegistry:
    """``registry.json`` in ``folder``, which must lie in the installed package, be JSON and match the published
    ``tool/registry`` contract."""
    file = folder / REGISTRY_FILE
    try:
        if not _contained(folder, file):
            raise RegistryRefused([_registry_refusal("it lies outside the installed package")])
        document = json.loads(file.read_bytes())
    except OSError as failure:
        raise RegistryRefused([_registry_refusal(f"it can't be read ({_errno_name(failure)})")]) from None
    except (ValueError, RecursionError):
        raise RegistryRefused([_registry_refusal("it is not JSON")]) from None
    if _published(REGISTRY_CONTRACT, lambda: violations(REGISTRY_SCHEMA_ID, document)):
        raise RegistryRefused([_registry_refusal("it fails the tool/registry contract")])
    try:
        return registry_schema.ToolRegistry.model_validate(document)
    except (ValueError, RecursionError):  # a pydantic ValidationError is a ValueError
        raise RegistryRefused([_registry_refusal("it fails the tool/registry model")]) from None


def _published[T](contract: str, load: Callable[[], T]) -> T:
    """What ``load`` returns from the published contracts, or a refusal naming ``contract`` when the installed
    package can't supply it, with only the errno name of an OS error."""
    try:
        return load()
    except OSError as failure:
        message = f"the published {contract} contract can't be read ({_errno_name(failure)})"
    except PUBLISHED_FAILURES:
        message = f"the published {contract} contract is missing or can't be decoded"
    raise RegistryRefused([error(CONTRACT_UNAVAILABLE, REGISTRY_FILE, message, subject=contract)])


def _registry_refusal(message: str) -> Finding:
    return error(REGISTRY_INVALID, REGISTRY_FILE, f"the tool registry: {message}", subject=REGISTRY_FILE)


def _bundled(
    folder: Traversable, entries: Iterable[ToolRegistryEntry]
) -> tuple[list[_Loaded], list[Finding]]:
    """Each entry whose two bundled schemas pass the integrity checks, with its schemas, and a finding for each
    check a bundle fails."""
    loaded: list[_Loaded] = []
    findings: list[Finding] = []
    envelope = _published(ENVELOPE_CONTRACT, _envelope_reference)
    for index, entry in enumerate(entries):
        input_schema, input_findings = _bundle(
            folder, _Field(entry, index, "input_schema"), entry.input_schema, _input_header(entry)
        )
        output_schema, output_findings = _bundle(
            folder,
            _Field(entry, index, "output_schema"),
            entry.output_schema,
            _output_header(entry, envelope),
        )
        findings += input_findings + output_findings
        if input_schema is not None and output_schema is not None:
            schemas = ToolSchemas(entry.input, entry.payload, input_schema, output_schema)
            loaded.append(_Loaded(entry, schemas))
    return loaded, findings


@dataclass(frozen=True)
class _Field:
    """The registry field that names a bundled schema: a finding points at it rather than quoting its path."""

    entry: ToolRegistryEntry
    index: int
    name: str

    def refusal(self, code: str, message: str) -> Finding:
        tool = self.entry.descriptor.name
        where = pointer("tools", self.index, self.name)
        return error(
            code, REGISTRY_FILE, f"tool {tool}: its {self.name}: {message}", pointer=where, subject=tool
        )


def _bundle(
    folder: Traversable, field: _Field, file: str, header: JsonObject
) -> tuple[JsonObject | None, list[Finding]]:
    """The bundled schema ``file`` that ``field`` names, or ``None`` with the findings that refuse it: it lies
    outside the installed package, is missing or isn't a JSON object, or its ``$id`` or header differs from what
    the entry names, or either holds a URI fragment. That a bundle reaches no reference outside itself is checked
    when the contracts are built, by ``test_schema_self_contained.py``."""
    schema, refusal = _read_bundle(folder, field, file)
    if schema is None:
        return None, [refusal] if refusal is not None else []
    findings = _header_mismatches(field, schema, file, header)
    return (None if findings else schema), findings


def _read_bundle(folder: Traversable, field: _Field, file: str) -> tuple[JsonObject | None, Finding | None]:
    target = folder / file
    try:
        if not _contained(folder, target):
            return None, field.refusal(SCHEMA_OUTSIDE_PACKAGE, "it lies outside the installed package")
        if not target.is_file():
            return None, field.refusal(SCHEMA_MISSING, "the bundled schema is missing")
        schema = json.loads(target.read_bytes())
    except OSError as failure:
        return None, field.refusal(SCHEMA_UNREADABLE, f"it can't be read ({_errno_name(failure)})")
    except (ValueError, RecursionError):
        schema = None
    if not isinstance(schema, dict):
        return None, field.refusal(SCHEMA_UNREADABLE, "it is not a JSON object")
    return schema, None


def _contained(folder: Traversable, target: Traversable) -> bool:
    """Whether ``target``, once its links are followed, lies in ``folder`` as the installed package names it.
    The package above ``folder`` is resolved but ``folder`` itself is not, so a link on the folder, which would
    move the bundles and the root they are checked against together, leaves it. The contract's path pattern
    already keeps a name below the folder; this catches a link out of it. A folder that isn't on the file
    system, such as one in a zip, holds no links."""
    if not isinstance(folder, Path) or not isinstance(target, Path):
        return True
    try:
        return target.resolve().is_relative_to(folder.parent.resolve() / folder.name)
    except RuntimeError:  # a link loop, before Python 3.13 raised it as an OSError
        return False


def _input_header(entry: ToolRegistryEntry) -> JsonObject:
    """What the bundled input schema's header must hold: the entry's input contract and its version."""
    return {"x-version": entry.input.version, "x-contract": _reference_json(entry.input)}


def _output_header(entry: ToolRegistryEntry, envelope: JsonObject) -> JsonObject:
    """What the bundled output schema's header must hold: the installed envelope contract, and the entry's
    payload contract and its version."""
    return {
        "x-version": entry.payload.version,
        "x-contract": envelope,
        "x-payload": _reference_json(entry.payload),
    }


def _header_mismatches(field: _Field, schema: JsonObject, file: str, header: JsonObject) -> list[Finding]:
    found = []
    schema_id = schema.get("$id")
    if "#" in file or (isinstance(schema_id, str) and "#" in schema_id):
        # the validation step looks a bundle up by its $id, and would read what follows a # as a fragment
        found.append(field.refusal(SCHEMA_ID_FRAGMENT, "its $id or file name holds a URI fragment"))
    elif schema_id != f"{TOOLS_BASE_URI}{file}":
        found.append(field.refusal(SCHEMA_ID_MISMATCH, "its $id is not the one its registry entry names"))
    if schema.get("x-version") != header["x-version"]:
        found.append(field.refusal(SCHEMA_VERSION_MISMATCH, "its x-version differs from its registry entry"))
    for key in sorted(header.keys() - {"x-version"}):
        if schema.get(key) != header[key]:
            found.append(
                field.refusal(SCHEMA_CONTRACT_MISMATCH, f"its {key} differs from its registry entry")
            )
    return found


def _envelope_reference() -> JsonObject:
    """The installed envelope contract, as a bundled output schema's ``x-contract`` names it. The generated model
    requires its version, so a contract with none raises a ``ValueError`` rather than matching a null header."""
    version = schema_at(ENVELOPE_SCHEMA_ID).get("x-version")
    return _reference_json(ContractReference.model_validate({"id": ENVELOPE_SCHEMA_ID, "version": version}))


def _reference_json(reference: ContractReference) -> JsonObject:
    return reference.model_dump(mode="json")


def _errno_name(failure: OSError) -> str:
    return errno.errorcode.get(failure.errno or 0, "no errno")


def _declared(tool: _Loaded) -> DeclaredTool:
    """The entry as the descriptor checks read it. Its findings point at ``registry.json``, because an entry
    carries no declaration path and its bundle's path is registry data, which a finding never quotes."""
    fields = list(tool.schemas.input_schema.get("properties", {}))
    return DeclaredTool(tool.entry.descriptor, REGISTRY_FILE, fields, tool.entry.payload.id)


def _flag_on(entry: ToolRegistryEntry, enabled: Collection[str]) -> bool:
    flag = entry.descriptor.flag
    return flag is None or flag in enabled


def v8_tool_names(folder: Traversable = REGISTRY_FOLDER) -> frozenset[str]:
    """The names of the tools an agent may call on a v8 project: each one whose descriptor sets ``v8_layout``, as a
    registry that serves only a v8 project lists them, less the admin tools, which the chain refuses off ``cli``.
    A tool behind a feature flag counts whatever the flag says: :func:`served_tool_names` is the set a run serves.
    Raises what loading the registry raises, such as ``RegistryRefused``."""
    return frozenset(
        entry.descriptor.name
        for entry in _registry(folder).tools
        if entry.descriptor.v8_layout is True and entry.descriptor.access is not Access.admin
    )


def served_tool_names(
    enabled_flags: Collection[str], folder: Traversable = REGISTRY_FOLDER
) -> frozenset[str]:
    """The names of the tools a run serves to an agent on a v8 project, as its ``tools/list`` lists them: the
    tools of :func:`v8_tool_names` whose flag is none or one of ``enabled_flags``, the flags the edge turned on.
    The guides name a tool only when it is here, so none points an agent at a tool the server doesn't list."""
    return served_tools(enabled_flags, folder).served


@dataclass(frozen=True)
class ServedTools:
    """The tools a run serves an agent on a v8 project (``served``), and ``off``: each other tool of
    :func:`v8_tool_names`, one a feature flag the run has off leaves out, with that flag."""

    served: frozenset[str]
    off: Mapping[str, str]


def served_tools(enabled_flags: Collection[str], folder: Traversable = REGISTRY_FOLDER) -> ServedTools:
    """The :class:`ServedTools` of a run whose edge turned on ``enabled_flags``, from one load of the registry."""
    flags = {
        entry.descriptor.name: entry.descriptor.flag
        for entry in _registry(folder).tools
        if entry.descriptor.v8_layout is True and entry.descriptor.access is not Access.admin
    }
    return ServedTools(
        frozenset(name for name, flag in flags.items() if flag is None or flag in enabled_flags),
        {
            name: flag
            for name, flag in sorted(flags.items())
            if flag is not None and flag not in enabled_flags
        },
    )


def _layout_admits(entry: ToolRegistryEntry, *, v8_only: bool) -> bool:
    """Whether a registry that serves only a v8 project holds ``entry``: every entry when it doesn't, else a tool
    that works on the v8 layout, or an admin tool, which the chain refuses off ``cli``."""
    descriptor = entry.descriptor
    return not v8_only or descriptor.v8_layout is True or descriptor.access is Access.admin


def _body_without_descriptor(name: str) -> Finding:
    message = f"tool {name}: a body is bound to a tool with no descriptor in the registry"
    return error(BODY_WITHOUT_DESCRIPTOR, REGISTRY_FILE, message, subject=name)


def _entry_without_body(name: str) -> Finding:
    message = f"tool {name}: the registry names a tool with no body bound to it"
    return error(ENTRY_WITHOUT_BODY, REGISTRY_FILE, message, subject=name)

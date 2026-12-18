# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-only subcommands: ``READ_ONLY_COMMANDS`` and the generator of their options from the bundled input
schemas (spec 009, FR-049 to FR-051; research R3; data-model.md, ``READ_ONLY_COMMANDS``).

The table holds each command's words and the name of its tool, and nothing else: the one fact no contract holds. A
command exists only when its tool is in the registry with access ``read``, so a tool that isn't built gives no
subcommand. Each top-level property of the tool's bundled input schema becomes ``--<name>``: a scalar or an enum
takes one value, an array of scalars repeats the option, and any other property takes JSON. ``--input FILE|-`` gives
the whole arguments object instead. Text is converted to the property's JSON type when it parses as that type and
passed on unchanged when it doesn't: the command rejects no value, and spec 011's validation step gives the finding.

Each command calls its tool through ``Edge.call``, the in-process path ``config`` uses and ``debug call`` is to use
(critique C8), and prints the envelope with ``--json`` as one document. It runs one tool and writes nothing itself."""

from __future__ import annotations

import copy
import errno
import inspect
import json
import math
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any

import typer
from benchhand_contracts.models.tool import registry_schema
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.registry import REGISTRY_FILE

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

Words = tuple[str, ...]

READ_ONLY_COMMANDS: Mapping[Words, str] = MappingProxyType(
    {
        ("inspect",): "model.inspect",
        ("measure",): "model.measure",
        ("parts", "list"): "version.parts",
        ("parts", "show"): "version.parts",
        ("diff",): "model.diff",
        ("view",): "viewer.compare",
        ("docs",): "docs.get",
        ("standards", "search"): "standards.search",
        ("standards", "show"): "standards.show",
        ("docset", "list"): "docset.list",
        ("docset", "show"): "docset.show",
        ("docset", "unknowns"): "docset.unknowns",
        ("docset", "preview"): "docset.preview",
    }
)
"""The command of each FR-049 read-only adapter, as its words, and the tool it runs: names only. A test checks it
against the catalogue's ``role: read-only-adapter`` entries and the registry (SC-009)."""

INPUT_OPTION = "--input"
RESERVED = frozenset({"input", "json", "project", "limit", "help"})
"""The names the command's own options take. A tool property of one of these is reached through ``--input``."""
_OPTION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_REF_DEPTH = 8
_SCALARS = frozenset({"string", "integer", "number", "boolean"})
_DEFS = "#/$defs/"
_JSON_FAILURES = (ValueError, RecursionError)


@dataclass(frozen=True)
class ReadTool:
    """What a command is generated from: the tool's name and title, and its bundled input schema."""

    name: str
    title: str
    schema: Mapping[str, Any]


@dataclass(frozen=True)
class Kind:
    """How an option's text becomes a JSON value: ``type`` is a scalar JSON type, ``enum`` or ``json``."""

    type: str
    members: tuple[Any, ...] = ()
    repeats: bool = False


@dataclass(frozen=True)
class Option:
    """One generated option: the property it fills, how its text converts and its help."""

    name: str
    kind: Kind
    help: str | None


def file_rows(folder: Traversable) -> dict[Words, ReadTool]:
    """The rows of ``READ_ONLY_COMMANDS`` whose tool the registry file in ``folder`` names with access ``read``,
    read before the edge exists, so the command line can be parsed. A file that can't be read gives no row: the
    edge refuses it when it builds the registry."""
    try:
        registry = registry_schema.ToolRegistry.model_validate_json((folder / REGISTRY_FILE).read_bytes())
        tools = {
            entry.descriptor.name: ReadTool(
                entry.descriptor.name,
                entry.descriptor.title,
                json.loads((folder / entry.input_schema).read_bytes()),
            )
            for entry in registry.tools
            if entry.descriptor.access == Access.read
        }
    except (OSError, *_JSON_FAILURES):
        return {}
    return {words: tools[tool] for words, tool in READ_ONLY_COMMANDS.items() if tool in tools}


def registry_rows(registry: ToolRegistry) -> dict[Words, ReadTool]:
    """The rows of ``READ_ONLY_COMMANDS`` whose tool is in ``registry`` with access ``read``: a tool whose body
    isn't built, or whose flag is off, isn't there, and gives no command (FR-049)."""
    tools = {
        name: ReadTool(name, descriptor.title, registry.schemas(name).input_schema)
        for name, descriptor in registry.view(Surface.cli).items()
        if descriptor.access == Access.read
    }
    return {words: tools[tool] for words, tool in READ_ONLY_COMMANDS.items() if tool in tools}


def with_read_only(app: typer.Typer, rows: Mapping[Words, ReadTool]) -> typer.Typer:
    """A copy of ``app`` with the command of each of ``rows`` added; ``app`` itself is left as it is."""
    copied = copy.copy(app)
    copied.registered_commands = list(app.registered_commands)
    copied.registered_groups = list(app.registered_groups)
    groups: dict[str, typer.Typer] = {}
    for words, tool in rows.items():
        name = words[-1]
        target = copied
        if len(words) > 1:
            if words[0] not in groups:
                groups[words[0]] = typer.Typer(no_args_is_help=True, help=f"Read-only {words[0]} commands.")
                copied.add_typer(groups[words[0]], name=words[0])
            target = groups[words[0]]
        target.command(name, help=tool.title)(_callback(words, tool))
    return copied


def options_of(schema: Mapping[str, Any]) -> list[Option]:
    """The options of the top-level properties of ``schema``, in its order. A property whose name the command's own
    options take, or that can't be written as an option name, is left to ``--input``."""
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    options = []
    for name, subschema in properties.items():
        if name in RESERVED or not _OPTION_NAME.fullmatch(name):
            continue
        resolved = _resolve(subschema, schema)
        description = resolved.get("description") if isinstance(resolved, dict) else None
        options.append(
            Option(name, kind_of(subschema, schema), description if isinstance(description, str) else None)
        )
    return options


def _resolve(subschema: Any, root: Mapping[str, Any]) -> Any:
    """``subschema`` with a local ``$ref`` followed, to a bounded depth; anything else is returned as it is."""
    for _ in range(_REF_DEPTH):
        ref = subschema.get("$ref") if isinstance(subschema, dict) else None
        if not isinstance(ref, str) or not ref.startswith(_DEFS):
            return subschema
        subschema = root.get("$defs", {}).get(ref.removeprefix(_DEFS))
    return subschema


def _scalar_kind(subschema: Any) -> Kind | None:
    """The kind of a scalar or an enum of scalars, or None."""
    if not isinstance(subschema, dict):
        return None
    members = subschema.get("enum")
    if isinstance(members, list) and members and all(_is_scalar(member) for member in members):
        return Kind("enum", tuple(members))
    kind = subschema.get("type")
    return Kind(kind) if kind in _SCALARS else None


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, str | int | float | bool)


def kind_of(subschema: Any, root: Mapping[str, Any]) -> Kind:
    """How the text of the option of ``subschema`` converts: a scalar or an enum takes one value, an array of
    scalars repeats, anything else takes JSON."""
    resolved = _resolve(subschema, root)
    scalar = _scalar_kind(resolved)
    if scalar is not None:
        return scalar
    if isinstance(resolved, dict) and resolved.get("type") == "array":
        item = _scalar_kind(_resolve(resolved.get("items"), root))
        if item is not None:
            return Kind(item.type, item.members, repeats=True)
    return Kind("json")


def convert(text: str, kind: Kind) -> Any:
    """``text`` as the JSON value of ``kind`` when it parses as that type, otherwise ``text`` unchanged: nothing
    is rejected here, so spec 011's validation step names the refusal."""
    match kind.type:
        case "string":
            return text
        case "integer":
            return _integer(text)
        case "number":
            return _number(text)
        case "boolean":
            return {"true": True, "false": False}.get(text, text)
        case "enum":
            return _member(text, kind.members)
        case _:
            return _json(text)


def _integer(text: str) -> Any:
    try:
        return int(text) if re.fullmatch(r"[+-]?[0-9]+", text) else text
    except ValueError:  # more digits than Python converts
        return text


def _number(text: str) -> Any:
    try:
        value = float(text)
    except ValueError:
        return text
    return value if math.isfinite(value) else text


def _member(text: str, members: Sequence[Any]) -> Any:
    """The enum member that ``text`` spells, as a string or as JSON, else ``text``."""
    for member in members:
        if member == text and isinstance(member, str) or json.dumps(member) == text:
            return member
    return text


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except _JSON_FAILURES:
        return text


def arguments_of(options: Sequence[Option], given: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments object of the options the command line gave, by property name, each converted."""
    arguments: dict[str, Any] = {}
    for option in options:
        value = given.get(option.name)
        if value is None or option.kind.repeats and not value:
            continue
        arguments[option.name] = (
            [convert(item, option.kind) for item in value]
            if option.kind.repeats
            else convert(value, option.kind)
        )
    return arguments


def _parameter(name: str, annotation: Any) -> inspect.Parameter:
    return inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=annotation)


def _option_parameters(options: Sequence[Option]) -> dict[str, inspect.Parameter]:
    """The signature parameter of each option, by a Python name that stands for the property."""
    parameters = {}
    for index, option in enumerate(options):
        kind = list[str] if option.kind.repeats else str
        info = typer.Option(f"--{option.name}", metavar=_metavar(option), help=option.help)
        parameters[f"option_{index}"] = _parameter(f"option_{index}", Annotated[kind | None, info])
    return parameters


def _metavar(option: Option) -> str:
    return "JSON" if option.kind.type == "json" else option.kind.type.upper()


def _read_input(source: str, limit: int) -> bytes:
    """The bytes of the file ``source``, or of stdin for ``-``, at most ``limit`` and one more, so that an input
    past the limit reaches the chain's own bound and is refused there."""
    try:
        if source == "-":
            return sys.stdin.buffer.read(limit + 1)
        with Path(source).open("rb") as stream:
            return stream.read(limit + 1)
    except OSError as error:
        name = "unknown" if error.errno is None else errno.errorcode.get(error.errno, "unknown")
        raise typer.BadParameter(f"can't be read ({name})", param_hint=INPUT_OPTION) from None


def _callback(words: Words, tool: ReadTool) -> Callable[..., None]:
    """The command function of ``tool``, whose signature holds one option for each property of its input schema."""
    options = options_of(tool.schema)
    names = list(_option_parameters(options))

    def run(**given: Any) -> None:
        edge = given["ctx"].find_object(Edge)
        if edge is None:
            raise typer.Exit(2)
        edge.check_project_given(given["project"])
        values = {option.name: given[key] for option, key in zip(options, names, strict=True)}
        arguments = arguments_of(options, values)
        source = given["input_file"]
        if source is not None:
            if arguments:
                raise typer.BadParameter(
                    f"{INPUT_OPTION} gives the whole arguments, so no other argument may follow"
                )
            raw = _read_input(source, edge.limits.values["chain.max_arguments_bytes"].value)
        else:
            raw = json.dumps(arguments).encode()
        envelope = edge.call(tool.name, raw)
        raise typer.Exit(
            print_envelope(envelope, command=" ".join(words), as_json=given["json_output"], home=edge.home)
        )

    own = {
        "ctx": inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=typer.Context),
        "input_file": _parameter(
            "input_file",
            Annotated[
                str | None,
                typer.Option(INPUT_OPTION, metavar="FILE|-", help="The whole arguments object, as JSON."),
            ],
        ),
        "project": _parameter("project", ProjectOption),
        "limit": _parameter("limit", LimitOption),
        "json_output": inspect.Parameter(
            "json_output", inspect.Parameter.KEYWORD_ONLY, default=False, annotation=JsonOption
        ),
    }
    parameters = {**own, **_option_parameters(options)}
    run.__signature__ = inspect.Signature(list(parameters.values()))  # type: ignore[attr-defined]
    run.__annotations__ = {name: parameter.annotation for name, parameter in parameters.items()}
    run.__doc__ = tool.title
    return run

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-only subcommands: ``READ_ONLY_COMMANDS`` and the generator of their options from the bundled input
schemas (spec 009, FR-049 to FR-051; research R3; data-model.md, ``READ_ONLY_COMMANDS``).

The table holds each command's words and the name of its tool, and nothing else: the one fact no contract holds. A
command exists only when its tool is in the registry with access ``read``, so a tool that isn't built gives no
subcommand. Each top-level property of the tool's bundled input schema becomes ``--<name>``, and ``--input FILE|-``
gives the whole arguments object instead. The CLI decodes no value: the text of a property whose type is exactly
``string`` becomes a JSON string, and the text of any other property (a number, a boolean, an object, an array or a
union) goes into the arguments document as raw JSON, so the chain's strict parse and spec 011's validation step
judge it and give the finding. An array takes one JSON text, not a repeated option.

A repeat of ``--input`` or of any option is a usage error, so no earlier value is dropped unseen. Each command calls
its tool through ``Edge.call``, the in-process path ``config`` uses and ``debug call`` is to use (critique C8), and
prints the envelope with ``--json`` as one document; without it a v8 command's text ends with its payload, as
indented JSON. It runs one tool, and writes only what the chain does: the call's audit line and, for ``diff`` of
``@working``, the store's lock file under git's common folder when it is missing."""

from __future__ import annotations

import copy
import errno
import inspect
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.tool import registry_schema
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.parse import UNTERMINATED, outside_strings
from benchhand_core.middleware.registry import REGISTRY_FILE, v8_tool_names

from benchhand.cli.edge import PROJECT_FILE, Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import NO_PROVIDER, print_envelope, show_payload
from benchhand.cli.read_commands import READ_ONLY_COMMANDS, RETIRED_ON_V8, V8_READ_ONLY_COMMANDS, Words

__all__ = ["READ_ONLY_COMMANDS", "RETIRED_ON_V8", "V8_READ_ONLY_COMMANDS", "Words"]

RETIRED = "cli.command_retired"
"""The refusal of an FR-049 command that 0.3.0 doesn't keep, run on a v8 project (``retired_refusal``)."""
GUIDE_TOOL = "flow.guide"
"""The MCP tool a retired command's next action names when the tool it ran has no v8 form: the one that says what
to do next on the project."""

INPUT_OPTION = "--input"
RESERVED = frozenset({"input", "json", "project", "limit", "help", "id"})
"""The names the command's own options take, and ``id``, which would be named after the setting ``project.id``,
and no option is named after a setting (spec 009, FR-061). A tool property of one of these is reached through
``--input``, such as ``machine show``'s ``id``."""
_OPTION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_REF_DEPTH = 8
_NUMERIC = frozenset({"integer", "number", "boolean"})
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
    """How an option's text enters the arguments: as a JSON string when ``quoted``, otherwise as raw JSON text.
    ``metavar`` is what the help shows for it."""

    quoted: bool
    metavar: str


@dataclass(frozen=True)
class Option:
    """One generated option: the property it fills, how its text enters the arguments and its help."""

    name: str
    kind: Kind
    help: str | None


def file_rows(folder: Traversable) -> dict[Words, ReadTool]:
    """The rows of both tables whose tool the registry file in ``folder`` names with access ``read``, read before
    the edge exists, so the command line can be parsed before its project's layout is known. A command of both
    tables, ``diff``, is parsed as the v8 one, because its FR-049 tool has no body in this release. A file that
    can't be read gives no row: the edge refuses it when it builds the registry."""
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
    table = {**READ_ONLY_COMMANDS, **V8_READ_ONLY_COMMANDS}
    return {words: tools[tool] for words, tool in table.items() if tool is not None and tool in tools}


def registry_rows(registry: ToolRegistry, *, v8: bool = False, old: bool = True) -> dict[Words, ReadTool]:
    """The rows whose tool is in ``registry`` with access ``read``: a tool whose body isn't built, or whose flag is
    off, isn't there, and gives no command (FR-049). ``v8`` adds the rows of ``V8_READ_ONLY_COMMANDS`` and ``old``
    those of ``READ_ONLY_COMMANDS``; a run outside a project has both, and a command of both is the v8 one."""
    tools = {
        name: ReadTool(name, descriptor.title, registry.schemas(name).input_schema)
        for name, descriptor in registry.view(Surface.cli).items()
        if descriptor.access == Access.read
    }
    table = {**(READ_ONLY_COMMANDS if old else {}), **(V8_READ_ONLY_COMMANDS if v8 else {})}
    return {words: tools[tool] for words, tool in table.items() if tool is not None and tool in tools}


def edge_rows(edge: Edge) -> dict[Words, ReadTool]:
    """The rows the run of ``edge`` mounts: the v8 table on a v8 project, as ``benchhand mcp`` binds one, the FR-049
    table on a project that ``design/`` marks, and both outside a project."""
    v8 = edge.session.v8_layout
    old_layout = edge.project_root is not None and not v8
    return registry_rows(edge.registry, v8=not old_layout, old=not v8)


def retired_refusal(edge: Edge, command: Words) -> Envelope | None:
    """The ``refused`` envelope of ``command`` when it is an FR-049 command that 0.3.0 doesn't keep and the run is
    on a v8 project, else None. No tool runs. Its fix names the MCP tool an agent calls in its place, when the tool
    the command ran works on the v8 layout."""
    if command not in RETIRED_ON_V8 or not edge.session.v8_layout:
        return None
    words = " ".join(command)
    tool = READ_ONLY_COMMANDS[command]
    v8_tool = tool if tool is not None and tool in v8_tool_names() else None
    action = (
        f"start benchhand mcp and have the agent call {v8_tool}"
        if v8_tool is not None
        else f"start benchhand mcp: {words} has no form on this layout"
    )
    finding = Finding(
        code=RETIRED,
        severity=Severity.error,
        subject=words,
        message=f"benchhand {words} isn't offered on a project that {PROJECT_FILE} marks",
        action=action,
    )
    return Envelope(
        status=EnvelopeStatus.refused,
        warm=True,
        warm_reason=NO_PROVIDER,
        reason="the command isn't offered on this project's layout",
        findings=[finding],
        next_actions=[
            EnvelopeNextAction(
                tool=v8_tool or GUIDE_TOOL,
                reason=f"An agent connected through benchhand mcp calls {v8_tool or GUIDE_TOOL} instead.",
                needs_user=True,
            )
        ],
    )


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
        definitions = root.get("$defs")
        subschema = definitions.get(ref.removeprefix(_DEFS)) if isinstance(definitions, dict) else None
    return subschema


def kind_of(subschema: Any, root: Mapping[str, Any]) -> Kind:
    """How the text of the option of ``subschema`` enters the arguments: a property whose every value is text, its
    type exactly ``string``, an ``enum`` of strings alone, or each branch of its ``anyOf`` or ``oneOf`` a string
    type or a text ``const``, such as ``version.diff``'s ``0.1.0`` or ``@working``, is quoted, and any other, a
    union with another type included, is raw JSON text for the chain's strict parse."""
    resolved = _resolve(subschema, root)
    kind = resolved.get("type") if isinstance(resolved, dict) else None
    if _is_text(resolved, root, _REF_DEPTH):
        return Kind(quoted=True, metavar="TEXT")
    return Kind(quoted=False, metavar=kind.upper() if isinstance(kind, str) and kind in _NUMERIC else "JSON")


def _is_text(resolved: Any, root: Mapping[str, Any], depth: int) -> bool:
    """Whether every value ``resolved`` admits is a string, its branches followed to ``depth`` levels."""
    if not isinstance(resolved, dict):
        return False
    if resolved.get("type") in ("string", ["string"]) or isinstance(resolved.get("const"), str):
        return True
    if _is_text_enum(resolved):
        return True
    branches = resolved.get("anyOf", resolved.get("oneOf"))
    if depth <= 0 or not isinstance(branches, list) or not branches or "type" in resolved:
        return False
    return all(_is_text(_resolve(branch, root), root, depth - 1) for branch in branches)


def _is_text_enum(resolved: Mapping[str, Any]) -> bool:
    """Whether ``resolved`` is an ``enum`` of strings alone, as a union of text values such as a process (``fdm`` or
    ``sheet``) is in the schemas, with no ``type`` beside it."""
    values = resolved.get("enum")
    return isinstance(values, list) and bool(values) and all(isinstance(value, str) for value in values)


def argument_texts(options: Sequence[Option], given: Mapping[str, Sequence[str] | None]) -> dict[str, bytes]:
    """The JSON text of the value of each option the command line gave, by property name: ``given`` holds the
    values of each, in the order written, and only the first is used. The CLI decodes no value: the chain's strict
    parse sees what was typed, repeated keys, deep nesting and long integers included. Raw text that isn't the shape
    of one JSON value, one that closes the object or adds a member of its own, is a usage error.

    Text that isn't UTF-8 is not quoted: the bytes it was decoded from go on as they are, so quoting adds no byte
    and the chain's UTF-8 check, not its size bound, gives the finding."""
    texts: dict[str, bytes] = {}
    for option in options:
        values = given.get(option.name)
        if not values:
            continue
        text = values[0]
        if option.kind.quoted and _is_utf8(text):
            text = json.dumps(text, ensure_ascii=False)
        elif not option.kind.quoted and not is_one_value(text):
            raise typer.BadParameter("isn't one JSON value", param_hint=f"--{option.name}")
        texts[option.name] = _utf8(text)
    return texts


_STRUCTURE = re.compile(r'["\\\[\]{}:,]')
"""The characters the shape check acts on; it skips every other character."""


def is_one_value(text: str) -> bool:
    """Whether the raw JSON ``text`` has the shape of one value: its strings end, its brackets close in step and
    never past its own start, and no comma or colon stands outside a bracket or string. It is no parse: a word
    that isn't JSON passes, for the chain's strict parse to refuse. It stops ``text`` from closing the arguments
    object or adding a member to it."""
    depth = 0
    for char in outside_strings(text, _STRUCTURE):
        if char == UNTERMINATED:
            return False
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth < 0:
                return False
        elif char in ",:" and depth == 0:
            return False
    return depth == 0


def _is_utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _utf8(text: str) -> bytes:
    """The UTF-8 bytes of ``text``. Text that has none, a surrogate that stands for an undecodable byte of argv,
    gives the bytes it was decoded from (or, for any other surrogate, its bytes as written), so the chain's
    UTF-8 check refuses them with its finding."""
    for errors in ("strict", "surrogateescape"):
        try:
            return text.encode("utf-8", errors)
        except UnicodeEncodeError:
            continue
    return text.encode("utf-8", "surrogatepass")


def repeated(options: Sequence[Option], given: Mapping[str, Sequence[str] | None]) -> list[str]:
    """The names of the options the command line gave more than once."""
    return [option.name for option in options if len(given.get(option.name) or ()) > 1]


def arguments_document(texts: Mapping[str, bytes]) -> bytes:
    """The arguments object of ``texts``, each value written as it is."""
    return b"{" + b",".join(json.dumps(name).encode() + b":" + text for name, text in texts.items()) + b"}"


def _parameter(name: str, annotation: Any) -> inspect.Parameter:
    return inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=annotation)


def _option_parameters(options: Sequence[Option]) -> dict[str, inspect.Parameter]:
    """The signature parameter of each option, by a Python name that stands for the property."""
    parameters = {}
    for index, option in enumerate(options):
        info = typer.Option(f"--{option.name}", metavar=option.kind.metavar, help=option.help)
        parameters[f"option_{index}"] = _parameter(f"option_{index}", Annotated[list[str] | None, info])
    return parameters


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


def _arguments(sources: Sequence[str] | None, texts: Mapping[str, bytes], limit: int) -> bytes:
    """The arguments the command line gives, as JSON bytes: the document of ``--input``, or the options' own."""
    if not sources:
        return arguments_document(texts)
    if len(sources) > 1:
        raise typer.BadParameter("give it once", param_hint=INPUT_OPTION)
    if texts:
        raise typer.BadParameter(f"{INPUT_OPTION} gives the whole arguments, so no other argument may follow")
    return _read_input(sources[0], limit)


def _callback(words: Words, tool: ReadTool) -> Callable[..., None]:
    """The command function of ``tool``, whose signature holds one option for each property of its input schema."""
    options = options_of(tool.schema)
    names = list(_option_parameters(options))
    # a v8 command prints its result without --json; the FR-049 ones print their findings alone, as before
    show = show_payload if words in V8_READ_ONLY_COMMANDS else None

    def run(**given: Any) -> None:
        edge = given["ctx"].find_object(Edge)
        if edge is None:
            raise typer.Exit(2)
        if words in V8_READ_ONLY_COMMANDS:
            # a v8 command works on a project, as `benchhand mcp` binds one (FR-011)
            edge.require_project(given["project"], tool=tool.name, as_json=given["json_output"])
        edge.check_project_given(given["project"])
        values = {option.name: given[key] for option, key in zip(options, names, strict=True)}
        for name in repeated(options, values):
            raise typer.BadParameter("give it once", param_hint=f"--{name}")
        texts = argument_texts(options, values)
        raw = _arguments(given["input_file"], texts, edge.limits.values["chain.max_arguments_bytes"].value)
        envelope = edge.call(tool.name, raw)
        raise typer.Exit(
            print_envelope(
                envelope, command=" ".join(words), as_json=given["json_output"], home=edge.home, show=show
            )
        )

    own = {
        "ctx": inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=typer.Context),
        "input_file": _parameter(
            "input_file",
            Annotated[
                list[str] | None,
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

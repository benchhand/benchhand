# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The constants of the scope file and its typed results: the CEL type of a schema node, the message that types an
object node, and a scope's variables, with the refusal that reports a scope file it can't read."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from benchhand_contracts.finding import Finding

from .sources import CONTRACTS_DIR

SCOPE_FILE_NAME = "cel/scopes.yaml"


"""The scope file's path below ``contracts/``."""


SCOPE_FILE = f"{CONTRACTS_DIR}/{SCOPE_FILE_NAME}"


SCOPE_SCHEMA_PATH = "cel/scope.schema.json"
"""The scope file's contract, by its path below the schemas. Its ``$id`` is the compiled tree's (``_Schemas``)."""


PROFILE_SCHEMA_PATH = "cel/profile.schema.json"
"""``Cel.Profile``, by its path below the schemas."""


PROTO_ROOT = "benchhand.contracts"


# A fixed bound, not a setting.
MAX_WALK_DEPTH = 64


"""How many schema nodes deep the walk follows one chain of fields, ``$ref``s and combinators, and how deep it
looks into nested combinators for a shape, before it refuses with ``cel.limit.exceeded``. A message is walked
once, so a recursive contract stays well inside it."""


FILE_INVALID = "cel.scope.file_invalid"


NOT_STRUCTURAL = "cel.scope.not_structural"


LIMIT_EXCEEDED = "cel.limit.exceeded"


UNKNOWN_TYPE = "cel.profile.unknown_type"


_FILE_ACTION = (
    f"Correct {SCOPE_FILE} against Cel.Scope.RuleScopeFile (docs/contract/cel.md), then run `task contracts`."
)


_WALK_ACTION = (
    "List the field in the scope's omit entries, or make the contract structural (ADR-0020, "
    "Structural scopes), then run `task contracts`."
)


_TYPE_ACTION = (
    f"Point the variable at a scalar or a sealed object in {SCOPE_FILE}, then run `task contracts`; "
    "a manifest declares only a CEL primitive or a message."
)


_MANIFEST_ACTION = "Regenerate the manifest with `task contracts`; only the generator writes it."


_SCALARS = {"string": "string", "integer": "int", "number": "double", "boolean": "bool"}


_SHAPE_KEYWORDS = frozenset(
    {"type", "properties", "patternProperties", "additionalProperties", "items", "prefixItems", "$ref"}
    | {"enum", "const"}
)


_UNIONS = ("oneOf", "anyOf")


_UNION_NAMES = {"oneOf": "a oneOf", "anyOf": "an anyOf"}


_STRING: Mapping[str, str] = {"type": "string"}


"""The part a union of string branches stands for (``_union_part``). Read only."""


_STRING_KEYWORDS = frozenset({"type", "format", "pattern", "minLength", "maxLength", "not"})


"""The keywords a branch of a union of strings may hold (ADR-0020, amended 2026-12-01), besides annotations."""


_ANNOTATION_KEYWORDS = frozenset({"description", "title", "$comment", "examples"})


"""Keywords that constrain nothing. An ``x-`` extension keyword is an annotation too."""


_REF_KEYWORD = frozenset({"$ref"})


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# The positions of a JSON Schema 2020-12 document that hold a schema, by how a pointer steps into them.
_SCHEMA_KEYWORDS = frozenset(
    {"items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames"}
    | {"unevaluatedItems", "unevaluatedProperties"}
)


_SCHEMA_MAP_KEYWORDS = frozenset({"properties", "$defs", "patternProperties", "dependentSchemas"})


_SCHEMA_LIST_KEYWORDS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})


_ARRAY_INDEX = re.compile("0|[1-9][0-9]*")


"""An RFC 6901 array index: ASCII digits, without a leading zero. Used with ``fullmatch``."""


@dataclass(frozen=True)
class Location:
    """A node of a published schema: its path below ``schemas/`` and a JSON pointer into it."""

    rel_path: str
    pointer: str

    def child(self, *tokens: str) -> Location:
        return Location(self.rel_path, self.pointer + "".join(f"/{_escape(token)}" for token in tokens))

    def __str__(self) -> str:
        return f"{self.rel_path}#{self.pointer}"


@dataclass(frozen=True)
class CelType:
    """The CEL type of a schema node. ``name`` is the scalar's CEL name or the message's full name;
    ``element`` is a list's item or a map's value type."""

    kind: Literal["scalar", "message", "list", "map"]
    name: str = ""
    element: CelType | None = None
    nullable: bool = False

    @property
    def cel_name(self) -> str:
        """The type as CEL writes it, such as ``int``, ``wrapper(string)`` or ``map(string, list(int))``."""
        if self.kind == "list" and self.element is not None:
            return f"list({self.element.cel_name})"
        if self.kind == "map" and self.element is not None:
            return f"map(string, {self.element.cel_name})"
        return f"wrapper({self.name})" if self.nullable else self.name


@dataclass(frozen=True)
class MessageField:
    name: str
    type: CelType
    required: bool


@dataclass(frozen=True)
class MessageType:
    """The message that types one sealed object node, without the fields its scope omits."""

    full_name: str
    source: Location
    fields: tuple[MessageField, ...]


@dataclass(frozen=True)
class TypedVariable:
    name: str
    type: CelType


@dataclass(frozen=True)
class TypedScope:
    """One structural scope: its variables' types and every message they reach, ordered by full name."""

    name: str
    variables: tuple[TypedVariable, ...]
    messages: tuple[MessageType, ...]

    def message_names(self) -> frozenset[str]:
        return frozenset(message.full_name for message in self.messages)


class ScopeFileRefused(Exception):
    """The scope file, or a scope it declares, is refused. ``findings`` holds every reason."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        self.findings = tuple(findings)
        lines = [f"{f.code} {f.path}#{f.pointer or ''}: {f.message}" for f in self.findings]
        super().__init__(f"{SCOPE_FILE} is refused:\n" + "\n".join(f"  {line}" for line in lines))


@dataclass(frozen=True)
class ScopeFile:
    """The scope file as one validated read: its ``profile`` (the extensions, options, checkers of record and
    container every scope's manifest shares), its typed scopes, in the file's order, and each scope's
    ``Cel.Scope.ScopeDeclaration`` as the file holds it, in the same order."""

    profile: dict[str, Any]
    scopes: tuple[TypedScope, ...]
    declarations: tuple[dict[str, Any], ...]


def _tokens(pointer: str) -> list[str]:
    return [_unescape(token) for token in pointer.split("/")[1:]]


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The published schemas a scope file points into, looked up by ``$id`` and path, and what ``Cel.Profile`` says
about names."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import unquote

from .cel_scopes_model import (
    _ARRAY_INDEX,
    _SCHEMA_KEYWORDS,
    _SCHEMA_LIST_KEYWORDS,
    _SCHEMA_MAP_KEYWORDS,
    PROFILE_SCHEMA_PATH,
    SCOPE_SCHEMA_PATH,
    Location,
    _tokens,
)
from .examples import contract_registry
from .sources import Contract

_MISSING = object()


class _Schemas:
    """The published schemas by ``$id`` and by path, and node lookup with relative ``$ref``s."""

    def __init__(self, contracts: Sequence[Contract]) -> None:
        self.by_id = {contract.schema_id: contract for contract in contracts}
        self.by_path = {contract.rel_path: contract for contract in contracts}
        self.registry = contract_registry(list(contracts))

    @property
    def scope_schema_id(self) -> str:
        """The ``$id`` of the scope file's contract in the tree compiled."""
        return self.by_path[SCOPE_SCHEMA_PATH].schema_id

    @property
    def profile_schema_id(self) -> str:
        """The ``$id`` of ``Cel.Profile`` in the tree compiled."""
        return self.by_path[PROFILE_SCHEMA_PATH].schema_id

    def node(self, location: Location) -> Any:
        """The schema at ``location``, or ``_MISSING`` when the pointer leaves the schema positions of the
        document, such as into ``examples``, or names nothing."""
        contract = self.by_path.get(location.rel_path)
        if contract is None:
            return _MISSING
        current: Any = contract.schema
        tokens = _tokens(location.pointer)
        position = 0
        while position < len(tokens) and current is not _MISSING:
            current, position = _schema_child(current, tokens, position)
        return current if isinstance(current, dict | bool) else _MISSING

    def resolve(self, ref: str, base: Location) -> Location:
        target, _, fragment = ref.partition("#")
        rel_path = (
            posixpath.normpath(posixpath.join(posixpath.dirname(base.rel_path), target)) if target else ""
        )
        return Location(rel_path or base.rel_path, unquote(fragment))

    def schema(self, schema_id: str) -> dict[str, Any]:
        return self.by_id[schema_id].schema


def _schema_child(node: Any, tokens: list[str], position: int) -> tuple[Any, int]:
    """The schema that ``tokens[position:]`` steps into from the schema ``node``, and the position after the
    tokens it used: one for a keyword that holds a schema, two for a keyword that holds a map or a list of them.
    Anything else is ``_MISSING``."""
    if not isinstance(node, dict):
        return _MISSING, position
    keyword = tokens[position]
    value = node.get(keyword, _MISSING)
    if keyword in _SCHEMA_KEYWORDS:
        return value, position + 1
    if position + 1 == len(tokens):
        return _MISSING, position
    key = tokens[position + 1]
    if keyword in _SCHEMA_MAP_KEYWORDS and isinstance(value, dict):
        return value.get(key, _MISSING), position + 2
    if keyword in _SCHEMA_LIST_KEYWORDS and isinstance(value, list) and _ARRAY_INDEX.fullmatch(key):
        if len(key) > len(str(len(value))):  # past the end, and int() of a long token can raise
            return _MISSING, position + 2
        index = int(key)
        return (value[index] if index < len(value) else _MISSING), position + 2
    return _MISSING, position


class _ProfileTerms:
    """What ``Cel.Profile`` says about names: the CEL primitive types, the variable-name and message-name
    patterns, and CEL's reserved words (the ``not`` of ``VariableName``)."""

    def __init__(self, schemas: _Schemas) -> None:
        defs = schemas.schema(schemas.profile_schema_id)["$defs"]
        self.primitive_types = frozenset(defs["PrimitiveType"]["enum"])
        self.reserved_words = frozenset(
            word for clause in defs["VariableName"]["not"]["anyOf"] for word in clause.get("enum", [])
        )
        self._variable = re.compile(defs["VariableName"]["pattern"])
        self._message = re.compile(defs["MessageTypeName"]["pattern"])

    def is_variable_name(self, value: Any) -> bool:
        return (
            isinstance(value, str) and bool(self._variable.match(value)) and value not in self.reserved_words
        )

    def is_message_name(self, value: Any) -> bool:
        return isinstance(value, str) and bool(self._message.match(value))

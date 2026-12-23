# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each value of a YAML file is (spec 001, research R5).

The loader composes the file into PyYAML nodes and maps the JSON pointer of every value to its start mark, so
each issue it reports carries a line, a column and a caret. An alias is its own occurrence, marked where the alias
is written. Inside a scalar, an offset into its value maps line by line: each source line's text that the value
holds is a run of the value at its own place in the file, so a caret lands on the folded text of a block scalar
(`>-`, `|`) or a plain scalar over several lines where the expression has it.

A file whose text gives a mapping key twice still composes. Its data then leaves out every value of each repeated
key, which is ambiguous, so the loader checks every other part of the file and nothing reads a value it can't tell.

Known limit: a scalar maps only when its source text spells its value exactly, as a plain or block scalar does. A
quoted scalar with an escape, such as a backslash escape or a doubled single quote, doesn't map: its issue is located
at the scalar's start, with no excerpt, and never on a shifted or cut column. The flow file is the user's own, under
spec 003's single-user threat model (003 FR-063), so a lost column inside one costs precision, not safety.
"""

from __future__ import annotations

import bisect
import copy
from collections.abc import Set
from dataclasses import dataclass
from typing import Any

import yaml

from benchhand_core.flow.literals import MASK
from benchhand_core.record.finding import pointer as json_pointer
from benchhand_core.record.formats import FormatError, compose_yaml

_Parts = tuple[str | int, ...]


@dataclass(frozen=True)
class Location:
    """A position in a file: its 1-based line and column."""

    line: int
    column: int


@dataclass(frozen=True)
class DuplicateKey:
    """A mapping key given a second time: the parts of the pointer the key has, and where the repeat is."""

    parts: tuple[str | int, ...]
    location: Location

    @property
    def pointer(self) -> str:
        """The exact JSON pointer, which names the key as the file writes it, a lone surrogate too, so no other
        key shares it: for the loader's own use only. A finding shows `json_pointer(*parts)`, which stops at the
        object that holds a key it can't write."""
        return "".join(f"/{str(part).replace('~', '~0').replace('/', '~1')}" for part in self.parts)


@dataclass(frozen=True)
class _Run:
    offset: int
    """Where this run of source text starts in the scalar's value."""
    location: Location
    size: int


def _unique_keys(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict[str, Any]:
    loader.flatten_mapping(node)
    keys = [loader.construct_object(key_node, deep=True) for key_node, _ in node.value]
    for key, (key_node, _) in zip(keys, node.value, strict=True):
        if not isinstance(key, str):
            raise FormatError(f"line {key_node.start_mark.line + 1}: a mapping key is not text")
    return {
        key: loader.construct_object(value_node, deep=True)
        for key, (_, value_node) in zip(keys, node.value, strict=True)
        if keys.count(key) == 1
    }


class _UniqueKeys(yaml.SafeLoader):
    """Builds the data of composed nodes, leaving out every value of a mapping key given more than once."""


_UniqueKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_keys)


def compose(text: str) -> yaml.Node | None:
    """The YAML node tree of `text` under the record loader's bounds (record/formats.py), or None for an empty
    document, each alias a node of its own marked where the alias is written. Raises `FormatError` for text that
    can't be composed into nodes, and `TooLarge` for text past a bound."""
    return compose_yaml(text, alias_occurrences=True).root


def unique_keys_data(root: yaml.Node | None) -> Any:
    """The data of the node tree `root`, without any value of a key given twice in one mapping. Raises
    `FormatError` for a key that is not text, and `yaml.YAMLError` for a node no safe constructor builds."""
    if root is None:
        return None
    loader = _UniqueKeys("")
    try:
        return loader.construct_document(root)
    finally:
        loader.dispose()


def _key(node: yaml.Node) -> tuple[str, str] | None:
    return (node.tag, node.value) if isinstance(node, yaml.ScalarNode) else None


def _start(node: yaml.Node) -> Location:
    return Location(node.start_mark.line + 1, node.start_mark.column + 1)


def _skip_space(value: str, offset: int) -> int:
    """``offset`` moved past the whitespace of ``value`` that starts there."""
    while offset < len(value) and value[offset].isspace():
        offset += 1
    return offset


def _common_prefix(one: str, other: str) -> int:
    size = 0
    while size < min(len(one), len(other)) and one[size] == other[size]:
        size += 1
    return size


def _set(data: Any, parts: _Parts, value: Any) -> None:
    # Set the value at `parts`, when every container above it is there.
    for part in parts[:-1]:
        if isinstance(data, dict) and part in data:
            data = data[part]
        elif isinstance(data, list) and isinstance(part, int) and 0 <= part < len(data):
            data = data[part]
        else:
            return
    if isinstance(data, dict):
        data[parts[-1]] = value


class YamlLocator:
    """The JSON pointer of every value of one YAML document, mapped to its node."""

    def __init__(self, text: str, root: yaml.Node | None) -> None:
        self._lines = text.splitlines()
        self._nodes: dict[str, yaml.Node] = {}
        self._duplicates: list[DuplicateKey] = []
        self._repeated: dict[_Parts, list[yaml.Node]] = {}
        if root is not None:
            self._walk(root)

    @property
    def duplicates(self) -> tuple[DuplicateKey, ...]:
        """Every mapping key given more than once, each repeat in file order."""
        return tuple(sorted(self._duplicates, key=lambda found: (found.location.line, found.location.column)))

    def readings(self, data: Any) -> list[Any]:
        """The ways the file can be read: `data`, which leaves out each repeated key's values, with every repeated
        key set to its first value, then its second, and so on, a key with fewer values keeping its last."""
        count = max((len(values) for values in self._repeated.values()), default=0)
        readings = []
        for index in range(count):
            reading = copy.deepcopy(data)
            for parts, values in self._repeated.items():
                _set(reading, parts, unique_keys_data(values[min(index, len(values) - 1)]))
            readings.append(reading)
        return readings

    def _walk(self, root: yaml.Node) -> None:
        # Iterative, and each node once: the values inside an aliased collection are written only at its anchor,
        # so a pointer into the alias falls back to the alias itself.
        walked: set[int] = set()
        pending: list[tuple[_Parts, yaml.Node]] = [((), root)]
        while pending:
            parts, node = pending.pop()
            if id(node) in walked:
                continue
            walked.add(id(node))
            self._nodes[json_pointer(*parts)] = node
            if isinstance(node, yaml.MappingNode):
                pending.extend(self._mapping_children(parts, node))
            elif isinstance(node, yaml.SequenceNode):
                pending.extend(((*parts, index), item) for index, item in enumerate(node.value))

    def _mapping_children(self, parts: _Parts, node: yaml.MappingNode) -> list[tuple[_Parts, yaml.Node]]:
        children: list[tuple[_Parts, yaml.Node]] = []
        seen: dict[tuple[str, str], yaml.Node] = {}
        for key_node, value_node in node.value:
            key = _key(key_node)
            if key is None:
                continue
            child = (*parts, key[1])
            if key in seen:
                self._duplicates.append(DuplicateKey(child, _start(key_node)))
                self._repeated.setdefault(child, [seen[key]]).append(value_node)
                continue
            seen[key] = value_node
            children.append((child, value_node))
        return children

    def _node(self, at: str) -> yaml.Node | None:
        # The value at the pointer, else the nearest ancestor that the file has.
        while at not in self._nodes and at:
            at = at.rsplit("/", 1)[0]
        return self._nodes.get(at)

    def at(self, at: str) -> Location:
        """Where the value at JSON pointer `at` starts, or its nearest ancestor's start when the file lacks it."""
        node = self._node(at)
        return Location(1, 1) if node is None else _start(node)

    def at_offset(self, at: str, offset: int) -> Location:
        """Where the character at `offset` in the scalar value at `at` is in the file."""
        node = self._node(at)
        runs = self._runs(node) if isinstance(node, yaml.ScalarNode) else []
        if not runs:
            return self.at(at)
        run = runs[max(bisect.bisect_right([run.offset for run in runs], offset) - 1, 0)]
        return Location(run.location.line, run.location.column + max(offset - run.offset, 0))

    def excerpt(self, at: str, line: int, masked: Set[int]) -> str | None:
        """Source line `line` as far as it is the scalar value at `at`: every other character is a space, and each
        character at an offset of the value in `masked` is elided. None when the line holds none of the value."""
        node = self._node(at)
        source = self._lines[line - 1] if 0 < line <= len(self._lines) else ""
        runs = (
            [run for run in self._runs(node) if run.location.line == line]
            if isinstance(node, yaml.ScalarNode)
            else []
        )
        if not runs:
            return None
        shown = [" "] * len(source)
        for run in runs:
            for step in range(run.size):
                column = run.location.column - 1 + step
                shown[column] = MASK if run.offset + step in masked else source[column]
        return "".join(shown).rstrip()

    def _runs(self, node: yaml.ScalarNode) -> list[_Run]:
        start, value = node.start_mark, node.value
        block = node.style in ("|", ">")
        quote = 1 if node.style in ('"', "'") else 0
        runs: list[_Run] = []
        offset = 0
        for number in range(
            start.line + 1 if block else start.line, min(node.end_mark.line, len(self._lines) - 1) + 1
        ):
            line = self._lines[number]
            first = number == start.line
            begin = start.column + quote if first else len(line) - len(line.lstrip())
            if not first or block:
                # A line break folds into whitespace, and a continuation line's indentation isn't in the value.
                offset = _skip_space(value, offset)
            size = _common_prefix(line[begin:], value[offset:])
            if size:
                runs.append(_Run(offset, Location(number + 1, begin + 1), size))
                offset += size
        offset = _skip_space(value, offset)
        # Fail closed: a value its source doesn't spell out in full, as an escaped quoted scalar's, maps nowhere.
        return runs if offset == len(value) else []

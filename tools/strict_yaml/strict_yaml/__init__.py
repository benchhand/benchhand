# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Strict, bounded YAML for the dev tooling that still reads YAML: `cel_crosscheck` (the frozen old flow and the slot
file) and `limit_measure` (a prototype record copy's YAML depth and aliases), and test fixtures. It moved here
from `benchhand_core.record.formats` when the shipped packages dropped YAML and PyYAML (M5.7g, bead bhn-b201o), and
PyYAML comes from the workspace's `yaml-tools` dependency group, never from a shipped package's dependencies.

The loader keeps dates as text, refuses a key given twice or a key that isn't text, and refuses a document past its
byte, depth or alias bound before any value is built."""

from __future__ import annotations

import copy
from typing import Any

import yaml
from benchhand_core.record.formats import MAX_TEXT_BYTES

MAX_YAML_DEPTH = 64
"""The most levels of nested mappings and sequences in one YAML document."""
MAX_YAML_ALIASES = 1000
"""The most alias uses in one YAML document, as its aliases expand it."""


class FormatError(ValueError):
    """Text that isn't valid strict YAML. `line` (1-based) and `column` (1-based) say where, when the reader knows;
    the message never quotes the text at that place."""

    def __init__(self, message: str, *, line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.line = line
        self.column = column


class TooLarge(FormatError):
    """Text past a fixed bound: `bound` is `max_bytes`, `max_depth` or `max_aliases`. The message is fixed and
    quotes nothing from the text."""

    def __init__(self, bound: str) -> None:
        super().__init__(f"is past its {bound} bound")
        self.bound = bound


class _StrictLoader(yaml.SafeLoader):
    """Safe YAML that keeps dates as text (the contracts state dates as strings) and refuses a key given twice
    or a key that is not a string. `line_offset` is the number of lines the text follows in its file, added to each
    reported line."""

    line_offset = 0


_StrictLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _key_problem(node: yaml.Node, reason: str, line_offset: int) -> FormatError:
    """A fixed reason at the key's line and column: the key and the text around it are never quoted, since
    a finding must not quote a rejected value (spec 005 FR-082)."""
    mark = node.start_mark
    line = mark.line + 1 + line_offset
    return FormatError(
        f"line {line}: {reason}, at column {mark.column + 1}",
        line=line,
        column=mark.column + 1,
    )


def _construct_mapping(loader: _StrictLoader, node: yaml.MappingNode) -> dict[str, Any]:
    loader.flatten_mapping(node)
    mapping: dict[str, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str):
            raise _key_problem(key_node, "a mapping key is not text", loader.line_offset)
        if key in mapping:
            raise _key_problem(key_node, "a mapping key is given twice", loader.line_offset)
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


class _Shape:
    """What the composed part of one collection holds so far: the height of its deepest child and its alias
    uses, each as the aliases expand it."""

    def __init__(self) -> None:
        self.height = 0
        self.aliases = 0


class _BoundedLoader(_StrictLoader):
    """The strict loader, refusing a document past its depth or alias bound while the document is composed, so
    nothing past the bound is parsed and no value is built. The depth and the aliases count the document as its
    aliases expand it: an alias counts once plus the aliases of the node it names, and adds that node's depth
    where it stands. So an alias bomb is past `MAX_YAML_ALIASES` long before it expands, and an alias inside
    the node it names, the document's root included, is past any depth."""

    def __init__(self, text: str, alias_occurrences: bool = False) -> None:
        super().__init__(text)
        self.alias_occurrences = alias_occurrences
        self.alias_uses = 0
        self.anchor_starts: list[int] = []  # where each anchor (&name) starts, as the document composes
        self.open: list[_Shape] = []  # each collection being composed, outermost first
        self.composed: dict[int, tuple[int, int]] = {}  # id of each composed collection: its height, aliases

    def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            alias = self.peek_event()
            self._count_alias(alias.anchor)
            node = super().compose_node(parent, index)
            if not self.alias_occurrences or node is None:
                return node
            occurrence = copy.copy(node)  # an editor that maps values to marks needs the alias's own place
            occurrence.start_mark, occurrence.end_mark = alias.start_mark, alias.end_mark
            return occurrence
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:
            self.anchor_starts.append(event.start_mark.index)
        if not self.check_event(yaml.SequenceStartEvent, yaml.MappingStartEvent):
            return super().compose_node(parent, index)
        if len(self.open) >= MAX_YAML_DEPTH:
            raise TooLarge("max_depth")
        shape = _Shape()
        self.open.append(shape)
        node = super().compose_node(parent, index)
        self.open.pop()
        self.composed[id(node)] = (shape.height + 1, shape.aliases)
        self._attach(shape.height + 1, shape.aliases)
        return node

    def _count_alias(self, anchor: str | None) -> None:
        """Count one alias as its node expands it. An alias to a collection still being composed holds itself."""
        target = self.anchors.get(anchor) if anchor is not None else None
        if target is None:
            return  # the composer refuses an undefined alias
        height, aliases = (
            (0, 0) if isinstance(target, yaml.ScalarNode) else self.composed.get(id(target), (-1, 0))
        )
        if height < 0 or len(self.open) + height > MAX_YAML_DEPTH:
            raise TooLarge("max_depth")
        self.alias_uses += 1 + aliases
        if self.alias_uses > MAX_YAML_ALIASES:
            raise TooLarge("max_aliases")
        self._attach(height, 1 + aliases)

    def _attach(self, height: int, aliases: int) -> None:
        """Add a composed child to the collection that holds it."""
        if self.open:
            holder = self.open[-1]
            holder.height = max(holder.height, height)
            holder.aliases += aliases


def line_column(text: str, offset: int) -> tuple[int, int]:
    """The 1-based line and column of character `offset` in `text`, counting line breaks as the YAML reader does."""
    line, start = 1, 0
    for index, char in enumerate(text[:offset]):
        if char in "\n\x85\u2028\u2029" or (char == "\r" and text[index + 1 : index + 2] != "\n"):
            line, start = line + 1, index + 1
    return line, offset - start + 1


def _not_yaml(error: BaseException, text: str, line_offset: int = 0) -> FormatError:
    """A fixed reason with the parser's line and column; the parser's own text quotes the file's line. A reader
    error has a character offset in place of a mark."""
    if isinstance(error, yaml.MarkedYAMLError) and error.problem_mark is not None:
        line, column = error.problem_mark.line + 1, error.problem_mark.column + 1
    elif isinstance(error, yaml.reader.ReaderError) and isinstance(error.position, int):
        line, column = line_column(text, error.position)
    else:
        return FormatError("is not valid YAML")
    line += line_offset
    return FormatError(f"line {line}: is not valid YAML, at column {column}", line=line, column=column)


def bounded_loader(text: str, alias_occurrences: bool = False, line_offset: int = 0) -> _BoundedLoader:
    """The loader of `text`, after its byte bound: TooLarge("max_bytes") before the parse."""
    if len(text.encode("utf-8", "surrogatepass")) > MAX_TEXT_BYTES:
        raise TooLarge("max_bytes")
    try:
        # The loader reads the stream as it is built, so a forbidden character fails here already.
        loader = _BoundedLoader(text, alias_occurrences)
    except yaml.YAMLError as error:
        raise _not_yaml(error, text, line_offset) from error
    loader.line_offset = line_offset
    return loader


def parse_yaml(text: str, *, line_offset: int = 0) -> Any:
    """The one document of `text`, the one bounded loader of every YAML parse of the dev tooling. TooLarge for a
    text past the fixed bounds: its bytes before the parse, its depth and aliases while it is composed, before
    any value is built. `line_offset` is the number of lines `text` follows in its file; it is added to the
    reported lines and leaves the text as it is."""
    loader = bounded_loader(text, line_offset=line_offset)
    try:
        return loader.get_single_data()
    except FormatError:
        raise
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as error:
        raise _not_yaml(error, text, line_offset) from error
    finally:
        loader.dispose()

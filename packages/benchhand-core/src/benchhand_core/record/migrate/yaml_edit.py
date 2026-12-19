# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Targeted edits of YAML text: rename a key, replace a scalar value, insert or remove mapping entries, add a key
after another, remove block-sequence items, append block-sequence entries, and bring a mapping to a new value
entry by entry (`merge_entry`).

Each edit is a splice at the character positions PyYAML's composer reports for the nodes it touches, so every
other byte of the file (comments, key order, quoting, flow or block style, indentation, line endings) stays as
written. A round-trip dump through a YAML library would re-flow the flow mappings the prototype writes.

An edit that would change an anchored node, a node reached through an alias, or a mapping with a merge key
raises LayoutError instead: the text of a shared node is not the place of one value. So does an edit of a
node the editor cannot locate by its delimiter tokens: a tagged or anchored key or value, a flow mapping whose
marks are not its braces, and a key that a mapping holds only through a merge key. So does any edit of a text
with a line break written as a bare carriage return (\\r): YAML ends a line and a comment there, but the
splices find lines by \\n, so a splice could run on into the next entry.
"""

from __future__ import annotations

import bisect
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from benchhand_core.record.finding import pointer as json_pointer
from benchhand_core.record.formats import compose_yaml

ANY = "*"  # a path step that matches every item of a sequence or every value of a mapping
MERGE_KEY = "<<"
Steps = tuple[str | int, ...]


class LayoutError(ValueError):
    """A YAML layout that a targeted edit cannot change safely; the file needs a hand edit."""

    def __init__(self, steps: Steps, message: str, fix: str) -> None:
        super().__init__(message)
        self.pointer = json_pointer(*steps)
        self.message = message
        self.fix = fix


class BlockScalarError(LayoutError):
    """An edit that would change, replace or remove a YAML block scalar (`|` or `>`): its header holds the comment
    and the line break the next entry needs, so it is never spliced."""


BLOCK_SCALAR_STYLES = ("|", ">")


SHARED_FIX = "Write the shared node out in full in place of its anchor (&) and its aliases (*), then migrate."
PLAIN_FIX = "Remove the YAML tag (!!) or anchor (&) from it, writing the value in full, then migrate again."
BLOCK_FIX = "Write the mapping in block style, one entry per line, then migrate again."
EXPLICIT_FIX = "Write the entry as `key: value` on one line, without the ? explicit-key marker, then migrate."
BLOCK_SCALAR_FIX = (
    "Write the value on the line of its key, quoted, in place of the | or > block, then try again."
)
BLOCK_SEQUENCE_FIX = "Write the sequence in block style, one `- item` per line, then migrate again."
STR_TAG = "tag:yaml.org,2002:str"
PLAIN_TEXT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")  # a plain scalar safe in flow and block context
BARE_CR_FIX = "Write the file's line breaks as \\n or \\r\\n, then migrate again."
BARE_CR = re.compile(r"\r(?!\n)")


@dataclass(frozen=True, order=True)
class Splice:
    """Replace text[start:end] with `text`."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Target:
    """A mapping a rule edits: the steps that reach it, and whether it is shared through an anchor."""

    steps: Steps
    mapping: MappingNode
    shared: bool


def _compose(text: str) -> tuple[Node | None, tuple[int, ...]]:
    """The composed root, and where each anchor (&name) starts. An alias (*name) is not an anchor: removing
    one removes a use, not the shared node. Each alias is a node marked where the alias is written, so a splice
    never takes the anchor's marks."""
    composed = compose_yaml(text, alias_occurrences=True)
    return composed.root, composed.anchor_starts


def _is_key(node: Node, name: str) -> bool:
    return isinstance(node, ScalarNode) and node.value == name


def _holds_block_scalar(node: Node) -> bool:
    """Whether `node` is, or holds anywhere below it, a YAML block scalar."""
    if isinstance(node, ScalarNode):
        return node.style in BLOCK_SCALAR_STYLES
    if isinstance(node, MappingNode):
        return any(_holds_block_scalar(key) or _holds_block_scalar(item) for key, item in node.value)
    return isinstance(node, SequenceNode) and any(_holds_block_scalar(item) for item in node.value)


def _refuse_block_scalar(steps: Steps, key: str, node: Node | None) -> None:
    if node is not None and _holds_block_scalar(node):
        message = f"{key} is, or holds, a YAML block scalar (| or >) that this edit would change"
        raise BlockScalarError((*steps, key), message, BLOCK_SCALAR_FIX)


def entry(mapping: MappingNode, key: str) -> int | None:
    """The index of `key`'s entry in `mapping`, or None."""
    return next((index for index, (node, _) in enumerate(mapping.value) if _is_key(node, key)), None)


def value_of(mapping: MappingNode, key: str) -> Node | None:
    index = entry(mapping, key)
    return None if index is None else mapping.value[index][1]


def _merged(mapping: MappingNode, seen: frozenset[int] = frozenset()) -> set[str]:
    """The keys `mapping` holds only through its merge key (<<), however deeply merged."""
    value = value_of(mapping, MERGE_KEY)
    sources = value.value if isinstance(value, SequenceNode) else [value] if value is not None else []
    keys: set[str] = set()
    for source in sources:
        if isinstance(source, MappingNode) and id(source) not in seen:
            keys |= {str(key.value) for key, _ in source.value if isinstance(key, ScalarNode)}
            keys |= _merged(source, seen | {id(mapping)})
    return keys - {MERGE_KEY}


def _children(node: Node, step: str) -> list[tuple[str | int, Node]]:
    if step == ANY and isinstance(node, SequenceNode):
        return list(enumerate(node.value))
    if not isinstance(node, MappingNode):
        return []
    return [
        (str(key.value), value)
        for key, value in node.value
        if isinstance(key, ScalarNode) and (step == ANY or key.value == step)
    ]


def _line_start(text: str, index: int) -> int:
    return text.rfind("\n", 0, index) + 1


def _after_line(text: str, index: int) -> int:
    """The start of the line after the one `index` is on (past a trailing comment), or the end of the text."""
    if not text[_line_start(text, index) : index].strip():
        return _line_start(text, index)  # `index` is already at the start of a line, past its indentation
    newline = text.find("\n", index)
    return len(text) if newline < 0 else newline + 1


def _alias(text: str, node: Node) -> bool:
    """Whether `node` stands for an alias (*name): only an alias starts with `*`, a plain scalar never does."""
    return text[node.start_mark.index : node.start_mark.index + 1] == "*"


def _content_end(text: str, node: Node) -> int:
    """Where `node`'s own text ends. A block collection's end mark sits at the next token, past the line
    breaks and comments that follow it, so its end is its last child's. An alias ends where it is written,
    whatever the node it names holds."""
    if (
        isinstance(node, MappingNode | SequenceNode)
        and not node.flow_style
        and node.value
        and not _alias(text, node)
    ):
        last = node.value[-1]
        return _content_end(text, last[1] if isinstance(node, MappingNode) else last)
    return node.end_mark.index


def _next_token(text: str, index: int) -> int:
    """The index of the next character after `index` that is neither white space nor part of a comment."""
    while index < len(text):
        char = text[index]
        if char == "#":
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline
        elif char in " \t\r\n":
            index += 1
        else:
            return index
    return index


@dataclass
class Document:
    """A YAML text being edited: its composed nodes, where its anchors are, and the splices made so far."""

    text: str
    root: Node | None
    anchored: tuple[int, ...]  # sorted
    splices: list[Splice] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str) -> Document:
        root, anchored = _compose(text)
        return cls(text, root, anchored)

    def _shared(self, node: Node) -> bool:
        """Whether `node` is an anchored node or an alias to one."""
        return _alias(self.text, node) or self._anchors_in(node.start_mark.index, node.start_mark.index + 1)

    def _anchors_in(self, start: int, end: int) -> bool:
        index = bisect.bisect_left(self.anchored, start)
        return index < len(self.anchored) and self.anchored[index] < end

    def root_target(self) -> Target | None:
        if not isinstance(self.root, MappingNode):
            return None
        return Target((), self.root, self._shared(self.root) or entry(self.root, MERGE_KEY) is not None)

    def mappings_at(self, path: tuple[str, ...]) -> Iterator[Target]:
        """Every mapping at `path` below the root; ANY steps over each sequence item or mapping value."""
        if self.root is not None:
            yield from self._walk(self.root, path, (), self._shared(self.root))

    def _walk(self, node: Node, path: tuple[str, ...], steps: Steps, shared: bool) -> Iterator[Target]:
        if not path:
            if isinstance(node, MappingNode):
                yield Target(steps, node, shared or entry(node, MERGE_KEY) is not None)
            return
        for step, child in _children(node, path[0]):
            yield from self._walk(child, path[1:], (*steps, step), shared or self._shared(child))

    def _refuse_shared(self, target: Target, key: str) -> None:
        if target.shared:
            raise LayoutError(
                (*target.steps, key),
                f"{key} sits in a mapping shared through a YAML anchor, alias or merge key",
                SHARED_FIX,
            )

    def has(self, target: Target, key: str) -> bool:
        """Whether `target` holds `key`, directly or through a merge key."""
        return entry(target.mapping, key) is not None or key in _merged(target.mapping)

    def _locate(self, target: Target, key: str) -> int | None:
        """The index of `key`'s entry, for an edit; LayoutError when the edit cannot be made in place."""
        index = entry(target.mapping, key)
        if index is None and key in _merged(target.mapping):
            message = f"{key} comes into this mapping only through a merge key (<<)"
            raise LayoutError((*target.steps, key), message, SHARED_FIX)
        if index is not None:
            self._refuse_shared(target, key)
            self._check_plain(target, key, target.mapping.value[index][0])
            if _explicit_key(self.text, target.mapping.value[index][0]):
                message = f"{key} is written as an explicit key (? {key})"
                raise LayoutError((*target.steps, key), message, EXPLICIT_FIX)
        return index

    def _check_plain(self, target: Target, key: str, node: Node) -> None:
        """Refuse a scalar whose marks span more than its own text: a tag or an anchor before it."""
        start, end = node.start_mark.index, node.end_mark.index
        quoted = isinstance(node, ScalarNode) and node.style in ("'", '"')
        own = self.text[start:end]
        plain = isinstance(node, ScalarNode) and (
            (quoted and own[:1] == node.style) or (not quoted and own == node.value)
        )
        if not plain or self._shared(node):
            raise LayoutError((*target.steps, key), f"{key} carries a YAML tag or anchor", PLAIN_FIX)

    def _check_braces(self, target: Target) -> None:
        """Refuse a flow mapping whose marks are not its braces, such as one written after a tag."""
        mapping = target.mapping
        if self.text[mapping.start_mark.index] != "{" or self.text[mapping.end_mark.index - 1] != "}":
            message = "a flow mapping with a YAML tag or anchor before its {"
            raise LayoutError(target.steps, message, PLAIN_FIX)

    def result(self) -> str:
        """The text with every splice made; the same splice made twice counts once. A text with a bare carriage
        return line break is refused before any splice is made."""
        if self.splices:
            _refuse_bare_cr(self.text)
        for splice in self.splices:
            if splice.end < splice.start:
                raise LayoutError((), "an edit would delete text before its own start", BLOCK_FIX)
        ordered = sorted(set(self.splices), reverse=True)
        for later, earlier in zip(ordered, ordered[1:], strict=False):
            if earlier.end > later.start:
                raise LayoutError((), "two edits of this file overlap", BLOCK_FIX)
        text = self.text
        for splice in ordered:
            text = text[: splice.start] + splice.text + text[splice.end :]
        return text

    # --- edits ------------------------------------------------------------------------------------------

    def replace_value(self, target: Target, key: str, plain: str) -> None:
        """Write `plain` (a name or a number, which needs no escaping) as `key`'s value, quoted as it was."""
        index = self._locate(target, key)
        value = None if index is None else target.mapping.value[index][1]
        if not isinstance(value, ScalarNode) or value.value == plain:
            return
        self._check_plain(target, key, value)
        self.splices.append(_scalar_splice(value, plain))

    def replace_text(self, target: Target, key: str, text: str) -> None:
        """Write `text` as `key`'s value, a YAML string however it reads: in the quotes the old value had, else
        plain when it reads back as that string, else single-quoted (`on` stays a string, not a boolean)."""
        index = self._locate(target, key)
        value = None if index is None else target.mapping.value[index][1]
        if not isinstance(value, ScalarNode) or (value.value == text and value.tag == STR_TAG):
            return
        self._check_plain(target, key, value)
        written = yaml_string(text, value.style if value.style in ("'", '"') else None)
        self.splices.append(Splice(value.start_mark.index, value.end_mark.index, written))

    def rename_key(self, target: Target, old: str, new: str) -> None:
        index = self._locate(target, old)
        if index is not None:
            key = target.mapping.value[index][0]
            assert isinstance(key, ScalarNode)  # _locate checked it
            self.splices.append(_scalar_splice(key, new))

    def insert_first(self, target: Target, entries: list[tuple[str, str]], newline: str = "\n") -> None:
        """Insert `entries` (key, text value) before the first entry of `target`, a top-level mapping."""
        mapping = target.mapping
        self._refuse_shared(target, entries[0][0])
        if mapping.flow_style:
            self._check_braces(target)
            rendered = ", ".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in entries)
            at = mapping.start_mark.index + 1
            self.splices.append(Splice(at, at, rendered + (", " if mapping.value else "")))
            return
        if mapping.value:
            self._check_plain(target, str(mapping.value[0][0].value), mapping.value[0][0])
        lines = yaml.safe_dump(dict(entries), sort_keys=False, allow_unicode=True, width=1 << 30)
        at = mapping.value[0][0].start_mark.index if mapping.value else mapping.start_mark.index
        self.splices.append(Splice(at, at, lines.replace("\n", newline)))

    def set_entry(
        self, target: Target, key: str, value: Mapping[str, Any] | str | float | bool | None
    ) -> None:
        """Set `key` of the mapping `target` to `value`, a JSON scalar or a mapping of them, written as the text of
        JSON scalars: every string quoted, since a bare on, off, yes or no is a boolean in YAML 1.1. An entry the
        mapping has is replaced whole; a new one goes last. The value is written in flow style when `target` is a
        flow mapping or the replaced value was one, and in block style otherwise. A mapping that is shared through
        an anchor, or an entry that holds one, refuses the edit (`LayoutError`)."""
        index = self._locate(target, key)
        mapping = target.mapping
        if index is not None:
            self._replace_entry(target, index, value)
        elif mapping.flow_style:
            self._check_braces(target)
            self._refuse_shared(target, key)
            self.splices.append(_flow_append(self.text, mapping, key, value))
        else:
            self._refuse_shared(target, key)
            self.splices.append(_block_append(self.text, mapping, key, value))

    def _replace_entry(
        self, target: Target, index: int, value: Mapping[str, Any] | str | float | bool | None
    ) -> None:
        name, old = target.mapping.value[index]
        end = _content_end(self.text, old)
        if self._anchors_in(name.start_mark.index, end):
            raise LayoutError(
                (*target.steps, str(name.value)), f"{name.value} holds a YAML anchor", SHARED_FIX
            )
        key = self.text[name.start_mark.index : name.end_mark.index]
        flowed = target.mapping.flow_style or bool(getattr(old, "flow_style", False))
        if flowed:
            rendered = f"{key}: {_flow_text(value)}"
        else:
            column = name.start_mark.column
            rendered = f"{key}:{_block_text(value, column + 2, _newline(self.text))}"
        self.splices.append(Splice(name.start_mark.index, end, rendered))

    def merge_step(self, target: Target, key: str, value: Any) -> bool:
        """Make the first edit that brings `key` of `target` nearer to `value`, a JSON scalar or a mapping of them;
        whether there was one to make. A mapping that replaces a mapping is edited entry by entry, its new entries
        added last and its stale ones removed after, and a scalar that replaces a scalar is spliced over its own
        text alone, so the text around each value that changes, comments included, stays. Any other value replaces
        the entry whole (`set_entry`). A block scalar (`|` or `>`) that keeps its value stays as written; one that
        would change, be replaced or be removed refuses the edit (`BlockScalarError`). Each edit is made on the text
        the edit before it left (`merge_entry`)."""
        index = self._locate(target, key)
        old = None if index is None else target.mapping.value[index][1]
        if isinstance(old, ScalarNode) and old.style in BLOCK_SCALAR_STYLES and old.value == value:
            return False
        if isinstance(old, MappingNode) and isinstance(value, Mapping):
            if value:
                return self._merge_mapping(self._child(target, key, old), value)
            if not old.value:
                return False  # {} stays {}
        elif (
            isinstance(old, ScalarNode)
            and not isinstance(value, Mapping)
            and old.style not in BLOCK_SCALAR_STYLES
        ):
            return self._splice_scalar(target, key, old, value)
        _refuse_block_scalar(target.steps, key, old)
        self.set_entry(target, key, value)
        return True

    def _child(self, target: Target, key: str, node: MappingNode) -> Target:
        shared = target.shared or self._shared(node) or entry(node, MERGE_KEY) is not None
        return Target((*target.steps, key), node, shared)

    def _merge_mapping(self, target: Target, value: Mapping[str, Any]) -> bool:
        for name, item in value.items():
            if self.merge_step(target, name, item):
                return True
        stale = next(
            (
                (str(key.value), item)
                for key, item in target.mapping.value
                if isinstance(key, ScalarNode) and key.value not in value
            ),
            None,
        )
        if stale is None:
            return False
        _refuse_block_scalar(target.steps, *stale)
        self.remove_entries(target, (stale[0],))
        return True

    def _splice_scalar(self, target: Target, key: str, old: ScalarNode, value: Any) -> bool:
        """Write `value` as JSON text over the scalar `old`, the value of `key`; whether its text changed."""
        rendered = json.dumps(value, ensure_ascii=False)
        start, end = old.start_mark.index, old.end_mark.index
        if self.text[start:end] == rendered:
            return False
        if self._anchors_in(start, end) or self._shared(old):
            raise LayoutError((*target.steps, key), f"{key} holds a YAML anchor", SHARED_FIX)
        self.splices.append(Splice(start, end, rendered))
        return True

    def insert_after(self, target: Target, after: str, key: str, plain: str, newline: str = "\n") -> None:
        """Add the entry `key: plain` (written as given: a number, or text through `yaml_string`) right after
        `after`'s, in a block mapping on its own line at `after`'s indentation, or in a flow mapping after its
        value."""
        index = self._locate(target, after)
        if index is None:
            message = f"{after} is missing, so there is no place to add {key}"
            raise LayoutError((*target.steps, after), message, BLOCK_FIX)
        self._refuse_shared(target, key)
        name, value = target.mapping.value[index]
        self._check_plain(target, after, value)
        end = _content_end(self.text, value)
        if target.mapping.flow_style:
            self._check_braces(target)
            self.splices.append(Splice(end, end, f", {key}: {plain}"))
            return
        entry_text = f"{' ' * name.start_mark.column}{key}: {plain}"
        self.splices.append(_line_splice(self.text, _after_line(self.text, end), entry_text, newline))

    def _refuse_shared_sequence(self, target: Target, key: str, sequence: SequenceNode) -> None:
        """Refuse an edit of a sequence written with an anchor or reached through an alias: every alias of it
        would change too (a `closes: *inside` loses what `parts: &inside` loses)."""
        if self._shared(sequence):
            message = f"{key} is a sequence shared through a YAML anchor (&) or alias (*)"
            raise LayoutError((*target.steps, key), message, SHARED_FIX)

    def remove_items(self, target: Target, key: str, values: frozenset[str]) -> None:
        """Remove the items of `values` (plain scalars) from the block sequence at `key`, each with its own line.
        The caller keeps one item at least: a sequence left empty is removed with `remove_entries`."""
        index = self._locate(target, key)
        sequence = None if index is None else target.mapping.value[index][1]
        if not isinstance(sequence, SequenceNode):
            return
        self._refuse_shared_sequence(target, key, sequence)
        if sequence.flow_style:
            raise LayoutError((*target.steps, key), f"{key} is a flow sequence", BLOCK_SEQUENCE_FIX)
        for item in sequence.value:
            if isinstance(item, ScalarNode) and item.value in values:
                self._check_plain(target, key, item)
                self.splices.append(self._item_line(target, key, item))

    def _item_line(self, target: Target, key: str, item: ScalarNode) -> Splice:
        """The splice that removes `item`'s own line of a block sequence."""
        start = item.start_mark.index
        before = self.text[_line_start(self.text, start) : start].strip()
        if before != "-":
            raise LayoutError((*target.steps, key), f"an item of {key} shares its line", BLOCK_SEQUENCE_FIX)
        return Splice(_line_start(self.text, start), _after_line(self.text, item.end_mark.index), "")

    def append_items(
        self, target: Target, key: str, items: list[dict[str, object]], newline: str = "\n"
    ) -> None:
        """Add `items` (mappings), in order, after the last entry of the block sequence at `key`, dashed at the
        column the sequence's own dashes use. One splice holds them all, so their order stays as given."""
        index = self._locate(target, key)
        sequence = None if index is None else target.mapping.value[index][1]
        if not isinstance(sequence, SequenceNode) or not sequence.value:
            raise LayoutError((*target.steps, key), f"{key} is not a list with an entry", BLOCK_SEQUENCE_FIX)
        self._refuse_shared_sequence(target, key, sequence)
        if sequence.flow_style:
            raise LayoutError((*target.steps, key), f"{key} is a flow sequence", BLOCK_SEQUENCE_FIX)
        dumped = yaml.safe_dump(items, sort_keys=False, allow_unicode=True, width=1 << 30)
        pad = " " * sequence.start_mark.column
        text = "".join(f"{pad}{line}{newline}" for line in dumped.splitlines())
        self.splices.append(
            _line_splice(
                self.text, _after_line(self.text, _content_end(self.text, sequence.value[-1])), text, newline
            )
        )

    def remove_entries(self, target: Target, keys: tuple[str, ...]) -> None:
        """Remove the entries of `keys` from `target`; a mapping left empty becomes {}. An anchor inside a
        removed entry refuses the edit, since an alias elsewhere may name it."""
        removed = {index for key in keys if (index := self._locate(target, key)) is not None}
        if not removed:
            return
        for index in removed:
            key, value = target.mapping.value[index]
            if self._anchors_in(key.start_mark.index, _content_end(self.text, value)):
                name = str(key.value)
                raise LayoutError((*target.steps, name), f"{name} holds a YAML anchor", SHARED_FIX)
        if target.mapping.flow_style:
            self._check_braces(target)
            self.splices.extend(_flow_removal(self.text, target.mapping, removed))
        else:
            self.splices.extend(_block_removal(self.text, target.mapping, removed))


_PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_/]*")
_COMMENT = re.compile(r"(?:^|(?<=[ \t]))#", re.MULTILINE)
MAX_MERGE_EDITS = 1000
MAPPING_FIX = "Write it as a mapping, then try again."


def merge_entry(
    text: str,
    path: tuple[str, ...],
    key: str,
    value: Mapping[str, Any] | str | float | bool | None,
    *,
    create: bool = False,
) -> str:
    """`text` with `key` of the first mapping at `path` brought to `value`, one edit at a time
    (`Document.merge_step`), each made on the text the edit before it left, so no two edits share a place. With
    `create`, a mapping at `path` that is missing is made at the root. A layout no edit can change in place
    raises LayoutError."""
    for _ in range(MAX_MERGE_EDITS):
        document = Document.parse(text)
        target = next(document.mappings_at(path), None)
        if target is None:
            root = document.root_target()
            if not create or root is None or len(path) != 1:
                raise LayoutError(path, f"{'/'.join(path)} is no mapping", MAPPING_FIX)
            document.set_entry(root, path[0], {key: value})
        elif not document.merge_step(target, key, value):
            return text
        text = document.result()
    raise LayoutError((*path, key), f"{key} takes more than {MAX_MERGE_EDITS} edits", BLOCK_FIX)


def comments(text: str) -> list[str]:
    """The comments of the YAML `text`, in order: each `#` that starts a line or follows white space, outside
    every scalar, to the end of its line."""
    spans = sorted(
        (token.start_mark.index, token.end_mark.index)
        for token in yaml.scan(text, Loader=yaml.SafeLoader)
        if isinstance(token, yaml.ScalarToken)
    )
    starts = [start for start, _ in spans]
    found = []
    done = 0  # where the last comment found ends
    for match in _COMMENT.finditer(text):
        at = match.start()
        inside = bisect.bisect_right(starts, at) - 1
        if at < done or (inside >= 0 and spans[inside][1] > at):
            continue
        end = len(text) if (newline := text.find("\n", at)) < 0 else newline
        found.append(text[at:end].rstrip())
        done = end
    return found


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _key_text(key: str) -> str:
    return key if _PLAIN_KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _flow_text(value: Any) -> str:
    """`value` as a YAML flow node: a mapping as `{key: value, ...}`, a scalar as its JSON text."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_key_text(key)}: {_flow_text(item)}" for key, item in value.items()) + "}"
    return json.dumps(value, ensure_ascii=False)


def _block_text(value: Any, indent: int, newline: str) -> str:
    """`value` as the text that follows `key:` in a block mapping whose keys sit at column `indent - 2`: a scalar
    after a space, a mapping on the lines below, each indented to `indent`, with no final line break."""
    if not isinstance(value, Mapping) or not value:
        return " " + ("{}" if isinstance(value, Mapping) else json.dumps(value, ensure_ascii=False))
    lines = [
        f"{' ' * indent}{_key_text(key)}:{_block_text(item, indent + 2, newline)}"
        for key, item in value.items()
    ]
    return newline + newline.join(lines)


def _flow_append(text: str, mapping: MappingNode, key: str, value: Any) -> Splice:
    """The insertion of `key: value` as the last entry of the flow mapping `mapping`."""
    entry_text = f"{_key_text(key)}: {_flow_text(value)}"
    if not mapping.value:
        at = mapping.start_mark.index + 1
        return Splice(at, at, entry_text)
    end = _content_end(text, mapping.value[-1][1])
    after = _next_token(text, end)
    if text[after : after + 1] == ",":  # a trailing comma stays last
        return Splice(after + 1, after + 1, f" {entry_text},")
    return Splice(end, end, f", {entry_text}")


def _block_append(text: str, mapping: MappingNode, key: str, value: Any) -> Splice:
    """The insertion of `key: value` as the last entry of the block mapping `mapping`, on the lines after its last
    entry (past that entry's trailing comment)."""
    newline = _newline(text)
    column = mapping.value[0][0].start_mark.column
    at = _after_line(text, _content_end(text, mapping.value[-1][1]))
    lead = "" if at == 0 or text[at - 1] == "\n" else newline
    entry_text = f"{' ' * column}{_key_text(key)}:{_block_text(value, column + 2, newline)}{newline}"
    return Splice(at, at, lead + entry_text)


def _line_splice(text: str, at: int, lines: str, newline: str) -> Splice:
    """Insert `lines` (each ending in a line break, or a single line without one) as whole lines at `at`, a line
    start or the end of a text with no final line break, which then gets one first."""
    body = lines if lines.endswith(newline) else lines + newline
    if at == len(text) and not text.endswith("\n"):
        return Splice(at, at, newline + body[: -len(newline)])
    return Splice(at, at, body)


def _refuse_bare_cr(text: str) -> None:
    """Refuse a text with a line break written as a bare carriage return: the splices find lines by \\n."""
    found = BARE_CR.search(text)
    if found is not None:
        line = len(re.findall(r"\r\n?|\n", text[: found.start()])) + 1
        message = (
            f"line {line} ends in a bare carriage return (\\r), a line break the edit's splices can't place"
        )
        raise LayoutError((), message, BARE_CR_FIX)


def _scalar_splice(node: ScalarNode, plain: str) -> Splice:
    quote = node.style if node.style in ("'", '"') else ""
    return Splice(node.start_mark.index, node.end_mark.index, f"{quote}{plain}{quote}")


def yaml_string(text: str, style: str | None = None) -> str:
    """`text` written as a YAML string scalar that is safe in block and flow context: in `style` (' or ") when
    given, else plain when it reads back as that string, else single-quoted; double-quoted (JSON escapes) when it
    holds a character a single-quoted scalar can't carry as written."""
    printable = text.isprintable()
    if style == '"' or not printable:
        return json.dumps(text, ensure_ascii=False)
    if style is None and PLAIN_TEXT.match(text) and _reads_as_text(text):
        return text
    return "'" + text.replace("'", "''") + "'"


def _reads_as_text(text: str) -> bool:
    """Whether `text`, written plain, resolves to a string: not `on`, `null`, `1e3` or another typed scalar."""
    try:
        return yaml.safe_load(text) == text
    except yaml.YAMLError:
        return False


def _flow_entry_splice(text: str, entry: tuple[Node, Node]) -> Splice:
    """One removed flow entry that a kept entry follows: from its key to its own comma, and the white space and
    comment on its line after it. A comment line of its own below stays with the entry it precedes. An entry
    alone on its lines takes its lines with it."""
    key, value = entry
    start = key.start_mark.index
    comma = _next_token(text, _content_end(text, value))
    if text[comma : comma + 1] != ",":
        raise LayoutError((), "a flow entry does not end at a comma", BLOCK_FIX)
    end = comma + 1
    while text[end : end + 1] in (" ", "\t"):
        end += 1
    if text[end : end + 1] == "#":
        end = _line_end(text, end)
    if text[end : end + 1] in ("\r", "\n") and not text[_line_start(text, start) : start].strip():
        return Splice(_line_start(text, start), _after_line(text, end), "")
    return Splice(start, end, "")


def _line_end(text: str, index: int) -> int:
    """The index of the line break that ends the line `index` is on, or the end of the text."""
    newline = text.find("\n", index)
    return len(text) if newline < 0 else newline


def _flow_removal(text: str, mapping: MappingNode, removed: set[int]) -> list[Splice]:
    """Each removed entry goes with the separator after it. When the removed entries end the mapping, the
    comma after the last kept entry goes too, but not the comment after that comma."""
    entries = mapping.value
    kept = [index for index in range(len(entries)) if index not in removed]
    if not kept:
        return [Splice(mapping.start_mark.index + 1, mapping.end_mark.index - 1, "")]
    last_kept = kept[-1]
    splices = [_flow_entry_splice(text, entries[index]) for index in sorted(removed) if index < last_kept]
    if last_kept + 1 < len(entries):
        comma = _next_token(text, _content_end(text, entries[last_kept][1]))
        tail = entries[last_kept + 1][0].start_mark.index
        end = _content_end(text, entries[-1][1])
        after = _next_token(text, end)
        if text[after : after + 1] == ",":
            end = after + 1
        if text[comma + 1 : tail].strip():  # a comment after the comma stays with the kept entry
            splices.append(Splice(comma, comma + 1, ""))
            splices.append(Splice(tail, end, ""))
        else:
            splices.append(Splice(comma, end, ""))
    return splices


def _explicit_key(text: str, key: Node) -> bool:
    """Whether `key` is written after a `?` explicit-key marker."""
    before = text[: key.start_mark.index].rstrip(" \t")
    return before.endswith("?")


def _block_removal(text: str, mapping: MappingNode, removed: set[int]) -> list[Splice]:
    entries = mapping.value
    if len(removed) == len(entries):
        return [Splice(entries[0][0].start_mark.index, _content_end(text, entries[-1][1]), "{}")]
    splices = []
    covered: set[int] = set()
    for index in sorted(removed):
        if index in covered:
            continue
        start = entries[index][0].start_mark.index
        prefix = text[_line_start(text, start) : start].strip()
        if not prefix:
            end = _after_line(text, _content_end(text, entries[index][1]))
            splices.append(Splice(_line_start(text, start), end, ""))
            continue
        if not prefix.endswith("-"):
            message = "a removed entry starts its line after something other than a dash"
            raise LayoutError((), message, BLOCK_FIX)
        # The first entry, written after a sequence dash: the next kept key takes its place on that line, and
        # the removed entries between them go with it.
        following = next(other for other in range(index + 1, len(entries)) if other not in removed)
        splices.append(Splice(start, entries[following][0].start_mark.index, ""))
        covered.update(range(index + 1, following))
    return splices

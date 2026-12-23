# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sizes and depths the smoke measures against FR-048's fixed bounds (`benchhand_core.cel.limits`)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand_core.cel.limits import (
    MAX_ARTIFACT_BYTES,
    MAX_EXPRESSION_DEPTH,
    MAX_JSON_DEPTH,
    MAX_OUTPUT_BYTES,
)
from benchhand_core.cel.presence import checked_tree
from benchhand_core.record.formats import MAX_TEXT_BYTES
from google.protobuf.message import Message

EXPR = "cel.expr.Expr"


@dataclass(frozen=True)
class Measure:
    """The largest value measured of one bound, the file it came from and the bound."""

    name: str
    value: int
    where: str
    bound: int

    @property
    def within(self) -> bool:
        return self.value <= self.bound


def packaged_cel() -> Path:
    """The packaged folder of the scope manifests and descriptor sets."""
    return Path(str(files("benchhand_contracts").joinpath("cel")))


def json_depth(value: Any) -> int:
    """The nesting depth of a JSON value: a scalar is 0, an array or object one more than its deepest member."""
    deepest = 0
    pending = [(value, 0)]
    while pending:
        node, depth = pending.pop()
        if isinstance(node, dict | list):
            depth += 1
            deepest = max(deepest, depth)
            pending.extend((child, depth) for child in (node.values() if isinstance(node, dict) else node))
    return deepest


def expression_depth(payload: bytes) -> int:
    """The nesting depth of the `cel.expr.Expr` tree of a bundle payload: the root is 1."""
    deepest = 0
    pending = [(checked_tree(payload), 1)]
    while pending:
        node, depth = pending.pop()
        deepest = max(deepest, depth)
        pending.extend(_expr_children(node, depth))
    return deepest


def _expr_children(node: Message, depth: int) -> Iterator[tuple[Message, int]]:
    """Each message child of `node` with its depth: one deeper for an `Expr`, the same for any other message."""
    for field, value in node.ListFields():
        if field.message_type is None:
            continue
        for child in [value] if isinstance(value, Message) else value:
            yield child, depth + 1 if child.DESCRIPTOR.full_name == EXPR else depth


def _largest(name: str, paths: Iterable[Path], bound: int) -> Measure:
    sized = [(path.stat().st_size, path.name) for path in paths]
    value, where = max(sized)
    return Measure(name, value, where, bound)


def _payloads(bundle: Path) -> list[bytes]:
    document = json.loads(bundle.read_bytes())
    named = [document["output"], document.get("explanation")]
    return [base64.b64decode(entry["payload"]) for entry in named if entry is not None]


def measures(sources: list[Path], bundles: list[Path], compile_output: tuple[int, str]) -> list[Measure]:
    """Each of FR-048's bounds that a load reads or a compile runs, with the largest value measured: the rule-list
    sources, the bundles, the packaged manifests and descriptor sets, the JSON depth of every bundle and manifest,
    the depth of every compiled expression, and the largest output of a compile tool run."""
    cel = packaged_cel()
    manifests = sorted(cel.glob("*.profile.json"))
    json_files = [*bundles, *manifests]
    depths = [(json_depth(json.loads(path.read_bytes())), path.name) for path in json_files]
    expressions = [
        (expression_depth(payload), bundle.name) for bundle in bundles for payload in _payloads(bundle)
    ]
    return [
        _largest("rule-list source bytes", sources, MAX_TEXT_BYTES),
        _largest("bundle bytes", bundles, MAX_ARTIFACT_BYTES),
        _largest("manifest bytes", manifests, MAX_ARTIFACT_BYTES),
        _largest("descriptor set bytes", sorted(cel.glob("*.binpb")), MAX_ARTIFACT_BYTES),
        Measure("JSON nesting depth", *max(depths), MAX_JSON_DEPTH),
        Measure("compiled expression depth", *max(expressions), MAX_EXPRESSION_DEPTH),
        Measure("compile tool output bytes", *compile_output, MAX_OUTPUT_BYTES),
    ]

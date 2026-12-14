# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record limits a run resolved (``assembly.max_depth``, ``record.quote_max_chars``, ``records.yaml_max_bytes``), in force for the
validation inside ``in_force``. With none set, each rule reads its registry default."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_DEPTH: ContextVar[int | None] = ContextVar("record_max_depth", default=None)
_QUOTE: ContextVar[int | None] = ContextVar("record_quote_max_chars", default=None)
_YAML_BYTES: ContextVar[int | None] = ContextVar("records_yaml_max_bytes", default=None)


def max_depth(default: int) -> int:
    """The nesting depth bound in force, else `default`."""
    value = _DEPTH.get()
    return default if value is None else value


def yaml_max_bytes(default: int) -> int:
    """The record YAML file size bound in force, else `default`."""
    value = _YAML_BYTES.get()
    return default if value is None else value


def quote_max_chars(default: int) -> int:
    """The quote bound in force, else `default`."""
    value = _QUOTE.get()
    return default if value is None else value


@contextmanager
def in_force(
    *, depth: int | None = None, quote: int | None = None, yaml_bytes: int | None = None
) -> Iterator[None]:
    """Run the block with the given limits in force; a None keeps the one outside."""
    tokens = [
        (_DEPTH, _DEPTH.set(depth if depth is not None else _DEPTH.get())),
        (_QUOTE, _QUOTE.set(quote if quote is not None else _QUOTE.get())),
        (_YAML_BYTES, _YAML_BYTES.set(yaml_bytes if yaml_bytes is not None else _YAML_BYTES.get())),
    ]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)

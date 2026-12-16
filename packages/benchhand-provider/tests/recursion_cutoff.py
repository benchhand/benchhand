# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The recursion cutoff of ``framing.loads_strict``, checked against the decoder it replaced.

The provider answers a body that is not JSON with a ``parse-error`` reply and exits on a framing error, so
where the recursion limit cuts a deeply nested body decides whether the provider lives. Before msgspec,
``json.loads`` ran in the frame of ``loads_strict``; the fallback must run there still. This file imports
nothing but ``benchhand_provider`` and the standard library, so the Python 3.11 wheel test (where the C JSON
scanner counts against the recursion limit) runs it as a script, and the provider tests call ``sweep``."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

from benchhand_provider import framing


def strict_loads_before_msgspec(body: bytes) -> Any:
    """``loads_strict`` as it was before msgspec: ``json.loads`` called from this frame."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise framing.ParseError("the body is not UTF-8") from exc
    if text.startswith("\ufeff"):
        raise framing.ParseError("the body starts with a byte order mark")
    try:
        value = json.loads(text, object_pairs_hook=framing._pairs, parse_constant=framing._constant)  # noqa: SLF001
    except RecursionError as exc:
        raise framing.FramingError("nesting too deep") from exc
    except ValueError as exc:
        raise framing.ParseError(f"the body is not valid JSON: {exc}") from exc
    if framing.depth_of(value) > framing.MAX_DEPTH:
        raise framing.FramingError(f"nesting deeper than {framing.MAX_DEPTH}")
    return value


def result_of(decode: Callable[[bytes], Any], body: bytes) -> str:
    """How the provider would take ``decode(body)``: a value, a reply, an exit, or a crash."""
    try:
        decode(body)
    except framing.ParseError:
        return "parse-error reply"
    except framing.FramingError:
        return "framing exit"
    except RecursionError:
        return "crash"
    return "value"


def stack_depth() -> int:
    depth, frame = 0, sys._getframe()  # noqa: SLF001
    while frame is not None:
        depth, frame = depth + 1, frame.f_back
    return depth


NESTED_NAN = (b"[" * 50 + b"NaN" + b"]" * 50, b'{"a":' * 50 + b"NaN" + b"}" * 50)


def sweep(window: int = 140) -> set[str]:
    """For every recursion limit from just above the current depth, upward ``window`` steps, compare what the
    two decoders make of a nested ``NaN``. Returns what the decoder before msgspec made of them, across the
    limits. Raises AssertionError at the first limit where the two differ."""
    start, seen = stack_depth() + 4, set[str]()
    saved = sys.getrecursionlimit()
    try:
        for limit in range(start, start + window):
            sys.setrecursionlimit(limit)
            for body in NESTED_NAN:
                before = result_of(strict_loads_before_msgspec, body)
                after = result_of(framing.loads_strict, body)
                seen.add(before)
                assert after == before, f"recursion limit {limit}: {before} before msgspec, {after} now"
    finally:
        sys.setrecursionlimit(saved)
    return seen


if __name__ == "__main__":
    seen = sweep()
    if sys.version_info[:2] == (3, 11):
        assert {"parse-error reply", "framing exit"} <= seen, f"the sweep missed the cutoff: {seen}"
    print("recursion cutoff ok", sorted(seen))

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A finished job's output: the worker's output file read under its cap, and the kept result parsed back strictly.

Split out of `benchhand_core.jobs.service`, which re-exports every name here (spec 004, FR-006, research R9)."""

from __future__ import annotations

import json
import math
from typing import Any, NoReturn

from benchhand_core.middleware.validation import I_JSON_INTEGER_LIMIT


class _OutputOverCap(Exception):
    """A worker output over RESULT_MAX_BYTES, which isn't read (FR-055)."""


class _Unreadable(Exception):
    """A kept result that is gone, isn't a regular file or can't be read; the message says which."""


def _kept_object(content: bytes) -> dict[str, Any]:
    """The kept result's JSON object, as the JobResult payload holds it, decoded so that it canonicalises to the
    kept bytes again. `NaN` and the infinities aren't JSON, so a file holding one isn't read."""
    try:
        kept = json.loads(
            content, parse_constant=_no_constant, parse_int=_kept_integer, parse_float=_finite_float
        )
    except (
        ValueError,
        RecursionError,
    ):  # not UTF-8, not JSON, a constant JSON has no form for, or nested too deep
        raise _Unreadable("isn't JSON") from None
    if not isinstance(kept, dict):
        raise _Unreadable("isn't a JSON object")
    return kept


def _kept_integer(token: str) -> int | float:
    """An integer token of the kept result as the finaliser kept it. RFC 8785 writes only integers within
    ±(2^53 − 1), so a token past that was a binary64 float written in integer form (tests/middleware/test_digest.py),
    and it stays one."""
    value = int(token)
    return value if abs(value) <= I_JSON_INTEGER_LIMIT else _finite_float(token)


def _finite_float(token: str) -> float:
    """A number token as a binary64 float. One past its range, which would read as an infinity, isn't JSON that
    RFC 8785 can write, so the file isn't read (ValueError, as _kept_object reads it)."""
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("a number past binary64's range")
    return value


def _no_constant(constant: str) -> NoReturn:
    raise ValueError(f"{constant} is not a JSON number")

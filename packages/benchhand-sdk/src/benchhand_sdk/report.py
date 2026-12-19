# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report hook: a part model hands named values to its build record (spec 016, FR-013; bead bhn-i7m).

``report(width=3.0, holes=[12.0, 24.0])`` keeps the values for the part being built. The kernel provider's worker
reads them with :func:`collected` when ``build`` returns and writes them to the part's ``PartBuildRecord`` under
``report``, then calls :func:`reset` before it takes another part, so one part's values never reach the next.

A value is a number, a boolean, a string of at most 1,000 characters or a list of at most 64 numbers, under a
lower-case name of at most 64 characters, and a part reports at most 64 names and 102,400 bytes of JSON in all.
A value outside that raises ``ValueError`` at the call, so the part fails with the model's file and line. Calling
``report`` again with a name replaces its value. A list is copied at the call and again by :func:`collected`, so a
model that changes or reuses its list afterwards changes nothing that was reported.

Printing is not reporting: what a model prints goes to the build job's log under its part number, and only a
reported value reaches the record. This module loads no kernel."""

from __future__ import annotations

import json
import math
import re
from typing import Any

__all__ = ["collected", "report", "reset"]

MAX_NAMES = 64
MAX_NAME_CHARS = 64
MAX_TEXT_CHARS = 1000
MAX_NUMBERS = 64
MAX_BYTES = 102_400
"""The most bytes of the report's JSON, compact and sorted by name, as the record's contract bounds it."""
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

_values: dict[str, Any] = {}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check(name: str, value: Any) -> None:
    if len(name) > MAX_NAME_CHARS or not _NAME.match(name):
        raise ValueError(
            f"report name {name!r} isn't a lower-case name of at most {MAX_NAME_CHARS} characters"
        )
    if isinstance(value, bool) or _number(value):
        return
    if isinstance(value, str):
        if len(value) > MAX_TEXT_CHARS:
            raise ValueError(
                f"report value {name!r} is a string of {len(value)} characters, over {MAX_TEXT_CHARS}"
            )
        return
    if (
        isinstance(value, (list, tuple))
        and len(value) <= MAX_NUMBERS
        and all(_number(each) for each in value)
    ):
        return
    raise ValueError(
        f"report value {name!r} must be a finite number, a boolean, a string or a list of at most "
        f"{MAX_NUMBERS} finite numbers"
    )


def _copy(value: Any) -> Any:
    """``value``, with a list or a tuple as a new list, so the caller's list can't change what is kept."""
    return list(value) if isinstance(value, (list, tuple)) else value


def _size(values: dict[str, Any]) -> int:
    return len(json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def report(**values: Any) -> None:
    """Keep ``values`` for the part being built. ``ValueError`` for a name or value the record can't hold, or when
    the report would pass its bounds; nothing of that call is kept then."""
    values = {name: _copy(value) for name, value in values.items()}
    for name, value in values.items():
        _check(name, value)
    merged = {**_values, **values}
    if len(merged) > MAX_NAMES:
        raise ValueError(f"a part reports at most {MAX_NAMES} names")
    if _size(merged) > MAX_BYTES:
        raise ValueError(f"the report would pass {MAX_BYTES:,} bytes")
    _values.update(merged)


def collected() -> dict[str, Any]:
    """The values reported since the last :func:`reset`, as a new dict whose lists are new lists too."""
    return {name: _copy(value) for name, value in _values.items()}


def reset() -> None:
    """Forget every reported value. The kernel provider's worker calls it between parts."""
    _values.clear()

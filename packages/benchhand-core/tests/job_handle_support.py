# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The largest job handle the bundled ``jobs/job`` schema accepts (spec 011 FR-063, research R17). It follows the
rule of ``tests/test_contracts_job_handle_bounds.py``, which proves the handle fits ``JOB_HANDLE_MAX_BYTES``: each
string is filled to its ``maxLength`` with the character of longest RFC 8785 form its pattern accepts, each
timestamp takes its longest accepted form, and each nullable field takes its longer branch."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urldefrag, urljoin

import rfc8785
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.jobs.job_schema import JobHandle

JOB_CONTRACT = "https://benchhand.github.io/benchhand/contracts/jobs/job.schema.json"
HANDLE_ID = f"{JOB_CONTRACT}#/$defs/JobHandle"

# Characters in falling order of their RFC 8785 size: a C0 control is escaped as \u00XX (6 bytes), a character
# outside the BMP is 4 bytes of UTF-8 and one character to maxLength, a quote is escaped (2 bytes), a letter is 1.
CHARACTERS = ("\u0001", "\U0001f600", '"', "a")
# What a pattern may ask for before the repeated character: nothing, or an absolute path's /.
PREFIXES = ("", "/")
# The longest Timestamp: every field at its widest, a leap second and three fractional digits.
LONGEST_TIMESTAMP = "9999-12-31T23:59:60.999Z"
# The longest RFC 8785 form of a double in [0, 1], 24 bytes: 17 significant digits after "0.00000". A smaller
# value takes an exponent and at most 23 bytes, such as 1.2345678901234567e-308.
LONGEST_UNIT_FRACTION = 1.2345678901234567e-06
# A string schema without a maxLength must refuse every candidate this long, or the string is unbounded.
PROBE_LENGTH = 1024

STARTUP_SECONDS = 120.0


def _size(value: Any) -> int:
    return len(rfc8785.dumps(value))


def _accepts(schema_id: str, value: Any) -> bool:
    return not violations(schema_id, value)


def _child(schema_id: str, *parts: str) -> str:
    base, fragment = urldefrag(schema_id)
    escaped = (part.replace("~", "~0").replace("/", "~1") for part in parts)
    return f"{base}#{fragment}/{'/'.join(escaped)}"


def _largest(schema_id: str) -> Any:
    """The accepted value of the schema at `schema_id` with the longest RFC 8785 form: the longer branch of a
    union, every property of an object, each string at its longest and each number at its longest bound."""
    schema = schema_at(schema_id)
    if "$ref" in schema:
        return _largest(urljoin(schema_id, schema["$ref"]))
    for keyword in ("oneOf", "anyOf"):
        if keyword in schema:
            return max(
                (_largest(_child(schema_id, keyword, str(i))) for i in range(len(schema[keyword]))), key=_size
            )
    if "enum" in schema:
        return max(schema["enum"], key=_size)
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    return max((_LARGEST_OF_TYPE[kind](schema_id, schema) for kind in types), key=_size)


def _largest_object(schema_id: str, schema: dict[str, Any]) -> dict[str, Any]:
    assert schema.get("additionalProperties") is False, f"{schema_id} is open, so it has no largest form"
    return {name: _largest(_child(schema_id, "properties", name)) for name in schema["properties"]}


def _largest_integer(schema_id: str, schema: dict[str, Any]) -> int:
    assert {"minimum", "maximum"} <= schema.keys(), f"{schema_id} is an unbounded integer"
    return max((schema["minimum"], schema["maximum"]), key=_size)


def _largest_number(schema_id: str, schema: dict[str, Any]) -> float:
    assert (schema.get("minimum"), schema.get("maximum")) == (0, 1), f"{schema_id}: no known longest number"
    return LONGEST_UNIT_FRACTION


def _longest_run(schema_id: str, schema: dict[str, Any], prefix: str, character: str) -> str | None:
    """`prefix` and then `character` repeated, at the longest length the schema accepts, or None."""
    if "maxLength" in schema:
        upper = schema["maxLength"]
    else:
        assert not _accepts(schema_id, prefix + character * PROBE_LENGTH), (
            f"{schema_id} is an unbounded string"
        )
        upper = PROBE_LENGTH - 1
    for length in range(upper, len(prefix), -1):
        value = prefix + character * (length - len(prefix))
        if _accepts(schema_id, value):
            return value
    return None


def _string_candidates(schema_id: str, schema: dict[str, Any]) -> Iterator[str]:
    yield LONGEST_TIMESTAMP
    for prefix in PREFIXES:
        for character in CHARACTERS:
            run = _longest_run(schema_id, schema, prefix, character)
            if run is not None:
                yield run


def _largest_string(schema_id: str, schema: dict[str, Any]) -> str:
    accepted = [value for value in _string_candidates(schema_id, schema) if _accepts(schema_id, value)]
    assert accepted, f"{schema_id} accepts none of the candidate strings"
    return max(accepted, key=_size)


def _null(schema_id: str, schema: dict[str, Any]) -> None:
    return None


_LARGEST_OF_TYPE: dict[str, Callable[[str, dict[str, Any]], Any]] = {
    "object": _largest_object,
    "integer": _largest_integer,
    "number": _largest_number,
    "string": _largest_string,
    "null": _null,
}


def largest_handle_wire() -> dict[str, Any]:
    """The largest schema-valid ``JobHandle``, as the wire form."""
    handle = _largest(HANDLE_ID)
    assert violations(HANDLE_ID, handle) == []
    return handle


def largest_handle() -> JobHandle:
    """The largest schema-valid ``JobHandle``, as the generated model."""
    return JobHandle.model_validate(largest_handle_wire())


def rfc8785_size(value: Any) -> int:
    """The bytes of ``value`` in RFC 8785 form."""
    return _size(value)

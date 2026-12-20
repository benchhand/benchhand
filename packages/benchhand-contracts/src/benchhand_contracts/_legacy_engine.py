# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The engine before jsonschema-rs: ``jsonschema`` with ECMAScript patterns from ``regress``.

``validation`` judges with jsonschema-rs and falls back to this engine where it can't show that the Rust engine
reads the same value or the same schemas as Python does: an instance that jsonschema-rs reads differently from
Python (a ``dict`` subclass, an integer or float the bridge may change) and a registry that resolves references
by its own ``retrieve`` function or holds resources that the Rust copy can't import.

``x-dimension`` is a keyword here as in jsonschema-rs: a unit of the wrong dimension fails it (spec 005, FR-053).

One change from the stock traversal: ``additionalProperties`` descends into the extra members in the order of the
instance, where ``jsonschema`` loops over a ``set`` and so reports a different first error under each hash seed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

import attrs
import regress
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError

from .quantity import dimension_mismatch

# A fixed bound, not a setting.
PATTERN_CACHE_SIZE = 256
"""How many compiled patterns stay cached across calls. The packaged contracts hold under a hundred, and an
explicit registry's patterns can't pile up past the bound."""

_stock_additional_properties = Draft202012Validator.VALIDATORS["additionalProperties"]


@lru_cache(maxsize=PATTERN_CACHE_SIZE)
def _ecmascript_regex(pattern: str) -> regress.Regex:
    # Ajv compiles patterns with the "u" flag.
    return regress.Regex(pattern, "u")


def _pattern(
    validator: Any, pattern: str, instance: Any, _schema: dict[str, Any]
) -> Iterator[ValidationError]:
    # Python's re lets ``$`` match before a trailing newline, so "kernel\n" would match ^[a-z]+$.
    if validator.is_type(instance, "string") and _ecmascript_regex(pattern).find(instance) is None:
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


def _x_dimension(
    _validator: Any, expected: Any, instance: Any, _schema: dict[str, Any]
) -> Iterator[ValidationError]:
    message = dimension_mismatch(instance, expected)
    if message is not None:
        yield ValidationError(message)


def _pattern_properties(
    validator: Any, patterns: dict[str, Any], instance: Any, _schema: dict[str, Any]
) -> Iterator[ValidationError]:
    if not validator.is_type(instance, "object"):
        return
    for pattern, subschema in patterns.items():
        for name, value in instance.items():
            if _ecmascript_regex(pattern).find(name) is not None:
                yield from validator.descend(value, subschema, path=name, schema_path=pattern)


def _additional_properties(
    validator: Any, additional: Any, instance: Any, schema: dict[str, Any]
) -> Iterator[ValidationError]:
    """``additionalProperties`` as ``jsonschema`` runs it, except that a schema is applied to the extra members in
    the order of the instance. The message of a refusal lists them sorted, which doesn't depend on the order."""
    if not (validator.is_type(instance, "object") and validator.is_type(additional, "object")):
        yield from _stock_additional_properties(validator, additional, instance, schema)
        return
    named = schema.get("properties", {})
    matching = "|".join(schema.get("patternProperties", {}))
    for name in instance:
        if name not in named and not (matching and re.search(matching, name)):
            yield from validator.descend(instance[name], additional, path=name)


LegacyValidator = validators.extend(
    Draft202012Validator,
    {
        "pattern": _pattern,
        "patternProperties": _pattern_properties,
        "additionalProperties": _additional_properties,
        "x-dimension": _x_dimension,
    },
)
"""JSON Schema 2020-12 with ECMAScript regular expressions, as the TypeScript validators use."""


def _evolve_keeping_the_class(self: Any, **changes: Any) -> Any:
    """``evolve`` without the switch to the class that a subschema's ``$schema`` names. jsonschema picks the
    class again at each subschema it descends into, so past a ``$ref`` to a contract's root, whose ``$schema``
    is 2020-12, the stock validator would match patterns with Python's ``re`` and accept a final newline that
    Ajv refuses. Every packaged contract is 2020-12, so the class stays."""
    changes.setdefault("schema", self.schema)
    for field in attrs.fields(type(self)):
        if field.init and field.alias not in changes:
            changes[field.alias] = getattr(self, field.name)
    return type(self)(**changes)


LegacyValidator.evolve = _evolve_keeping_the_class

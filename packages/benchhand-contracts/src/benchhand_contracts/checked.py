# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``SchemaCheckedModel``: the one base of every wrapper that holds a generated model to its published schema
(ADR-0017: every boundary validates at runtime).

A wrapper subclasses it ahead of the generated model and names its schema::

    class Finding(SchemaCheckedModel, Finding):
        published_schema_id: ClassVar[str] = FINDING_SCHEMA_ID

Building or validating the wrapper runs the published schema on the input as it would go over the wire, before
pydantic coerces it, so ``"1"`` for an integer or a free-form timestamp is refused exactly as the Python and Ajv
validators refuse it. An instance passed to ``model_validate``, such as a ``model_copy(update=...)``, is validated
again from its wire form. As a field of another pydantic model a wrapper would be revalidated from all its
attributes, set or not, so no model declares one as a field type.

The input is the wire form only: object keys are the contract's names, such as ``requires-python``, at every
level. A nested dict keyed by the generated model's Python names is refused; a nested model object is turned
into its wire form first.

A refusal is a :class:`ContractRefusal`, never pydantic's ``ValidationError``. It names each failure by the JSON
pointer of the offending value and the rule that failed, and quotes the rejected value when it is a scalar, cut
to ``QUOTE_MAX_CHARS``. The schema validator's messages and pydantic's errors can carry a whole object or array,
which a refusal never quotes (spec 005, FR-082). ``to_wire`` gives the instance as the contract
has it, with an unset optional left out rather than written as ``null``.

A timestamp keeps the exact string it was given: pydantic parses it to a ``datetime`` and would write
``.412Z`` back as ``.412000Z``, so ``to_wire`` writes the accepted string again wherever the field still holds
the instant and offset that string parsed to. A value a ``model_copy(update=...)`` changed is written in
pydantic's form. The value handed to pydantic is the wire form too, so a nested wrapper, such as a built
``ProvenanceStamp`` given as an ``AuditEntry``'s provenance, arrives as the plain value its field expects.

A stated limit: the schema's timestamp pattern checks the form, not the calendar, so a timestamp such as
``2026-02-30T09:14:07Z`` or a leap second ``...T23:59:60Z`` matches the schema and Ajv accepts it, but Python
has no ``datetime`` for it. The wrapper refuses it with a ``ContractRefusal`` that names the field, pydantic's
error type and the quoted timestamp.

A stated limit: a refusal from the pydantic side quotes its scalar input without asking whether the field is a URL, whose
value can hold userinfo. No shipped wrapper narrows a URL field, so a wrapper must not add a constraint, such as
``max_length``, to one."""

from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from typing import Any, ClassVar, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    ModelWrapValidatorHandler,
    PrivateAttr,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from pydantic_core import to_json, to_jsonable_python

from .validation import I_JSON_RULE, ContractViolation, json_pointer, quoted, violations


class ContractRefusal(ValueError):
    """A wrapper refused its input. ``violations`` keep each failure's pointer, its schema path, the rule that
    failed, for a missing property the property's name, and the rejected value when it is a scalar, cut to
    ``QUOTE_MAX_CHARS``."""

    def __init__(self, schema_id: str, found: list[ContractViolation]) -> None:
        self.schema_id = schema_id
        self.violations = found
        super().__init__("; ".join(str(violation) for violation in found))

    def errors(self) -> list[dict[str, str | None]]:
        """Each failure as a dict of ``pointer``, ``schema_path``, ``rule``, ``missing`` and ``quote``."""
        return [
            {
                "pointer": violation.pointer,
                "schema_path": violation.schema_path,
                "rule": violation.message,
                "missing": violation.missing,
                "quote": violation.quote,
            }
            for violation in self.violations
        ]

    def json(self) -> str:
        """``errors()`` as JSON text."""
        return json.dumps(self.errors())


def _stated(violation: ContractViolation) -> ContractViolation:
    """``violation`` with the rule that failed for its message, followed by its quote when it has one."""
    if not violation.schema_path:
        # A boundary rule with no keyword in the schema: a NaN or Infinity, or a string that isn't I-JSON.
        rule = I_JSON_RULE if violation.message == I_JSON_RULE else "finite number"
    else:
        rule = violation.schema_path.rsplit("/", 1)[-1]
    if violation.missing is not None:
        rule = f"{rule} {violation.missing}"
    if violation.quote is not None:
        rule = f"{rule}: {violation.quote}"
    stated = ContractViolation(
        violation.schema_id, violation.pointer, violation.schema_path, rule, violation.missing
    )
    stated.quote = violation.quote
    stated.unexpected = violation.unexpected
    return stated


def _wire(value: Any, open_copies: dict[int, Any] | None = None) -> Any:
    """``value`` as JSON would carry it: a model by ``to_wire``'s rules, an enum by its value, a tuple as a
    list. A plain string stays a string, and a dict keeps its keys, so the schema sees what the caller gave.

    A container that holds itself is not copied again: the back-edge gets the copy still being built, so the copy
    holds the same cycle at the same place and the schema check refuses it there with the i-json rule, instead of
    the copy recursing forever. A container reached twice without holding itself is copied at each place."""
    if isinstance(value, SchemaCheckedModel):
        return value.to_wire()
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True, exclude_unset=True, warnings=False)
    if isinstance(value, Enum):
        return _wire(value.value, open_copies)
    if not isinstance(value, (dict, list, tuple)):
        return to_jsonable_python(value)
    open_copies = {} if open_copies is None else open_copies
    if id(value) in open_copies:
        return open_copies[id(value)]
    copy: dict[Any, Any] | list[Any] = {} if isinstance(value, dict) else []
    open_copies[id(value)] = copy
    try:
        if isinstance(value, dict):
            for key, item in value.items():
                copy[key] = _wire(item, open_copies)  # type: ignore[index]
        else:
            for item in value:
                copy.append(_wire(item, open_copies))  # type: ignore[union-attr]
        return copy
    finally:
        del open_copies[id(value)]


class SchemaCheckedModel(BaseModel):
    """Refused with a :class:`ContractRefusal` unless the wire-form input matches the published schema at
    ``published_schema_id``. Put it first among the bases, before the generated model."""

    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")
    published_schema_id: ClassVar[str]
    # The wire form the schema accepted, which to_wire reads its timestamp strings from.
    _accepted_wire: Any = PrivateAttr(default=None)

    def __init__(self, /, *args: Any, **data: Any) -> None:
        # A wrapper over a RootModel, such as ProvenanceStamp, takes its root positionally.
        try:
            super().__init__(*args, **data)  # pyright: ignore[reportCallIssue]
        except ValidationError as error:
            refusal = self._refusal(error)
        else:
            return
        # From None, so a traceback shows neither pydantic's error nor an exception the caller is handling.
        raise refusal from None

    @classmethod
    def model_validate(cls, obj: Any, **options: Any) -> Self:
        # An instance, such as a model_copy(update=...), is validated again from its wire form: pydantic would
        # hand the before validator every attribute, set or not.
        wire = _wire(obj) if isinstance(obj, BaseModel) else obj
        try:
            return super().model_validate(wire, **options)
        except ValidationError as error:
            refusal = cls._refusal(error)
        raise refusal from None

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **options: Any) -> Self:
        try:
            return super().model_validate_json(json_data, **options)
        except ValidationError as error:
            refusal = cls._refusal(error)
        raise refusal from None

    @classmethod
    def model_validate_strings(cls, obj: Any, **options: Any) -> Self:
        try:
            return super().model_validate_strings(obj, **options)
        except ValidationError as error:
            refusal = cls._refusal(error)
        raise refusal from None

    @classmethod
    def _refusal(cls, error: ValidationError) -> ContractRefusal:
        """``error`` as a refusal: the one the published-schema check raised, else each of pydantic's failures by
        its location and its error type, such as text that isn't JSON."""
        return _embedded_refusal(error) or ContractRefusal(
            cls.published_schema_id, _pydantic_violations(cls, error, None)
        )

    @model_validator(mode="wrap")
    @classmethod
    def _matches_the_published_schema(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # Pydantic gets the wire form the schema checked, so a nested wrapper arrives as the plain value its
        # field expects, and every value is parsed from the form the schema saw.
        wire = _wire(data)
        found = violations(cls.published_schema_id, wire)
        if found:
            raise ContractRefusal(cls.published_schema_id, [_stated(violation) for violation in found])
        try:
            built = handler(wire)
        except ValidationError as error:
            # The check runs at each level of a subclassed wrapper, so an inner level's refusal passes through.
            raise _embedded_refusal(error) or ContractRefusal(
                cls.published_schema_id, _pydantic_violations(cls, error, wire)
            ) from None
        built._accepted_wire = wire
        return built

    def to_wire(self) -> dict[str, Any]:
        """The instance as the contract has it: JSON values under the contract's names, with only the fields
        that were given. An unset optional is left out, never written as ``null``, and a timestamp keeps the
        string it was given while the field still holds that instant and offset."""
        written = self.model_dump(mode="json", by_alias=True, exclude_unset=True)
        held = self.model_dump(mode="python", by_alias=True, exclude_unset=True)
        return _with_accepted_timestamps(written, held, self._accepted_wire)

    def to_wire_json(self) -> str:
        """``to_wire`` as JSON text."""
        return to_json(self.to_wire()).decode()


_DATETIME = TypeAdapter(datetime)


def _embedded_refusal(error: ValidationError) -> ContractRefusal | None:
    """A copy of the refusal the published-schema check raised inside ``error``, or None."""
    for item in error.errors(include_url=False, include_input=False):
        raised = item.get("ctx", {}).get("error")
        if isinstance(raised, ContractRefusal):
            return ContractRefusal(raised.schema_id, raised.violations)
    return None


def _pydantic_violations(
    model: type[SchemaCheckedModel], error: ValidationError, wire: Any
) -> list[ContractViolation]:
    """Each of pydantic's failures in ``error`` by its place in ``wire``, its error type and its input when that is
    a scalar. With no ``wire``, such as for text that isn't JSON, the place is pydantic's location and nothing is
    quoted, since the input is the whole text."""
    found: dict[tuple[str, str], ContractViolation] = {}
    for item in error.errors(include_url=False, include_context=False):
        parts = item["loc"] if wire is None else _instance_path(wire, item["loc"])
        violation = ContractViolation(model.published_schema_id, json_pointer(parts), "", item["type"])
        violation.quote = None if wire is None else quoted(item.get("input"))
        # Each branch of a union fails at the same place alike, so it is reported once.
        found.setdefault((violation.pointer, violation.message), violation)
    return list(found.values())


def _instance_path(instance: Any, loc: tuple[str | int, ...]) -> list[str | int]:
    """The parts of pydantic's location ``loc`` that lead through ``instance``. Pydantic writes the label of a
    union's branch into a location, such as ``AuditEntry1``, and a missing field's name; neither
    leads anywhere, so each is left out."""
    parts: list[str | int] = []
    node = instance
    for part in loc:
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node):
            node = node[part]
        else:
            continue
        parts.append(part)
    return parts


def _parses_to(text: str, value: datetime) -> bool:
    """``text`` is a timestamp that parses to ``value``, with the same offset."""
    try:
        parsed = _DATETIME.validate_python(text)
    except ValidationError:
        return False
    return parsed == value and parsed.utcoffset() == value.utcoffset()


def _with_accepted_timestamps(written: Any, held: Any, accepted: Any) -> Any:
    """``written``, the JSON form, with each ``datetime`` in ``held``, the Python form at the same place,
    written as the string ``accepted`` held there when that string still parses to it."""
    if isinstance(held, datetime):
        return accepted if isinstance(accepted, str) and _parses_to(accepted, held) else written
    if isinstance(written, dict) and isinstance(held, dict):
        given = accepted if isinstance(accepted, dict) else {}
        return {
            key: _with_accepted_timestamps(item, held.get(key), given.get(key))
            for key, item in written.items()
        }
    if isinstance(written, list) and isinstance(held, (list, tuple)):
        given = accepted if isinstance(accepted, list) else []
        padded = [*given, *([None] * (len(written) - len(given)))]
        return [_with_accepted_timestamps(*items) for items in zip(written, held, padded, strict=False)]
    return written

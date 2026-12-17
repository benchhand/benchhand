# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The validation step (spec 011, FR-035 to FR-037, FR-067; research R4).

Inbound, the step checks the plain value the strict parser returned, in two passes: first the I-JSON domain of
RFC 7493 (integers within ±(2^53 − 1), finite numbers, and strings and keys with no lone surrogate and no
noncharacter), then the tool's published input contract through ``benchhand_contracts.validation.violations``.
Each violation becomes one error finding that names the argument by its JSON Pointer and the rule by its schema
path, every violation is reported, and the call stops before the body. Passed arguments are the value checked,
unchanged: no coercion, no default, no drop. The body's typed model is built from their RFC 8785 bytes in strict
JSON mode, and a model that holds any value other than the one checked refuses the call (FR-067).

Outbound, the step checks the whole envelope last, against the tool's bundled output schema. A violation in a
finding a step added drops that finding, with a warning naming the step; the chain tracks each finding's owner by
the finding itself, never by its value. Any other violation is the tool's: the result becomes ``error`` without
its payload, verdict, job or any other part that broke the contract. The validator reports some violations one at
a time, so the step checks again after each set it sorts, until nothing new appears. The result the step leaves is
checked against the bundled schema again, and falls back to a plain error if a repair still breaks it. A result
the step can't write or check at all is rebuilt from nothing the body gave, with ``UNREADABLE_RESULT`` as the last
resort. No finding quotes an argument or result value; each names the value by its JSON pointer."""

from __future__ import annotations

import copy
import importlib
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import Enum
from typing import TYPE_CHECKING, Any

from benchhand_contracts import ContractRefusal, ContractViolation, Envelope, schema_at, violations
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.common.finding_schema import FindingArgument
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.validation import I_JSON_RULE, SCHEMA_SUFFIX, json_pointer
from pydantic import BaseModel, RootModel
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.middleware.findings import Placement, place_owned
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallState, JsonObject, RefusedArgument
from benchhand_core.record.contracts import CONTRACTS_URI
from benchhand_core.record.finding import Finding, Severity, argument

if TYPE_CHECKING:
    from benchhand_core.middleware.registry import ToolSchemas

MODELS_PACKAGE = "benchhand_contracts.models"
STEP = "validation"
I_JSON_INTEGER_LIMIT = 2**53 - 1
"""The largest magnitude of an I-JSON integer (RFC 7493, section 2.2), which RFC 8785 can write exactly."""
RESULT_WITHHELD_KEYS = ("payload", "verdict", "job")
"""What an invalid tool result loses as it becomes ``error``: its payload, and the parts only ``ok`` and ``pending``
carry."""
WARMTH_UNKNOWN = "the tool's result broke its output contract, so whether a provider started warm is unknown"
"""The ``warm_reason`` of a repaired result whose own report of its warmth broke the contract."""
_RULE_MESSAGES = {
    "additionalProperties": "holds an argument its input contract doesn't declare",
    "unevaluatedProperties": "holds an argument its input contract doesn't declare",
}
_SURROGATE = re.compile("[\ud800-\udfff]")
_NONCHARACTER = re.compile(
    "[\ufdd0-\ufdef"
    + "".join(chr(plane << 16 | 0xFFFE) + chr(plane << 16 | 0xFFFF) for plane in range(17))
    + "]"
)
"""The noncharacters of Unicode: U+FDD0 to U+FDEF, and the last two code points of each plane (RFC 7493, 2.1)."""
_FRACTION = re.compile(r"\.(\d+)")
"""The fraction of a second in a time."""
UNREADABLE_RESULT: JsonObject = {
    "status": "error",
    "warm": False,
    "warm_reason": WARMTH_UNKNOWN,
    "findings": [
        {
            "code": codes.VALIDATION_RESULT_INVALID,
            "severity": "error",
            "message": "The tool's result breaks its output contract and can't be repaired. The tool ran; its "
            "result is an error and every part of it is withheld.",
            "subject": f"chain.{STEP}",
        }
    ],
    "next_actions": [],
}
"""The result of last resort, when no repair matches the output contract: built from constants only."""


class InputModelMissing(LookupError):
    """No generated model in ``benchhand_contracts.models`` answers a tool's input contract ``$id``."""


class ToolContractsMissing(LookupError):
    """The validation step holds no contracts for the tool; the chain turns this into ``chain.validation.failed``,
    so a tool with no contracts never runs (FR-032)."""


def input_model(schema_id: str) -> type[BaseModel]:
    """The generated model of the contract at ``schema_id``, by the generator's naming rule:
    ``<area>/<stem>.schema.json#/$defs/<Name>`` is ``benchhand_contracts.models.<area>.<stem>_schema.<Name>``, and
    the contract's root is that module's one model that is no ``$defs`` entry, case and separators aside. A
    model is any pydantic model the module defines, a ``RootModel`` included, as the generator counts them.
    Raise ``InputModelMissing`` when there is none, or more than one, or when two names of the schema collide
    after normalisation: a collision fails loudly, never picks one."""
    document, _, fragment = schema_id.partition("#")
    stem = document.removeprefix(CONTRACTS_URI).removesuffix(SCHEMA_SUFFIX)
    if stem in (document, document.removeprefix(CONTRACTS_URI)):
        raise InputModelMissing(f"{schema_id} is not a packaged contract's $id")
    module_name = f"{MODELS_PACKAGE}.{stem.replace('/', '.').replace('-', '_')}_schema"
    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        raise InputModelMissing(f"{schema_id}: no module {module_name}") from error
    schema = schema_at(document)
    _refuse_collision(schema_id, schema)
    if fragment:
        found = _defs_model(module, fragment)
    else:
        defs = {_class_key(name) for name in schema.get("$defs", {})}
        roots = [model for model in _models_of(module) if _class_key(model.__name__) not in defs]
        found = roots[0] if len(roots) == 1 else None
    if found is None:
        raise InputModelMissing(f"{schema_id}: no one generated model in {module_name}")
    return found


def _refuse_collision(schema_id: str, schema: Any) -> None:
    """Raise ``InputModelMissing`` when two ``$defs`` keys of the schema share a ``_class_key``: the generator
    suffixes the later class (``FooBar1``), so no name tells them apart. The root's title is prose and names no
    class: the root's class takes its TypeSpec name, which ``contracts_gen`` refuses when a class of a
    ``$defs`` entry would take it too."""
    seen: dict[str, str] = {}
    for name in schema.get("$defs", {}):
        key = _class_key(name)
        if key in seen:
            raise InputModelMissing(f"{schema_id}: {seen[key]!r} and {name!r} collide as {key!r}")
        seen[key] = name


def _defs_model(module: Any, fragment: str) -> type[BaseModel] | None:
    parts = fragment.split("/")
    if len(parts) != 3 or parts[:2] != ["", "$defs"]:
        return None
    found = getattr(module, parts[2], None)
    return found if found in _models_of(module) else None


def _class_key(name: str) -> str:
    """A ``$defs`` name or a generated class name with case and separators set aside. The generator spells a
    snake_case definition as a PascalCase class, so ``sealed_part`` and ``SealedPart`` share one key."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def _models_of(module: Any) -> list[type[BaseModel]]:
    """The pydantic models ``module`` defines, by the test of ``contracts_gen.tools._root_model``. A parametrised
    generic binding ``RootModel[A | B]`` that pydantic adds to the module of a ``oneOf`` definition is a base of a
    generated model, not one of them. A named specialization, such as ``class Box(Base[int])``, still counts."""
    return [
        value
        for value in vars(module).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == module.__name__
        and value.__pydantic_generic_metadata__["origin"] is not RootModel
    ]


@dataclass(frozen=True)
class _ToolContract:
    """What the step checks one tool against, resolved once when the step is built."""

    input_id: str
    """The published input contract's ``$id``, which ``violations`` resolves among the packaged contracts."""
    model: type[BaseModel]
    output_id: str
    """The bundled output schema's ``$id``."""
    output_registry: Registry
    """A registry that holds only the bundled output schema, which is self-contained."""

    @classmethod
    def of(cls, schemas: ToolSchemas) -> _ToolContract:
        output = copy.deepcopy(schemas.output_schema)
        resource = DRAFT202012.create_resource(output)
        output_id = output["$id"]
        registry = Registry().with_resource(output_id, resource)
        return cls(schemas.input.id, input_model(schemas.input.id), output_id, registry)

    def output_violations(self, wire: JsonObject) -> list[ContractViolation]:
        return violations(self.output_id, wire, registry=self.output_registry)


class ContractValidation:
    """The chain's validation step, over the contracts of each tool by name (FR-035 to FR-037, FR-067). Each
    tool's input model is resolved here, so a missing one refuses to build the step, not a call."""

    def __init__(self, schemas: Mapping[str, ToolSchemas]) -> None:
        self._contracts = {name: _ToolContract.of(tool) for name, tool in schemas.items()}

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        contract = self._contract_of(call)
        name = _tool_name(call)
        found = list(_outside_domain(raw, contract.input_id, name))
        if not found:
            found = [_argument_invalid(violation, name) for violation in violations(contract.input_id, raw)]
        if found:
            return _refuse(call, found)
        model = contract.model.model_validate_json(canonical_json(raw), strict=True)
        changed = _first_difference(model.model_dump(mode="python", by_alias=True, exclude_unset=True), raw)
        if changed is not None:
            pointer = json_pointer(changed)
            message = f"{_named(pointer)} would reach the tool as a different value from the one sent."
            code = codes.VALIDATION_ARGUMENT_NOT_JSON
            return _refuse(call, [_argument_finding(code, name, pointer, contract.input_id, message)])
        call.arguments, call.input = raw, model
        return None

    def inbound(self, call: CallState) -> Envelope | None:
        return None  # the chain calls check in its place

    def outbound(self, call: CallState) -> None:
        if call.descriptor is None or call.envelope is None:
            return  # an unknown tool has no contract; its refusal is the chain's own
        contract = self._contract_of(call)
        subject = _tool_name(call)
        envelope = call.envelope
        try:
            wire = _readable(envelope)
            found = contract.output_violations(wire)
        except Exception:  # a result the step can't write or check: nothing the body gave is used
            call.envelope, call.finding_owners = _rebuilt(call, contract, subject)
            return
        if not found:
            return
        owners = call.owners_of_findings()
        broken = _classified(wire, found, owners, contract, subject)
        call.envelope, call.finding_owners = _first_valid(contract, _repairs(envelope, owners, broken))

    def commit(self, call: CallState) -> None:
        return None

    def _contract_of(self, call: CallState) -> _ToolContract:
        name = _tool_name(call)
        contract = self._contracts.get(name)
        if contract is None:
            raise ToolContractsMissing(f"the validation step holds no contracts for tool {name}")
        return contract


def _tool_name(call: CallState) -> str:
    if call.descriptor is None:
        raise ToolContractsMissing("an unknown tool has no contracts")
    return call.descriptor.name


# --- inbound ---------------------------------------------------------------------------------------------------


def _refuse(call: CallState, found: Sequence[Finding]) -> Envelope:
    call.refusal = tuple(RefusedArgument(finding.code, _pointer_of(finding)) for finding in found)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=list(found),
        next_actions=[],
    )


def _pointer_of(finding: Finding) -> str:
    return "" if finding.argument is None else finding.argument.pointer


def _argument_finding(code: str, subject: str, pointer: str, schema_path: str, message: str) -> Finding:
    return argument(code, FindingArgument(pointer=pointer, schema_path=schema_path), subject, message)


def _named(pointer: str) -> str:
    return f"Argument {pointer}" if pointer else "The arguments object"


@dataclass(frozen=True)
class _Visit:
    parts: tuple[str | int, ...]
    value: Any


def _outside_domain(raw: Any, input_id: str, subject: str) -> Iterator[Finding]:
    """A ``chain.validation.argument_not_json`` finding for each value of ``raw`` outside the I-JSON domain, in
    document order, walked without recursion. Its schema path is the input contract's ``$id`` (FR-067)."""
    pending = [_Visit((), raw)]
    while pending:
        visit = pending.pop()
        problem = _domain_problem(visit.value)
        if problem is not None:
            pointer = json_pointer(visit.parts)
            message = f"{_named(pointer)} {problem}."
            yield _argument_finding(codes.VALIDATION_ARGUMENT_NOT_JSON, subject, pointer, input_id, message)
        pending.extend(reversed(list(_children(visit))))


def _children(visit: _Visit) -> Iterator[_Visit]:
    value = visit.value
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and _text_problem(key) is None:
                yield _Visit((*visit.parts, key), item)
            else:
                yield _Visit((*visit.parts, "*"), _BadKey())
    elif isinstance(value, list):
        yield from (_Visit((*visit.parts, index), item) for index, item in enumerate(value))


class _BadKey:
    """Stands in for the member of a key that is no I-JSON string, so the walk reports the key once."""


def _domain_problem(value: Any) -> str | None:
    """Why ``value`` itself lies outside the I-JSON domain, naming no part of it, or None."""
    if isinstance(value, _BadKey):
        return "has a key that holds a lone surrogate or a noncharacter, which I-JSON excludes"
    if value is None or isinstance(value, bool | dict | list):
        return None
    if isinstance(value, int):
        return None if abs(value) <= I_JSON_INTEGER_LIMIT else "is an integer outside ±(2^53 − 1)"
    if isinstance(value, float):
        return None if value - value == 0 else "is not a finite number"
    if isinstance(value, str):
        return _text_problem(value)
    return "is not a JSON value"


def _text_problem(text: str) -> str | None:
    if _SURROGATE.search(text):
        return "holds a lone surrogate, which is not valid Unicode"
    if _NONCHARACTER.search(text):
        return "holds a Unicode noncharacter, which I-JSON excludes"
    return None


def _argument_invalid(violation: ContractViolation, subject: str) -> Finding:
    pointer = violation.pointer
    schema_path = violation.schema_path or violation.schema_id
    rule = schema_path.rpartition("/")[2]
    if violation.missing is not None:
        message = f"{_named(pointer)} lacks the required argument {violation.missing}."
    else:
        message = (
            f"{_named(pointer)} {_RULE_MESSAGES.get(rule, f'breaks the {rule} rule of its input contract')}."
        )
    return _argument_finding(codes.VALIDATION_ARGUMENT_INVALID, subject, pointer, schema_path, message)


def _first_difference(held: Any, sent: Any) -> tuple[str | int, ...] | None:
    """The path of the first place, in document order, where ``held``, a model's dump in Python mode, holds a
    value other than ``sent``, the JSON value checked; None when they agree. Walked without recursion."""
    pending: list[tuple[tuple[str | int, ...], Any, Any]] = [((), held, sent)]
    while pending:
        parts, one, other = pending.pop()
        if isinstance(one, Enum):
            one = one.value
        if isinstance(one, dict) and isinstance(other, dict):
            if set(one) != set(other):
                return parts
            pending.extend(((*parts, key), one[key], other[key]) for key in reversed(list(other)))
        elif isinstance(one, list | tuple) and isinstance(other, list):
            if len(one) != len(other):
                return parts
            pending.extend(((*parts, at), one[at], other[at]) for at in reversed(range(len(other))))
        elif not _same_value(one, other):
            return parts
    return None


def _same_value(held: Any, sent: Any) -> bool:
    """Whether the model's leaf ``held`` is the JSON value ``sent``. Numbers compare exactly, so a float the model
    reads back as another number differs. A date or time compares by its canonical form with the source string,
    so a fraction of a second the model can't hold, past the microsecond, differs."""
    if isinstance(held, datetime | date | time):
        return isinstance(sent, str) and _timestamp_text(sent) == _timestamp_text(held.isoformat())
    if isinstance(held, bool) or isinstance(sent, bool):
        return type(held) is type(sent) and held == sent
    if isinstance(held, int | float):
        return isinstance(sent, int | float) and held == sent
    return type(held) is type(sent) and held == sent


def _timestamp_text(text: str) -> str:
    """``text``, a date, a time or a timestamp, written one way: in upper case, with ``T`` between the date and the
    time, ``+00:00`` for ``Z``, and its fraction of a second without trailing zeros."""
    text = text.upper()
    if len(text) > 10 and text[10] == " ":
        text = f"{text[:10]}T{text[11:]}"
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    return _FRACTION.sub(_fraction_text, text, count=1)


def _fraction_text(fraction: re.Match[str]) -> str:
    digits = fraction.group(1).rstrip("0")
    return f".{digits}" if digits else ""


# --- outbound --------------------------------------------------------------------------------------------------


class _Unreadable(ValueError):
    """The result's ``findings`` is no list of findings, so the step can't tell which parts are whose."""


def _readable(envelope: Envelope) -> JsonObject:
    """The wire form of ``envelope``. Raise when it can't be written, or when its ``findings`` is no list."""
    wire = envelope.to_wire()
    if not isinstance(envelope.findings, list) or not isinstance(wire.get("findings"), list):
        raise _Unreadable("the result's findings is not a list")
    return wire


@dataclass
class _Broken:
    """A result's violations, split by the owner of the part each lies in, gathered over the passes of
    ``_classified``."""

    subject: str
    output_id: str
    step_findings: dict[int, Finding] = field(default_factory=dict)
    """The index of each invalid finding a step added, with the warning that drops it."""
    tool_findings: set[int] = field(default_factory=set)
    """The index of each invalid finding of the tool's."""
    tool_fields: set[str] = field(default_factory=set)
    """The top-level envelope fields of the tool's that break the contract outside its findings."""
    tool_errors: dict[str, Finding] = field(default_factory=dict)
    """One ``result_invalid`` error per broken part of the tool's, by its message, so a violation a later pass
    finds again is still one error."""

    def removed(self) -> set[int]:
        return self.tool_findings | set(self.step_findings)

    def progress(self) -> tuple[int, int, int]:
        return len(self.removed()), len(self.tool_fields), len(self.tool_errors)

    def classify(
        self, found: Sequence[ContractViolation], slots: Sequence[int | None], owners: Sequence[str | None]
    ) -> None:
        """Sort ``found``, the violations of a probe whose findings stand at ``slots`` of the result's own (None
        for one the step put there), into the step findings to drop and the tool's broken parts."""
        for violation in found:
            at = _finding_index(violation.pointer)
            slot = slots[at] if at is not None and at < len(slots) else None
            where = _where(violation) if slot is None else _with_index(_where(violation), slot)
            rule = _rule(violation, self.output_id)
            owner = None if slot is None else owners[slot]
            if slot is not None and owner is not None:
                self.step_findings.setdefault(slot, _dropped_warning(where, rule, owner))
                continue
            error = _result_invalid(where, rule, self.subject)
            self.tool_errors.setdefault(error.message, error)
            if slot is not None:
                self.tool_findings.add(slot)
            elif at is None and (name := _field_of(violation.pointer)) is not None:
                self.tool_fields.add(name)


def _classified(
    wire: JsonObject,
    found: Sequence[ContractViolation],
    owners: Sequence[str | None],
    contract: _ToolContract,
    subject: str,
) -> _Broken:
    """The broken parts of the result ``wire``, whose first violations are ``found``. The validator reports some
    violations only one at a time, such as text outside I-JSON, so after each pass the step checks the result
    without the parts found so far, as it would leave, and sorts what that exposes. Each pass that goes on drops
    at least one more finding or field, or turns the result into an error, so the passes are bounded by the count
    of findings and fields."""
    broken = _Broken(subject, contract.output_id)
    placeholder = _wire_of(_result_invalid(_ROOT, contract.output_id, subject))
    slots: list[int | None] = list(range(len(wire["findings"])))
    for _ in range(len(wire["findings"]) + len(wire) + 1):
        before = broken.progress()
        broken.classify(found, slots, owners)
        if broken.progress() == before:
            break
        probe, slots = _probe(wire, broken, placeholder)
        found = contract.output_violations(probe)
        if not found:
            break
    return broken


def _probe(wire: JsonObject, broken: _Broken, placeholder: Any) -> tuple[JsonObject, list[int | None]]:
    """``wire`` as the step would leave it with the parts in ``broken`` dropped, and where each of its findings
    stands among the result's own. Once the tool broke a part it is an error, led by ``placeholder``."""
    findings = wire["findings"]
    removed = broken.removed()
    remaining = (
        [] if "findings" in broken.tool_fields else [at for at in range(len(findings)) if at not in removed]
    )
    warnings = [_wire_of(warning) for warning in broken.step_findings.values()]
    kept = [findings[at] for at in remaining]
    trailing: list[int | None] = [None] * len(warnings)
    if not broken.tool_errors:
        return {**wire, "findings": [*kept, *warnings]}, [*remaining, *trailing]
    dropped = (*RESULT_WITHHELD_KEYS, *broken.tool_fields, "findings")
    fields = _as_error({key: value for key, value in wire.items() if key not in dropped})
    return {**fields, "findings": [placeholder, *kept, *warnings]}, [None, *remaining, *trailing]


@dataclass(frozen=True)
class _Repair:
    """One candidate result: its fields other than ``findings``, and its findings with their owners."""

    fields: JsonObject
    findings: list[finding_schema.Finding]
    owners: list[str | None]


_ROOT = "the envelope's root"


def _finding_index(pointer: str) -> int | None:
    """The index of the finding the result pointer ``pointer`` lies in, or None outside one finding."""
    parts = pointer.split("/")
    if len(parts) >= 3 and parts[1] == "findings" and parts[2].isdigit():
        return int(parts[2])
    return None


def _with_index(pointer: str, index: int) -> str:
    """``pointer``, into one finding of a probe, as a pointer into the result's finding ``index``."""
    parts = pointer.split("/")
    if len(parts) >= 3:
        parts[2] = str(index)
    return "/".join(parts)


def _field_of(pointer: str) -> str | None:
    """The top-level field the result pointer ``pointer`` lies in, or None for the envelope's root."""
    parts = pointer.split("/")
    return parts[1].replace("~1", "/").replace("~0", "~") if len(parts) > 1 else None


def _repairs(envelope: Envelope, owners: Sequence[str | None], broken: _Broken) -> list[_Repair]:
    """The results to try, in order: without the broken step findings alone when the tool broke nothing; then as
    an error without every part that broke; then a plain error that keeps the valid findings; then one that holds
    only the step's own findings, which are valid by construction."""
    removed = broken.removed()
    pairs = zip(envelope.findings, owners, strict=True)
    kept = (
        []
        if "findings" in broken.tool_fields
        else [pair for at, pair in enumerate(pairs) if at not in removed]
    )
    warnings = list(broken.step_findings.values())
    errors = list(broken.tool_errors.values())
    wire = envelope.to_wire()
    repairs = []
    if not errors:
        repairs.append(_repair(wire, kept, [], warnings))
        errors = [_result_invalid(_ROOT, broken.output_id, broken.subject)]  # for the fallbacks below
    dropped = (*RESULT_WITHHELD_KEYS, *broken.tool_fields)
    repairs.append(
        _repair(_as_error({k: v for k, v in wire.items() if k not in dropped}), kept, errors, warnings)
    )
    repairs.append(_repair(_as_error({}), kept, errors, warnings))
    repairs.append(_repair(_as_error({}), [], errors, warnings))
    return repairs


def _rebuilt(call: CallState, contract: _ToolContract, subject: str) -> tuple[Envelope, list[str | None]]:
    """The result of a body whose envelope can't be written or checked, built from nothing the body gave: status
    ``error`` and the ``result_invalid`` error, with the findings steps added that the chain couldn't place in it,
    if those match the contract, else the error alone."""
    error = _result_invalid(_ROOT, f"{contract.output_id}, json", subject)
    pending = list(call.added)
    pending_owners = [*call.added_owners, *([None] * len(pending))][: len(pending)]
    call.added.clear()
    call.added_owners.clear()
    findings, owners = place_owned(
        [], [], [error, *pending], [STEP, *pending_owners], Placement.validation_first
    )
    repairs = [_Repair(_as_error({}), findings, owners), _Repair(_as_error({}), [error], [STEP])]
    return _first_valid(contract, repairs)


def _as_error(fields: JsonObject) -> JsonObject:
    """``fields`` as the fields of an ``error`` result, with each required field it lacks filled in."""
    result = {**fields, "status": EnvelopeStatus.error.value}
    result.setdefault("next_actions", [])
    if "warm" not in result or (result["warm"] is False and "warm_reason" not in result):
        result["warm"], result["warm_reason"] = False, WARMTH_UNKNOWN
    return result


def _repair(
    wire: JsonObject,
    kept: Sequence[tuple[finding_schema.Finding, str | None]],
    errors: Sequence[Finding],
    warnings: Sequence[Finding],
) -> _Repair:
    """A candidate over ``wire``: its errors first and the warnings last, as ``Placement.validation_first`` places
    them, around the findings kept."""
    added = [*errors, *warnings]
    findings, owners = place_owned(
        [finding for finding, _ in kept],
        [owner for _, owner in kept],
        added,
        [STEP] * len(added),
        Placement.validation_first,
    )
    return _Repair({k: v for k, v in wire.items() if k != "findings"}, findings, owners)


def unreadable_result() -> Envelope:
    """``UNREADABLE_RESULT`` as an envelope."""
    return Envelope.model_validate(copy.deepcopy(UNREADABLE_RESULT))


def _first_valid(contract: _ToolContract, repairs: Sequence[_Repair]) -> tuple[Envelope, list[str | None]]:
    """The first repair whose whole wire form matches the tool's bundled output schema, with its owners, or the
    result of last resort."""
    for repair in repairs:
        try:
            whole = {**repair.fields, "findings": [_wire_of(finding) for finding in repair.findings]}
            if not contract.output_violations(whole):
                return Envelope.model_validate(whole), list(repair.owners)
        except (ContractRefusal, ValueError, TypeError):
            continue
    return unreadable_result(), [STEP]


def _where(violation: ContractViolation) -> str:
    return violation.pointer or _ROOT


def _rule(violation: ContractViolation, schema_id: str) -> str:
    """The violation's schema path; for one no schema keyword judges, a NaN or an infinity or text outside
    I-JSON, the ``$id`` of ``schema_id`` and a label of the rule."""
    if violation.schema_path:
        return violation.schema_path
    label = "i-json" if violation.message == I_JSON_RULE else "json-number"
    return f"{schema_id}, {label}"


WHERE_MAX_CHARS = 256
"""The most characters of the place a result-invalid finding names, so that the finding has a largest size and the
chain's reserve can hold it (research R17)."""
RULE_MAX_CHARS = 320
"""The most characters of the rule such a finding names."""
_ELLIPSIS = "…"


def _clipped(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - len(_ELLIPSIS)] + _ELLIPSIS


def _dropped_warning(where: str, rule: str, step: str) -> Finding:
    where, rule = _clipped(where, WHERE_MAX_CHARS), _clipped(rule, RULE_MAX_CHARS)
    message = (
        f"A finding the {step} step added breaks the output contract at {where} (rule {rule}), so it is "
        "dropped; the tool's status and payload stay."
    )
    return codes.chain_finding(codes.VALIDATION_RESULT_INVALID, Severity.warning, f"chain.{step}", message)


def _result_invalid(where: str, rule: str, subject: str) -> Finding:
    where, rule = _clipped(where, WHERE_MAX_CHARS), _clipped(rule, RULE_MAX_CHARS)
    message = (
        f"The tool's result breaks its output contract at {where} (rule {rule}). "
        "The tool ran; its result is an error and its payload is withheld."
    )
    return codes.chain_finding(codes.VALIDATION_RESULT_INVALID, Severity.error, subject, message)


def _wire_of(finding: finding_schema.Finding) -> Any:
    return finding.model_dump(mode="json", by_alias=True, exclude_unset=True)

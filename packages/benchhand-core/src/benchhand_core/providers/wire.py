# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One message in each direction: serialised and checked against the published protocol schema (FR-003, FR-009).

Nothing here restates a shape. `benchhand_provider.contract` validates, and a message is judged as its envelope
(`Request`, `Notification`, `SuccessResponse`, `ErrorResponse`) and its payload (the `params` or `result` of its
method). A receiver drops the properties the schema doesn't define before it validates the rest, and nothing is
coerced. A violation carries the schema path.

Two shortcuts keep the host's cost for a message of 64 KiB under its 5 ms (plan, Performance Goals), and both
are read from the schema. An envelope's field whose schema is `true` (`params`, `result`) is left out of the
envelope's check and judged as the payload. A payload's property whose schema is a bare `{"type": "object"}`
(a hook's `input` and `output`) is left out of the payload's check, because the schema says nothing of what is
inside it. What the schema can't judge is checked over the whole message instead:

- going out, one walk of the original value, before it is serialised, refuses what JSON can't hold or would
  coerce: a key that isn't a string, a tuple or any other non-JSON value, NaN, an integer past ±(2^53−1) and
  nesting past 64. A lone surrogate, which the walk doesn't look for, sends the whole message to the schema;
- coming in, `loads_strict` has refused nesting and duplicate keys, and a search of the bytes decides whether the
  body could hold an integer past ±(2^53−1), a number that overflows or a lone surrogate. Such a body gets the
  walk (`transport_problem`, before the message is routed or ignored) and the whole schema.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache, partial
from typing import Any

from benchhand_contracts import ContractViolation, schema_at
from benchhand_provider import contract, framing

from benchhand_core.providers.diagnostics import (
    PROVIDER_PROTOCOL_VIOLATION,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.sinks import EXCERPT_BYTES, cap

# What a search of the bytes can rule out cheaply. Each byte is classed (`_CLASSES`), and a body that holds none
# of `_MARKERS` has no integer past 2^53 (a run of 16 digits that doesn't follow a `.`), no overflow to infinity
# (a three-digit exponent) and no lone surrogate (a `\ud` escape). The search stays conservative: a body that has
# a marker gets the full check.
_CLASSES = bytearray(b"x" * 256)
for _byte in b"0123456789":
    _CLASSES[_byte] = ord("0")
for _byte in b"+-":
    _CLASSES[_byte] = ord("s")
for _byte in b"eE":
    _CLASSES[_byte] = ord("e")
for _byte in b"uU":
    _CLASSES[_byte] = ord("u")
for _byte in b"dD":
    _CLASSES[_byte] = ord("d")
_CLASSES[ord(".")] = ord(".")
_CLASSES[ord("\\")] = ord("\\")
_CLASS_TABLE = bytes(_CLASSES)
_MARKERS = (b"x" + b"0" * 16, b"s" + b"0" * 16, b"0e000", b"0es000", b"\\ud")
_SURROGATE_ESCAPE = b"\\ud"  # how `framing.dumps`, ASCII only, writes any surrogate
LABELS = {
    "Request": "request",
    "Notification": "notification",
    "SuccessResponse": "response",
    "ErrorResponse": "error response",
}
_OPEN_OBJECT = {"type": "object"}
_ANNOTATIONS = frozenset({"title", "description", "examples", "$comment", "default", "deprecated"})
_PLAIN = frozenset({str, bool, type(None)})
_CONTAINERS = frozenset({dict, list})


@dataclass(frozen=True)
class Payload:
    """What a method carries: its envelope's payload field and its schema definition."""

    field: str
    definition: str


def params_payload(method: str) -> Payload | None:
    """The params of `method`, or None when the method has none to check."""
    if method in contract.HOOK_METHODS:
        return Payload("params", contract.params_definition(method))
    definition = {
        "initialize": "InitializeParams",
        "$/cancelRequest": "CancelParams",
        "$/progress": "ProgressParams",
        "$/log": "LogParams",
    }.get(method)
    return Payload("params", definition) if definition else None


def result_payload(method: str) -> Payload | None:
    """The result of `method`, or None when it has none to check."""
    if method == "initialize":
        return Payload("result", "InitializeResult")
    if method in contract.HOOK_METHODS:
        return Payload("result", contract.result_definition(method))
    return None


# ---- what the schema lets the checks leave out


def _definition(definition: str) -> Any:
    """`$defs/<definition>`, its `$ref` followed while it is the whole schema."""
    schema = schema_at(contract.schema_id(definition))
    while isinstance(schema, dict) and set(schema) == {"$ref"} and schema["$ref"].startswith("#/"):
        schema = schema_at(contract.PROTOCOL_SCHEMA_ID + schema["$ref"])
    return schema


@cache
def elided_fields(envelope: str) -> frozenset[str]:
    """The fields of `envelope` whose schema is `true`: the envelope's check accepts anything there, so it is
    given `{}` in their place, and the payload's check judges them."""
    properties = _definition(envelope).get("properties", {})
    return frozenset(name for name, schema in properties.items() if schema is True)


@cache
def open_fields(definition: str) -> frozenset[str]:
    """The properties of `definition` whose schema is a bare `{"type": "object"}`, annotations aside: the schema
    asks only that each is an object, so the payload's check is given `{}` in their place."""
    schema = _definition(definition)
    properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
    return frozenset(
        name
        for name, each in properties.items()
        if isinstance(each, dict) and {k: v for k, v in each.items() if k not in _ANNOTATIONS} == _OPEN_OBJECT
    )


# ---- what JSON can't hold


def _entries(item: dict[Any, Any] | list[Any]) -> Iterable[tuple[Any, Any]] | None:
    """The keys and values of a container, or None when a key of an object isn't a string."""
    if isinstance(item, list):  # the walk pushes only exact lists and dicts
        return enumerate(item)
    for key in item:
        if type(key) is not str:
            return None
    return item.items()


def _what(value: Any) -> str:
    if type(value) is int:
        return "an integer outside \u00b1(2^53\u22121)"
    if type(value) is float:
        return "NaN or Infinity"
    return f"a value of type {type(value).__name__}, which isn't JSON"


def _pointer(path: tuple[Any, ...]) -> str:
    parts: list[str] = []
    while path:
        path, key = path
        parts.append(str(key).replace("~", "~0").replace("/", "~1"))
    return "".join(f"/{part}" for part in reversed(parts)) or "/"


def _holds_plain(value: Any) -> bool:
    """Whether ``value`` is a scalar JSON holds exactly: a plain type, an integer within ±(2^53−1) or a finite
    float."""
    kind = type(value)
    limit = framing.MAX_SAFE_INT
    return (
        kind in _PLAIN
        or (kind is int and -limit <= value <= limit)
        or (kind is float and math.isfinite(value))
    )


def _first_problem(value: dict[str, Any] | list[Any]) -> str | None:
    """What in `value` no JSON text can hold, and where: a key that isn't a string, a value that is no JSON
    type exactly (a tuple, a set, an enum or a subclass of `str` or `int` among them), NaN or Infinity, an
    integer outside ±(2^53−1), or nesting deeper than `framing.MAX_DEPTH`. None when there is nothing. One walk
    with its own stack; a scalar is judged where it is met."""
    stack: list[tuple[Any, int, tuple[Any, ...]]] = [(value, 1, ())]
    while stack:
        item, depth, path = stack.pop()
        if depth > framing.MAX_DEPTH:
            return f"nesting deeper than {framing.MAX_DEPTH} at {_pointer(path)}"
        entries = _entries(item)
        if entries is None:
            return f"a key that isn't a string at {_pointer(path)}"
        for key, child in entries:
            if _holds_plain(child):
                continue
            if type(child) not in _CONTAINERS:
                return f"{_what(child)} at {_pointer((path, key))}"
            stack.append((child, depth + 1, (path, key)))
    return None


def _suspicious(body: bytes) -> bool:
    classed = body.translate(_CLASS_TABLE)
    return any(marker in classed for marker in _MARKERS)


def transport_problem(value: Any, body: bytes) -> ProviderFailure | None:
    """The `provider-protocol-violation` of a received message that breaks protocol section 1's limits, an
    integer past ±(2^53−1) or a number that overflows, whatever the message is and whether or not anything
    reads it (FR-003). `loads_strict` refused nesting and duplicate keys before."""
    if type(value) not in _CONTAINERS or not _suspicious(body):
        return None
    problem = _first_problem(value)
    if problem is None:
        return None
    return host_failure(PROVIDER_PROTOCOL_VIOLATION, f"the message has {problem}")


# ---- judging a message


Judge = Callable[[str, Any], tuple[Any, list[ContractViolation]]]


def _check_only(definition: str, value: Any) -> tuple[Any, list[ContractViolation]]:
    return value, contract.check(definition, value)


def _without(value: Any, fields: frozenset[str]) -> tuple[Any, dict[str, Any]]:
    """`value` with each of `fields` it has as `{}` (a copy of the top level only), and what they held. A
    field that holds no object stays: the schema must see it."""
    if not fields or not isinstance(value, dict):
        return value, {}
    kept = {name: value[name] for name in fields if isinstance(value.get(name), dict)}
    return ({**value, **{name: {} for name in kept}} if kept else value), kept


def _judge_part(
    definition: str, value: Any, fields: frozenset[str], judge: Judge
) -> tuple[Any, list[ContractViolation]]:
    """`judge` on `value` with `fields` left out, and what it returns with them put back as they were."""
    shown, kept = _without(value, fields)
    judged, found = judge(definition, shown)
    if kept and isinstance(judged, dict):
        judged.update({name: held for name, held in kept.items() if name in judged})
    return judged, found


def violation_failure(
    found: list[ContractViolation], what: str, make: Callable[..., ProviderFailure] | None = None
) -> ProviderFailure:
    """The typed failure of `what` breaking the schema, with the schema path (FR-009): by default a received
    message's, `provider-protocol-violation`. The validator's message quotes the provider's value, so it is cut
    to the excerpt bound (`sinks.EXCERPT_BYTES`)."""
    first = found[0]
    return (make or partial(host_failure, PROVIDER_PROTOCOL_VIOLATION))(
        f"{what} breaks the protocol schema at {first.pointer or '/'}: {cap(first.message, EXCERPT_BYTES)}",
        schema_path=first.schema_path,
        pointer=first.pointer,
    )


def judge_envelope(
    value: Any, envelope: str, judge: Judge, *, full: bool, any_method: bool = False
) -> tuple[Any, list[ContractViolation]]:
    """`value` as `envelope`, and the violations. Unless `full`, its payload is left out of the check and put
    back unchanged. With `any_method`, a `method` that is a string the schema doesn't name isn't one of them:
    protocol section 5 drops such a notification and answers such a request with `invalid-request`."""
    fields = frozenset() if full else elided_fields(envelope)
    judged, found = _judge_part(envelope, value, fields, judge)
    if any_method and isinstance(value, dict) and type(value.get("method")) is str:
        found = [violation for violation in found if violation.pointer != "/method"]
    return judged, found


def receive_envelope(
    value: Any, body: bytes, envelope: str, *, any_method: bool = False
) -> tuple[Any, list[ContractViolation]]:
    """A received envelope as the schema's receiver reads it, and its violations; the whole message is judged
    when its bytes could hold what only the whole check finds."""
    return judge_envelope(value, envelope, contract.receive, full=_suspicious(body), any_method=any_method)


def accept_envelope(value: Any, body: bytes, envelope: str, *, any_method: bool = False) -> dict[str, Any]:
    """A received envelope as `receive_envelope` reads it. Raises its `provider-protocol-violation`."""
    judged, found = receive_envelope(value, body, envelope, any_method=any_method)
    if found:
        raise violation_failure(found, f"the {LABELS[envelope]}")
    return judged  # type: ignore[no-any-return]  # an envelope that validates is an object


def _judge_payload(
    message: dict[str, Any], payload: Payload | None, full: bool, judge: Judge
) -> tuple[list[ContractViolation], str]:
    """`judge` on the payload of `message`, which takes the judged payload in its place, and the violations.
    With `full`, the payload's open objects are judged too."""
    if payload is None or payload.field not in message:
        return [], ""
    fields = frozenset() if full else open_fields(payload.definition)
    message[payload.field], found = _judge_part(payload.definition, message[payload.field], fields, judge)
    return found, f"the {payload.field} of "


def accept_payload(
    message: dict[str, Any], body: bytes, envelope: str, payload: Payload | None
) -> dict[str, Any]:
    """The payload of an accepted envelope, judged as the schema's receiver reads it: the properties it doesn't
    define dropped, the rest validated and unchanged. Raises a `provider-protocol-violation` with the schema
    path for a payload that still breaks the schema."""
    accepted = dict(message)
    found, part = _judge_payload(accepted, payload, _suspicious(body), contract.receive)
    if found:
        raise violation_failure(found, f"{part}the {LABELS[envelope]}")
    return accepted


def accept(value: Any, body: bytes, envelope: str, payload: Payload | None) -> dict[str, Any]:
    """An incoming message whole: its transport limits, its envelope, then its payload. Raises the first
    `provider-protocol-violation`."""
    problem = transport_problem(value, body)
    if problem is not None:
        raise problem
    return accept_payload(accept_envelope(value, body, envelope), body, envelope, payload)


def encode(message: dict[str, Any], envelope: str, payload: Payload | None) -> bytes:
    """The body of an outgoing message, checked first: the original value for what JSON can't hold or would
    coerce, then against the schema. Raises a `ProviderFailure` named `invalid-params`, with the schema path
    for a schema violation. Nothing is sent or changed."""
    label = LABELS.get(envelope, envelope)
    problem = _first_problem(message) if type(message) is dict else "no JSON object"
    if problem is not None:
        raise provider_failure("invalid-params", f"the {label} to the provider has {problem}")
    body = framing.dumps(message)
    full = payload is None or _SURROGATE_ESCAPE in body
    _, found = judge_envelope(message, envelope, _check_only, full=full)
    part = ""
    if not found:
        found, part = _judge_payload(dict(message), payload, full, _check_only)
    if found:
        raise violation_failure(
            found, f"{part}the {label} to the provider", partial(provider_failure, "invalid-params")
        )
    return body

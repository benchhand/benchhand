# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One message in each direction: serialised and checked against the published protocol schema (FR-009).

Nothing here restates a shape. `benchhand_provider.contract` validates, and a message is judged as its envelope
(`Request`, `Notification`, `SuccessResponse`, `ErrorResponse`) and its payload (the `params` or `result` of its
method). A receiver drops the properties the schema doesn't define before it validates the rest, and nothing is
coerced. A violation carries the schema path.

A hook's `input` and `output` are open objects: the schema says nothing of what is inside them, so the checks
leave them out and look at the rest. The checks that judge every value, an integer past ±(2^53−1) or a lone
surrogate, run over the whole message only when its bytes could hold one, which a search of the bytes decides.
That keeps the host's cost for a message of 64 KiB under its 5 ms (plan, Performance Goals).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from benchhand_contracts import ContractViolation
from benchhand_provider import contract, framing

from benchhand_core.providers.diagnostics import (
    PROVIDER_PROTOCOL_VIOLATION,
    ProviderFailure,
    host_failure,
    provider_failure,
)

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
LABELS = {
    "Request": "request",
    "Notification": "notification",
    "SuccessResponse": "response",
    "ErrorResponse": "error response",
}
OPEN_PARAMS = "input"
OPEN_RESULT = "output"
CLI_RUN = "cli/run"  # its `input` is a typed object (CliRunInput), which the checks keep


@dataclass(frozen=True)
class Payload:
    """What a method carries: its envelope's payload field, its schema definition and its open field."""

    field: str
    definition: str
    open_field: str | None = None


def params_payload(method: str) -> Payload | None:
    """The params of `method`, or None when the method has none to check."""
    if method == "initialize":
        return Payload("params", "InitializeParams")
    if method in contract.HOOK_METHODS:
        return Payload(
            "params", contract.params_definition(method), None if method == CLI_RUN else OPEN_PARAMS
        )
    if method == "$/progress":
        return Payload("params", "ProgressParams")
    if method == "$/log":
        return Payload("params", "LogParams")
    return None


def result_payload(method: str) -> Payload | None:
    """The result of `method`, or None when it has none to check."""
    if method == "initialize":
        return Payload("result", "InitializeResult")
    if method in contract.HOOK_METHODS:
        return Payload(
            "result", contract.result_definition(method), None if method == CLI_RUN else OPEN_RESULT
        )
    return None


def _suspicious(body: bytes) -> bool:
    classed = body.translate(_CLASS_TABLE)
    return any(marker in classed for marker in _MARKERS)


Judge = Callable[[str, Any], tuple[Any, list[ContractViolation]]]


def _check_only(definition: str, value: Any) -> tuple[Any, list[ContractViolation]]:
    return value, contract.check(definition, value)


def _shell(value: Any, open_field: str | None) -> Any:
    """`value` with its open object swapped for an empty one: a copy of the top level only."""
    if open_field is None or not isinstance(value, dict) or not isinstance(value.get(open_field), dict):
        return value
    return {**value, open_field: {}}


def _judged(
    message: Any, envelope: str, payload: Payload | None, full: bool, judge: Judge
) -> tuple[Any, list[ContractViolation], str]:
    """The message after `judge` has seen its envelope and then its payload, the violations of the first part
    that has any, and a name for that part. With `full` the open objects are judged too."""
    name = f"the {LABELS.get(envelope, envelope)}"
    if payload is None or not isinstance(message, dict) or payload.field not in message:
        stripped, found = judge(envelope, message)
        return stripped, found, name
    original = message[payload.field]
    stripped, found = judge(envelope, message if full else {**message, payload.field: {}})
    if found:
        return stripped, found, name
    open_field = None if full else payload.open_field
    checked, found = judge(payload.definition, _shell(original, open_field))
    stripped[payload.field] = checked
    if open_field is not None and isinstance(checked, dict) and open_field in checked:
        checked[open_field] = original[open_field]
    return stripped, found, f"the {payload.field} of {name}"


def violation_failure(
    found: list[ContractViolation], what: str, make: Callable[..., ProviderFailure] | None = None
) -> ProviderFailure:
    """The typed failure of `what` breaking the schema, with the schema path (FR-009): by default a received
    message's, `provider-protocol-violation`."""
    first = found[0]
    return (make or partial(host_failure, PROVIDER_PROTOCOL_VIOLATION))(
        f"{what} breaks the protocol schema at {first.pointer or '/'}: {first.message}",
        schema_path=first.schema_path,
        pointer=first.pointer,
    )


def encode(message: dict[str, Any], envelope: str, payload: Payload | None) -> bytes:
    """The body of an outgoing message, checked against the schema first. Raises a `ProviderFailure` named
    `invalid-params`, with the schema path, for a message that breaks it. Nothing is sent or changed."""
    try:
        body = framing.dumps(message)
    except (ValueError, TypeError) as exc:
        raise provider_failure("invalid-params", f"the message can't be written as JSON: {exc}") from exc
    full = _suspicious(body)
    _, found, what = _judged(message, envelope, payload, full, _check_only)
    if found:
        raise violation_failure(found, what + " to the provider", partial(provider_failure, "invalid-params"))
    if full and (problem := framing.transport_problem(message)):
        raise provider_failure("invalid-params", f"the {LABELS.get(envelope, envelope)} has {problem}")
    return body


def accept(value: Any, body: bytes, envelope: str, payload: Payload | None) -> dict[str, Any]:
    """An incoming message as the schema's receiver reads it: the properties it doesn't define dropped, the
    rest validated and unchanged. Raises a `ProviderFailure` named `provider-protocol-violation`, with the
    schema path, for a message that still breaks the schema."""
    full = _suspicious(body)
    if full and (problem := framing.transport_problem(value)):
        raise host_failure(PROVIDER_PROTOCOL_VIOLATION, f"the {LABELS.get(envelope, envelope)} has {problem}")
    stripped, found, what = _judged(value, envelope, payload, full, contract.receive)
    if found:
        raise violation_failure(found, what)
    return stripped

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What both sides read from the published provider-protocol contract (ADR-0017, research R4).

Nothing here restates a message shape. The method list, the per-hook params and result definitions and the
numeric error codes come from the packaged ``protocol.schema.json`` and its generated models. Validation is
``benchhand_contracts.violations``. Like :mod:`benchhand_provider.framing`, this module imports nothing else
of the runtime, so the host's connection can import it from the core.
"""

from __future__ import annotations

import copy
import re
from functools import cache
from types import MappingProxyType
from typing import Any

from benchhand_contracts import ContractViolation, UnknownSchemaError, schema_at, violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.provider import protocol_schema
from benchhand_contracts.schema_ids import contract_id

PROTOCOL_SCHEMA_ID = contract_id("provider/protocol.schema.json")
ADDITIONAL_PROPERTIES = "/additionalProperties"


def schema_id(definition: str) -> str:
    """The schema id of one ``$defs`` entry of the protocol contract; the root schema when ``""``."""
    return f"{PROTOCOL_SCHEMA_ID}#/$defs/{definition}" if definition else PROTOCOL_SCHEMA_ID


def check(definition: str, instance: Any) -> list[ContractViolation]:
    """Every violation of ``instance`` against ``$defs/<definition>``; the root schema when ``""``."""
    return violations(schema_id(definition), instance)


def receive(definition: str, instance: Any) -> tuple[Any, list[ContractViolation]]:
    """Check a received value as protocol section 9 says: unknown fields are ignored (FR-009).

    The published schemas describe what a sender may send, so their objects are closed. A receiver drops
    every property a closed object doesn't define, then validates what is left. Nothing is coerced: the
    value keeps its types, and each remaining violation is a :class:`ContractViolation` that carries its
    ``schema_path``. Returns the stripped copy and those violations; ``instance`` itself isn't changed."""
    value = copy.deepcopy(instance)
    while True:
        found = check(definition, value)
        removed = False
        for violation in found:
            if violation.schema_path.endswith(ADDITIONAL_PROPERTIES):
                removed |= _drop_unknown(value, violation)
        if not removed:
            return value, found


def _drop_unknown(value: Any, violation: ContractViolation) -> bool:
    target = _at_pointer(value, violation.pointer)
    if not isinstance(target, dict):
        return False
    try:
        schema = schema_at(violation.schema_path.removesuffix(ADDITIONAL_PROPERTIES))
    except UnknownSchemaError:
        return False
    known = schema.get("properties", {}) if isinstance(schema, dict) else {}
    unknown = [key for key in target if key not in known]
    for key in unknown:
        del target[key]
    return bool(unknown)


def _at_pointer(value: Any, pointer: str) -> Any:
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def to_wire(model: ContractModel) -> Any:
    """A generated model as its JSON value: field aliases, and absent optional fields left out."""
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def envelope(model: type[ContractModel], fields: dict[str, Any]) -> dict[str, Any]:
    """An outgoing message built through its generated envelope model (``Notification``, ``SuccessResponse``
    or ``ErrorResponse``), as its JSON value. Unlike :func:`to_wire`, a field set to ``None`` stays in: the
    ``result`` of ``shutdown`` and the ``id`` of an error that answers no request are explicit nulls."""
    return model.model_validate(fields).model_dump(mode="json", by_alias=True, exclude_unset=True)


@cache
def protocol_version() -> int:
    """The protocol major version the packaged contract describes (``x-protocol-version``)."""
    return int(schema_at(PROTOCOL_SCHEMA_ID)["x-protocol-version"])


@cache
def error_codes() -> MappingProxyType[str, int]:
    """``data.code`` -> JSON-RPC error code, from ``$defs/ErrorCodes``."""
    return MappingProxyType(dict(schema_at(schema_id("ErrorCodes"))["const"]))


METHODS: frozenset[str] = frozenset(method.value for method in protocol_schema.Method)
HOOK_METHODS: frozenset[str] = frozenset(
    method.value
    for method in protocol_schema.Method
    if "/" in method.value and not method.value.startswith("$/")
)


def _pascal(method: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[-/]", method))


def params_definition(method: str) -> str:
    """``kernel/build`` -> ``KernelBuildParams`` (protocol section 4)."""
    return _pascal(method) + "Params"


def result_definition(method: str) -> str:
    """``kernel/build`` -> ``KernelBuildResult`` (protocol section 4)."""
    return _pascal(method) + "Result"


def params_value(method: str, params: Any) -> Any:
    """A hook's checked params as its generated model, for example ``KernelBuildParams``.

    A params definition that is a union of one base model is generated as a root model; the hook gets that
    base model (``HookParamsBase``). ``cli/run`` gets ``CliRunParams``, whose ``input`` is typed."""
    parsed = getattr(protocol_schema, params_definition(method)).model_validate(params)
    return getattr(parsed, "root", parsed)


def hook_method(kind: str, hook_id: str) -> str:
    """The request method of a declared hook: ``<kind>/<id>`` (protocol section 4)."""
    return f"{kind}/{hook_id}"

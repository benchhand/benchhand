# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every message the kit sends, built from the ``examples`` of the published protocol schema (FR-059).

The examples are the packaged ``protocol.examples.json``, which ``tools/gen`` generates from the contract.
A message here is a deep copy of an example with the few fields a case must set: an id, a method, paths, the
features a host offers. Nothing else in the kit writes a message literal, so the contract and the kit can't
drift apart. The invalid messages are the generated ``invalid`` entries themselves (the instance, with an id
and its paths moved onto scratch).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import HookKind

from benchhand_provider.contract import schema_at, schema_id

ADD_UNKNOWN = "add-unknown-property"
"""The one generated mutation a receiver accepts: unknown fields are ignored (protocol section 9)."""
ROOT = "protocol.schema.json"
_GONE: Any = object()


@cache
def _entries() -> dict[str, dict[str, Any]]:
    path = files("benchhand_contracts") / "examples" / "provider" / "protocol.examples.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return {entry["schema_id"].rpartition("/")[2]: entry for entry in cases}


def examples(definition: str) -> tuple[list[Any], list[dict[str, Any]]]:
    """The valid examples of ``$defs/<definition>`` (the root schema for ``ROOT``) and its generated
    invalid mutations, which are shared, not copies."""
    entry = _entries()[definition]
    return entry["valid"], entry["invalid"]


def definitions() -> list[str]:
    """Every definition that has examples, the root schema included."""
    return list(_entries())


class Message(dict[str, Any]):
    """A message that comes from an example: a copy of it, with the entry it was copied from in ``source``.

    ``Session.send`` sends nothing else, so a message written by hand can't reach a provider (FR-059). A copy
    of a message keeps its source."""

    source: tuple[str, str, int] = ("", "", -1)
    """``(definition, "valid" or "invalid", index)``: the ``examples`` entry the message is a copy of."""


def _tag(value: Any, source: tuple[str, str, int]) -> Message:
    message = Message(value)
    message.source = source
    return message


def _valid(definition: str, index: int = 0) -> Message:
    return _tag(copy.deepcopy(examples(definition)[0][index]), (definition, "valid", index))


def valid_examples(definition: str) -> list[Message]:
    """Copies of every valid example of ``$defs/<definition>``, each with its source."""
    return [_valid(definition, index) for index in range(len(examples(definition)[0]))]


def example_at(source: tuple[str, str, int]) -> Any:
    """The ``examples`` entry a message's ``source`` names: a valid example, or an invalid one's instance."""
    definition, kind, index = source
    valid, invalid = examples(definition)
    return valid[index] if kind == "valid" else invalid[index]["instance"]


# Envelopes ----------------------------------------------------------------------------------------


def request(request_id: Any, method: str, params: Any = _GONE) -> Message:
    """A request: the ``Request`` example with its id, its method and, when given, its params replaced."""
    message = _valid("Request")
    message["id"], message["method"] = request_id, method
    if params is _GONE:
        del message["params"]
    else:
        message["params"] = params
    return message


def notification(method: str, params: Any = _GONE) -> Message:
    """A notification: the ``Notification`` example with its method and, when given, its params replaced."""
    message = _valid("Notification")
    message["method"] = method
    if params is _GONE:
        del message["params"]
    else:
        message["params"] = params
    return message


def success(request_id: Any, result: Any = None) -> Message:
    """A response with a result (``null`` by default), from the ``SuccessResponse`` example."""
    message = _valid("SuccessResponse")
    message["id"], message["result"] = request_id, result
    return message


def failure(request_id: Any, code: int, name: str, text: str) -> Message:
    """An error response, from the ``ErrorResponse`` example. ``name`` is the error's ``data.code``."""
    message = _valid("ErrorResponse")
    message["id"] = request_id
    error = message["error"]
    error["code"], error["message"], error["data"]["code"] = code, text, name
    return message


# Params -------------------------------------------------------------------------------------------


def initialize_params(
    *, features: tuple[str, ...], versions: tuple[int, int], limit: int, project_root: str | None
) -> Message:
    """The ``InitializeParams`` example for a host that offers ``features`` and every hook kind, speaks
    ``versions`` (lowest, highest) and proposes ``limit``. ``project_root`` is left out when ``None``."""
    params = _valid("InitializeParams")
    params["minProtocolVersion"], params["protocolVersion"] = versions
    capabilities = params["capabilities"]
    capabilities["hooks"], capabilities["features"] = [kind.value for kind in HookKind], list(features)
    params["limits"]["maxMessageBytes"] = limit
    if project_root is None:
        del params["projectRoot"]
    else:
        params["projectRoot"] = project_root
    return params


def max_in_flight() -> int:
    """What the host proposes as ``maxInFlight``: the example's, which is the host's cap."""
    return int(_valid("InitializeParams")["limits"]["maxInFlight"])


def hook_params(method: str, project_root: str, out_dir: str, input_value: dict[str, Any] | None) -> Message:
    """The ``HookParamsBase`` example moved onto ``project_root`` and ``out_dir``. Its ``input`` is
    ``input_value``, else the input of the ``Request`` example for ``method``, else empty."""
    params = _valid("HookParamsBase")
    params["projectRoot"], params["outDir"] = project_root, out_dir
    params["input"] = copy.deepcopy(input_value) if input_value is not None else default_input(method)
    return params


def expand(value: Any, names: dict[str, str]) -> Any:
    """``value`` with each ``${name}`` of ``names`` replaced in every string, however deep; another ``${...}``
    stays as written. The result is a copy."""
    if isinstance(value, str):
        for name, text in names.items():
            value = value.replace("${" + name + "}", text)
        return value
    if isinstance(value, list):
        return [expand(item, names) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, names) for key, item in value.items()}
    return value


def default_input(method: str) -> dict[str, Any]:
    """The ``input`` the ``Request`` example for ``method`` carries, or an empty one."""
    for example in examples("Request")[0]:
        if example["method"] == method:
            return copy.deepcopy(example["params"]["input"])
    return {}


def cancel_params(request_id: Any) -> Message:
    """The ``CancelParams`` example for ``request_id``."""
    params = _valid("CancelParams")
    params["id"] = request_id
    return params


# Invalid messages ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Invalid:
    """One generated invalid example: where it came from, and the instance."""

    definition: str
    index: int
    """The position in the definition's ``invalid`` list."""
    mutation: str
    pointer: str
    instance: Any
    source: Any
    """The valid example this mutation was generated from."""

    @property
    def key(self) -> tuple[str, int]:
        return (self.definition, self.index)

    @property
    def tolerated(self) -> bool:
        """A receiver ignores an unknown field, so it accepts this one (protocol section 9), unless the
        definition is a map, whose keys are the sender's and which has no unknown field to drop."""
        return self.mutation == ADD_UNKNOWN and not _is_map(self.definition)

    def describe(self) -> str:
        return f"{self.definition} with {self.mutation} {self.pointer}"


def _is_map(definition: str) -> bool:
    """Whether ``$defs/<definition>`` is a map: its ``additionalProperties`` is a schema, or its
    ``propertyNames`` are constrained. The generated unknown-property mutation of its example is refused for
    its key, and a receiver can't mend that by dropping it."""
    schema = schema_at(schema_id("" if definition == ROOT else definition))
    return isinstance(schema, dict) and (
        isinstance(schema.get("additionalProperties"), dict) or "propertyNames" in schema
    )


def invalid_examples() -> list[Invalid]:
    """Every invalid example of the published schema, in file order."""
    found = []
    for definition in definitions():
        valid, invalid = examples(definition)
        for index, entry in enumerate(invalid):
            found.append(
                Invalid(
                    definition,
                    index,
                    entry["mutation"],
                    entry["pointer"],
                    _tag(copy.deepcopy(entry["instance"]), (definition, "invalid", index)),
                    _tag(copy.deepcopy(valid[entry["example"]]), (definition, "valid", entry["example"])),
                )
            )
    return found

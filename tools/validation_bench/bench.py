# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What validating one protocol message costs, in microseconds.

Run ``uv run python tools/validation_bench/bench.py``. The messages are the valid and the invalid examples of
``provider/protocol.schema.json``, each judged ``ITERATIONS`` times. ``violations`` is the call the runtime
makes; the other two rows are the engines alone, without its walk for NaN, lone surrogates and non-JSON containers
and without its findings: ``jsonschema`` as the engine before jsonschema-rs, and jsonschema-rs.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import jsonschema_rs
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import _registry  # the packaged contracts, as the validator reads them
from jsonschema import Draft202012Validator

PROTOCOL = contract_id("provider/protocol.schema.json")
ITERATIONS = 200


def _messages() -> tuple[list[Any], list[Any]]:
    """The valid examples of the protocol's message shapes, and an invalid one made of each by dropping a key."""
    registry = _registry()
    valid: list[Any] = []
    for name, shape in registry.contents(PROTOCOL)["$defs"].items():
        valid.extend((f"{PROTOCOL}#/$defs/{name}", example) for example in shape.get("examples", []))
    invalid = [
        (schema_id, {key: value for key, value in list(ex.items())[1:]})
        for schema_id, ex in valid
        if isinstance(ex, dict) and ex
    ]
    return valid, invalid


def _microseconds(judge: Callable[[str, Any], object], messages: list[Any]) -> float:
    started = time.perf_counter()
    for _ in range(ITERATIONS):
        for schema_id, instance in messages:
            judge(schema_id, instance)
    return (time.perf_counter() - started) / (ITERATIONS * len(messages)) * 1e6


def main() -> None:
    registry = _registry()
    valid, invalid = _messages()
    python_engine = {
        schema_id: Draft202012Validator({"$ref": schema_id}, registry=registry)
        for schema_id in {schema_id for schema_id, _ in valid}
    }
    resources = [(uri, registry.contents(uri)) for uri in registry]
    rust_registry = jsonschema_rs.Registry(resources, draft=jsonschema_rs.Draft202012)
    rust_engine = {
        schema_id: jsonschema_rs.Draft202012Validator({"$ref": schema_id}, registry=rust_registry)
        for schema_id in python_engine
    }
    rows = [
        ("violations(), valid messages", lambda s, i: violations(s, i), valid),
        ("violations(), invalid messages", lambda s, i: violations(s, i), invalid),
        ("jsonschema is_valid, valid", lambda s, i: python_engine[s].is_valid(i), valid),
        ("jsonschema-rs is_valid, valid", lambda s, i: rust_engine[s].is_valid(i), valid),
    ]
    print(f"{len(valid)} valid and {len(invalid)} invalid messages, {ITERATIONS} iterations each")
    for label, judge, messages in rows:
        print(f"{label:34} {_microseconds(judge, messages):9.1f} us")


if __name__ == "__main__":
    main()

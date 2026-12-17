# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What core's outbound validation of a tool result costs, in microseconds.

Run ``uv run python tools/validation_bench/outbound.py``. For three tools' bundled output schemas it runs what
``ContractValidation.outbound`` runs for a result, over a registry made once per tool, as the step makes it: the
check of the result (``output_violations``) and, for a result that breaks its contract, the classification passes
and the repair candidates that follow (``_classified``, ``_repairs``, ``_first_valid``). The valid result is the
common case; the broken one has a payload that no tool returns.

Run it on a commit before and after a change of the validator to compare them; the first call of each row is
timed apart as the cost of a validator that isn't compiled yet.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from importlib.resources import files
from typing import Any

from benchhand_core.middleware import Envelope
from benchhand_core.middleware.validation import _classified, _first_valid, _repairs, _ToolContract
from pydantic import BaseModel
from referencing import Registry
from referencing.jsonschema import DRAFT202012

TOOLS = ("jobs.status", "evidence.assess", "selection.assess")
ITERATIONS = 200
VALID: dict[str, Any] = {
    "status": "ok",
    "verdict": "pass",
    "warm": False,
    "warm_reason": "the provider started cold",
    "findings": [],
    "next_actions": [],
}
BROKEN: dict[str, Any] = {**VALID, "payload": {"no_such_field": 1}}


def _contract(tool: str) -> _ToolContract:
    schema = json.loads(
        (files("benchhand_contracts") / "tools" / f"{tool}.output.schema.json").read_text("utf-8")
    )
    registry = Registry().with_resource(schema["$id"], DRAFT202012.create_resource(copy.deepcopy(schema)))
    return _ToolContract("", BaseModel, schema["$id"], registry)


def outbound(contract: _ToolContract, wire: dict[str, Any], tool: str) -> int:
    """The work of ``ContractValidation.outbound`` for ``wire``; the number of violations the check found."""
    found = contract.output_violations(wire)
    if found:
        envelope = Envelope.model_validate(wire)
        owners: list[str | None] = [None] * len(envelope.findings)
        broken = _classified(wire, found, owners, contract, tool)
        _first_valid(contract, _repairs(envelope, owners, broken))
    return len(found)


def _microseconds(work: Callable[[], object]) -> float:
    started = time.perf_counter()
    for _ in range(ITERATIONS):
        work()
    return (time.perf_counter() - started) / ITERATIONS * 1e6


def main() -> None:
    for tool in TOOLS:
        contract = _contract(tool)
        for label, wire in (("valid", VALID), ("broken payload", BROKEN)):
            started = time.perf_counter()
            found = outbound(contract, wire, tool)
            first = (time.perf_counter() - started) * 1e6
            steady = _microseconds(lambda c=contract, w=wire, t=tool: outbound(c, w, t))
            print(
                f"{tool:18} {label:15} {found} violations  first call {first:9.0f} us  steady {steady:9.1f} us"
            )


if __name__ == "__main__":
    main()

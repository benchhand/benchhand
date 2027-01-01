# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a check result keeps the published ``process/check-result`` contract (bead bhn-po3d4).

The generated ``CheckResult`` model leaves out the schema's ``if``, ``then`` and ``dependentRequired``, so a result
with a ``limit`` and no ``measured`` value, or ``not_applicable`` with no reason, passes the model and only the
schema refuses it. The build's ``checks.json`` (a ``store/checks`` document, judged whole, which holds each result by
``$ref``) and the save's (a bare array of results, judged result by result) are two files, each written by its own
code. Both give the reason of a refusal here, so it is one rule."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from benchhand_contracts import ContractViolation, violations
from benchhand_contracts.schema_ids import contract_id

__all__ = ["CHECK_RESULT_SCHEMA", "breach_reason", "first_breach"]

CHECK_RESULT_SCHEMA = contract_id("process/check-result.schema.json")


def breach_reason(breach: ContractViolation) -> str:
    """What ``breach`` says is broken, without quoting the value: the keyword that failed, or, where no schema
    keyword judged the value (a non-finite number), the fixed message that names the rule."""
    keyword = breach.schema_path.rsplit("/", 1)[-1]
    return f"{keyword} isn't met" if keyword else breach.message


def first_breach(wires: Sequence[Any]) -> ContractViolation | None:
    """The first way a result of ``wires`` breaks the check-result contract, its pointer from the array of
    ``wires``, such as ``/2/limit``; None when each keeps it."""
    for index, wire in enumerate(wires):
        found = violations(CHECK_RESULT_SCHEMA, wire)
        if found:
            first = found[0]
            return ContractViolation(
                first.schema_id, f"/{index}{first.pointer}", first.schema_path, first.message, first.missing
            )
    return None

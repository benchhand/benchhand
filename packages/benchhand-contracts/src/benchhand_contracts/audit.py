# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``AuditEntry``: the generated model of ``schemas/tool/audit.schema.json`` that also checks the schema's own
rules when it is built.

datamodel-code-generator turns the schema's ``oneOf`` of ``tool`` and ``unknown_tool`` into an ordinary union
whose branches each admit the other's field, and drops its ``dependentRequired`` and ``allOf``. So the
generated ``BenchhandAuditEntryProvisional`` accepts an entry with both a tool and ``unknown_tool``, a reason code
on an entry that isn't refused, or a pending entry without its job. This subclass runs the published schema on
every entry's wire-form input through ``SchemaCheckedModel``, so no entry that breaks the contract is written
(ADR-0017: every boundary validates at runtime), and the writer takes the line from ``to_wire_json``."""

from __future__ import annotations

from typing import ClassVar, Self

from pydantic import model_validator

from .checked import ContractRefusal, SchemaCheckedModel
from .models.tool.audit_schema import BenchhandAuditEntryProvisional
from .validation import ContractViolation

AUDIT_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/tool/audit.schema.json"


class AuditEntry(SchemaCheckedModel, BenchhandAuditEntryProvisional):
    """An audit entry, refused with a ``ContractRefusal`` unless it matches the published schema and its
    ``reason_code`` is the first of its ``finding_codes``."""

    published_schema_id: ClassVar[str] = AUDIT_SCHEMA_ID

    @model_validator(mode="after")
    def _reason_code_is_the_first_finding_code(self) -> Self:
        # The schema can't compare two fields, so this producer rule is checked here, after the schema check.
        # The refusal names the field and the rule, never a value.
        entry = self.root
        if entry.reason_code is not None and entry.reason_code != entry.finding_codes[0]:
            rule = ContractViolation(AUDIT_SCHEMA_ID, "/reason_code", "", "first of finding_codes")
            raise ContractRefusal(AUDIT_SCHEMA_ID, [rule])
        return self

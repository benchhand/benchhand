# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``VerificationRow``: the generated model of ``schemas/record/verification-row.schema.json`` that also checks
the schema's own rules when it is built.

datamodel-code-generator drops the schema's ``allOf`` of ``if``/``then`` rules, so the generated
``BenchhandVerificationMatrixRowDesignVerificationCsv`` accepts a ``not_applicable`` row with neither a reason nor a
decision, or a ``waived`` row without both. This subclass runs the published schema on every row it builds, so
no row that breaks the contract leaves the process (ADR-0017: every boundary validates at runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.record.verification_row_schema import BenchhandVerificationMatrixRowDesignVerificationCsv

VERIFICATION_ROW_SCHEMA_ID = (
    "https://benchhand.github.io/benchhand/contracts/record/verification-row.schema.json"
)


class VerificationRow(SchemaCheckedModel, BenchhandVerificationMatrixRowDesignVerificationCsv):
    """A verification matrix row, refused with a ``ContractRefusal`` unless it matches the published
    schema. A blank reason or decision cell reads back as null, and the schema counts a null one as absent."""

    published_schema_id: ClassVar[str] = VERIFICATION_ROW_SCHEMA_ID

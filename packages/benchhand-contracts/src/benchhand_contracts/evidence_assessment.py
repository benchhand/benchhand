# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``EvidenceAssessment``: the generated model of ``schemas/record/evidence-assessment.schema.json`` that also
checks the schema's own rules when it is built, among them those of every finding in its ``findings``.

``findings`` holds items of ``common/finding.schema.json``. datamodel-code-generator drops that schema's ``not``,
``if``/``then`` and ``dependentRequired`` rules, so the generated
``evidence_assessment_schema.EvidenceAssessment`` accepts a nested finding that names both a path and an
argument, names neither and no subject, or gives a line without a path. This subclass runs the published
schema on every assessment it builds, so no finding that breaks the contract leaves the process inside one
(ADR-0017: every boundary validates at runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.record import evidence_assessment_schema

EVIDENCE_ASSESSMENT_SCHEMA_ID = (
    "https://benchhand.github.io/benchhand/contracts/record/evidence-assessment.schema.json"
)


class EvidenceAssessment(SchemaCheckedModel, evidence_assessment_schema.EvidenceAssessment):
    """An evidence assessment, refused with a ``ContractRefusal`` unless it matches the published schema."""

    published_schema_id: ClassVar[str] = EVIDENCE_ASSESSMENT_SCHEMA_ID

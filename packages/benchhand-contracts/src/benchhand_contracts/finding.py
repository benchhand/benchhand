# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``Finding``: the generated model of ``schemas/common/finding.schema.json`` that also checks the schema's
own rules when it is built.

datamodel-code-generator drops the schema's ``not``, ``if``/``then`` and ``dependentRequired`` rules, so the
generated ``finding_schema.Finding`` accepts a finding that names both a path and an argument, a path and a
host_path, neither and no subject, or a pointer, line or column without what it needs. This subclass runs
the published schema on every finding it builds, so no finding that breaks the contract leaves the process
(ADR-0017: every boundary validates at runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.common import finding_schema
from .schema_ids import contract_id

FINDING_SCHEMA_ID = contract_id("common/finding.schema.json")


class Finding(SchemaCheckedModel, finding_schema.Finding):
    """A finding, refused with a ``ContractRefusal`` unless it matches the published schema."""

    published_schema_id: ClassVar[str] = FINDING_SCHEMA_ID

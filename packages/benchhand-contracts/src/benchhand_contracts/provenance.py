# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``ProvenanceStamp``: the generated model of ``schemas/tool/provenance.schema.json`` that also checks the
schema's own rules when it is built.

datamodel-code-generator turns the schema's ``oneOf`` of ``tool`` and ``unknown_tool`` into the generated
``BenchhandProvenanceStampProvisional``, an ordinary union whose branches each admit the other's field, and drops
its ``dependentRequired``. So the generated model accepts a stamp with both a tool and ``unknown_tool``, a known
tool without its contracts, or an unknown one with contracts. This subclass runs the published schema on every
stamp it builds, so no stamp that breaks the contract leaves the process (ADR-0017: every boundary validates
at runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.tool.provenance_schema import BenchhandProvenanceStampProvisional

PROVENANCE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/tool/provenance.schema.json"


class ProvenanceStamp(SchemaCheckedModel, BenchhandProvenanceStampProvisional):
    """A provenance stamp, refused with a ``ContractRefusal`` unless it matches the published
    schema."""

    published_schema_id: ClassVar[str] = PROVENANCE_SCHEMA_ID

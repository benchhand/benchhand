# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``SealIntent``: the generated model of ``schemas/record/seal-intent.schema.json`` that also checks the
schema's own rules when it is built.

datamodel-code-generator drops the schema's ``not`` rules and its ``uniqueItems``, so the generated
``seal_intent_schema.SealIntent`` accepts a carried check of kind ``versions``, a subject of ``.`` or
``..``, or the same carried check twice. This subclass runs the published schema on every seal intent it
builds, so no intent that breaks the contract leaves the process (ADR-0017: every boundary validates at
runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.record import seal_intent_schema

SEAL_INTENT_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/record/seal-intent.schema.json"


class SealIntent(SchemaCheckedModel, seal_intent_schema.SealIntent):
    """A seal intent, refused with a ``ContractRefusal`` unless it matches the published schema."""

    published_schema_id: ClassVar[str] = SEAL_INTENT_SCHEMA_ID

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``ProviderManifest``: the generated model of ``schemas/provider/manifest.schema.json`` that also checks the
schema's own rules when it is built.

datamodel-code-generator drops the ``not`` rules, such as the one of ``Common.Finding.ProjectPath`` and the control
character rule of ``HttpsUrl``, and the ``uniqueItems`` of the freecad environment's ``addons``, and it admits a
``null`` for every optional field. So the generated ``Manifest`` accepts a lock path with a ``..``
segment or a drive letter, the same addon listed twice, a pinned file's url with a control character and a null
``files`` list. This subclass runs the published schema on every manifest it builds, so no manifest that breaks
the contract leaves the process (ADR-0017: every boundary validates at runtime)."""

from __future__ import annotations

from typing import ClassVar

from .checked import SchemaCheckedModel
from .models.provider.manifest_schema import Manifest
from .schema_ids import contract_id

PROVIDER_MANIFEST_SCHEMA_ID = contract_id("provider/manifest.schema.json")


class ProviderManifest(SchemaCheckedModel, Manifest):
    """A provider manifest, refused with a ``ContractRefusal`` unless it matches the published
    schema."""

    published_schema_id: ClassVar[str] = PROVIDER_MANIFEST_SCHEMA_ID

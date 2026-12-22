# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-contracts: models and validators generated from contracts/ (ADR-0017).

The stable API:

- ``validate(schema_id, instance)`` raises ``ContractViolation`` when an instance doesn't match the
  contract with that ``$id``, and ``UnknownSchemaError`` when no packaged contract has the id.
  ``violations(schema_id, instance)`` returns every violation instead, the one ``validate`` raises first.
  ``schema_at(schema_id)`` returns a copy of the packaged schema or subschema at that id and fragment.
- ``benchhand_contracts.models.<dir>.<name>_schema`` holds the pydantic models of the packaged schema
  ``schemas/<dir>/<name>.schema.json``, for example ``benchhand_contracts.models.provider.protocol_schema``.
  The schema is generated from the TypeSpec source ``contracts/<dir>/<name>.tsp`` in the repository.
- ``SchemaCheckedModel`` is the one base of the wrappers below. Building a wrapper runs the published schema on
  its wire-form input before pydantic coerces it. A break raises ``ContractRefusal``, a ``ValueError`` that
  names only redacted pointers and rules, never a value. ``to_wire()`` gives the instance with only the fields
  that were given.
- ``Finding`` is the model of the packaged schema ``schemas/common/finding.schema.json``. Building one checks
  the schema's rules the generated model can't express, and raises ``ContractRefusal`` on a break.
- ``Envelope`` is the model of the packaged schema ``schemas/envelope/envelope.schema.json``, checked the same way.
- ``EvidenceAssessment`` is the model of the packaged schema ``schemas/record/evidence-assessment.schema.json``,
  checked the same way, so a finding in its ``findings`` is held to ``common/finding.schema.json``. So is one in
  an ``Envelope``.
- ``ProvenanceStamp`` is the model of the packaged schema ``schemas/tool/provenance.schema.json``, checked the
  same way.
- ``SealIntent`` is the model of the packaged schema ``schemas/record/seal-intent.schema.json``, checked the
  same way.
- ``VerificationRow`` is the model of the packaged schema ``schemas/record/verification-row.schema.json``,
  checked the same way.
- ``ProviderManifest`` is the model of the packaged schema ``schemas/provider/manifest.schema.json``, checked the
  same way.
- ``AuditEntry`` is the model of the packaged schema ``schemas/tool/audit.schema.json``, checked the same way.
  Its ``AuditSettings`` needs no check of its own, so it is the generated
  ``benchhand_contracts.models.tool.audit_schema.AuditSettings``.
- ``kernel_tree_bounds(tree)`` returns why a kernel export tree breaks its depth or node bound, the
  ``x-max-depth`` and ``x-max-nodes`` annotations of ``provider/protocol.schema.json``'s ``ExportTreeNode``, or
  None. JSON Schema can't count either, so the host calls it before dispatch and the provider on receipt.
  ``kernel_tree_limits()`` gives the two bounds, ``(max_depth, max_nodes)``, to a builder that counts first.

The schemas ship as package data in ``benchhand_contracts/schemas`` and the conformance fixtures in
``benchhand_contracts/examples``, so an installed wheel needs no repository checkout.
"""

from .audit import AuditEntry
from .checked import ContractRefusal, SchemaCheckedModel
from .envelope import Envelope
from .evidence_assessment import EvidenceAssessment
from .finding import Finding
from .kernel_tree import kernel_tree_bounds, kernel_tree_limits
from .provenance import ProvenanceStamp
from .provider_manifest import ProviderManifest
from .seal_intent import SealIntent
from .validation import ContractViolation, UnknownSchemaError, schema_at, validate, violations
from .verification_row import VerificationRow

__all__ = [
    "AuditEntry",
    "ContractRefusal",
    "ContractViolation",
    "Envelope",
    "EvidenceAssessment",
    "Finding",
    "ProvenanceStamp",
    "ProviderManifest",
    "SchemaCheckedModel",
    "SealIntent",
    "UnknownSchemaError",
    "VerificationRow",
    "kernel_tree_bounds",
    "kernel_tree_limits",
    "schema_at",
    "validate",
    "violations",
]

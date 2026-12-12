# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The middleware of the tool contract (spec 011): descriptor checks, and the chain every tool call passes."""

from benchhand_core.middleware.audit import AuditStep
from benchhand_core.middleware.build import BodyFactory, RunInputs, build_chain
from benchhand_core.middleware.cache import Cache
from benchhand_core.middleware.chain import BoundTool, Chain, ChainSlots, PlaceholderBody, ToolBody
from benchhand_core.middleware.containment import InputOutsideRoots, NamedRoot
from benchhand_core.middleware.finaliser import ChainResultFinaliser
from benchhand_core.middleware.parse import ArgumentsRefused, parse_arguments
from benchhand_core.middleware.policy import (
    PolicyStep,
    StageAllowed,
    StageCheck,
    StageCheckUnavailable,
    StageDecision,
    StageRefused,
)
from benchhand_core.middleware.provenance import ProvenanceStep, ProviderHost, RegisteredProvider
from benchhand_core.middleware.registry import RegistryRefused, ToolRegistry, ToolSchemas
from benchhand_core.middleware.step import (
    CallContext,
    CallFacts,
    CallState,
    Envelope,
    InputDigestMismatch,
    InputHandle,
    JsonObject,
    RefusedArgument,
    ReportedInput,
    Step,
    Surface,
    ToolReport,
    ValidationStep,
)
from benchhand_core.middleware.telemetry import TELEMETRY_FIELDS, Telemetry, TelemetryRecord
from benchhand_core.middleware.validation import ContractValidation, InputModelMissing, ToolContractsMissing

__all__ = [
    "TELEMETRY_FIELDS",
    "ArgumentsRefused",
    "AuditStep",
    "BodyFactory",
    "BoundTool",
    "PlaceholderBody",
    "Cache",
    "CallContext",
    "CallFacts",
    "CallState",
    "Chain",
    "ChainResultFinaliser",
    "ChainSlots",
    "ContractValidation",
    "Envelope",
    "InputDigestMismatch",
    "InputHandle",
    "InputModelMissing",
    "InputOutsideRoots",
    "JsonObject",
    "NamedRoot",
    "PolicyStep",
    "ProvenanceStep",
    "ProviderHost",
    "RefusedArgument",
    "RegisteredProvider",
    "RegistryRefused",
    "ReportedInput",
    "RunInputs",
    "StageAllowed",
    "StageCheck",
    "StageCheckUnavailable",
    "StageDecision",
    "StageRefused",
    "Step",
    "Surface",
    "Telemetry",
    "TelemetryRecord",
    "ToolBody",
    "ToolContractsMissing",
    "ToolRegistry",
    "ToolReport",
    "ToolSchemas",
    "ValidationStep",
    "build_chain",
    "parse_arguments",
]

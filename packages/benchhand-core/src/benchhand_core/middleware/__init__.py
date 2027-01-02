# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The middleware of the tool contract (spec 011): descriptor checks, and the chain every tool call passes."""

from benchhand_core.middleware.audit import AuditStep
from benchhand_core.middleware.build import BodyFactory, RunInputs, build_chain
from benchhand_core.middleware.cache import Cache
from benchhand_core.middleware.chain import (
    BoundTool,
    Chain,
    ChainSlots,
    LimitsRefused,
    PlaceholderBody,
    ToolBody,
)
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
    InputNotReserved,
    JsonObject,
    RefusedArgument,
    ReportedInput,
    Step,
    Surface,
    ToolReport,
    ValidationStep,
    stampable,
)
from benchhand_core.middleware.telemetry import TELEMETRY_FIELDS, Telemetry, TelemetryRecord
from benchhand_core.middleware.validation import ContractValidation, InputModelMissing, ToolContractsMissing
from benchhand_core.tools.ports import (
    OPEN_BUILD_KEY_PREFIX,
    BindRefused,
    BoundProject,
    ClientState,
    JobServicePort,
    JobServiceShuttingDown,
    JobServiceUnavailable,
    JournalReadPort,
    NoClientState,
    NoJobService,
    NoQueuedBuilds,
    OneShotSession,
    ProjectBinding,
    ProjectSession,
    QueuedBuilds,
    ServerSession,
    open_build_key,
)

__all__ = [
    "TELEMETRY_FIELDS",
    "ArgumentsRefused",
    "AuditStep",
    "BindRefused",
    "BodyFactory",
    "BoundProject",
    "BoundTool",
    "Cache",
    "CallContext",
    "CallFacts",
    "CallState",
    "Chain",
    "ChainResultFinaliser",
    "ChainSlots",
    "LimitsRefused",
    "ClientState",
    "ContractValidation",
    "Envelope",
    "InputDigestMismatch",
    "InputHandle",
    "InputModelMissing",
    "InputNotReserved",
    "InputOutsideRoots",
    "JobServicePort",
    "JobServiceShuttingDown",
    "JobServiceUnavailable",
    "JournalReadPort",
    "JsonObject",
    "NamedRoot",
    "NoClientState",
    "NoJobService",
    "NoQueuedBuilds",
    "OPEN_BUILD_KEY_PREFIX",
    "OneShotSession",
    "ServerSession",
    "PlaceholderBody",
    "PolicyStep",
    "ProjectBinding",
    "ProjectSession",
    "ProvenanceStep",
    "QueuedBuilds",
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
    "open_build_key",
    "parse_arguments",
    "stampable",
]

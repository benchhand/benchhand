# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host side of the provider runtime (spec 010)."""

from __future__ import annotations

from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.calls import HookOutcome, PendingCall, call_hook, start_provider
from benchhand_core.providers.connection import Connection, HookRequest
from benchhand_core.providers.deadlines import DeadlinePolicy, Deadlines, SettingsRefused
from benchhand_core.providers.diagnostics import HOST_DIAGNOSTICS, ProviderFailure
from benchhand_core.providers.findings import failure_finding, failure_findings
from benchhand_core.providers.host import PinnedDistribution, Preflight, ProviderHost
from benchhand_core.providers.inputs import InputFile, InputRoots, OpenedInputs
from benchhand_core.providers.inspection import InspectedLocation, Inspection, ProviderInspection
from benchhand_core.providers.process import ProviderProcess, StderrRing, provider_environment
from benchhand_core.providers.residency import LeasedCall, ManagedProvider, ProviderLease, ProviderUse

__all__ = [
    "HOST_DIAGNOSTICS",
    "Connection",
    "DeadlinePolicy",
    "Deadlines",
    "HookOutcome",
    "HookRequest",
    "InputFile",
    "InputRoots",
    "InspectedLocation",
    "Inspection",
    "LeasedCall",
    "ManagedProvider",
    "OpenedInputs",
    "PendingCall",
    "PinnedDistribution",
    "Preflight",
    "ProviderFailure",
    "ProviderHost",
    "ProviderInspection",
    "ProviderLease",
    "ProviderProcess",
    "ProviderUse",
    "SettingsRefused",
    "StderrRing",
    "VerifiedArtifact",
    "call_hook",
    "failure_finding",
    "failure_findings",
    "provider_environment",
    "start_provider",
    "verify_artifacts",
]

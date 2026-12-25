# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inspection of the discovered providers: what ``ProviderHost.inspect()`` returns (spec 010, FR-036, FR-045,
FR-074; research R13; critique C5; ledger 009-M6).

The inspection reports what discovery already read and validated, and each provider's environment state as the
warmer holds it. It starts no provider process, installs, downloads and builds nothing, and reads no manifest at a
location the loader didn't authorize (SC-009). Spec 009's ``env.doctor`` presents it.

- Each discovered provider is reported with its source, kinds, hooks, external needs, kept ``cli`` entries and the
  findings about it, and whether it is runnable, unselected or refused by a name collision. An unselected provider
  carries ``provider.unselected`` with the fix of naming it in ``providers.select``; a refused one carries its
  ``provider.name_collision``.
- The environment state is the warm-up state, one of ``missing``, ``running`` with its progress, ``stopped`` or
  ``finished``, and apart from it the availability and the failure (``EnvironmentState``).
- Each location on the loader's unauthorized list is reported with its reason and its fix.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.manifest_schema import CliItem
from benchhand_contracts.models.provider.protocol_schema import Needs

from benchhand_core.config.providers import UnauthorizedLocation
from benchhand_core.providers.discovery import (
    NAME_COLLISION,
    DiscoveredProvider,
    Discovery,
    Source,
    select_fix,
    unauthorized_fix,
)
from benchhand_core.providers.environments.key import pinned_files
from benchhand_core.providers.environments.warmer import EnvironmentState

Authorization = Literal["runnable", "unselected", "refused"]
"""``runnable``: authorized and selected. ``unselected``: authorized, but ``providers.select`` doesn't name it, so
it is inert (FR-074). ``refused``: a name collision refused it (FR-043); its environment reads ``missing`` and
``unavailable``, whatever the provider of that name that won has."""

StateOf = Callable[[str], EnvironmentState]
"""A provider's environment state by name, read without starting anything."""


@dataclass(frozen=True)
class ProviderInspection:
    """One discovered provider as the inspection reports it. ``hooks`` are ``<kind>/<id>``; ``cli`` holds the
    entries discovery kept (FR-053)."""

    name: str
    version: str
    source: Source
    label: str
    """How a finding names the source: never a host path (FR-065)."""
    authorization: Authorization
    kinds: tuple[str, ...]
    hooks: tuple[str, ...]
    environment: EnvironmentState
    environment_kind: str
    """The manifest's ``environment.kind``: ``uv``, ``freecad`` or ``system``."""
    builds_environment: bool
    """Whether the host builds an environment for it: a ``uv`` provider, or a ``freecad`` one that lists pinned
    files. A ``system`` provider, and a ``freecad`` one with no files, have none to build."""
    needs: Needs
    cli: tuple[CliItem, ...]
    findings: tuple[Finding, ...]
    warm_gap: str | None = None
    """Why ``env.warm`` builds nothing for an environment the host does build when the provider starts, or None when
    the warm-up builds it or the provider has none. A ``freecad`` provider that names a lock or lists pinned files is
    built at its start, under the FreeCAD found then, so the warm-up can't build it: it is neither warmed nor ready."""


@dataclass(frozen=True)
class InspectedLocation:
    """A location the loader didn't authorize, with its reason (``location.reason``) and its fix (FR-074)."""

    location: UnauthorizedLocation
    fix: str


@dataclass(frozen=True)
class Inspection:
    """What ``ProviderHost.inspect()`` returns: every discovered manifest, the runnable providers first, then the
    unselected ones, then those a name collision refused; the unauthorized locations; and every finding of
    discovery."""

    providers: tuple[ProviderInspection, ...]
    unauthorized: tuple[InspectedLocation, ...]
    findings: tuple[Finding, ...]


def inspect_discovery(discovery: Discovery, state_of: StateOf) -> Inspection:
    """The inspection of ``discovery``, with each provider's environment state from ``state_of``. Starts nothing."""
    providers = [
        *(_inspected(each, "runnable", discovery, state_of) for each in discovery.providers),
        *(_inspected(each, "unselected", discovery, state_of) for each in discovery.unselected),
        *(_inspected(each, "refused", discovery, _not_available) for each in discovery.refused),
    ]
    locations = tuple(InspectedLocation(item, unauthorized_fix(item)) for item in discovery.unauthorized)
    return Inspection(tuple(providers), locations, discovery.findings)


def _inspected(
    provider: DiscoveredProvider, authorization: Authorization, discovery: Discovery, state_of: StateOf
) -> ProviderInspection:
    manifest = provider.manifest
    shared = (
        finding
        for finding in discovery.findings
        if finding.code == NAME_COLLISION and finding.subject == provider.name
    )
    findings = [*provider.findings, *shared]
    if authorization == "unselected":
        findings.append(_unselected_finding(provider.name))
    return ProviderInspection(
        name=provider.name,
        version=manifest.version,
        source=provider.source,
        label=provider.label,
        authorization=authorization,
        kinds=tuple(kind.value for kind in manifest.kinds),
        hooks=tuple(f"{hook.kind.value}/{hook.id}" for hook in manifest.hooks),
        environment=state_of(provider.name),
        environment_kind=manifest.environment.kind,
        builds_environment=manifest.environment.kind == "uv" or bool(pinned_files(manifest)),
        needs=manifest.needs,
        cli=provider.cli,
        findings=tuple(findings),
        warm_gap=_warm_gap(provider),
    )


FREECAD_WARM_GAP = "the warm-up builds no freecad environment: it is built when the provider starts, under the FreeCAD found then"
"""The ``warm_gap`` of a ``freecad`` provider with an environment."""


def _warm_gap(provider: DiscoveredProvider) -> str | None:
    manifest = provider.manifest
    if manifest.environment.kind != "freecad":
        return None
    has_lock = getattr(manifest.environment, "lock", None) is not None
    return FREECAD_WARM_GAP if has_lock or pinned_files(manifest) else None


def _not_available(name: str) -> EnvironmentState:
    return EnvironmentState(name, "missing", "unavailable")


def _unselected_finding(name: str) -> Finding:
    return Finding.model_validate(
        {
            "code": "provider.unselected",
            "severity": "info",
            "message": f"{name} is authorized, but providers.select doesn't name it, so it isn't warmed or started",
            "subject": name,
            "action": select_fix(name),
        }
    )

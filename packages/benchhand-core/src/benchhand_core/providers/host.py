# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider host of one server session: discovery, inspection, leases and the clean shutdown (spec 010, FR-024,
FR-045, FR-074; research R7, R13; data-model ``ProviderHost``).

- ``discover()`` runs discovery once for the session, from spec 009's loader output, and returns that result after.
- ``inspect()`` reports every discovered provider and each unauthorized location, and starts nothing (SC-009).
- ``lease(name)`` gives a lease on a runnable provider. Each provider is one ``ManagedProvider`` for the session,
  started by its first lease. It never raises: a lease on a name that isn't runnable, on a kind the host can't
  start, or after the close, holds no provider and every call of it is UNKNOWN with the reason.
- ``preflight(name)`` is the preflight accessor (FR-030): the environment key of a runnable provider and the
  distributions it resolves, from its manifest and lock, before the environment is built or the provider starts.
- ``lease(name).call(method, params, reply_headroom=..., budget_cap=...)`` is the dispatch seam (FR-019): as the
  request's first byte goes out, the host writes the seconds left on its deadline, less the headroom and at most the
  cap, into it as ``input.budget_s``, or, with no more than the headroom left, sends nothing and fails it.
- ``close()`` marks every provider closing, then waits for each to shut down, resident or not, and closes the
  warmer. Inside a callback of the caller's it runs on a thread of its own and returns at once.

A ``system`` provider runs its manifest's command as found on ``PATH``, with no environment built, through
``start_provider``, which runs the launch check first (FR-033, FR-074). A ``uv`` or ``freecad`` provider isn't
started yet: its lease holds no provider, and its calls are UNKNOWN with ``infra.provider.environment_failed``,
starting nothing, not even a timer thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

from benchhand_core.config.limits import resolve_limits
from benchhand_core.config.load import LoadedConfig
from benchhand_core.providers.calls import start_provider
from benchhand_core.providers.connection import Connection
from benchhand_core.providers.deadlines import DeadlinePolicy, Deadlines
from benchhand_core.providers.delivery import inside_callback
from benchhand_core.providers.diagnostics import (
    HOOK_MISSING,
    PROVIDER_ENVIRONMENT_FAILED,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery, discover, select_fix
from benchhand_core.providers.environments.key import EnvironmentKey, ResolvedDistribution
from benchhand_core.providers.environments.warmer import EnvironmentState, EnvironmentWarmer
from benchhand_core.providers.inspection import Inspection, inspect_discovery
from benchhand_core.providers.process import Cancellation
from benchhand_core.providers.residency import (
    ManagedProvider,
    ProviderLease,
    Starter,
    closed_failure,
    hand_off_close,
)


@dataclass(frozen=True)
class PinnedDistribution:
    """One distribution a provider's environment installs, as its lock pins it: its normalised name, its exact
    version ('' for a direct URL) and the sha256 of each wheel the install accepts. Where it comes from, an index,
    a find-links location or a direct URL, stays inside the builder's key and is never given out."""

    name: str
    version: str
    sha256: tuple[str, ...]


@dataclass(frozen=True)
class Preflight:
    """What the host knows of a provider's environment before it builds one: the complete environment key (FR-030)
    and the pinned distributions it covers, apart from each other. The key serves reuse. The distributions are the
    environment's resolved inputs, which a caller checks pins against, never the provider's reply."""

    provider: str
    key: EnvironmentKey
    distributions: tuple[PinnedDistribution, ...]


def _pinned(distribution: ResolvedDistribution) -> PinnedDistribution:
    return PinnedDistribution(distribution.name, distribution.version, distribution.sha256)


class ProviderHost:
    """The discovered providers of one server session, their processes and the environment warmer.

    ``loaded`` is spec 009's loader output, ``project_root`` the folder a provider runs in. ``warmer`` gives the
    environment states the inspection reports; without one every environment reads ``missing``. ``builtin_root``
    and ``roots`` go to ``discover()``. One lock guards the discovery, the managed providers and the close."""

    def __init__(  # noqa: PLR0913 - the loader output, the project and the three discovery inputs, each named
        self,
        loaded: LoadedConfig[BenchhandConfig],
        *,
        project_root: Path,
        warmer: EnvironmentWarmer | None = None,
        builtin_root: Path | None = None,
        roots: Sequence[Path] | None = None,
    ) -> None:
        self._loaded = loaded
        self._project_root = project_root
        self._warmer = warmer
        self._builtin_root = builtin_root
        self._roots = roots
        self._policy = DeadlinePolicy.from_config(
            loaded.layers, resolve_limits(loaded.layers), loaded.unusable
        )
        self._lock = threading.Lock()
        self._discovery: Discovery | None = None
        self._managed: dict[str, ManagedProvider] = {}
        self._closed = False

    def discover(self) -> Discovery:
        """The session's discovery, run on the first call. Starts nothing (FR-074)."""
        with self._lock:
            if self._discovery is None:
                self._discovery = discover(self._loaded, builtin_root=self._builtin_root, roots=self._roots)
            return self._discovery

    def inspect(self) -> Inspection:
        """Every discovered provider, each unauthorized location and the findings. Starts no provider process,
        and installs, downloads and builds nothing (FR-045, SC-009)."""
        return inspect_discovery(self.discover(), self._state_of)

    def _state_of(self, name: str) -> EnvironmentState:
        if self._warmer is None:
            return EnvironmentState(name, "missing", "unavailable")
        return self._warmer.state(name)

    def lease(self, name: str) -> ProviderLease:
        """A lease on the runnable provider ``name``, starting its process when none is up. Never raises; after the
        close it runs no discovery."""
        with self._lock:
            if self._closed:
                return ProviderLease(None, None, closed_failure(name))
        discovery = self.discover()
        with self._lock:
            if self._closed:
                return ProviderLease(None, None, closed_failure(name))
            managed = self._managed.get(name)
            if managed is None:
                provider = next((each for each in discovery.providers if each.name == name), None)
                refusal = _not_runnable(discovery, name) if provider is None else _unstartable(provider)
                if provider is None or refusal is not None:
                    return ProviderLease(None, None, refusal)
                managed = ManagedProvider(
                    provider.manifest, _starter(provider, self._project_root), policy=self._policy
                )
                self._managed[name] = managed
        return managed.lease()

    def preflight(self, name: str) -> Preflight:
        """The environment key and the pinned distributions of the runnable provider ``name``, from its manifest and
        lock once the interpreter and the platform are selected. Starts no provider process and builds, installs,
        downloads and compiles nothing (FR-030). Raises ``ProviderFailure`` when ``name`` isn't runnable, when its
        kind builds no environment here, so that it has no key to give, when the host has no warmer, when it has no
        lock, whose key only its build in the pool resolves, or when the resolution fails: a caller that gets no
        key treats nothing as unchanged."""
        with self._lock:
            if self._closed:
                raise closed_failure(name)
        discovery = self.discover()
        provider = next((each for each in discovery.providers if each.name == name), None)
        if provider is None:
            raise _not_runnable(discovery, name)
        resolved = None if self._warmer is None else self._warmer.resolve(provider)
        if resolved is None:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"{name} has no environment key: the host builds no environment for it",
            )
        return Preflight(name, resolved.key, tuple(_pinned(each) for each in resolved.distributions))

    def close(self) -> None:
        """Shut every provider down, resident or not, and close the warmer: every provider is marked closing before
        the close waits on any of them, then each is reaped within its deadline. Inside a callback of the caller's
        it does all that on a thread of its own, `provider-host-close`, and returns at once, once per host: a later
        one there returns at once too, since the first close is under way. Leases from the first close on hold no
        provider. Idempotent."""
        with self._lock:
            first, self._closed = not self._closed, True
        if inside_callback() and (not first or hand_off_close(self._close_providers)):
            return
        self._close_providers()

    def _close_providers(self) -> None:
        with self._lock:
            managed = list(self._managed.values())
        for each in managed:
            each.begin_close()
        for each in managed:
            each.close()
        if self._warmer is not None:
            self._warmer.close()


def _not_runnable(discovery: Discovery, name: str) -> ProviderFailure:
    if any(each.name == name for each in discovery.unselected):
        return provider_failure(
            "unselected",
            f"{name} isn't runnable: providers.select doesn't name it",
            detail={"fix": select_fix(name)},
        )
    return provider_failure(HOOK_MISSING, f"no runnable provider is named {name}")


def _unstartable(provider: DiscoveredProvider) -> ProviderFailure | None:
    """Why the host can't start ``provider`` at all, or None for a ``system`` provider, which it can."""
    kind = provider.manifest.environment.kind
    if kind == "system":
        return None
    # STUB(bhn-5lyd): the uv and freecad kinds start once the host builds and finds their environments.
    return host_failure(
        PROVIDER_ENVIRONMENT_FAILED,
        f"the host can't start a {kind} provider yet, so {provider.name} isn't started",
    )


def _starter(provider: DiscoveredProvider, project_root: Path) -> Starter:
    """How the host starts the ``system`` provider ``provider``: its command as written, found on ``PATH``."""

    def start_system(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        return start_provider(
            provider.manifest,
            list(provider.manifest.command),
            project_root=project_root,
            deadlines=deadlines,
            on_spawn=on_spawn,
            discovered=provider,
        )

    return start_system

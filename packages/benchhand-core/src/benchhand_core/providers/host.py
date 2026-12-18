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
``start_provider``, which runs the launch check first (FR-033, FR-074). A command that can't start is
``provider-spawn-failed``, naming it.

A ``freecad`` provider runs its command under the interpreter the ``FreeCADPython`` locator finds, which replaces
the command's first word, with ``FREECADCMD`` set to it (FR-032). With no FreeCAD its start fails with
``provider.external_missing``, naming FreeCAD and the fix, and starts nothing. A manifest that lists pinned files
first gets its files-only environment from the builder, which downloads each file and keeps it only on a sha256
match, and checks them again before every launch: a failure, a cache folder the builder can't use among them, is
``provider-environment-failed`` naming the manifest and starts nothing. The launch check runs before the FreeCAD
search and the download (FR-074), and the host's close cancels a download under way: the start then spawns
nothing. The addons and the lock are installed into that folder by spec 015's build.

A ``uv`` provider isn't started yet: its lease holds no provider, and its calls are UNKNOWN with
``infra.provider.environment_failed``, starting nothing, not even a timer thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

from benchhand_core.config.limits import resolve_limits
from benchhand_core.config.load import LoadedConfig
from benchhand_core.providers.calls import platform_refusal, start_provider
from benchhand_core.providers.connection import Connection
from benchhand_core.providers.deadlines import DeadlinePolicy, Deadlines
from benchhand_core.providers.delivery import inside_callback
from benchhand_core.providers.diagnostics import (
    EXTERNAL_MISSING,
    HOOK_MISSING,
    PROVIDER_ENVIRONMENT_FAILED,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.discovery import (
    DiscoveredProvider,
    Discovery,
    check_launch,
    discover,
    select_fix,
)
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.freecad import (
    FREECAD_VARIABLE,
    FreeCADInterpreter,
    FreeCADNotFound,
    FreeCADPython,
    NoFreeCAD,
)
from benchhand_core.providers.environments.key import EnvironmentKey, ResolvedDistribution, pinned_files
from benchhand_core.providers.environments.store import ENV_KEY_VARIABLE, provider_files_variables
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
    and ``roots`` go to ``discover()``. ``freecad`` finds the interpreter of a ``freecad`` provider, and ``builder``
    builds its files-only environment; without a builder a ``freecad`` provider that lists files isn't started.
    One lock guards the discovery, the managed providers and the close."""

    def __init__(  # noqa: PLR0913 - the loader output, the project and the three discovery inputs, each named
        self,
        loaded: LoadedConfig[BenchhandConfig],
        *,
        project_root: Path,
        warmer: EnvironmentWarmer | None = None,
        builtin_root: Path | None = None,
        roots: Sequence[Path] | None = None,
        freecad: FreeCADPython | None = None,
        builder: EnvironmentBuilder | None = None,
    ) -> None:
        self._freecad: FreeCADPython = freecad or NoFreeCAD()
        self._builder = builder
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
                closing = threading.Event()
                start = _starter(
                    provider, self._project_root, _Preparation(self._freecad, self._builder, closing)
                )
                managed = ManagedProvider(provider.manifest, start, closing=closing, policy=self._policy)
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
    """Why the host can't start ``provider`` at all, or None for a ``system`` or ``freecad`` provider, which it can."""
    kind = provider.manifest.environment.kind
    if kind in ("system", "freecad"):
        return None
    # STUB(bhn-5lyd-uv): the uv kind starts once the host builds and finds its environment.
    return host_failure(
        PROVIDER_ENVIRONMENT_FAILED,
        f"the host can't start a {kind} provider yet, so {provider.name} isn't started",
    )


@dataclass(frozen=True)
class _Preparation:
    """What a ``freecad`` start needs before its spawn: the locator, the builder of its files, and the event the
    provider's close sets, which cancels a build under way and any spawn after it."""

    freecad: FreeCADPython
    builder: EnvironmentBuilder | None
    closing: threading.Event


def _starter(provider: DiscoveredProvider, project_root: Path, preparation: _Preparation) -> Starter:
    """How the host starts ``provider``: a ``system`` provider's command as written, found on ``PATH``, or a
    ``freecad`` provider's under the interpreter of a supported FreeCAD."""

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        prepared: tuple[list[str], dict[str, str], FreeCADInterpreter | None] | ProviderFailure = (
            list(provider.manifest.command),
            {},
            None,
        )
        if provider.manifest.environment.kind == "freecad":
            prepared = _freecad_launch(provider, preparation)
        if (
            preparation.closing.is_set()
        ):  # the close came while the start prepared, or cancelled it: spawn nothing
            return closed_failure(provider.name)
        if isinstance(prepared, ProviderFailure):
            return prepared
        command, variables, selection = prepared
        return start_provider(
            provider.manifest,
            command,
            project_root=project_root,
            deadlines=deadlines,
            on_spawn=on_spawn,
            discovered=provider,
            host_variables=variables,
            selection=selection,
        )

    return start


def _freecad_launch(
    provider: DiscoveredProvider, preparation: _Preparation
) -> tuple[list[str], dict[str, str], FreeCADInterpreter] | ProviderFailure:
    """The command, the host-set variables and the selection of a ``freecad`` provider's launch, or why it can't launch. Nothing
    is looked for or downloaded on a platform that can't run providers or for a provider the launch check refuses,
    and nothing is started on any failure here (FR-032, FR-074). ``start_provider`` checks the launch again."""
    if (refusal := platform_refusal() or check_launch(provider)) is not None:
        return refusal
    found = preparation.freecad.find()
    if isinstance(found, FreeCADNotFound):
        return provider_failure(EXTERNAL_MISSING, found.reason, detail={"fix": found.fix})
    interpreter = str(found.path)
    variables = {FREECAD_VARIABLE: interpreter}
    if pinned_files(provider.manifest):
        built = _files_environment(provider, preparation)
        if isinstance(built, ProviderFailure):
            return built
        variables[ENV_KEY_VARIABLE] = built.key.digest
        variables.update(provider_files_variables(built.path, pinned_files(provider.manifest)))
    return [interpreter, *provider.manifest.command[1:]], variables, found


def _files_environment(
    provider: DiscoveredProvider, preparation: _Preparation
) -> BuiltEnvironment | ProviderFailure:
    """The finished files-only environment of ``provider``: each pinned file there and hashed again, or the
    failure of the build, which is also the refusal of a file that doesn't match its sha256. The close of the
    provider cancels the build. A cache folder the builder can't use is ``provider-environment-failed`` naming the
    manifest, as any other failed build is, never a spawn failure."""
    builder = preparation.builder
    if builder is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{provider.name} lists pinned files and this host has no environment builder, so it isn't started",
        )
    files = tuple(getattr(provider.manifest.environment, "files", None) or ())
    try:
        resolved = builder.resolve_files_only(BuildRequest(provider.name, "", (), None, files))
        return builder.build_resolved(resolved, cancel=preparation.closing)
    except EnvironmentBuildFailure as failure:
        return failure
    except OSError as error:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
            f"{error.strerror or error}",
        )

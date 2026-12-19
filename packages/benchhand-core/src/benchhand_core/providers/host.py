# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider host of one server session: discovery, inspection, leases and the clean shutdown (spec 010, FR-024,
FR-045, FR-074; research R7, R13; data-model ``ProviderHost``).

- ``discover()`` runs discovery once for the session, from spec 009's loader output, and returns that result after.
- ``inspect()`` reports every discovered provider and each unauthorized location, and starts nothing (SC-009).
- ``lease(name, report=..., inputs=...)`` gives a lease on a runnable provider, for the bytes its call opened through
  the step interface (``open_inputs``), which are bound to that call's report: the settings files and the provider's
  manifest must be among them and match the discovery's, and the report must be the one that opened them, or the
  lease holds no provider (fail closed). Each provider is one ``ManagedProvider`` for the
  session; the lease that starts its process, the first or one after a failed start or an idle shutdown, starts it
  from its own opened bytes. It never raises: a lease on a name that isn't runnable, on a kind the host can't
  start, or after the close, holds no provider and every call of it is UNKNOWN with the reason.
- ``preflight(name)`` is the preflight accessor (FR-030): the environment key of a runnable provider and the
  distributions it resolves, from its manifest and lock, before the environment is built or the provider starts.
- ``launch_key(name, inputs)`` is the key a start of the installed provider ``name``, selected or not, builds now,
  resolved as its launch resolves it, from the lock bytes a call opened and through the host's builder, with nothing
  written; ``running_keys(name)`` are the keys recorded at the launch of its processes that are up. The ``admin``
  sharing check compares these (FR-039).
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

A ``uv`` provider runs its command's program from its built environment's ``bin`` folder. The start builds the
environment with the builder, from the manifest's lock when it names one, and the launch check runs first. The lock's
bytes come from the opener of the lease that starts it (``lease(name, report=..., inputs=...)``), never from a
path the host opens: bytes over the cap or that don't match the manifest's lock sha256 fail the start before any ``uv`` command and
before ``initialize`` (FR-066, FR-076). A program that isn't in the environment fails the start with
``provider-environment-failed``; a host with no builder refuses the lease so, before it manages the provider. The
host's close cancels a build under way.

The files a call reads (FR-066, critique C4): ``input_files()`` lists every ``benchhand.toml`` and manifest discovery
read, valid or not, each under its named root with the sha256 of the bytes read, and with providers named it adds the
lock of each, which a start may read. ``open_inputs(report, ...)`` opens them through spec 011's step interface,
once, and refuses a settings or manifest file that changed since discovery with ``infra.provider.manifest_changed``.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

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
from benchhand_core.providers.inputs import (
    MAX_INPUT_BYTES,
    InputFile,
    InputRoots,
    OpenedInputs,
    check_opened,
    lock_file,
    manifest_file,
    open_inputs,
    over_cap,
    presence_changed,
    read_file,
    settings_file,
    settings_target_changed,
)
from benchhand_core.providers.inspection import Inspection, inspect_discovery
from benchhand_core.providers.process import Cancellation
from benchhand_core.providers.residency import (
    Launched,
    ManagedProvider,
    ProviderLease,
    ProviderUse,
    Starter,
    closed_failure,
    hand_off_close,
)
from benchhand_core.providers.uses import UseLedger

if TYPE_CHECKING:
    from benchhand_core.middleware.provenance import RegisteredProvider
    from benchhand_core.middleware.step import ToolReport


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
    builds its files-only environment; without a builder a ``freecad`` provider that lists files isn't started, and
    a ``uv`` provider isn't started. ``input_roots`` are the folders of the named roots the call's context names, which
    place the files of ``input_files``. One lock guards the discovery, the managed providers and the close."""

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
        input_roots: InputRoots | None = None,
    ) -> None:
        self._input_roots = input_roots or InputRoots(project=project_root)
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
        self._uses = UseLedger()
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

    @property
    def input_roots(self) -> InputRoots:
        """The folders of the named roots that place the files of ``input_files``."""
        return self._input_roots

    @property
    def project_root(self) -> Path:
        """The folder a provider runs in, which a tool puts in a request's ``projectRoot``."""
        return self._project_root

    def provider(self, name: str) -> DiscoveredProvider | ProviderFailure:
        """The runnable provider ``name``, or why it isn't: ``provider.unselected`` or ``provider.hook_missing``."""
        discovery = self.discover()
        found = next((each for each in discovery.providers if each.name == name), None)
        return _not_runnable(discovery, name) if found is None else found

    def record_uses(self, call_id: str, uses: Sequence[ProviderUse]) -> None:
        """Keep the providers the call ``call_id`` used, for the provenance step to stamp (FR-066)."""
        self._uses.record(call_id, uses)

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        """The provenance step's port: the provider ``name`` as the call ``call_id`` used it, or None when the call
        recorded no use of it (spec 011, FR-066)."""
        return self._uses.provider_use(call_id, name)

    def lease(
        self, name: str, *, report: ToolReport | None = None, inputs: OpenedInputs | None = None
    ) -> ProviderLease:
        """A lease on the runnable provider ``name``, starting its process when none is up. ``inputs`` are the bytes
        the call opened for the provider's files (``open_inputs``), and ``report`` is that call's own report. The
        lease needs both, and that the report is the one that opened the inputs: the settings files and the
        provider's manifest must be among them and hash to the discovery's sha256, or it holds no provider, with
        ``infra.provider.inputs_unopened`` (no inputs, or those of another call) or ``infra.provider.manifest_changed``,
        and nothing is built or started.
        When this lease starts the process, the start takes the lock of a ``uv`` provider from them. Never raises;
        after the close it runs no discovery."""
        with self._lock:
            if self._closed:
                return ProviderLease(None, None, closed_failure(name))
        discovery = self.discover()
        provider = next((each for each in discovery.providers if each.name == name), None)
        if provider is None:
            return ProviderLease(None, None, _not_runnable(discovery, name))
        checked = [*self._settings_files(), manifest_file(provider, self._input_roots)]
        refusal = (
            self._presence_refusal()
            or check_opened(name, inputs, checked, report)
            or _unstartable(provider, self._builder)
        )
        if refusal is not None:
            return ProviderLease(None, None, refusal)
        assert inputs is not None  # check_opened refuses a lease without them
        with self._lock:
            if self._closed:
                return ProviderLease(None, None, closed_failure(name))
            managed = self._managed.get(name)
            closing = threading.Event() if managed is None else managed.closing
            preparation = _Preparation(self._freecad, self._builder, closing, inputs)
            start = _starter(provider, self._project_root, preparation)
            if managed is None:
                managed = ManagedProvider(provider.manifest, start, closing=closing, policy=self._policy)
                self._managed[name] = managed
        return managed.lease(start)

    def _settings_files(self) -> list[InputFile]:
        return [settings_file(read, self._input_roots) for read in self._loaded.reads]

    def _presence_refusal(self) -> ProviderFailure | None:
        """``infra.provider.manifest_changed`` when a settings path the loader looked at, or a manifest path
        discovery looked at, has a file now where it had none, or none where it had one, or a settings path it read
        leads to another file now; else None."""
        settings = [(path, present, "a benchhand.toml", False) for path, present in self._loaded.looked]
        manifests = [
            (each.path, each.present, f"the provider manifest {each.label}", each.by_file)
            for each in self.discover().looked
        ]
        return presence_changed([*settings, *manifests]) or settings_target_changed(self._loaded.reads)

    def input_files(self, providers: Sequence[str] | None = None) -> tuple[InputFile, ...]:
        """The files the host read, each under its project path or named root with the sha256 of the bytes it
        read (FR-066): every ``benchhand.toml`` the loader read and every manifest discovery read, runnable,
        unselected, refused by a collision or invalid. With names, it adds the lock of each ``uv`` provider among
        them that names one, which this call's start reads if its lease is the one that starts the process; a lock
        that resolves outside its provider's package is left out, since it is never opened. A name that isn't
        runnable adds nothing. The list holds what the host read so far, whatever a call does next, so a call that
        fails before negotiation reports it all."""
        return tuple(file for file in self._call_files(providers) if file.refusal is None)

    def _call_files(
        self, providers: Sequence[str] | None, *, unselected: bool = False
    ) -> tuple[InputFile, ...]:
        """``input_files(providers)``, with a refused lock kept, so that its opening fails. With ``unselected``,
        the lock of each named unselected provider is added too."""
        discovery = self.discover()
        files = self._settings_files() + [read_file(each, self._input_roots) for each in discovery.reads]
        candidates = (*discovery.providers, *(discovery.unselected if unselected else ()))
        for each in (item for item in candidates if providers is not None and item.name in providers):
            lock = lock_file(each, self._input_roots)
            files += [] if lock is None else [lock]
        return _distinct_files(files)

    def open_inputs(
        self, report: ToolReport, providers: Sequence[str] | None = None, *, unselected: bool = False
    ) -> OpenedInputs:
        """Open ``input_files(providers)`` through ``report``, spec 011's step interface, which reports each as a tool
        input with the digest of the bytes it opens, and keep the bytes: the start of a provider takes them and opens
        no path again. With ``unselected``, the locks of the named unselected providers are opened too, whose keys
        the ``admin`` sharing check compares. Raises ``ProviderFailure``: ``infra.provider.manifest_changed`` for a settings or manifest file
        that differs from the one discovery read, ``infra.provider.environment_failed`` for a lock outside its
        provider's package, which isn't opened, or over the cap, and the opener's ``InputOutsideRoots`` for a file
        outside every root. A settings or manifest path that had no file at discovery and has one now, or had one and
        has none, is ``infra.provider.manifest_changed`` too, before anything is opened."""
        refusal = self._presence_refusal()
        if refusal is not None:
            raise refusal
        return open_inputs(report, self._call_files(providers, unselected=unselected))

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

    def launch_key(self, name: str, inputs: OpenedInputs) -> EnvironmentKey:
        """The environment key a start of the installed provider ``name``, runnable or unselected, builds now,
        resolved the way its launch resolves it: from the lock bytes ``inputs`` holds for a ``uv`` provider, through
        the host's own builder, and from the pinned files of a ``freecad`` provider that lists them. Starts no
        provider process, builds, installs, downloads and compiles nothing, and writes nothing, in the builder's
        cache or elsewhere. Raises ``ProviderFailure``: ``name`` isn't installed, the host has no builder, the lock
        wasn't opened or doesn't match, the provider has no lock, whose key only its build resolves, its kind builds
        no environment, the host is closed, or the resolution fails, such as its interpreter lookup."""
        with self._lock:
            if self._closed:
                raise closed_failure(name)
        discovery = self.discover()
        installed = (*discovery.providers, *discovery.unselected)
        provider = next((each for each in installed if each.name == name), None)
        if provider is None:
            raise _not_runnable(discovery, name)
        builder = self._builder
        if builder is None:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"{name} has no environment key: this host has no environment builder",
            )
        request = _build_request(provider, inputs)
        if isinstance(request, ProviderFailure):
            raise request
        try:
            if provider.manifest.environment.kind == "freecad":
                return builder.resolve_files_only(request).key
            return builder.locked_key(request)
        except OSError as error:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"the environment key of {name} can't be resolved: {error.strerror or error}",
            ) from None

    def running_keys(self, name: str) -> frozenset[EnvironmentKey | None]:
        """The environment key recorded at the launch of each process of ``name`` that is up, None for one with no
        key recorded or a start under way (``ManagedProvider.environment_keys``); empty when none is. Starts
        nothing."""
        with self._lock:
            managed = self._managed.get(name)
        return frozenset() if managed is None else managed.environment_keys()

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


def _unstartable(provider: DiscoveredProvider, builder: EnvironmentBuilder | None) -> ProviderFailure | None:
    """Why the host can't start ``provider`` at all, before it manages it: a ``uv`` provider on a host with no
    builder. None for any other."""
    if provider.manifest.environment.kind == "uv" and builder is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{provider.name} is a uv provider and this host has no environment builder, so it isn't started",
        )
    return None


def _distinct_files(files: Sequence[InputFile]) -> tuple[InputFile, ...]:
    """``files`` in order, each file once by its path."""
    seen: dict[Path, InputFile] = {}
    for file in files:
        seen.setdefault(file.real, file)
    return tuple(seen.values())


@dataclass(frozen=True)
class _Preparation:
    """What a start needs before its spawn: the locator of a ``freecad`` provider, the builder of its environment,
    the event the provider's close sets, which cancels a build under way and any spawn after it, and the bytes the
    call of the lease opened, which hold the lock of a ``uv`` provider as it was chosen when opened."""

    freecad: FreeCADPython
    builder: EnvironmentBuilder | None
    closing: threading.Event
    inputs: OpenedInputs


def _starter(provider: DiscoveredProvider, project_root: Path, preparation: _Preparation) -> Starter:
    """How the host starts ``provider``: a ``system`` provider's command as written, found on ``PATH``, a
    ``freecad`` provider's under the interpreter of a supported FreeCAD, or a ``uv`` provider's from its built
    environment."""

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Launched | ProviderFailure:
        prepared: tuple[list[str], dict[str, str], FreeCADInterpreter | None] | ProviderFailure = (
            list(provider.manifest.command),
            {},
            None,
        )
        kind = provider.manifest.environment.kind
        if kind == "freecad":
            prepared = _freecad_launch(provider, preparation)
        elif kind == "uv":
            prepared = _uv_launch(provider, preparation)
        if (
            preparation.closing.is_set()
        ):  # the close came while the start prepared, or cancelled it: spawn nothing
            return closed_failure(provider.name)
        if isinstance(prepared, ProviderFailure):
            return prepared
        command, variables, selection = prepared
        started = start_provider(
            provider.manifest,
            command,
            project_root=project_root,
            deadlines=deadlines,
            on_spawn=on_spawn,
            discovered=provider,
            host_variables=variables,
            selection=selection,
        )
        return _launched(started, variables)

    return start


def _launched(started: Connection | ProviderFailure, variables: dict[str, str]) -> Launched | ProviderFailure:
    """A started connection with the environment key its launch set, which the provider's process records, or
    the start failure."""
    if isinstance(started, ProviderFailure):
        return started
    digest = variables.get(ENV_KEY_VARIABLE)
    return Launched(started, None if digest is None else EnvironmentKey(digest))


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
    try:
        resolved = builder.resolve_files_only(_files_request(provider))
        return builder.build_resolved(resolved, cancel=preparation.closing)
    except EnvironmentBuildFailure as failure:
        return failure
    except OSError as error:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
            f"{error.strerror or error}",
        )


def _uv_launch(
    provider: DiscoveredProvider, preparation: _Preparation
) -> tuple[list[str], dict[str, str], None] | ProviderFailure:
    """The command and the host-set variables of a ``uv`` provider's launch, or why it can't launch. As for a
    ``freecad`` provider, nothing is built for a platform that can't run providers or a provider the launch check
    refuses (FR-074). The environment is built from the manifest's lock when it names one (FR-030, FR-076)."""
    if (refusal := platform_refusal() or check_launch(provider)) is not None:
        return refusal
    built = _uv_environment(provider, preparation)
    if isinstance(built, ProviderFailure):
        return built
    command = _environment_command(provider, built)
    if isinstance(command, ProviderFailure):
        return command
    variables = {ENV_KEY_VARIABLE: built.key.digest}
    variables.update(provider_files_variables(built.path, pinned_files(provider.manifest)))
    return command, variables, None


def _uv_environment(
    provider: DiscoveredProvider, preparation: _Preparation
) -> BuiltEnvironment | ProviderFailure:
    """The finished environment of a ``uv`` provider, built from the lock's bytes when it has a lock: the lock is
    checked against its sha256 before the builder runs any ``uv`` command, and the builder gets its text, never its
    path. The provider's close cancels the build."""
    builder = preparation.builder
    if builder is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{provider.name} is a uv provider and this host has no environment builder, so it isn't started",
        )
    lock = _lock_text(provider, preparation.inputs)
    if isinstance(lock, ProviderFailure):
        return lock
    request = _uv_request(provider, lock)
    try:
        return builder.build(request, cancel=preparation.closing)
    except EnvironmentBuildFailure as failure:
        return failure
    except OSError as error:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
            f"{error.strerror or error}",
        )


def _uv_request(provider: DiscoveredProvider, lock: str | None) -> BuildRequest:
    """What the start of a ``uv`` provider builds its environment from, with ``lock`` the text of its lock."""
    environment = provider.manifest.environment
    return BuildRequest(
        provider.name,
        getattr(environment, "requires_python", ""),
        tuple(getattr(environment, "dependencies", ())),
        lock,
        tuple(getattr(environment, "files", None) or ()),
    )


def _files_request(provider: DiscoveredProvider) -> BuildRequest:
    """What the start of a ``freecad`` provider builds its files-only environment from."""
    files = tuple(getattr(provider.manifest.environment, "files", None) or ())
    return BuildRequest(provider.name, "", (), None, files)


def _build_request(provider: DiscoveredProvider, inputs: OpenedInputs) -> BuildRequest | ProviderFailure:
    """The request a start of ``provider`` builds its environment from, its lock taken from ``inputs``, or why no
    key can be resolved before its build: a ``uv`` provider with no lock, or a kind that builds no environment."""
    kind = provider.manifest.environment.kind
    if kind == "freecad" and pinned_files(provider.manifest):
        return _files_request(provider)
    if kind != "uv":
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{provider.name} has no environment key: the host builds no environment for it",
        )
    lock = _lock_text(provider, inputs)
    if lock is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{provider.name} has no lock, so its environment key is known only once its build resolves it",
        )
    return lock if isinstance(lock, ProviderFailure) else _uv_request(provider, lock)


def _lock_text(provider: DiscoveredProvider, inputs: OpenedInputs) -> str | None | ProviderFailure:
    """The text of the lock's bytes the call opened (``inputs``), or None for a provider with no lock, or the failure
    of a lock that wasn't opened, is over the cap, doesn't match the manifest's sha256 over all its bytes or isn't
    text. The file is never read or resolved here (FR-066)."""
    lock = getattr(provider.manifest.environment, "lock", None)
    if lock is None:
        return None
    opened = inputs.lock_of(provider.name)
    if opened is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the lock of {provider.name} wasn't opened through the step interface for this call, so it isn't started",
        )
    file, data = opened
    if len(data) > MAX_INPUT_BYTES:
        return over_cap(file)
    if hashlib.sha256(data).hexdigest() != lock.sha256:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the lock of the manifest {provider.name} doesn't hash to its sha256, so nothing is built",
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED, f"the lock of the manifest {provider.name} isn't UTF-8 text"
        )


def _environment_command(
    provider: DiscoveredProvider, built: BuiltEnvironment
) -> list[str] | ProviderFailure:
    """The manifest's command with its program taken from the environment's ``bin`` folder. The program is a bare
    name there, ``python`` or an installed script; one that isn't is refused, so a ``uv`` provider never runs
    under a program the build didn't make."""
    program, *arguments = provider.manifest.command
    found = built.path / "bin" / program
    if "/" in program or not found.is_file():
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the command of {provider.name} must name a program in its environment's bin folder, "
            "such as python or an installed script, so it isn't started",
        )
    return [str(found), *arguments]

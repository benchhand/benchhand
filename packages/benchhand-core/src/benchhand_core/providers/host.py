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
- ``check_inputs()`` is the per-call input check, which ``open_inputs`` runs first and the doctor and setup run
  with no step interface: it reads each settings and manifest file again. On a change, a host given ``reload``
  loads the settings and runs discovery again: a change that leaves every launch as it was applies live at once,
  and a change to how a provider starts is queued at the admission barrier (``admit``) and adopted once the work
  admitted under the old launch ends, with no restart of the server (bead bhn-krsec, ``providers/reload.py``). An
  invalid file, or a changed limit, which applies when the server restarts (PR #1784), is refused with
  ``infra.provider.manifest_changed``, and the host keeps what it had.
- ``admit()`` admits a build, a doctor run, a warm-up or a lease: while any runs, no launch change is adopted.
- ``adopt_settings(loaded, start=, installed=)`` takes a fresh load of the same settings files as the session's when
  the server's own edit of ``benchhand.toml``, ``project.open`` with ``init``, is the one change and the load resolves
  with no error to the same providers, deadlines and limits, so that edit leaves the providers usable without a
  restart (bead bhn-9v7xw). Any other change goes through ``check_inputs``'s reload.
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
nothing. A manifest that names a lock gets spec 015's build instead, from the lock's bytes of the lease that starts
it, as for a ``uv`` provider: ``site/``, the addons and the pinned files. The host hands the built folder to the
provider in ``BENCHHAND_FREECAD_ENVIRONMENT``, beside the environment key in ``BENCHHAND_ENV_KEY``, and starts
nothing when the build fails or the FreeCAD found has no version to key it by. From a source checkout the lock's
unpublished pins of benchhand's own distributions are replaced with wheels built from the workspace, pinned by their
sha256 (``freecad/workspace.py``); an installed release builds from the shipped lock as it is.

A ``uv`` provider runs its command's program from its built environment's ``bin`` folder. The start builds the
environment with the builder, from the manifest's lock when it names one, and the launch check runs first. The lock's
bytes come from the opener of the lease that starts it (``lease(name, report=..., inputs=...)``), never from a
path the host opens: bytes over the cap or that don't match the manifest's lock sha256 fail the start before any ``uv`` command and
before ``initialize`` (FR-066, FR-076). A program that isn't in the environment fails the start with
``provider-environment-failed``; a host with no builder refuses the lease so, before it manages the provider. The
host's close cancels a build under way.

A process the host starts in an environment it built, a ``uv`` or a ``freecad`` provider's, keeps that environment
(``LaunchedEnvironment``): its key, the resolved set the builder installed, after any placeholder pin took a
workspace's or a release's wheel, and its interpreter and platform. Every use of the process names it
(``ProviderUse.environment``), and a build's ``env/lock.txt`` is made from it, not from ``preflight``. A ``system``
provider's process runs in none.

The files a call reads (FR-066, critique C4): ``input_files()`` lists every ``benchhand.toml`` and manifest discovery
read, valid or not, each under its named root with the sha256 of the bytes read, and with providers named it adds the
lock of each, which a start may read. ``open_inputs(report, ...)`` opens them through spec 011's step interface,
once, and refuses a settings or manifest file that changed since discovery with ``infra.provider.manifest_changed``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

from benchhand_core.config.limits import LimitValue, ResolvedLimits, resolve_limits
from benchhand_core.config.load import LoadedConfig
from benchhand_core.config.provider_limits import stderr_sizes
from benchhand_core.middleware.containment import InputOutsideRoots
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
    Source,
    check_launch,
    discover,
    select_fix,
)
from benchhand_core.providers.environments.builder import (
    UV_MISSING_FIX,
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.entry import (
    SAFE_PATH_VARIABLE,
    honours_safe_path,
    launched_module,
    module_distribution,
    module_owned,
    overrides_import_path,
)
from benchhand_core.providers.environments.freecad import (
    FREECAD_ENVIRONMENT_VARIABLE,
    FREECAD_PLACE_VARIABLE,
    FREECAD_STATUS_VARIABLE,
    FREECAD_VARIABLE,
    FREECAD_VERSION_VARIABLE,
    FreeCADInterpreter,
    FreeCADNotFound,
    FreeCADPresence,
    FreeCADPython,
    is_listed,
)
from benchhand_core.providers.environments.key import (
    NO_SOURCE,
    EnvironmentKey,
    LaunchedEnvironment,
    ResolvedDistribution,
    pinned_files,
)
from benchhand_core.providers.environments.record import (
    RecordedEnvironment,
    declared_inputs,
    recorded_environment,
)
from benchhand_core.providers.environments.store import (
    ENV_KEY_VARIABLE,
    PROGRAM_FOLDER,
    locate_environment,
    program_problem,
    provider_files_variables,
)
from benchhand_core.providers.environments.warmer import EnvironmentState, EnvironmentWarmer, WarmStart
from benchhand_core.providers.inputs import (
    MAX_INPUT_BYTES,
    InputFile,
    InputRoots,
    OpenedInputs,
    check_lock,
    check_opened,
    check_unchanged,
    lock_file,
    manifest_file,
    open_inputs,
    over_cap,
    read_file,
    settings_file,
    settings_target_changed,
    target_changed,
)
from benchhand_core.providers.inspection import Inspection, inspect_discovery
from benchhand_core.providers.process import Cancellation
from benchhand_core.providers.reload import (
    RELOAD_WAIT_SECONDS,
    change_pending,
    changed_settings_file,
    held_back,
    invalid_discovery,
    invalid_settings,
    launch_changed,
    limit_change,
    reload_unfinished,
    restart_names,
    vanished_settings,
)
from benchhand_core.providers.residency import (
    ManagedProvider,
    ProviderLease,
    ProviderUse,
    Starter,
    closed_failure,
    hand_off_close,
)
from benchhand_core.providers.snapshot import HostSnapshot, launch_digest, launch_digests
from benchhand_core.providers.uses import UseLedger

ADDON_FETCH_TIMEOUT_LIMIT = "freecad.addon_fetch_timeout_s"
"""The limit of a ``freecad`` environment build's addon fetches, which the host resolves once from its settings."""
_NO_STORE = "the host has no environment cache to read, as BENCHHAND_CACHE_DIR names none"
"""Why the store isn't read by a host given no cache folder: fixed text, no path."""

Reload = Callable[[], LoadedConfig[BenchhandConfig]]
"""A fresh load of the session's settings files, made as the host's own ``loaded`` was (bead bhn-krsec)."""


@dataclass(eq=False)
class _Admission:
    """One piece of work the host admitted (``ProviderHost.admit``): while it is active, the host adopts no launch
    change, and the leases its context takes are nested in it. ``kept`` holds the bytes of each settings, manifest
    and lock file a nested call opened through ``report``, the work's own report, so a later nested call of the same
    report takes them again rather than the bytes of a queued change now on disk."""

    host: ProviderHost
    active: bool = True
    report: ToolReport | None = None
    kept: dict[Path, bytes] = field(default_factory=dict)

    def kept_for(self, report: ToolReport) -> dict[Path, bytes] | None:
        """The bytes kept for ``report``, the first report that opened files in this work; None for another."""
        if self.report is None:
            self.report = report
        return self.kept if self.report is report else None


_ADMISSIONS: ContextVar[tuple[_Admission, ...]] = ContextVar("benchhand_provider_admissions", default=())
"""The admissions the running context holds, innermost last: a lease in it is nested in its work."""

if TYPE_CHECKING:
    from benchhand_core.middleware.provenance import RegisteredProvider
    from benchhand_core.middleware.step import ToolReport


@dataclass(frozen=True)
class HostEvidence:
    """What a doctor or setup run judges of the host: one snapshot, taken inside one admission
    (``ProviderHost.evidence``), so every check, plan and stamp reads one launch of each provider and one set of
    manifests. ``refusal`` is the admission's own when the host didn't admit the run: a changed file that doesn't
    validate, or a queued change that didn't clear in time. Then every input check gives it, so no result passes."""

    host: ProviderHost
    snapshot: HostSnapshot
    refusal: ProviderFailure | None = None

    def inspect(self) -> Inspection:
        """The inspection of the snapshot, each environment's state the warm-up's of the snapshot's launch."""
        return self.host.inspect(self.snapshot)

    def check_inputs(self) -> ProviderFailure | None:
        """None while the host holds the snapshot and its files hold their bytes; else the admission's refusal, a
        changed file's, or ``change_pending`` for a change taken or queued since (``ProviderHost.superseded``)."""
        return self.refusal or self.host.superseded(self.snapshot)

    def check_locks(self, names: Collection[str]) -> ProviderFailure | None:
        """``ProviderHost.check_locks`` of the locks the snapshot's manifests name."""
        return self.host.check_locks(names, self.snapshot)

    def input_files(self) -> tuple[InputFile, ...]:
        """The settings and manifest files of the snapshot, with the digests its discovery validated."""
        return self.host.input_files(snapshot=self.snapshot)

    def launch(self, name: str) -> str | None:
        """The launch digest of the runnable provider ``name`` in the snapshot, or None when it isn't runnable."""
        return self.snapshot.launch(name)

    def recorded(self, name: str) -> RecordedEnvironment:
        """``ProviderHost.recorded`` of the snapshot's provider ``name``."""
        return self.host.recorded(name, self.snapshot)


def _changed_launches(held: Mapping[str, str], found: Mapping[str, str]) -> set[str]:
    """The providers whose launch digest differs between ``held`` and ``found``, either side's alone included."""
    return {name for name in {*held, *found} if held.get(name) != found.get(name)}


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
    resolved: tuple[ResolvedDistribution, ...] = ()
    """The same set as the lock resolves it, with each entry's marker and extras, which a part's inline header is
    checked against (FR-072); none when the host gives only the pins. Each entry's source is blanked: where it
    comes from stays inside the builder's key, as for ``distributions``."""
    target: tuple[str, str] | None = None
    """The interpreter's exact version and the platform tag the key was computed for, such as ``("3.12.7",
    "linux-x86_64")``; None when the host doesn't know them."""
    command: tuple[str, ...] = ()
    """The manifest's launch command, as the host runs it in the environment: the key doesn't cover it, so a caller
    that credits the key to a distribution checks that the command runs that distribution (bead bhn-3wzdq). Empty
    when the host doesn't give it, which runs no distribution a caller can name."""
    safe_path: bool = False
    """Whether the host runs ``command`` with the working directory kept off the import path, so a file in the
    project root can't shadow the module it names: a ``python -m <module>`` launch, which the host gives
    ``PYTHONSAFEPATH=1``, on an interpreter that honours it (``target`` 3.11 or later; ``entry.honours_safe_path``),
    and that ``[providers] env_passthrough`` hands no import-path variable (``entry.overrides_import_path``, bead
    bhn-krsec), which could put other code in front of the pinned wheel's."""
    module_owned: bool | None = None
    """When the environment of ``key`` is already built: whether the distribution named for the module ``command``
    runs lists that module in its installed files (``entry.module_owned``). None when it isn't built yet or the
    command runs no module; the launch then checks it, and reports no environment for a launch that fails it."""

    @property
    def module(self) -> str | None:
        """The module ``command`` runs when it is ``python -m <module>`` with nothing more, else None."""
        return launched_module(self.command)


def _unsourced(distribution: ResolvedDistribution) -> ResolvedDistribution:
    return dataclasses.replace(distribution, source=NO_SOURCE)


def _pinned(distribution: ResolvedDistribution) -> PinnedDistribution:
    return PinnedDistribution(distribution.name, distribution.version, distribution.sha256)


def _derived(loaded: LoadedConfig[BenchhandConfig], limits: ResolvedLimits) -> tuple[DeadlinePolicy, float]:
    """What the host takes from the loaded settings and their resolved ``limits`` (the run's ``--limit`` values
    included) besides discovery's handoff: the deadline policy and the add-on fetch timeout."""
    policy = DeadlinePolicy.from_config(loaded.layers, limits, loaded.unusable)
    return policy, float(limits.values[ADDON_FETCH_TIMEOUT_LIMIT].value)


def _same_providers(held: LoadedConfig[BenchhandConfig], loaded: LoadedConfig[BenchhandConfig]) -> bool:
    """Whether ``loaded`` read the files ``held`` read, at the same resolved paths, and gives discovery the same
    handoff and provider settings."""
    files = [(each.file, each.in_project, each.resolved) for each in held.reads]
    return (
        files == [(each.file, each.in_project, each.resolved) for each in loaded.reads]
        and held.providers == loaded.providers
        and held.config.providers == loaded.config.providers
    )


def _only_written(
    held: LoadedConfig[BenchhandConfig],
    loaded: LoadedConfig[BenchhandConfig],
    start: str | None,
    installed: str,
) -> bool:
    """Whether the files ``loaded`` read differ from those ``held`` read by the one write that started from the
    bytes of digest ``start`` and installed those of ``installed``, in the project's ``benchhand.toml``, and by
    nothing else: the user's file holds the bytes ``held`` read. The two read the same files (``_same_providers``)."""
    return all(
        (old.sha256, new.sha256) == (start, installed) if old.in_project else old.sha256 == new.sha256
        for old, new in zip(held.reads, loaded.reads, strict=True)
    )


def _warmer_bounds(limits: ResolvedLimits) -> dict[str, int]:
    """The warmer's bounds from the resolved ``limits``: its pool, its build queue and its request queue."""
    values = limits.values
    return {
        "pool_size": values["providers.warm_pool_size"].value,
        "queue_keys": values["providers.build_queue_keys"].value,
        "request_queue_length": values["providers.request_queue_length"].value,
    }


def _resolved(
    loaded: LoadedConfig[BenchhandConfig], cli: Mapping[str, int] | None
) -> tuple[DeadlinePolicy, dict[str, LimitValue]] | None:
    """The deadline policy and every registered limit's value ``loaded`` resolves, or None when it resolves with an
    error: a file that gave no layer, a refused value or a limit out of range, whose fallback value would hide it."""
    limits = resolve_limits(loaded.layers, cli)
    errors = (
        finding for finding in (*loaded.findings, *limits.findings) if finding.severity is Severity.error
    )
    if loaded.unusable or next(errors, None) is not None:
        return None
    return DeadlinePolicy.from_config(loaded.layers, limits, loaded.unusable), dict(limits.values)


class ProviderHost:
    """The discovered providers of one server session, their processes and the environment warmer.

    ``loaded`` is spec 009's loader output, ``project_root`` the folder a provider runs in. ``warmer`` gives the
    environment states the inspection reports; without one every environment reads ``missing``. ``builtin_root``
    and ``roots`` go to ``discover()``. ``freecad`` finds the interpreter of a ``freecad`` provider, and ``builder``
    builds its files-only environment; without a builder a ``freecad`` provider that lists files isn't started, and
    a ``uv`` provider isn't started. ``uv_missing`` says the host has no builder because it has no uv on ``PATH``, so
    those refusals say how to get uv. ``cache_refusal`` is the finding of a ``BENCHHAND_CACHE_DIR`` that names no
    cache, the reason a host with uv has no builder, which a caller such as setup reports rather than build nothing. ``input_roots`` are the folders of the named roots the call's context names, which
    place the files of ``input_files``. ``record_cache`` is the cache folder a host with no builder reads the
    environment receipts from (``recorded``). One lock guards the discovery, the managed providers and the close."""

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
        uv_missing: bool = False,
        cli_limits: Mapping[str, int] | None = None,
        cache_refusal: Finding | None = None,
        reload: Reload | None = None,
        reload_wait_s: float = RELOAD_WAIT_SECONDS,
        record_cache: Path | None = None,
    ) -> None:
        from benchhand_core.freecad.locator import FreeCADLocator  # noqa: PLC0415 - it imports this package

        self._input_roots = input_roots or InputRoots(project=project_root)
        self._freecad: FreeCADPython = freecad or FreeCADLocator()
        self._builder = builder
        self._record_cache = record_cache
        self._uv_missing = uv_missing and builder is None
        self._cache_refusal = None if builder is not None else cache_refusal
        self._first = loaded  # the load the first snapshot is made from, at the first discovery
        self._project_root = project_root
        self._warmer = warmer
        self._warm_inputs: OpenedInputs | None = None
        self._builtin_root = builtin_root
        self._roots = roots
        self._cli_limits = dict(cli_limits or {})
        self._lock = threading.Lock()
        self._snapshot: HostSnapshot | None = None  # made at the first discovery, then by each adoption
        self._managed: dict[str, ManagedProvider] = {}
        self._uses = UseLedger()
        self._closed = False
        self._reload = reload
        self._reload_wait_s = reload_wait_s
        self._reloading = threading.Lock()  # one load of changed settings at a time; taken before ``_lock``
        self._admitted = 0  # the work admitted and not ended (``admit``)
        self._pending: HostSnapshot | None = (
            None  # a validated launch change, queued until no admitted work runs
        )
        self._barrier = threading.Condition(self._lock)  # the queued change was adopted or dropped

    def discover(self) -> Discovery:
        """The session's discovery: the current snapshot's, run on the first call. Starts nothing (FR-074)."""
        return self._current().discovery

    def snapshot(self) -> HostSnapshot:
        """The settings and providers the host holds now (``providers/snapshot.py``), discovered on the first call.
        Reloads nothing: ``check_inputs`` first takes a change."""
        return self._current()

    def launch_digests(self) -> Mapping[str, str]:
        """The launch digest of each runnable provider of the snapshot the host holds now
        (``kernel.keys.ProviderLaunches``). Read inside admitted work, it holds for the work's whole run: a build
        keys every part it stores with the digests of the providers the part names."""
        return dict(self._current().launches)

    @contextmanager
    def admit(self) -> Iterator[None]:
        """Admit one piece of work, a build, a doctor run or a lease, for the length of the block (the admission
        barrier; ``providers/reload.py``). A changed file is taken first: a live change is adopted at once, and a
        change to how a provider starts is queued. While one is queued no new work is admitted, and the caller waits
        for the work admitted before to end, when the change is adopted, at most ``reload_wait_s``: past that it
        raises ``held_back``, and the change stays queued. Inside the block the host adopts no launch change, so
        the work runs under one launch of each provider to its end. Work nested in admitted work, such as a lease of
        a build, is admitted with it and never waits. Raises the refusal of a changed file that doesn't validate."""
        if self._held() is not None:
            yield
            return
        refusal = self._refresh() or self._pass_barrier(enter=True)
        if refusal is not None:
            raise refusal
        admission = _Admission(self)
        token = _ADMISSIONS.set((*_ADMISSIONS.get(), admission))
        try:
            yield
        finally:
            admission.active = False
            _ADMISSIONS.reset(token)
            self._leave()

    def queued(self) -> bool:
        """Whether a change to how a provider starts waits at the admission barrier (``admit``)."""
        with self._lock:
            return self._pending is not None

    @contextmanager
    def evidence(self) -> Iterator[HostEvidence]:
        """One admission (``admit``) for a doctor or setup run, with the snapshot the host holds once it is admitted:
        every check, plan and stamp of the run reads that snapshot (``HostEvidence``). A refused admission raises
        nothing here: the evidence carries the refusal, which every input check then gives, so no result passes."""
        refusal = None
        with ExitStack() as stack:
            try:
                stack.enter_context(self.admit())
            except ProviderFailure as failure:
                refusal = failure
            yield HostEvidence(self, self._current(), refusal)

    def superseded(self, snapshot: HostSnapshot) -> ProviderFailure | None:
        """None while the host holds ``snapshot`` with no change queued and its files still hold the bytes it
        validated. Else the refusal of a changed file that doesn't validate, or ``change_pending``: a change was
        taken or queued since ``snapshot`` was taken, so a result judged on it is superseded. A changed file is
        loaded first, as ``check_inputs`` does."""
        if (refusal := self._refresh()) is not None:
            return refusal
        with self._lock:
            target = self._pending or self._snapshot
        if target is snapshot:
            return None
        return change_pending(_changed_launches(snapshot.launches, {} if target is None else target.launches))

    def _held(self) -> _Admission | None:
        """The admission of this host the running context holds, or None."""
        return next((each for each in _ADMISSIONS.get() if each.host is self and each.active), None)

    def _pass_barrier(self, *, enter: bool) -> ProviderFailure | None:
        """Wait, at most ``reload_wait_s``, until no launch change is queued, adopting a queued one at once when no
        admitted work runs, then count this caller admitted when it ``enter``s; ``held_back`` when the wait ran
        out."""
        with self._lock:
            retired = self._adopt_pending() if self._admitted == 0 else []
            passed = self._barrier.wait_for(lambda: self._pending is None, self._reload_wait_s)
            pending = self._pending
            if passed and enter:
                self._admitted += 1
        self._stop(retired)
        if passed or pending is None:
            return None
        held = self._current().launches
        return held_back(_changed_launches(held, pending.launches), self._reload_wait_s)

    def _leave(self) -> None:
        """End one admitted piece of work; the last to end adopts a queued launch change."""
        with self._lock:
            self._admitted -= 1
            retired = self._adopt_pending() if self._admitted == 0 else []
        self._stop(retired)

    def _adopt_pending(self) -> list[ManagedProvider]:
        """Adopt the queued launch change, when there is one and the host is open: the managed providers whose
        launch it changes are taken out, for the caller to stop once it lets the lock go, and the callers the
        barrier holds back are woken. The caller holds the lock, and no admitted work runs."""
        pending = self._pending
        if pending is None or self._closed or self._snapshot is None:
            return []
        names = restart_names(self._snapshot.launches, pending.launches)
        retired = [self._managed.pop(name) for name in sorted(names) if name in self._managed]
        self._adopt(replace(pending, generation=self._snapshot.generation + 1))
        self._pending = None
        self._barrier.notify_all()
        return retired

    @staticmethod
    def _stop(retired: Sequence[ManagedProvider]) -> None:
        """Stop the providers an adoption took out. No lease holds them: every lease is admitted work."""
        if not retired:
            return

        def close() -> None:
            for each in retired:
                each.close()

        if inside_callback() and hand_off_close(close):
            return
        close()

    def _current(self) -> HostSnapshot:
        with self._lock:
            if self._snapshot is None:
                found = discover(self._first, builtin_root=self._builtin_root, roots=self._roots)
                self._snapshot = self._snapshot_of(self._first, found, 0)
            return self._snapshot

    def _snapshot_of(
        self, loaded: LoadedConfig[BenchhandConfig], found: Discovery, generation: int
    ) -> HostSnapshot:
        limits = resolve_limits(loaded.layers, self._cli_limits)
        policy, addon_fetch_timeout_s = _derived(loaded, limits)
        launches = launch_digests(found)
        return HostSnapshot(generation, loaded, found, limits, policy, addon_fetch_timeout_s, launches)

    def inspect(self, snapshot: HostSnapshot | None = None) -> Inspection:
        """Every discovered provider, each unauthorized location and the findings, from one snapshot, ``snapshot`` or
        the one the host holds now: an environment's state is the warm-up's of the launch that snapshot holds.
        Starts no provider process, and installs, downloads and builds nothing (FR-045, SC-009)."""
        snapshot = snapshot or self._current()
        return inspect_discovery(snapshot.discovery, lambda name: self._state_of(name, snapshot))

    def warm(self, inputs: OpenedInputs, discovery: Discovery | None = None) -> WarmStart:
        """Start the warm-up of the runnable providers' environments, or reuse the one that runs, and return at
        once: ``WarmStart`` says whether it reused one, which providers the warm-up covers, and carries the event
        set when it ends (spec 010, FR-036). ``discovery`` narrows the providers it warms, as setup's step for one
        provider does (``env.providers.warm_provider``); by default it is the session's. ``inputs`` are the bytes
        the call opened (``open_inputs`` over the
        runnable providers), which hold each ``uv`` provider's lock as the warm-up builds from it: the warm-up it starts
        keeps them to its end, and a call that reuses a warm-up leaves them as they are. A host with no
        builder and no warmer builds nothing, so it raises ``ProviderFailure``. After the close nothing starts: the
        event is already set and no provider is covered. The warm-up takes its providers from the snapshot
        ``inputs`` were opened under, and each job and outcome is keyed by that snapshot's launch digest: a provider
        whose launch the host no longer holds, or that ``discovery`` gives under another launch, is refused with
        ``infra.provider.manifest_changed`` and nothing starts, and a running warm-up of another launch is not
        reused for it. A warm-up it starts is admitted work (``admit``) to its end: no launch change is adopted
        while it runs, and the barrier's ``held_back`` is raised when one queued doesn't clear in time."""
        snapshot = inputs.snapshot or self._current()
        chosen = snapshot.discovery if discovery is None else discovery
        if self._held() is not None:  # admitted with the work it is nested in, which holds the barrier
            with self._lock:
                self._admitted += 1
        elif (held := self._pass_barrier(enter=True)) is not None:
            raise held
        ends = self._leave
        try:
            warmer = self._warmer_for(chosen, snapshot)
            if warmer is None:
                ended = threading.Event()
                ended.set()
                ends()
                return WarmStart(False, ended)

            def bind() -> None:
                self._warm_inputs = inputs  # the warmer calls it under its lock, for an accepted start only

            started = warmer.start(chosen, bind, ended=ends)
        except BaseException:
            ends()
            raise
        if started.reused:  # the warm-up that runs was admitted itself
            ends()
        return started

    def _warmer_for(self, chosen: Discovery, snapshot: HostSnapshot) -> EnvironmentWarmer | None:
        """The warmer a warm-up of ``chosen``, opened under ``snapshot``, starts on, made now with the host's current
        bounds when there is none; None once the host is closed. Raises the refusal of a provider whose launch the
        host no longer holds, or of a host with neither a builder nor a warmer."""
        with self._lock:
            if self._closed:
                return None
            if (stale := self._stale_launch(chosen, snapshot)) is not None:
                raise stale
            if self._warmer is None:
                if self._builder is None:
                    raise host_failure(
                        PROVIDER_ENVIRONMENT_FAILED,
                        "this host has no environment builder, so no environment is warmed",
                    )
                current = self._snapshot if self._snapshot is not None else snapshot
                self._warmer = EnvironmentWarmer(
                    self._builder,
                    self._warm_request,
                    self._prepared_request,
                    **_warmer_bounds(current.limits),
                )
            return self._warmer

    def _stale_launch(self, chosen: Discovery, snapshot: HostSnapshot) -> ProviderFailure | None:
        """The refusal of the first provider of ``chosen`` that isn't the launch ``snapshot`` holds, or whose
        launch the host no longer holds; None when each is. The caller holds the lock."""
        current = self._snapshot
        for each in chosen.providers:
            launch = snapshot.launch(each.name)
            if launch is None or launch_digest(each, chosen.settings) != launch:
                return launch_changed(each.name)
            if current is None or current.launch(each.name) != launch:
                return launch_changed(each.name)
        return None

    def wait_warm(self, timeout: float) -> bool:
        """True once no warm-up runs, waiting at most ``timeout`` seconds for the one that does."""
        with self._lock:
            warmer = self._warmer
        return True if warmer is None else warmer.wait(timeout)

    def _warm_request(self, provider: DiscoveredProvider) -> BuildRequest | None:
        """What the warm-up builds ``provider``'s environment from: a ``uv`` provider's, from the lock the warming
        call opened, or None for a kind the warm-up doesn't build here. Raises the lock's ``ProviderFailure``."""
        inputs = self._warm_inputs
        if inputs is None or provider.manifest.environment.kind != "uv":
            return None
        lock = _lock_text(provider, inputs)
        if isinstance(lock, ProviderFailure):
            raise lock
        return _uv_request(provider, lock)

    def _prepared_request(
        self, provider: DiscoveredProvider, request: BuildRequest, cancel: threading.Event
    ) -> BuildRequest:
        """``request`` with the lock a normal launch builds from (``_workspace_locked``): a checkout's or a release's
        wheels in place of the placeholder pins of a built-in provider, so the warm-up resolves the launch's own key.
        It runs on the warm-up's worker, under the job's ``cancel`` and the builder's time limits, with the lock text
        the warming call opened."""
        builder = self._builder
        if builder is None:
            return request
        try:
            return _uv_request(provider, _workspace_locked(provider, builder, request.lock, cancel))
        except OSError as error:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
                f"{error.strerror or error}",
            ) from error

    def _filled_request(self, provider: DiscoveredProvider, request: BuildRequest) -> BuildRequest:
        """``request`` with the lock an installed release launches ``provider`` from, for the preflight: a provider
        ``INSTALLED_PROVIDERS`` names, at the manifest its installed distribution ships, has its placeholder pins
        given the sha256 of the release's own wheels, from the wheelhouse or uv's configured index
        (``_installed_locked``). That builds and installs nothing, so the preflight resolves the key of the
        environment the launch
        builds and runs, and a kernel of an installed release is keyed and its parts reused (M3.R, bead
        bhn-ni4ib.27). A checkout's workspace wheels are built only by a warm-up or a launch, so its answer keeps
        the placeholder, which keys nothing (``kernel.keys.runtime_of``). A failure to fill the pins raises, so the
        caller gets no key."""
        builder = self._builder
        pinned = getattr(provider.manifest.environment, "lock", None)
        if builder is None or request.lock is None or pinned is None:
            return request
        builder.require_supported_python(request)  # before the release's wheels are looked up
        try:
            installed = _installed_locked(provider, builder, request.lock, pinned.sha256)
        except OSError as error:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"the release wheels of {provider.name} can't be read, so it has no environment key: "
                f"{error.strerror or error}",
            ) from error
        return request if installed is None else replace(request, lock=installed)

    def _state_of(self, name: str, snapshot: HostSnapshot) -> EnvironmentState:
        if self._warmer is None:
            return EnvironmentState(name, "missing", "unavailable")
        return self._warmer.state(name, snapshot.launch(name) or "")

    def recorded(self, name: str, snapshot: HostSnapshot | None = None) -> RecordedEnvironment:
        """What the environment store records of the runnable provider ``name`` of ``snapshot``, or of the one the
        host holds now (``record.recorded_environment``): read only, so it resolves, builds, downloads and repairs
        nothing, and sees an environment another process built (bead bhn-kv5q6). The cache is the builder's, else
        the warmer's, else ``record_cache``, which a host with no ``uv`` is given, so the store is read whether or not
        uv is found. ``unreadable`` when there is none, ``absent`` for a provider that isn't runnable. A pinned file
        larger than the builder's download cap is refused unread."""
        provider = (snapshot or self._current()).provider(name)
        if provider is None:
            return RecordedEnvironment("absent")
        builder = self._builder or (None if self._warmer is None else self._warmer.builder)
        cache = self._record_cache if builder is None else builder.cache
        if cache is None:
            return RecordedEnvironment("unreadable", reason=_NO_STORE)
        if builder is None:
            return recorded_environment(cache, provider.manifest)
        return recorded_environment(cache, provider.manifest, max_file_bytes=builder.download_max_bytes)

    @property
    def input_roots(self) -> InputRoots:
        """The folders of the named roots that place the files of ``input_files``: those the host was given, with
        the ``provider`` folders the provider package folders its discovery verified (``Discovery.packages``), never
        any given. Runs the discovery when it hasn't run."""
        return self._roots_of(self._current())

    def _roots_of(self, snapshot: HostSnapshot) -> InputRoots:
        return replace(self._input_roots, provider=snapshot.discovery.packages)

    @property
    def project_root(self) -> Path:
        """The folder a provider runs in, which a tool puts in a request's ``projectRoot``."""
        return self._project_root

    @property
    def cache_refusal(self) -> Finding | None:
        """Why a host with uv has no environment builder: the finding of a ``BENCHHAND_CACHE_DIR`` that names no
        cache (``cache.dir_not_absolute``), or None."""
        return None if self._cache_refusal is None else self._cache_refusal.model_copy(deep=True)

    @property
    def environment_cache(self) -> Path | None:
        """The cache folder the host's environment builder writes its locks and environments under, or None when
        the host has no builder and so builds nothing."""
        return None if self._builder is None else self._builder.cache

    def provider(self, name: str) -> DiscoveredProvider | ProviderFailure:
        """The runnable provider ``name``, or why it isn't: ``provider.unselected`` or ``provider.hook_missing``."""
        discovery = self.discover()
        found = next((each for each in discovery.providers if each.name == name), None)
        return _not_runnable(discovery, name) if found is None else found

    def freecad_unserved(self, name: str, kind: str, hook: str) -> str | None:
        """Why the runnable ``freecad`` provider ``name`` can't serve the hook ``kind``/``hook`` under a supported
        FreeCAD here, or None when it can: it isn't runnable, doesn't declare the hook, isn't of kind ``freecad``, the
        locator finds no FreeCAD, or the one it selects is neither ``supported`` nor ``deprecated`` (FR-052). Asks the
        locator, as a launch does, and the real locator runs a bounded ``freecadcmd --version`` probe to read the
        version; it starts neither the provider nor an export (design-v8.7 §22, No FreeCAD)."""
        found = self.provider(name)
        if isinstance(found, ProviderFailure):
            return found.message
        if not any(each.kind.value == kind and each.id == hook for each in found.manifest.hooks):
            return f"the provider {name} doesn't declare the hook {kind}/{hook}"
        if found.manifest.environment.kind != "freecad":
            return f"the provider {name} doesn't run under FreeCAD"
        selected = self._freecad.find()
        if isinstance(selected, FreeCADNotFound):
            return selected.reason
        if not is_listed(selected.status):
            version = selected.version or "of an unknown version"
            return f"the FreeCAD found, {version}, is {selected.status or 'unlisted'}, not a supported one"
        return None

    def allow_unsupported_freecad(self) -> None:
        """Let a launch from now on select a FreeCAD the supported list doesn't hold (spec 015, FR-009, FR-057), as
        ``--allow-unsupported`` asks: the locator then selects an ``unlisted`` one, and every verdict of a process
        under it is UNKNOWN (``calls.under_selection``), never PASS. It changes only the host's own locator; a locator a
        caller handed in is left as it is."""
        from benchhand_core.freecad.locator import FreeCADLocator  # noqa: PLC0415 - it imports this package

        with self._lock:
            if isinstance(self._freecad, FreeCADLocator):
                self._freecad.allow_unsupported = True

    def freecad_present(self) -> bool | None:
        """Whether a FreeCAD executable is there at all, asked without running one (``FreeCADPresence``): False
        when a launch's lookup would find none, True when it would find a candidate whose version only a launch
        reads, and None when the locator can't say without running it. Starts, runs and downloads nothing."""
        return self._freecad.present() if isinstance(self._freecad, FreeCADPresence) else None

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
        after the close it runs no discovery. The lease takes the provider from the snapshot ``inputs`` were opened
        under, and is registered under the host's lock only while the host still holds that provider's launch
        (``snapshot.launch_digest``): a lease of another launch is refused with ``infra.provider.manifest_changed``.
        The lease waits at the admission barrier (``admit``) unless it is nested in admitted work, and holds its admission
        until it is released."""
        if self._held() is not None:
            return self._lease_once(name, report, inputs)
        if (held := self._pass_barrier(enter=True)) is not None:
            return ProviderLease(None, None, held)
        try:
            leased = self._lease_once(name, report, inputs)
        except BaseException:
            self._leave()  # an unexpected failure of the lease's setup ends its admission too
            raise
        if leased.failure is not None:
            self._leave()
        else:
            leased.on_release(self._leave)
        return leased

    def _lease_once(self, name: str, report: ToolReport | None, inputs: OpenedInputs | None) -> ProviderLease:
        with self._lock:
            if self._closed:
                return ProviderLease(None, None, closed_failure(name))
        snapshot = inputs.snapshot if inputs is not None and inputs.snapshot is not None else self._current()
        provider = snapshot.provider(name)
        if provider is None:
            return ProviderLease(None, None, _not_runnable(snapshot.discovery, name))
        checked = [*self._settings_files(snapshot), manifest_file(provider, self._roots_of(snapshot))]
        refusal = (
            self._target_refusal(snapshot)
            or check_opened(name, inputs, checked, report)
            or _unstartable(provider, self._builder, uv_missing=self._uv_missing)
        )
        if refusal is not None:
            return ProviderLease(None, None, refusal)
        assert inputs is not None  # check_opened refuses a lease without them
        with self._lock:
            registered = self._register(provider, snapshot, inputs)
        if isinstance(registered, ProviderFailure):
            return ProviderLease(None, None, registered)
        managed, start = registered
        return managed.lease(start)

    def _register(
        self, provider: DiscoveredProvider, snapshot: HostSnapshot, inputs: OpenedInputs
    ) -> tuple[ManagedProvider, Starter] | ProviderFailure:
        """The managed provider of ``provider``, registered now when there is none, and the starter of the lease's
        own bytes, or the refusal: the host closed, or it adopted a change to how the provider starts since
        ``snapshot``, which the inputs were opened under. The caller holds the lock and is admitted, so the host
        adopts no launch change until the lease ends. The bounds the start reads are the host's current ones, which
        apply live."""
        name = provider.name
        if self._closed:
            return closed_failure(name)
        current, managed = self._snapshot, self._managed.get(name)
        if current is None or current.launch(name) != snapshot.launch(name):
            return launch_changed(name)
        closing = threading.Event() if managed is None else managed.closing
        preparation = _Preparation(
            self._freecad,
            self._builder,
            closing,
            inputs,
            current.addon_fetch_timeout_s,
            uv_missing=self._uv_missing,
            stderr_sizes=stderr_sizes(current.limits),
            env_passthrough=tuple(snapshot.discovery.settings.env_passthrough or ()),
        )
        start = _starter(provider, self._project_root, preparation)
        if managed is None:
            managed = ManagedProvider(provider.manifest, start, closing=closing, policy=current.policy)
            self._managed[name] = managed
        return managed, start

    def _settings_files(self, snapshot: HostSnapshot) -> list[InputFile]:
        roots = self._roots_of(snapshot)
        return [settings_file(read, roots) for read in snapshot.loaded.reads]

    def _target_refusal(self, snapshot: HostSnapshot) -> ProviderFailure | None:
        """``infra.provider.manifest_changed`` when a settings or manifest path discovery read leads to another file
        now, such as a switched link; else None. A file that appears at a path discovery found empty is no input of
        it and starts no reload (bead bhn-tiz66)."""
        links = [
            (each.lookup, each.path, f"the provider manifest {each.label}")
            for each in snapshot.discovery.looked
        ]
        return settings_target_changed(snapshot.loaded.reads) or target_changed(links)

    def input_files(
        self, providers: Sequence[str] | None = None, *, snapshot: HostSnapshot | None = None
    ) -> tuple[InputFile, ...]:
        """The files the host read, each under its project path or named root with the sha256 of the bytes it
        read (FR-066): every ``benchhand.toml`` the loader read and every manifest discovery read, runnable,
        unselected, refused by a collision or invalid. With names, it adds the lock of each ``uv`` or ``freecad`` provider among
        them that names one, which this call's start reads if its lease is the one that starts the process; a lock
        that resolves outside its provider's package is left out, since it is never opened. A name that isn't
        runnable adds nothing. The list holds what the host read so far, whatever a call does next, so a call that
        fails before negotiation reports it all. ``snapshot`` gives those of that snapshot, not the one held now."""
        files = (
            file for file in self._call_files(providers, snapshot or self._current()) if file.refusal is None
        )
        return _distinct_files(list(files))

    def _call_files(self, providers: Sequence[str] | None, snapshot: HostSnapshot) -> tuple[InputFile, ...]:
        """``input_files(providers)`` of ``snapshot``, with a refused lock kept, so that its opening fails."""
        discovery = snapshot.discovery
        roots = self._roots_of(snapshot)
        files = self._settings_files(snapshot) + [read_file(each, roots) for each in discovery.reads]
        for each in (
            item for item in discovery.providers if providers is not None and item.name in providers
        ):
            lock = lock_file(each, roots)
            files += [] if lock is None else [lock]
        return _distinct_files(files, by_owner=True)

    def open_inputs(self, report: ToolReport, providers: Sequence[str] | None = None) -> OpenedInputs:
        """Open ``input_files(providers)`` through ``report``, spec 011's step interface, which reports each as a tool
        input with the digest of the bytes it opens, and keep the bytes: the start of a provider takes them and opens
        no path again. Raises ``ProviderFailure``: ``infra.provider.manifest_changed`` for a settings or manifest file
        that differs from the one discovery read, ``infra.provider.environment_failed`` for a lock outside its
        provider's package, which isn't opened, or over the cap, and the opener's ``InputOutsideRoots`` for a file
        outside every root. A settings or manifest path that leads to another file than the one discovery read is
        ``infra.provider.manifest_changed`` too, before anything is opened. A host given ``reload`` first loads a
        changed file again and takes it when it validates (``check_inputs``), so a call is refused only for a file
        that no longer validates, a queued launch change that held the call back too long, or a file that changed again as this call opened
        it: its bytes are opened once and must be the ones the host validated. The bytes carry the snapshot they
        were checked against (``OpenedInputs.snapshot``), which a lease and a warm-up take their provider from.
        A call that isn't nested in admitted work waits at the admission barrier first (``admit``); a nested call
        takes again, for the work's own report, the bytes an earlier call of the work opened, so a change queued
        while the work runs never reaches it."""
        refusal = self._refresh()
        admission = self._held()
        if refusal is None and admission is None:
            refusal = self._pass_barrier(enter=False)
        snapshot = self._current()
        files = self._call_files(providers, snapshot)
        if refusal is not None:
            if (
                self._target_refusal(snapshot) is None
            ):  # the stamp still names each file read before the refusal
                with suppress(ProviderFailure, InputOutsideRoots, OSError):
                    open_inputs(report, files)
            raise refusal
        kept = None if admission is None else admission.kept_for(report)
        return replace(open_inputs(report, files, kept), snapshot=snapshot)

    def check_inputs(self) -> ProviderFailure | None:
        """The per-call input check, also for a caller with no step interface, such as the doctor or setup: None
        when every settings and manifest file discovery read still holds the same bytes and is still the file its
        path leads to. Otherwise a host given ``reload`` loads the settings again and runs discovery again
        (bead bhn-krsec): a load or discovery that no longer validates is refused, naming the file and the error,
        and so is a changed limit, naming it, which applies when the server restarts (``reload.limit_change``);
        and the host keeps what it had. A valid one that changes no launch is taken at once as a new snapshot
        (``providers/snapshot.py``), and the running providers run on. One that changes how a provider starts
        (``reload.restart_names``) is queued for the admission barrier (``admit``), and adopted once no admitted
        work runs: the providers it changes are stopped then, and their next lease starts them under the new bytes.
        With no ``reload`` any change is refused, ``infra.provider.manifest_changed``. Never runs a provider under
        bytes nobody validated: a lease holds the bytes its call opened, which must match the snapshot's."""
        return self._refresh()

    def _stale(self, snapshot: HostSnapshot) -> ProviderFailure | None:
        """Why the files ``snapshot`` validated no longer hold their bytes or lead to another file, or None."""
        return self._target_refusal(snapshot) or check_unchanged(self._call_files(None, snapshot))

    def _refresh(self) -> ProviderFailure | None:
        stale = self._stale(self._target())
        if stale is None or self._reload is None:
            return stale
        if not self._reloading.acquire(timeout=self._reload_wait_s):
            return reload_unfinished(self._reload_wait_s)
        try:
            return None if self._stale(self._target()) is None else self._reload_now(self._reload)
        finally:
            self._reloading.release()

    def _target(self) -> HostSnapshot:
        """The snapshot the files on disk are checked against: the queued launch change, else the held one."""
        current = self._current()
        with self._lock:
            return self._pending or current

    def _reload_now(self, reload: Reload) -> ProviderFailure | None:
        """Load the settings with ``reload``, run discovery on them and, when they validate, adopt them at once if
        they change no launch, else queue them for the admission barrier; the caller holds ``_reloading``. A load
        that doesn't validate is refused and drops a queued change: the files on disk have moved past it, so it is
        never adopted (PR #1804 review r1). A closed host adopts and queues nothing."""
        held = self._current()
        validated = self._validated(held, reload())
        if isinstance(validated, ProviderFailure):
            with self._lock:
                self._drop_pending()
            return validated
        loaded, found = validated
        new = self._snapshot_of(loaded, found, held.generation + 1)
        with self._lock:
            current = self._snapshot
            assert current is not None  # ``_current`` made it
            if self._closed:
                return None
            if dict(new.launches) == dict(current.launches):  # live: no provider starts otherwise
                self._adopt(replace(new, generation=current.generation + 1))
                self._drop_pending()  # a queued change this one reverts
                return None
            self._pending = new
            retired = self._adopt_pending() if self._admitted == 0 else []
        self._stop(retired)
        return None

    def _validated(
        self, held: HostSnapshot, loaded: LoadedConfig[BenchhandConfig]
    ) -> tuple[LoadedConfig[BenchhandConfig], Discovery] | ProviderFailure:
        """``loaded`` and its discovery, or the refusal of settings that don't validate, change a limit, or give a
        discovery that doesn't validate against ``held``'s."""
        if (invalid := invalid_settings(loaded, self._cli_limits)) is not None:
            return invalid
        if (gone := vanished_settings(held.loaded, loaded)) is not None:
            return gone
        limits = resolve_limits(loaded.layers, self._cli_limits)
        if (
            limit := limit_change(held.limits, limits, changed_settings_file(held.loaded, loaded))
        ) is not None:
            return limit
        found = discover(loaded, builtin_root=self._builtin_root, roots=self._roots)
        if (invalid := invalid_discovery(held.discovery, found)) is not None:
            return invalid
        return loaded, found

    def _drop_pending(self) -> None:
        """Drop the queued launch change and wake the callers the barrier holds back. The caller holds the lock."""
        self._pending = None
        self._barrier.notify_all()

    def _adopt(self, new: HostSnapshot) -> None:
        """Hold ``new`` as the session's snapshot, and give its deadline policy to every managed provider in the same
        step, so a call admitted after it reads the new ``[providers] timeouts``. Its limits are the held ones: a
        limit edit is refused before (``reload.limit_change``). The caller holds the lock."""
        self._snapshot = new
        for each in self._managed.values():
            each.adopt_policy(new.policy)

    def check_locks(
        self, names: Collection[str], snapshot: HostSnapshot | None = None
    ) -> ProviderFailure | None:
        """The reuse check of the locks of the runnable providers ``names``: None while each one's manifest names
        holds the bytes its sha256 names, which every key the host resolved for it came from, else the first
        refusal (``check_lock``). A warm-up keeps the lock bytes it opened, and preflight keys from those, so without
        this a part stored under that key would be reused after its provider's lock changed or was removed, which a
        build of the part would refuse (bead bhn-qmn20). A name that isn't runnable, or a provider with no lock,
        checks nothing. Starts nothing and reloads nothing. ``snapshot`` checks the locks its manifests name, rather
        than the held snapshot's."""
        snapshot = snapshot or self._current()
        roots = self._roots_of(snapshot)
        for provider in (each for each in snapshot.discovery.providers if each.name in names):
            lock = lock_file(provider, roots)
            refused = None if lock is None else check_lock(lock)
            if refused is not None:
                return refused
        return None

    def adopt_settings(
        self, loaded: LoadedConfig[BenchhandConfig], *, start: str | None, installed: str
    ) -> bool:
        """Take ``loaded``, a load of the session's settings files made after the server's own write of the project's
        ``benchhand.toml``, from the bytes of digest ``start`` to those of ``installed``, as the session's settings,
        so ``check_inputs`` and a lease check the files against its digests. True only when that write is the one
        change: ``loaded`` read the same files, the project's file started from the bytes the host held and holds
        the bytes the write installed, the user's file is unchanged, and ``loaded`` resolves with no error to the
        provider locations, selection and settings, the deadline policy and every limit the host held, as an edit of
        ``[project] id`` does. Else, or once the host is closed, False, and a changed file is left to
        ``check_inputs``'s reload. Discovery isn't run again; the snapshot it makes keeps every launch, so it restarts
        nothing."""
        if not self._reloading.acquire(timeout=self._reload_wait_s):
            return False
        try:
            snapshot = self._current()
            with self._lock:
                if self._pending is not None:  # a queued launch change is the reload's to finish
                    return False
            held = snapshot.loaded
            if not _same_providers(held, loaded) or not _only_written(held, loaded, start, installed):
                return False
            resolved = _resolved(loaded, self._cli_limits)
            if resolved is None or resolved != _resolved(held, self._cli_limits):
                return False
            with self._lock:
                if self._closed or self._snapshot is not snapshot:
                    return False
                self._snapshot = replace(snapshot, generation=snapshot.generation + 1, loaded=loaded)
                return True
        finally:
            self._reloading.release()

    def preflight(self, name: str) -> Preflight:
        """The environment key and the pinned distributions of the runnable provider ``name``, from its manifest and
        lock once the interpreter and the platform are selected. Starts no provider process and builds, installs,
        downloads and compiles nothing (FR-030). Raises ``ProviderFailure`` when ``name`` isn't runnable, when its
        kind builds no environment here, so that it has no key to give, when the host has no warmer, when it has no
        lock, whose key only its build in the pool resolves, or when the resolution fails: a caller that gets no
        key treats nothing as unchanged. A settings or manifest file that changed since discovery read it raises the
        refusal ``check_inputs`` gives, ``infra.provider.manifest_changed``, so no key stands for inputs the host no
        longer holds and a build that would reuse under it sends its stage instead, which the same check refuses."""
        with self._lock:
            if self._closed:
                raise closed_failure(name)
        if (changed := self.check_inputs()) is not None:
            raise changed
        snapshot = self._current()
        provider = snapshot.provider(name)
        if provider is None:
            raise _not_runnable(snapshot.discovery, name)
        resolved = None if self._warmer is None else self._warmer.resolve(provider, fill=self._filled_request)
        if resolved is None:
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"{name} has no environment key: the host builds no environment for it",
            )
        pinned = tuple(_pinned(each) for each in resolved.distributions)
        unsourced = tuple(_unsourced(each) for each in resolved.distributions)
        command = tuple(provider.manifest.command)
        overridden = overrides_import_path(snapshot.discovery.settings.env_passthrough or ())
        return Preflight(
            name,
            resolved.key,
            pinned,
            unsourced,
            resolved.target,
            command,
            safe_path=honours_safe_path(command, resolved.target) and not overridden,
            module_owned=self._module_owned(resolved, command),
        )

    def _module_owned(self, resolved: ResolvedBuild, command: tuple[str, ...]) -> bool | None:
        """``Preflight.module_owned``: read from the environment of ``resolved``'s key when the builder's cache holds
        it ready, else None. Builds nothing."""
        module = launched_module(command)
        if module is None or self._builder is None:
            return None
        found = locate_environment(
            resolved.key,
            resolved.file_refs(),
            cache=self._builder.cache,
            layout=resolved.layout,
            records=resolved.records,
        ).found
        return None if found is None else module_owned(found.path, module)

    def close(self) -> None:
        """Shut every provider down, resident or not, and close the warmer: every provider is marked closing before
        the close waits on any of them, then each is reaped within its deadline. Inside a callback of the caller's
        it does all that on a thread of its own, `provider-host-close`, and returns at once, once per host: a later
        one there returns at once too, since the first close is under way. Leases from the first close on hold no
        provider. Idempotent."""
        with self._lock:
            first, self._closed = not self._closed, True
            self._pending = None  # nothing is adopted after the close
            self._barrier.notify_all()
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


def _unstartable(
    provider: DiscoveredProvider, builder: EnvironmentBuilder | None, *, uv_missing: bool
) -> ProviderFailure | None:
    """Why the host can't start ``provider`` at all, before it manages it: a ``uv`` provider on a host with no
    builder. None for any other."""
    if provider.manifest.environment.kind == "uv" and builder is None:
        return _no_builder(provider.name, "is a uv provider", uv_missing=uv_missing)
    return None


def _no_builder(name: str, what: str, *, uv_missing: bool) -> ProviderFailure:
    """The refusal of a start that needs the environment builder on a host that has none. With no uv on ``PATH``,
    the reason, it says so and its fix says how to get uv."""
    if uv_missing:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{name} {what} and this host has no uv on PATH, so it isn't started",
            detail={"fix": UV_MISSING_FIX},
        )
    return host_failure(
        PROVIDER_ENVIRONMENT_FAILED,
        f"{name} {what} and this host has no environment builder, so it isn't started",
    )


def _distinct_files(files: Sequence[InputFile], *, by_owner: bool = False) -> tuple[InputFile, ...]:
    """``files`` in order, each file once by its path, or once for each owner of it with ``by_owner``: a lock two
    providers pin is read once but each keeps its own."""
    seen: dict[tuple[Path, str | None], InputFile] = {}
    for file in files:
        seen.setdefault((file.real, file.owner if by_owner else None), file)
    return tuple(seen.values())


@dataclass(frozen=True)
class _Preparation:
    """What a start needs before its spawn: the locator of a ``freecad`` provider, the builder of its environment,
    the event the provider's close sets, which cancels a build under way and any spawn after it, and the bytes the
    call of the lease opened, which hold the lock of a ``uv`` or ``freecad`` provider as it was chosen when opened.
    ``addon_fetch_timeout_s`` is the resolved ``freecad.addon_fetch_timeout_s`` of a ``freecad`` build."""

    freecad: FreeCADPython
    builder: EnvironmentBuilder | None
    closing: threading.Event
    inputs: OpenedInputs
    addon_fetch_timeout_s: float
    uv_missing: bool = False
    """The host has no builder because it has no uv on ``PATH``."""
    stderr_sizes: tuple[int, int] | None = None
    """The host's resolved ``providers.stderr_ring_bytes`` and ``providers.stderr_tail_bytes``, which the process it
    spawns keeps its stderr in; the registry's defaults when None."""
    env_passthrough: tuple[str, ...] = ()
    """``[providers] env_passthrough`` of the snapshot the lease was registered under, which its launch digest
    covers: the host's own variables the process also gets (FR-002)."""


@dataclass(frozen=True)
class _Launch:
    """What a start spawns: the command, the variables the host sets, the FreeCAD selection of a ``freecad``
    provider, and the environment the host built for it, which every use of the process names; None for a
    ``system`` provider, which runs in none."""

    command: list[str]
    variables: dict[str, str]
    selection: FreeCADInterpreter | None = None
    environment: LaunchedEnvironment | None = None


def _starter(provider: DiscoveredProvider, project_root: Path, preparation: _Preparation) -> Starter:
    """How the host starts ``provider``: a ``system`` provider's command as written, found on ``PATH``, a
    ``freecad`` provider's under the interpreter of a supported FreeCAD, or a ``uv`` provider's from its built
    environment."""

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        prepared: _Launch | ProviderFailure = _Launch(list(provider.manifest.command), {})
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
        return start_provider(
            provider.manifest,
            prepared.command,
            project_root=project_root,
            deadlines=deadlines,
            on_spawn=on_spawn,
            discovered=provider,
            host_variables=prepared.variables,
            selection=prepared.selection,
            environment=prepared.environment,
            stderr_sizes=preparation.stderr_sizes,
            env_passthrough=preparation.env_passthrough,
        )

    return start


def _freecad_launch(provider: DiscoveredProvider, preparation: _Preparation) -> _Launch | ProviderFailure:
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
    if found.place is not None:
        variables[FREECAD_PLACE_VARIABLE] = found.place
    if found.status is not None:
        variables[FREECAD_STATUS_VARIABLE] = found.status
    if found.version is not None:
        variables[FREECAD_VERSION_VARIABLE] = found.version
    built = _freecad_built(provider, preparation, found)
    if isinstance(built, ProviderFailure):
        return built
    if built is not None:
        variables[ENV_KEY_VARIABLE] = built.key.digest
        variables.update(provider_files_variables(built.path, pinned_files(provider.manifest)))
        if getattr(provider.manifest.environment, "lock", None) is not None:
            variables[FREECAD_ENVIRONMENT_VARIABLE] = str(built.path)
    launched = None if built is None else built.launched()
    return _Launch([interpreter, *provider.manifest.command[1:]], variables, found, launched)


def _freecad_built(
    provider: DiscoveredProvider, preparation: _Preparation, found: FreeCADInterpreter
) -> BuiltEnvironment | None | ProviderFailure:
    """The finished environment of a ``freecad`` provider: spec 015's build when its manifest names a lock, the
    files-only one when it lists only pinned files, or None when it has neither."""
    if getattr(provider.manifest.environment, "lock", None) is not None:
        return _freecad_environment(provider, preparation, found)
    if pinned_files(provider.manifest):
        return _files_environment(provider, preparation)
    return None


def _freecad_environment(
    provider: DiscoveredProvider, preparation: _Preparation, found: FreeCADInterpreter
) -> BuiltEnvironment | ProviderFailure:
    """The finished ``freecad`` environment of ``provider``, built from its lock's bytes of the call under the FreeCAD
    ``found``, or the failure. A FreeCAD whose version couldn't be read has no key to build under, so nothing is built.
    From a source checkout, the lock's unpublished pins of benchhand's own distributions are replaced with wheels
    built from the workspace (``freecad/workspace.py``); an installed release builds from its lock unchanged.
    The provider's close cancels the build."""
    builder = preparation.builder
    if builder is None:
        return _no_builder(provider.name, "names a lock", uv_missing=preparation.uv_missing)
    if found.version is None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the version of the FreeCAD at {found.path} couldn't be read, so the environment of "
            f"{provider.name} can't be keyed and isn't built",
        )
    lock = _lock_bytes(provider, preparation.inputs)
    if isinstance(lock, ProviderFailure):
        return lock
    from benchhand_core.freecad.environment import (  # noqa: PLC0415 - it imports this package
        FreecadEnvironment,
        build_freecad_environment,
    )
    from benchhand_core.freecad.workspace import (  # noqa: PLC0415 - it imports this package
        checkout_wheels,
        source_checkout,
    )

    environment = provider.manifest.environment
    sha256 = hashlib.sha256(lock).hexdigest()  # _lock_bytes checked it against the manifest's lock sha256
    try:
        wheels = checkout_wheels(
            builder, lock, sha256, cancel=preparation.closing, checkout=source_checkout()
        )
        request = FreecadEnvironment(
            provider.name,
            found.path,
            found.version,
            lock,
            sha256,
            tuple(getattr(environment, "addons", None) or ()),
            tuple(getattr(environment, "files", None) or ()),
            preparation.addon_fetch_timeout_s,
            wheels,
        )
        return build_freecad_environment(builder, request, cancel=preparation.closing)
    except EnvironmentBuildFailure as failure:
        return failure
    except OSError as error:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
            f"{error.strerror or error}",
        )


def _files_environment(
    provider: DiscoveredProvider, preparation: _Preparation
) -> BuiltEnvironment | ProviderFailure:
    """The finished files-only environment of ``provider``: each pinned file there and hashed again, or the
    failure of the build, which is also the refusal of a file that doesn't match its sha256. The close of the
    provider cancels the build. A cache folder the builder can't use is ``provider-environment-failed`` naming the
    manifest, as any other failed build is, never a spawn failure."""
    builder = preparation.builder
    if builder is None:
        return _no_builder(provider.name, "lists pinned files", uv_missing=preparation.uv_missing)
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


def _uv_launch(provider: DiscoveredProvider, preparation: _Preparation) -> _Launch | ProviderFailure:
    """The command and the host-set variables of a ``uv`` provider's launch, or why it can't launch. As for a
    ``freecad`` provider, nothing is built for a platform that can't run providers or a provider the launch check
    refuses (FR-074). The environment is built from the manifest's lock when it names one (FR-030, FR-076), and the
    launch carries what it was built from: its key and the resolved set the builder installed, the lock's pins after
    any placeholder took a workspace's or a release's wheel."""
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
    module = launched_module(provider.manifest.command)
    if module is not None:  # bead bhn-3wzdq: the project root, its cwd, never shadows the installed module
        variables[SAFE_PATH_VARIABLE] = "1"
    return _Launch(command, variables, None, _credited(built, module))


def _credited(built: BuiltEnvironment, module: str | None) -> LaunchedEnvironment | None:
    """The environment a ``uv`` launch reports it ran in: ``built``'s, unless the launch is ``python -m <module>``,
    the distribution named for the module is pinned there with a wheel sha256, and its installed files don't list
    the module (bead bhn-3wzdq). Then the key over that wheel doesn't cover the code that runs, so the launch
    reports none, and nothing it builds is stored under a key. A cold preflight can't read the installed files, so
    this check stands for it."""
    if module is None:
        return built.launched()
    wanted = module_distribution(module)
    pinned = any(module_distribution(each.name) == wanted and each.sha256 for each in built.distributions)
    if pinned and not module_owned(built.path, module):
        return None
    return built.launched()


def _uv_environment(
    provider: DiscoveredProvider, preparation: _Preparation
) -> BuiltEnvironment | ProviderFailure:
    """The finished environment of a ``uv`` provider, built from the lock's bytes when it has a lock: the lock is
    checked against its sha256 before the builder runs any ``uv`` command, and the builder gets its text, never its
    path. The provider's close cancels the build."""
    builder = preparation.builder
    if builder is None:
        return _no_builder(provider.name, "is a uv provider", uv_missing=preparation.uv_missing)
    lock = _lock_text(provider, preparation.inputs)
    if isinstance(lock, ProviderFailure):
        return lock
    try:
        request = _uv_request(provider, lock)
        builder.require_supported_python(request, cancel=preparation.closing)  # before any wheel is built
        request = _uv_request(provider, _workspace_locked(provider, builder, lock, preparation.closing))
        return builder.build(request, cancel=preparation.closing)
    except EnvironmentBuildFailure as failure:
        return failure
    except OSError as error:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the environment of the manifest {provider.name} can't be built, so it isn't started: "
            f"{error.strerror or error}",
        )


def _workspace_locked(
    provider: DiscoveredProvider, builder: EnvironmentBuilder, lock: str | None, cancel: threading.Event
) -> str | None:
    """The lock text a ``uv`` provider is built from. From a source checkout, a built-in provider that
    ``CHECKOUT_PROVIDERS`` names, at the manifest that entry names in the checkout, has its unpublished pins of the
    entry's distributions replaced with wheels built from the checkout, pinned by their sha256
    (``freecad/workspace.py``, ``uv_lock_with_workspace_wheels``), after its lock is checked against the manifest's
    sha256. On an installed host, a provider that ``INSTALLED_PROVIDERS`` names, at the manifest its installed
    distribution ships, has its placeholder pins of the entry's distributions given the sha256 of the release's own
    wheels: those in the wheelhouse, checked against its ``SHA256SUMS``, or with no wheelhouse those uv's configured
    index lists for each pin's exact version (``uv_lock_with_release_wheels``). Every other
    lock reaches the builder as it is: a listed or installed provider's pins are its own, whatever they name, and no
    checkout wheel takes their place. The provider's close cancels the build, and the warm-up's job's ``cancel`` cancels its own."""
    from benchhand_core.freecad.workspace import (  # noqa: PLC0415 - it imports this package
        CHECKOUT_PROVIDERS,
        source_checkout,
        uv_lock_with_workspace_wheels,
    )

    entry = CHECKOUT_PROVIDERS.get(provider.name)
    pinned = getattr(provider.manifest.environment, "lock", None)
    if lock is None or pinned is None:
        return lock
    if (installed := _installed_locked(provider, builder, lock, pinned.sha256, cancel)) is not None:
        return installed
    if entry is None or provider.source is not Source.BUILTIN:
        return lock
    checkout = source_checkout(members=entry.members)
    if checkout is not None and provider.path != (checkout / entry.manifest).resolve():
        return lock
    return uv_lock_with_workspace_wheels(
        builder,
        lock,
        pinned.sha256,
        members=entry.members,
        cancel=cancel,
        checkout=checkout,
    )


def _installed_locked(
    provider: DiscoveredProvider,
    builder: EnvironmentBuilder,
    lock: str,
    lock_sha256: str,
    cancel: threading.Event | None = None,
) -> str | None:
    """The lock text of a provider ``INSTALLED_PROVIDERS`` names, found at the manifest its installed distribution
    ships, with its placeholder pins filled from the release's own wheels: the wheelhouse's, or without one the
    hashes uv's configured index lists (``uv_lock_with_release_wheels``), or None for any other provider."""
    from benchhand_core.freecad.workspace import (  # noqa: PLC0415 - it imports this package
        INSTALLED_PROVIDERS,
        installed_manifest,
        uv_lock_with_release_wheels,
    )

    entry = INSTALLED_PROVIDERS.get(provider.name)
    if entry is None or provider.path != installed_manifest(entry):
        return None
    return uv_lock_with_release_wheels(
        builder, lock, lock_sha256, pins=entry.pins, wheelhouse=builder.wheelhouse, cancel=cancel
    )


def _release_pins(provider: DiscoveredProvider) -> tuple[str, ...]:
    """Benchhand's own distributions the lock of ``provider`` pins, when it is a provider ``INSTALLED_PROVIDERS``
    names at the manifest its installed distribution ships: the sync takes them only as wheels (bhn-l1veq)."""
    from benchhand_core.freecad.workspace import (  # noqa: PLC0415 - it imports this package
        INSTALLED_PROVIDERS,
        installed_manifest,
    )

    entry = INSTALLED_PROVIDERS.get(provider.name)
    if entry is None or provider.path != installed_manifest(entry):
        return ()
    return tuple(sorted(entry.pins))


def _uv_request(provider: DiscoveredProvider, lock: str | None) -> BuildRequest:
    """What the start of a ``uv`` provider builds its environment from, with ``lock`` the text of its lock."""
    environment = provider.manifest.environment
    return BuildRequest(
        provider.name,
        getattr(environment, "requires_python", ""),
        tuple(getattr(environment, "dependencies", ())),
        lock,
        tuple(getattr(environment, "files", None) or ()),
        _release_pins(provider),
        declared_inputs(provider.manifest),
    )


def _files_request(provider: DiscoveredProvider) -> BuildRequest:
    """What the start of a ``freecad`` provider builds its files-only environment from."""
    files = tuple(getattr(provider.manifest.environment, "files", None) or ())
    return BuildRequest(provider.name, "", (), None, files)


def _lock_text(provider: DiscoveredProvider, inputs: OpenedInputs) -> str | None | ProviderFailure:
    """The text of the lock's bytes the call opened (``inputs``), or None for a provider with no lock, or the failure
    of a lock that wasn't opened, is over the cap, doesn't match the manifest's sha256 over all its bytes or isn't
    text. The file is never read or resolved here (FR-066)."""
    if getattr(provider.manifest.environment, "lock", None) is None:
        return None
    data = _lock_bytes(provider, inputs)
    if isinstance(data, ProviderFailure):
        return data
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED, f"the lock of the manifest {provider.name} isn't UTF-8 text"
        )


def _lock_bytes(provider: DiscoveredProvider, inputs: OpenedInputs) -> bytes | ProviderFailure:
    """The bytes of the lock the call opened (``inputs``) for ``provider``, whose manifest names one, or the failure
    of a lock that wasn't opened, is over the cap or doesn't match the manifest's sha256 over all its bytes."""
    lock = getattr(provider.manifest.environment, "lock", None)
    opened = inputs.lock_of(provider.name)
    if lock is None or opened is None:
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
    return data


def _environment_command(
    provider: DiscoveredProvider, built: BuiltEnvironment
) -> list[str] | ProviderFailure:
    """The manifest's command with its program taken from the environment's ``bin`` folder. The program is a bare
    name there, ``python`` or an installed script; one that isn't is refused, so a ``uv`` provider never runs
    under a program the build didn't make."""
    program, *arguments = provider.manifest.command
    found = built.path / PROGRAM_FOLDER / program
    if program_problem(built.path, program) is not None:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"the command of {provider.name} must name a program in its environment's bin folder, "
            "such as python or an installed script, so it isn't started",
        )
    return [str(found), *arguments]

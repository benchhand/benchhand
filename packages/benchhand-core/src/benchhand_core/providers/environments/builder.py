# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The uv build lifecycle (spec 010, FR-030, FR-034, FR-035, FR-038, FR-075; research R9; critique C6; security
review S3 and S6).

``EnvironmentBuilder.build`` resolves a provider's dependencies, or takes the manifest's lock, into a resolved set
and its environment key, then builds the key's folder once:

1. ``uv python find`` names the interpreter. It never downloads, so with none installed a build, and the warmer's
   build job, runs ``uv python install <spec>`` once, under the Python install lock and the build's time and output
   limits, and finds again; uv's own settings say whether it may download (``UV_PYTHON_DOWNLOADS=never``,
   ``UV_OFFLINE``). The install is opt-in (``resolve``'s ``install_python``): a preflight's resolution installs
   nothing and fails with the finding that names ``uv python install <spec>``. An install that fails, or is stopped,
   is a failed build whose message names the command, with the end of uv's output. A probe reads the interpreter's
   exact version and platform tag. A lock is used as
   it is. Without one, ``uv pip compile --generate-hashes`` resolves the dependencies into a set that names no
   index. Each ``uv pip`` call gets its package sources from ``sources.py``: the lock's own, or for a lock that
   names none the one default index the key holds, with ``--no-config`` and no uv source variable in its
   environment; a uv setting that names another source refuses the build before anything is looked up.
2. ``fcntl.flock`` on ``<cache>/envs/<key>.lock`` gives one build per key across threads and servers. A caller that
   waits for it then finds the finished folder and builds nothing. The holder removes the partial folders of a
   killed build of the key, whose lock was free, before it builds.
3. ``uv venv --relocatable`` and ``uv pip sync --require-hashes`` build ``<cache>/envs/<key>.partial-<random>``, the marker is
   written last inside it, and one rename makes it ``<cache>/envs/<key>``. A folder is finished or absent. The
   venv is relocatable, so the scripts that installs put in it still run from the folder the rename gives it. The
   lock is held by the supervisor of each tool too, so it is released only once the tool's group is gone, even
   if the builder is killed. Both bounds are checked when the lock is taken and again before the rename.

A failed build is ``provider-environment-failed`` with the end of the build output, cut at the stderr tail's limit
and held as written (FR-073): the provider's hooks are UNKNOWN through it, and no other provider is touched. A time
limit or a lock wait that passes, or a cancel, ends the build's processes, removes its partial folder and leaves the
warm-up state ``stopped``; any other failure leaves it ``finished``, with the failure (data-model, EnvironmentState).

The two limits are the registry's ``providers.build_timeout_s`` and ``providers.build_lock_wait_s``. The time limit
bounds the resolution and the build each, all the tools of a phase together: the resolution's find, install and
second find share one deadline. The lock waits are not counted in it.

A locked provider that is rebuilt after its folder was deleted gets the same key, because the key reads only the
lock. An unlocked provider is resolved again on every call, so a rebuild may give another key: the result then
carries ``changed_from``, the key this builder last returned for that provider's same declared inputs, and the host
logs the change. Only a finished call is remembered, and one provider's history is never another's.

Pinned files (FR-071, T021): after the install and before the marker, each file of the request is downloaded into
``<partial>/files/<name>`` and kept only when its sha256 matches (``downloads.py``). The key covers the files' names
and digests, and each download has the registry's ``providers.download_timeout_s`` and ``providers.download_max_bytes``.
Each download ends by the earlier of its own time limit and the build's. A manifest whose file names differ only
in case fails before anything is built. A download that fails or mismatches is a failed build; one past the byte cap
or the time limit, or cancelled, leaves the state ``stopped`` (FR-075).

Build steps (spec 015, FR-059): a ``freecad`` environment's key is made by spec 015, and its build adds steps of
its own, a ``BuildSteps`` the resolved build carries. They run inside the partial folder after the files are
downloaded and before the marker, under the build's lock, deadline and cancel (``StepContext``). A step that raises
fails the build, which removes its partial folder and writes no marker. The resolved build names the folders the
steps make (``ResolvedBuild.layout``) and the records they write at its root with their exact bytes
(``ResolvedBuild.records``), and a found folder that lacks one, or holds another record, is rebuilt, never reused.

Not here: the checks of a lock's path and sha256 (T022). The caller reads the lock
once, checks it and gives its text.
"""

from __future__ import annotations

import dataclasses
import fcntl
import logging
import os
import shlex
import shutil
import sysconfig
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol

from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from packaging.version import Version

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import PROVIDER_ENVIRONMENT_FAILED, ProviderFailure
from benchhand_core.providers.environments.downloads import DownloadFailed, DownloadOverCap, download_pinned
from benchhand_core.providers.environments.key import (
    NO_SOURCE,
    EnvironmentKey,
    FreecadKeyInputs,
    LaunchedEnvironment,
    PinnedFileRef,
    ResolvedDistribution,
    environment_key,
)
from benchhand_core.providers.environments.lock import ResolvedSetError, names_index, parse_resolved_set
from benchhand_core.providers.environments.python_range import (
    SUPPORTED_PYTHON,
    SUPPORTED_PYTHON_NAMES,
    cpython_versions,
    meets_supported,
)
from benchhand_core.providers.environments.record import write_record
from benchhand_core.providers.environments.runner import (
    POLL_SECONDS,
    Bounds,
    ProgressCallback,
    ToolStopped,
    run_tool,
)
from benchhand_core.providers.environments.sources import (
    LOCK_SOURCES,
    SourceRefused,
    UvCall,
    UvSources,
    uv_sources,
)
from benchhand_core.providers.environments.store import (
    FILES_FOLDER,
    RootRecord,
    environments_folder,
    locate_environment,
    write_marker,
)

log = logging.getLogger("benchhand.providers")

# The registry's defaults, for a builder made with none; the edge passes the limits in force for the project
# (``cli/edge._builder``). ``providers.download_*`` bound the downloads of a provider environment's pinned files, not
# ``setup``'s FreeCAD download, which has the fixed ``env.limits.DOWNLOAD_*``.
BUILD_TIMEOUT_SECONDS = float(ENTRIES["providers.build_timeout_s"].default)
LOCK_WAIT_SECONDS = float(ENTRIES["providers.build_lock_wait_s"].default)
DOWNLOAD_TIMEOUT_SECONDS = float(ENTRIES["providers.download_timeout_s"].default)
DOWNLOAD_MAX_BYTES = int(ENTRIES["providers.download_max_bytes"].default)
TAIL_BYTES = int(ENTRIES["providers.stderr_tail_bytes"].default)
FILES_ONLY_INTERPRETER = "freecad"
"""What the key of a files-only ``freecad`` environment holds where a ``uv`` one holds its interpreter's version."""
MAX_TAIL_BYTES = sinks.LOG_BYTES
"""The most of a build's output a failure carries, whatever tail a caller asks for."""
PROGRESS_BYTES = sinks.PROGRESS_MESSAGE_BYTES
"""The build progress line is cut like a ``$/progress`` message (FR-073)."""
UV_NO_INTERPRETER = 2
"""The status of ``uv python find`` when no installed interpreter matches."""
VERSION_LIST_BYTES = 4 << 20
"""The most of a ``uv python list`` a read keeps: the list is about 70 KB, and one that outgrows this is unreadable."""
VERSION_LISTS = (
    ("python", "list", "--all-versions", "--only-downloads", "--output-format", "json", "--quiet"),
    ("python", "list", "--all-versions", "--only-installed", "--output-format", "json", "--quiet"),
)
"""The two lists of the CPythons uv can select: those it downloads, and those found on the host. ``--quiet`` keeps
uv's warnings about an interpreter it can't inspect out of the JSON."""
PYTHON_INSTALL_LOCK = "python-install.lock"
"""The lock under ``<cache>/envs`` that one ``uv python install`` at a time holds, across builds and servers."""
GET_UV = "install uv with its official installer or your system's package manager"
"""How a host without uv gets it, which each finding about a missing uv names."""
UV_MISSING_FIX = f"{GET_UV[0].upper()}{GET_UV[1:]}, then start the provider again."
"""The fix of a start or a build that found no uv to run."""

PROBE = "import sys, sysconfig; print('.'.join(map(str, sys.version_info[:3])), sysconfig.get_platform())"

WarmState = Literal["missing", "running", "stopped", "finished"]
"""An environment's warm-up state, spec 009's four values (FR-036, critique C5). A failed build leaves ``stopped`` or
``finished``."""


class EnvironmentBuildFailure(ProviderFailure):
    """A failed build, as the host diagnostic ``provider-environment-failed``. ``state`` is the warm-up state it
    leaves: ``stopped`` when a bound passed or the build was cancelled, else ``finished`` with this failure."""

    def __init__(  # noqa: PLR0913 - the failure's fields, each keyword-only
        self,
        message: str,
        *,
        state: WarmState,
        output: bytes = b"",
        tail_bytes: int = TAIL_BYTES,
        fix: str | None = None,
    ) -> None:
        shown = sinks.stderr_tail(output, _capped_tail(tail_bytes)).decode("utf-8") if output else ""
        text = f"{message}\nthe build output ended with:\n{shown}" if shown else message
        super().__init__(
            PROVIDER_ENVIRONMENT_FAILED,
            "infra.provider.environment_failed",
            text,
            detail=None if fix is None else {"fix": fix},
        )
        self.state: WarmState = state
        if shown:
            raw = shown.encode("utf-8")
            log.warning(
                "the end of the build output (%d bytes): %s",
                len(raw),
                shown,
                extra={"build_output_bytes": len(raw)},
            )


def _capped_tail(tail_bytes: int) -> int:
    return max(0, min(tail_bytes, MAX_TAIL_BYTES))


@dataclass(frozen=True)
class BuildRequest:
    """What one provider's environment is built from: its ``requires-python``, its declared dependencies and the
    text of its lock, or None for a provider that ships none, and the pinned files its manifest lists."""

    provider: str
    requires_python: str
    dependencies: tuple[str, ...]
    lock: str | None = None
    files: tuple[PinnedFile, ...] = ()
    only_binary: tuple[str, ...] = ()
    """Distributions the sync takes only as wheels (``uv pip sync --only-binary``): benchhand's own pins of an
    installed release, which are never built from source (bhn-l1veq). It changes nothing installed from a wheel, so
    the key doesn't hold it."""
    inputs: str | None = None
    """The digest of the manifest inputs the request comes from (``record.declared_inputs``), or None: each
    finished environment of a request that has one is recorded for a plain doctor to read (``record.write_record``,
    bead bhn-kv5q6). It never enters the key."""

    def file_refs(self) -> tuple[PinnedFileRef, ...]:
        return tuple(PinnedFileRef(pinned.name, pinned.sha256) for pinned in self.files)


@dataclass(frozen=True)
class BuiltEnvironment:
    """A finished environment: its key and folder, whether this call built it, and the key an unlocked provider
    resolved to the last time when that was another one."""

    key: EnvironmentKey
    path: Path
    built: bool
    changed_from: EnvironmentKey | None = None
    distributions: tuple[ResolvedDistribution, ...] = ()
    """The resolved set the folder was built from: the lock's, after any replacement of its placeholder pins."""
    target: tuple[str, str] | None = None
    """The interpreter's exact version and the platform tag the key holds; None for an environment with none."""

    def launched(self) -> LaunchedEnvironment:
        """What a process launched in this environment ran in, each entry's source blanked (``NO_SOURCE``)."""
        resolved = tuple(dataclasses.replace(each, source=NO_SOURCE) for each in self.distributions)
        return LaunchedEnvironment(self.key, resolved, self.target)


@dataclass(frozen=True)
class StepContext:
    """What a build step runs under: the ``uv`` the builder found, the folder tools start in, the build's bounds
    (its deadline and cancel), the key of the environment it builds and the deadline itself on the monotonic
    clock."""

    uv: str
    cwd: Path
    bounds: Bounds
    key: EnvironmentKey
    """The key of the environment being built, which a step may record in the folder."""
    held_fds: tuple[int, ...] = ()
    """The build lock's descriptor: a tool a step starts keeps it open until its group is gone, as the builder's own."""
    wheelhouse: Path | None = None
    """The builder's ``wheelhouse``: a step that installs pinned wheels passes it as ``--find-links``."""

    @property
    def cancel(self) -> threading.Event:
        return self.bounds.cancel

    @property
    def due(self) -> float:
        return self.bounds.due


class BuildSteps(Protocol):
    """The steps a kind adds to a build: called with the partial folder, before its marker is written. A failure is
    an ``EnvironmentBuildFailure``; ``ToolStopped`` ends the build as a stopped one."""

    def __call__(self, partial: Path, context: StepContext) -> None: ...


@dataclass(frozen=True)
class ResolvedBuild:
    """A request resolved to its environment key: the resolved set as the text ``uv pip sync`` reads, the same set
    parsed into ``distributions``, and the interpreter. ``build_resolved`` builds it."""

    request: BuildRequest
    key: EnvironmentKey
    text: str
    interpreter: str
    distributions: tuple[ResolvedDistribution, ...]
    files: tuple[PinnedFile, ...] = ()
    files_only: bool = False
    """A ``freecad`` environment: a folder for the pinned files and the marker, with no uv environment in it."""
    steps: BuildSteps | None = None
    """The steps of spec 015's build, run in the folder after the files."""
    layout: tuple[str, ...] = ()
    """The folders the steps make, relative to the environment: a folder without one of them isn't reused."""
    records: tuple[RootRecord, ...] = ()
    """The files the steps write at the environment's root, with their exact bytes: a folder whose file differs
    isn't reused."""
    target: tuple[str, str] | None = None
    """The interpreter's exact version and the platform tag the probe reported, which the key holds; for a
    ``freecad`` environment, FreeCAD's version with its Python's ABI tag, such as ``FreeCAD 1.1.4 (cp311)``, and
    the wheel platform its key holds; None for an environment with no interpreter."""
    sources: UvCall = LOCK_SOURCES
    """The package sources of the ``uv pip sync``, decided with the key (``UvSources.call``)."""

    def file_refs(self) -> tuple[PinnedFileRef, ...]:
        return tuple(PinnedFileRef(pinned.name, pinned.sha256) for pinned in self.files)


@dataclass
class _Call:
    """One ``build`` call: its cancel flag, the tail and progress its tools use, and the time limit of the phase
    under way, which ``begin`` starts."""

    cancel: threading.Event
    progress: ProgressCallback | None
    tail_bytes: int
    phase_seconds: float
    due: float = 0.0
    lock_fd: int | None = None
    """The build lock's descriptor while it is held: each tool's supervisor keeps it open until its group is gone."""

    def begin(self) -> None:
        """Start a phase, the resolution or the build: its tools together get the time limit."""
        self.due = time.monotonic() + self.phase_seconds

    def exclude(self, since: float) -> None:
        """Leave out of the phase's time limit the lock wait that began at ``since``: the deadline moves by it."""
        self.due += max(0.0, time.monotonic() - since)

    def check(self) -> None:
        """Raise ``ToolStopped`` when a bound has passed: the cancel, or the phase's time limit."""
        if (reason := self.bounds().stop_reason()) is not None:
            raise ToolStopped(reason, b"")

    def bounds(self) -> Bounds:
        return Bounds(self.due, self.cancel)


@dataclass
class EnvironmentBuilder:
    """Builds environments under ``cache``, with the ``uv`` found once at the server's start (T022)."""

    uv: str
    cache: Path
    environ: Mapping[str, str] | None = None
    """The environment whose uv settings name the sources of a build (``sources.uv_sources``), by default the
    server's own. Each ``uv pip`` call runs in the server's environment without uv's source variables."""
    build_timeout_s: float = BUILD_TIMEOUT_SECONDS
    lock_wait_s: float = LOCK_WAIT_SECONDS
    download_timeout_s: float = DOWNLOAD_TIMEOUT_SECONDS
    download_max_bytes: int = DOWNLOAD_MAX_BYTES
    tail_bytes: int = TAIL_BYTES
    wheelhouse: Path | None = None
    """A folder of wheels the sync may take a pinned wheel from, ``BENCHHAND_WHEELHOUSE``: a release candidate's
    downloaded wheels, whose own distributions are on no index. It is passed as ``--find-links`` to ``uv pip sync
    --require-hashes`` only, so it can't change what is installed: each pin's sha256 names its bytes, wherever they
    come from, and the key is the lock's. A resolution without a lock never reads it."""
    _last_keys: dict[tuple[str, str, tuple[str, ...]], EnvironmentKey] = field(
        default_factory=dict, repr=False
    )
    _history_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _supported: set[str] = field(default_factory=set, repr=False)
    """Each ``requires-python`` a CPython uv can select was found to meet, by ``require_supported_python`` (which lists
    afresh on every call). The resolution inside a build or warm-up runs after that call and trusts this, rather than
    list every interpreter on the host again (bead bhn-thd1c). A CPython removed since is still for ``uv python find``
    to report; a range that met none is never kept, so a CPython installed since is seen."""

    def sources(self) -> UvSources:
        """The one default index of a lock that names none, as uv's environment and settings name it. Raises
        ``EnvironmentBuildFailure`` naming the setting when they name a source the key can't hold."""
        try:
            return uv_sources(
                os.environ if self.environ is None else self.environ, cwd=environments_folder(self.cache)
            )
        except SourceRefused as refused:
            raise EnvironmentBuildFailure(
                f"{refused}, which the environment key can't say a distribution came from, so nothing is built "
                "or reused",
                state="finished",
                fix=refused.fix,
            ) from None

    @property
    def default_index(self) -> str:
        """The default index the key of a lock that names none holds, without credentials (``sources``)."""
        return self.sources().keyed

    def build(
        self,
        request: BuildRequest,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> BuiltEnvironment:
        """The finished environment of ``request``, built when it isn't there, installing the CPython its lock
        needs when none is installed. Raises ``EnvironmentBuildFailure``, which says the warm-up state it leaves."""
        resolved = self.resolve(request, progress=progress, cancel=cancel, install_python=True)
        return self.build_resolved(resolved, progress=progress, cancel=cancel)

    def resolve(
        self,
        request: BuildRequest,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
        install_python: bool = False,
    ) -> ResolvedBuild:
        """The key of ``request`` and what its build installs, under the time limit: it builds nothing. With no
        installed CPython that matches, it runs ``uv python install`` only when ``install_python`` is set, as a
        build does; else it fails naming that command, and installs and downloads nothing. Raises
        ``EnvironmentBuildFailure``."""
        call, envs = self._begin(progress, cancel)
        try:
            return self._resolve(request, call, envs, install_python=install_python)
        except ToolStopped as stopped:
            raise _stopped(stopped, call) from None

    def build_resolved(
        self,
        resolved: ResolvedBuild,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> BuiltEnvironment:
        """The finished environment of ``resolved``, built under the key's lock when it isn't there. Raises
        ``EnvironmentBuildFailure``."""
        call, envs = self._begin(progress, cancel)
        try:
            with _build_lock(envs / f"{resolved.key}.lock", self.lock_wait_s, call.cancel) as held:
                call.lock_fd = held
                path, built = self._ensure(resolved, call, envs)
        except ToolStopped as stopped:
            raise _stopped(stopped, call) from None
        self.record(resolved.request, resolved.key)
        return BuiltEnvironment(
            resolved.key,
            path,
            built,
            self._note_key(resolved.request, resolved.key),
            resolved.distributions,
            resolved.target,
        )

    def require_supported_python(
        self, request: BuildRequest, *, cancel: threading.Event | None = None
    ) -> None:
        """Raise the ``EnvironmentBuildFailure`` of a ``requires-python`` that no CPython of the supported range
        meets, before the caller prepares a lock or builds a wheel for it. It runs ``uv python list`` twice and
        nothing else, afresh on every call: what the caller goes on to prepare rests on it, so a range that met before
        isn't trusted. A list that can't be read leaves the question to uv, which fails on the combined range."""
        call, envs = self._begin(None, cancel)
        try:
            self._require_supported_python(request, call, envs, trust_met=False)
        except ToolStopped as stopped:
            raise _stopped(stopped, call) from None

    def _require_supported_python(
        self, request: BuildRequest, call: _Call, envs: Path, *, trust_met: bool
    ) -> None:
        if not request.requires_python.strip():
            return  # the supported range itself: what uv can select within it is for uv to say
        if trust_met and request.requires_python in self._supported:
            return
        versions = self._selectable_cpythons(call, envs)
        if versions and not meets_supported(request.requires_python, versions):
            self._supported.discard(request.requires_python)
            raise _unsupported_python(request)
        if versions:
            self._supported.add(request.requires_python)

    def _selectable_cpythons(self, call: _Call, envs: Path) -> list[Version]:
        """The CPython versions uv can select: its downloads and the interpreters found on the host. Empty when
        either list can't be read (uv failed, or printed what isn't a list), so that no one refuses on a guess."""
        listed = replace(call, tail_bytes=VERSION_LIST_BYTES)
        versions: list[Version] = []
        for arguments in VERSION_LISTS:
            code, output = self._execute([self.uv, *arguments], listed, envs)
            found = cpython_versions(output) if code == 0 else None
            if found is None:
                return []
            versions += found
        return versions

    @staticmethod
    def resolve_files_only(request: BuildRequest) -> ResolvedBuild:
        """The key of the ``freecad`` kind's environment of ``request``: a folder that holds the pinned files and
        the marker (FR-032, FR-071). It runs no process. The files don't depend on the FreeCAD that runs the
        provider, so the key covers the platform and the files' names and digests; the addons and the lock that
        spec 015's build puts in the folder are its own inputs. Raises ``EnvironmentBuildFailure``."""
        _refuse_aliases(request.files)
        try:
            key = environment_key(FILES_ONLY_INTERPRETER, sysconfig.get_platform(), (), request.file_refs())
        except ValueError as error:
            raise EnvironmentBuildFailure(f"the files can't be keyed: {error}", state="finished") from None
        return ResolvedBuild(request, key, "", "", (), request.files, files_only=True)

    @staticmethod
    def resolve_freecad(  # noqa: PLR0913 - the request and spec 015's inputs, each keyword-only
        request: BuildRequest,
        *,
        freecad_version: str,
        platform: str,
        packages: tuple[ResolvedDistribution, ...],
        inputs: FreecadKeyInputs,
        steps: BuildSteps,
        layout: tuple[str, ...] = (),
    ) -> ResolvedBuild:
        """The key and steps of a ``freecad`` environment of spec 015: spec 010's key over FreeCAD's version and
        platform, the lock's packages and the pinned files, with ``inputs`` added (FR-024, FR-059). ``layout``
        names the folders the steps make, which a found folder must hold to be reused. Its target is FreeCAD's
        version with ``inputs``' ABI tag, and ``platform``. It runs no process. Raises ``EnvironmentBuildFailure``."""
        _refuse_aliases(request.files)
        try:
            key = environment_key(freecad_version, platform, packages, request.file_refs(), freecad=inputs)
        except ValueError as error:
            raise EnvironmentBuildFailure(
                f"the environment can't be keyed: {error}", state="finished"
            ) from None
        target = (f"FreeCAD {freecad_version} ({inputs.abi})", platform)
        return ResolvedBuild(
            request,
            key,
            "",
            "",
            packages,
            request.files,
            files_only=True,
            steps=steps,
            layout=layout,
            target=target,
        )

    def found(self, resolved: ResolvedBuild) -> BuiltEnvironment | None:
        """The finished folder of ``resolved`` when the cache holds one, found without its lock, or None. Builds
        nothing."""
        ready = locate_environment(
            resolved.key,
            resolved.file_refs(),
            cache=self.cache,
            layout=resolved.layout,
            records=resolved.records,
        ).found
        if ready is None:
            return None
        self.record(resolved.request, resolved.key)
        return BuiltEnvironment(
            resolved.key,
            ready.path,
            False,
            self._note_key(resolved.request, resolved.key),
            resolved.distributions,
            resolved.target,
        )

    def _begin(self, progress: ProgressCallback | None, cancel: threading.Event | None) -> tuple[_Call, Path]:
        call = _Call(
            cancel or threading.Event(),
            self._capped(progress),
            _capped_tail(self.tail_bytes),
            self.build_timeout_s,
        )
        envs = environments_folder(self.cache)
        envs.mkdir(parents=True, exist_ok=True)
        call.begin()
        return call, envs

    @staticmethod
    def _capped(progress: ProgressCallback | None) -> ProgressCallback | None:
        if progress is None:
            return None
        return lambda line: progress(sinks.cap(line, PROGRESS_BYTES))

    def record(self, request: BuildRequest, key: EnvironmentKey) -> None:
        """Record ``key`` as the finished environment of ``request``'s provider when the request names its inputs
        (``record.write_record``), with the pinned files it was built with. The warm-up calls it too for each
        request merged into another's build of the same key. The receipt is derivable, so a write that fails is
        logged and the environment is still handed out."""
        if request.inputs is None:
            return
        try:
            write_record(self.cache, request.provider, key, request.inputs, request.file_refs())
        except (OSError, ValueError) as error:
            why = error.strerror if isinstance(error, OSError) else None
            log.warning(
                "the environment record of provider %s can't be written: %s",
                request.provider,
                why or type(error).__name__,
            )

    def _note_key(self, request: BuildRequest, key: EnvironmentKey) -> EnvironmentKey | None:
        """Remember the key this call returned for an unlocked provider's declared inputs, and give the one it
        returned last time when that differs. The history is per provider and changes under a lock."""
        if request.lock is not None:
            return None
        declared = (request.provider, request.requires_python, request.dependencies)
        with self._history_lock:
            earlier = self._last_keys.get(declared)
            self._last_keys[declared] = key
        if earlier is None or earlier == key:
            return None
        log.warning(
            "provider %s has no lock and resolved another set: its environment key changed from %s to %s",
            request.provider,
            earlier,
            key,
            extra={"provider_environment_key": key.digest},
        )
        return earlier

    def _resolve(
        self, request: BuildRequest, call: _Call, envs: Path, *, install_python: bool
    ) -> ResolvedBuild:
        """The key, the resolved set and the interpreter of ``request``."""
        _refuse_aliases(request.files)
        sources = self.sources()  # before any lookup: a found folder is never credited under another source
        self._require_supported_python(request, call, envs, trust_met=True)
        interpreter = self._interpreter(
            supported_python(request.requires_python), call, envs, install=install_python
        )
        version, platform = self._probe(interpreter, call, envs)
        text = (
            request.lock
            if request.lock is not None
            else self._compile(request, interpreter, call, envs, sources)
        )
        try:
            resolved = parse_resolved_set(text, default_index=sources.keyed)
            key = environment_key(version, platform, resolved, request.file_refs())
        except (ResolvedSetError, ValueError) as error:
            raise EnvironmentBuildFailure(
                f"the resolved set can't be keyed: {error}", state="finished"
            ) from None
        return ResolvedBuild(
            request,
            key,
            text,
            interpreter,
            resolved,
            request.files,
            target=(version, platform),
            sources=sources.call(names_index=names_index(text)),
        )

    def _run(
        self,
        command: Sequence[str],
        call: _Call,
        envs: Path,
        *,
        show: bool = False,
        pip: UvCall | None = None,
    ) -> bytes:
        """A build tool's output once it succeeds. A tool that fails, or can't start, is a failed build. A ``uv
        pip`` call runs with the environment of its sources, ``pip``."""
        code, output = self._execute(command, call, envs, show=show, pip=pip)
        if code != 0:
            raise self._failed(command, code, output, call)
        return output

    def _execute(
        self,
        command: Sequence[str],
        call: _Call,
        envs: Path,
        *,
        show: bool = False,
        pip: UvCall | None = None,
    ) -> tuple[int, bytes]:
        """A build tool's exit status and output. A tool that can't start is a failed build."""
        try:
            return run_tool(
                command,
                cwd=envs,
                bounds=call.bounds(),
                tail_bytes=call.tail_bytes,
                progress=call.progress if show else None,
                held_fds=() if call.lock_fd is None else (call.lock_fd,),
                env=None if pip is None else pip.environ(),
                inherit=pip is None,
            )
        except OSError as error:
            if command[0] == self.uv and not os.access(self.uv, os.X_OK):
                raise EnvironmentBuildFailure(
                    f"this host's uv at {self.uv} can't be run ({error.strerror or error}), so the build can't start",
                    state="finished",
                    fix=UV_MISSING_FIX,
                ) from None
            raise EnvironmentBuildFailure(f"can't run {command[0]!r}: {error}", state="finished") from None

    @staticmethod
    def _failed(command: Sequence[str], code: int, output: bytes, call: _Call) -> EnvironmentBuildFailure:
        return EnvironmentBuildFailure(
            f"{Path(command[0]).name} {command[1]} ended with status {code}",
            state="finished",
            output=output,
            tail_bytes=call.tail_bytes,
        )

    def _interpreter(self, requires_python: str, call: _Call, envs: Path, *, install: bool) -> str:
        """The interpreter ``uv python find`` names. ``find`` never downloads, so a host whose uv has not installed
        a matching CPython gets one from ``_no_interpreter``, the one place that installs it, when ``install`` is
        set; without it, the failure that names the install command."""
        found = self._find(requires_python, call, envs)
        if found is not None:
            return found
        if not install:
            raise _no_python(requires_python, b"", call, tried=False)
        return self._no_interpreter(requires_python, call, envs)

    def _find(self, requires_python: str, call: _Call, envs: Path) -> str | None:
        """The interpreter ``uv python find`` names, or None when no installed one matches."""
        command = [self.uv, "python", "find", requires_python]
        code, output = self._execute(command, call, envs)
        if code not in (0, UV_NO_INTERPRETER):
            raise self._failed(command, code, output, call)
        path = output.decode("utf-8", "replace").strip().splitlines() if code == 0 else []
        return path[-1].strip() if path else None

    def _no_interpreter(self, requires_python: str, call: _Call, envs: Path) -> str:
        """No installed interpreter matches: ``uv python install`` installs one under the Python install lock, so
        two builds don't both install, and ``find`` names it. A build that waited finds what the other installed.
        The install keeps uv's own download settings (``UV_PYTHON_DOWNLOADS``, ``UV_OFFLINE``) and puts no
        ``python3.x`` in the user's ``bin`` folder. It fails with the finding that names the command, with the end
        of uv's output; one stopped by the time limit or a cancel names it too. The first find, the install and the
        second find share the phase's deadline; only the lock wait is left out of it."""
        lock = envs / PYTHON_INSTALL_LOCK
        waiting = time.monotonic()
        with _build_lock(
            lock, self.lock_wait_s, call.cancel, holder="another build's Python install"
        ) as held:
            call.exclude(waiting)
            call.lock_fd = held
            try:
                if (found := self._find(requires_python, call, envs)) is not None:
                    return found
                code, output = self._install_python(requires_python, call, envs)
                found = self._find(requires_python, call, envs) if code == 0 else None
            finally:
                call.lock_fd = None
        if found is None:
            raise _no_python(requires_python, output, call, tried=True)
        return found

    def _install_python(self, requires_python: str, call: _Call, envs: Path) -> tuple[int, bytes]:
        """``uv python install``'s status and output. A stop names the command, keeping its reason and output."""
        install = [self.uv, "python", "install", "--no-bin", requires_python]
        try:
            return self._execute(install, call, envs, show=True)
        except ToolStopped as stopped:
            shown = shlex.join(["uv", "python", "install", "--no-bin", requires_python])
            raise ToolStopped(f"{stopped.reason} while `{shown}` ran", stopped.output) from None

    def _probe(self, interpreter: str, call: _Call, envs: Path) -> tuple[str, str]:
        """The interpreter's exact version and its platform tag, both part of the key. The probe runs isolated
        (``-I``: no ``PYTHONPATH``, no user site, no current folder on the path), without ``site`` (``-S``: no
        ``.pth`` hook or ``sitecustomize`` of the interpreter's own site-packages) and writes no bytecode (``-B``),
        so no startup code of the user's, the project's or the interpreter's runs in it and it writes nothing
        outside the cache."""
        words = (
            self._run([interpreter, "-I", "-S", "-B", "-c", PROBE], call, envs)
            .decode("utf-8", "replace")
            .split()
        )
        if len(words) != 2:
            raise EnvironmentBuildFailure(
                "the interpreter reported no version and platform", state="finished"
            )
        return words[0], words[1]

    def _compile(
        self, request: BuildRequest, interpreter: str, call: _Call, envs: Path, sources: UvSources
    ) -> str:
        """Resolve the declared dependencies from the one default index of ``sources``, with the hashes of the
        wheels, into a set that names no index: the key holds the index without its credentials, and the sync gets
        it again."""
        with tempfile.TemporaryDirectory(prefix="benchhand-resolve-") as scratch:
            declared, resolved = Path(scratch, "requirements.in"), Path(scratch, "resolved.txt")
            declared.write_text("".join(f"{line}\n" for line in request.dependencies), encoding="utf-8")
            command = [self.uv, "pip", "compile", str(declared), "--generate-hashes", "--no-header"]
            pip = sources.call(names_index=False)
            command += [*pip.options, "--python", interpreter, "-o", str(resolved)]
            self._run(command, call, envs, show=True, pip=pip)
            return resolved.read_text(encoding="utf-8")

    def _ensure(self, plan: ResolvedBuild, call: _Call, envs: Path) -> tuple[Path, bool]:
        """Under the key's lock: the finished folder, found or built."""
        call.begin()
        call.check()  # a cancelled build never answers, not even with a finished folder
        key = plan.key
        lookup = locate_environment(
            key, plan.file_refs(), cache=self.cache, layout=plan.layout, records=plan.records
        )
        if (found := lookup.found) is not None:
            return found.path, False
        for leftover in envs.glob(f"{key}.partial-*"):  # the lock is ours: no other build of the key is live
            _remove(leftover)
        partial = envs / f"{key}.partial-{os.urandom(4).hex()}"
        try:
            self._install(plan, partial, call, envs)
            call.check()  # a sync that ended after a bound passed doesn't publish
            final = envs / key.digest
            _remove(final)  # a folder the marker, layout, record or file check refused
            partial.rename(final)
        except BaseException:
            _remove(partial)
            raise
        return final, True

    def _install(self, plan: ResolvedBuild, partial: Path, call: _Call, envs: Path) -> None:
        if plan.files_only:
            partial.mkdir()
        else:
            self._sync(plan, partial, call, envs)
        self._download(plan, partial, call)
        if plan.steps is not None:
            held = () if call.lock_fd is None else (call.lock_fd,)
            plan.steps(
                partial, StepContext(self.uv, partial.parent, call.bounds(), plan.key, held, self.wheelhouse)
            )
        write_marker(partial, plan.key)  # last: a folder without it isn't finished

    def _sync(self, plan: ResolvedBuild, partial: Path, call: _Call, envs: Path) -> None:
        self._run(
            [self.uv, "venv", "--relocatable", "--python", plan.interpreter, str(partial)],
            call,
            envs,
            show=True,
        )
        with tempfile.TemporaryDirectory(prefix="benchhand-sync-") as scratch:
            pinned = Path(scratch, "requirements.txt")
            pinned.write_text(plan.text, encoding="utf-8")
            command = [
                self.uv,
                "pip",
                "sync",
                *plan.sources.options,
                "--python",
                str(partial / "bin" / "python"),
            ]
            if self.wheelhouse is not None:
                command += ["--find-links", str(self.wheelhouse)]
            command += [flag for name in plan.request.only_binary for flag in ("--only-binary", name)]
            self._run([*command, "--require-hashes", str(pinned)], call, envs, show=True, pip=plan.sources)

    def _download(self, plan: ResolvedBuild, partial: Path, call: _Call) -> None:
        """Each pinned file into the folder's ``files``, kept only on a sha256 match. Each download ends by the
        earlier of its own time limit and the build's; a cancel or a passed limit raises ``ToolStopped``."""
        if not plan.files:
            return
        folder = partial / FILES_FOLDER
        folder.mkdir()
        for pinned in plan.files:
            call.check()
            try:
                download_pinned(
                    pinned,
                    folder,
                    timeout_s=self.download_timeout_s,
                    max_bytes=self.download_max_bytes,
                    cancel=call.cancel,
                    build_due=call.due,
                )
            except DownloadFailed as failure:
                state: WarmState = "stopped" if isinstance(failure, DownloadOverCap) else "finished"
                raise EnvironmentBuildFailure(str(failure), state=state) from None


def supported_python(requires_python: str) -> str:
    """The interpreter request of a provider that declares ``requires_python``: that, within ``SUPPORTED_PYTHON``,
    so uv never picks a CPython outside the supported range. A provider that declares none gets the range itself."""
    declared = [each.strip() for each in requires_python.split(",") if each.strip()]
    kept = dict.fromkeys([*declared, *SUPPORTED_PYTHON.split(",")])  # in order, each bound once
    return ",".join(kept)


def _unsupported_python(request: BuildRequest) -> EnvironmentBuildFailure:
    """The provider's ``requires-python`` leaves no CPython in ``SUPPORTED_PYTHON``, so no interpreter could be
    installed for it: a failed build that names both ranges, whose fix is a release of the provider that supports
    one, not an install command that can't succeed."""
    return EnvironmentBuildFailure(
        f"provider {request.provider} requires an unsupported Python: its requires-python is "
        f"{request.requires_python!r} and benchhand supports CPython {SUPPORTED_PYTHON_NAMES} "
        f"({SUPPORTED_PYTHON!r})",
        state="finished",
        fix=(
            f"Use a release of provider {request.provider} whose requires-python allows CPython "
            f"{SUPPORTED_PYTHON_NAMES}."
        ),
    )


def _no_python(requires_python: str, output: bytes, call: _Call, *, tried: bool) -> EnvironmentBuildFailure:
    """No installed interpreter in the supported range matches the provider, and uv couldn't install one when it
    ``tried``: a failed build whose message names the command that installs one, with the end of the install's
    output, and whose fix is that command."""
    install = shlex.join(["uv", "python", "install", requires_python])
    why = " and uv couldn't install one" if tried else ""
    return EnvironmentBuildFailure(
        f"no supported CPython ({SUPPORTED_PYTHON_NAMES}) satisfies {requires_python!r}{why}: run `{install}`, then start the "
        "provider again",
        state="finished",
        output=output,
        tail_bytes=call.tail_bytes,
        fix=f"Run `{install}`",
    )


def _refuse_aliases(files: tuple[PinnedFile, ...]) -> None:
    """Fail a manifest with two file names that are one name when case is ignored: on a case-insensitive file
    system, one would land on the other."""
    seen: dict[str, str] = {}
    for pinned in files:
        if (other := seen.get(pinned.name.casefold())) is not None:
            raise EnvironmentBuildFailure(
                f"the pinned files {other} and {pinned.name} have the same name when case is ignored",
                state="finished",
            )
        seen[pinned.name.casefold()] = pinned.name


def _stopped(stopped: ToolStopped, call: _Call) -> EnvironmentBuildFailure:
    return EnvironmentBuildFailure(
        stopped.reason, state="stopped", output=stopped.output, tail_bytes=call.tail_bytes
    )


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with suppress(FileNotFoundError):
            path.unlink()


@contextmanager
def _build_lock(  # noqa: ANN202 - a generator context
    path: Path,
    wait_seconds: float,
    cancel: threading.Event,
    *,
    holder: str = "another build of this environment",
):
    """Hold ``flock`` on ``path``, waiting up to ``wait_seconds``, and give its descriptor. A cancel is checked
    before each try, and the wait limit before each try after the first, so a cancelled caller never takes the lock
    and one that waited too long doesn't either. Either is a failed build that leaves the state ``stopped``;
    ``holder`` names what held the lock."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        due = time.monotonic() + wait_seconds
        first = True
        while True:
            if cancel.is_set():
                raise EnvironmentBuildFailure(
                    "the build was cancelled while it waited for its lock", state="stopped"
                )
            if not first and time.monotonic() >= due:
                raise EnvironmentBuildFailure(
                    f"{holder} held its lock for more than {wait_seconds:g} s",
                    state="stopped",
                )
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                first = False
                time.sleep(POLL_SECONDS)
        yield descriptor
    finally:
        os.close(descriptor)  # closing releases the flock, unless a supervisor still holds the description

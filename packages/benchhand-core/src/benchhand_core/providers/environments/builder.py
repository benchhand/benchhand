# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The uv build lifecycle (spec 010, FR-030, FR-034, FR-035, FR-038, FR-075; research R9; critique C6; security
review S3 and S6).

``EnvironmentBuilder.build`` resolves a provider's dependencies, or takes the manifest's lock, into a resolved set
and its environment key, then builds the key's folder once:

1. ``uv python find`` names the interpreter, and a probe reads its exact version and platform tag. A lock is used as
   it is. Without one, ``uv pip compile --generate-hashes`` resolves the dependencies, and the index and find-links
   it used are part of the set it writes, so the key covers them.
2. ``fcntl.flock`` on ``<cache>/envs/<key>.lock`` gives one build per key across threads and servers. A caller that
   waits for it then finds the finished folder and builds nothing. The holder removes the partial folders of a
   killed build of the key, whose lock was free, before it builds.
3. ``uv venv`` and ``uv pip sync --require-hashes`` build ``<cache>/envs/<key>.partial-<random>``, the marker is
   written last inside it, and one rename makes it ``<cache>/envs/<key>``. A folder is finished or absent.

A failed build is ``provider-environment-failed`` with the end of the build output, cut at the stderr tail's limit
and held as written (FR-073): the provider's hooks are UNKNOWN through it, and no other provider is touched. A time
limit or a lock wait that passes, or a cancel, ends the build's processes, removes its partial folder and leaves the
warm-up state ``stopped``; any other failure leaves it ``finished``, with the failure (data-model, EnvironmentState).

The two limits are the registry's ``providers.build_timeout_s`` and ``providers.build_lock_wait_s``. The time limit
bounds the resolution and the build each, all the tools of a phase together. The lock wait is not counted in it.

A locked provider that is rebuilt after its folder was deleted gets the same key, because the key reads only the
lock. An unlocked provider is resolved again on every call, so a rebuild may give another key: the result then
carries ``changed_from``, the key this builder last gave the same declared inputs, and the host logs the change.

Not here: pinned-file downloads (T021), and the checks of a lock's path and sha256 (T022). The caller reads the lock
once, checks it and gives its text.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import PROVIDER_ENVIRONMENT_FAILED, ProviderFailure
from benchhand_core.providers.environments.key import EnvironmentKey, environment_key
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
from benchhand_core.providers.environments.runner import (
    POLL_SECONDS,
    Bounds,
    ProgressCallback,
    ToolStopped,
    run_tool,
)
from benchhand_core.providers.environments.store import (
    environments_folder,
    locate_environment,
    write_marker,
)

log = logging.getLogger("benchhand.providers")

# The registry's defaults; STUB(bhn-ut5o): the resolved values later. A caller passes the resolved ones.
BUILD_TIMEOUT_SECONDS = float(ENTRIES["providers.build_timeout_s"].default)
LOCK_WAIT_SECONDS = float(ENTRIES["providers.build_lock_wait_s"].default)
TAIL_BYTES = int(ENTRIES["providers.stderr_tail_bytes"].default)
DEFAULT_INDEX = "https://pypi.org/simple"
"""The index uv uses when nothing configures one: the effective default of a lock that names none (FR-030)."""
PROGRESS_BYTES = sinks.PROGRESS_MESSAGE_BYTES
"""The build progress line is cut like a ``$/progress`` message (FR-073)."""
PROBE = "import sys, sysconfig; print('.'.join(map(str, sys.version_info[:3])), sysconfig.get_platform())"

WarmState = Literal["finished", "stopped"]


class EnvironmentBuildFailure(ProviderFailure):
    """A failed build, as the host diagnostic ``provider-environment-failed``. ``state`` is the warm-up state it
    leaves: ``stopped`` when a bound passed or the build was cancelled, else ``finished`` with this failure."""

    def __init__(
        self, message: str, *, state: WarmState, output: bytes = b"", tail_bytes: int = TAIL_BYTES
    ) -> None:
        shown = sinks.stderr_tail(output, tail_bytes).decode("utf-8") if output else ""
        text = f"{message}\nthe build output ended with:\n{shown}" if shown else message
        super().__init__(PROVIDER_ENVIRONMENT_FAILED, "infra.provider.environment_failed", text)
        self.state = state
        if shown:
            raw = shown.encode("utf-8")
            log.warning(
                "the end of the build output (%d bytes): %s",
                len(raw),
                shown,
                extra={"build_output_bytes": len(raw)},
            )


@dataclass(frozen=True)
class BuildRequest:
    """What one provider's environment is built from: its ``requires-python``, its declared dependencies and the
    text of its lock, or None for a provider that ships none."""

    provider: str
    requires_python: str
    dependencies: tuple[str, ...]
    lock: str | None = None


@dataclass(frozen=True)
class BuiltEnvironment:
    """A finished environment: its key and folder, whether this call built it, and the key an unlocked provider
    resolved to the last time when that was another one."""

    key: EnvironmentKey
    path: Path
    built: bool
    changed_from: EnvironmentKey | None = None


@dataclass(frozen=True)
class _Plan:
    """What a build installs: the key, the resolved set as the text ``uv pip sync`` reads, and the interpreter."""

    key: EnvironmentKey
    text: str
    interpreter: str


@dataclass
class _Call:
    """One ``build`` call: its cancel flag, the tail and progress its tools use, and the time limit of the phase
    under way, which ``begin`` starts."""

    cancel: threading.Event
    progress: ProgressCallback | None
    tail_bytes: int
    phase_seconds: float
    due: float = 0.0

    def begin(self) -> None:
        """Start a phase, the resolution or the build: its tools together get the time limit."""
        self.due = time.monotonic() + self.phase_seconds

    def bounds(self) -> Bounds:
        return Bounds(self.due, self.cancel)


@dataclass
class EnvironmentBuilder:
    """Builds environments under ``cache``, with the ``uv`` found once at the server's start (T022)."""

    uv: str
    cache: Path
    default_index: str = DEFAULT_INDEX
    build_timeout_s: float = BUILD_TIMEOUT_SECONDS
    lock_wait_s: float = LOCK_WAIT_SECONDS
    tail_bytes: int = TAIL_BYTES
    _last_keys: dict[tuple[str, tuple[str, ...]], EnvironmentKey] = field(default_factory=dict, repr=False)

    def build(
        self,
        request: BuildRequest,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> BuiltEnvironment:
        """The finished environment of ``request``, built when it isn't there. Raises ``EnvironmentBuildFailure``,
        which says the warm-up state it leaves."""
        call = _Call(
            cancel or threading.Event(), self._capped(progress), self.tail_bytes, self.build_timeout_s
        )
        envs = environments_folder(self.cache)
        envs.mkdir(parents=True, exist_ok=True)
        try:
            call.begin()
            plan = self._resolve(request, call, envs)
            changed = self._note_key(request, plan.key)
            with _build_lock(envs / f"{plan.key}.lock", self.lock_wait_s, call.cancel):
                path, built = self._ensure(plan, call, envs)
        except ToolStopped as stopped:
            raise EnvironmentBuildFailure(
                stopped.reason, state="stopped", output=stopped.output, tail_bytes=self.tail_bytes
            ) from None
        return BuiltEnvironment(plan.key, path, built, changed)

    @staticmethod
    def _capped(progress: ProgressCallback | None) -> ProgressCallback | None:
        if progress is None:
            return None
        return lambda line: progress(sinks.cap(line, PROGRESS_BYTES))

    def _note_key(self, request: BuildRequest, key: EnvironmentKey) -> EnvironmentKey | None:
        """Remember the key of an unlocked provider's declared inputs, and give the earlier one when it differs."""
        if request.lock is not None:
            return None
        declared = (request.requires_python, request.dependencies)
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

    def _resolve(self, request: BuildRequest, call: _Call, envs: Path) -> _Plan:
        """The key, the resolved set and the interpreter of ``request``."""
        interpreter = self._interpreter(request.requires_python, call, envs)
        version, platform = self._probe(interpreter, call, envs)
        text = request.lock if request.lock is not None else self._compile(request, interpreter, call, envs)
        try:
            resolved = parse_resolved_set(text, default_index=self.default_index)
            key = environment_key(version, platform, resolved)
        except (ResolvedSetError, ValueError) as error:
            raise EnvironmentBuildFailure(
                f"the resolved set can't be keyed: {error}", state="finished"
            ) from None
        return _Plan(key, text, interpreter)

    def _run(self, command: Sequence[str], call: _Call, envs: Path, *, show: bool = False) -> bytes:
        """A build tool's output once it succeeds. A tool that fails, or can't start, is a failed build."""
        try:
            code, output = run_tool(
                command,
                cwd=envs,
                bounds=call.bounds(),
                tail_bytes=call.tail_bytes,
                progress=call.progress if show else None,
            )
        except OSError as error:
            raise EnvironmentBuildFailure(f"can't run {command[0]!r}: {error}", state="finished") from None
        if code != 0:
            raise EnvironmentBuildFailure(
                f"{Path(command[0]).name} {command[1]} ended with status {code}",
                state="finished",
                output=output,
                tail_bytes=call.tail_bytes,
            )
        return output

    def _interpreter(self, requires_python: str, call: _Call, envs: Path) -> str:
        output = self._run([self.uv, "python", "find", requires_python], call, envs)
        path = output.decode("utf-8", "replace").strip().splitlines()
        if not path:
            raise EnvironmentBuildFailure(f"no Python satisfies {requires_python!r}", state="finished")
        return path[-1].strip()

    def _probe(self, interpreter: str, call: _Call, envs: Path) -> tuple[str, str]:
        """The interpreter's exact version and its platform tag, both part of the key."""
        words = self._run([interpreter, "-c", PROBE], call, envs).decode("utf-8", "replace").split()
        if len(words) != 2:
            raise EnvironmentBuildFailure(
                "the interpreter reported no version and platform", state="finished"
            )
        return words[0], words[1]

    def _compile(self, request: BuildRequest, interpreter: str, call: _Call, envs: Path) -> str:
        """Resolve the declared dependencies, with the hashes of the wheels, the index and the find-links."""
        with tempfile.TemporaryDirectory(prefix="benchhand-resolve-") as scratch:
            declared, resolved = Path(scratch, "requirements.in"), Path(scratch, "resolved.txt")
            declared.write_text("".join(f"{line}\n" for line in request.dependencies), encoding="utf-8")
            command = [self.uv, "pip", "compile", str(declared), "--generate-hashes", "--no-header"]
            command += ["--emit-index-url", "--emit-find-links", "--python", interpreter, "-o", str(resolved)]
            self._run(command, call, envs, show=True)
            return resolved.read_text(encoding="utf-8")

    def _ensure(self, plan: _Plan, call: _Call, envs: Path) -> tuple[Path, bool]:
        """Under the key's lock: the finished folder, found or built."""
        call.begin()
        key = plan.key
        if (found := locate_environment(key, (), cache=self.cache).found) is not None:
            return found.path, False
        for leftover in envs.glob(f"{key}.partial-*"):  # the lock is ours: no other build of the key is live
            _remove(leftover)
        partial = envs / f"{key}.partial-{os.urandom(4).hex()}"
        try:
            self._install(plan, partial, call, envs)
            final = envs / key.digest
            _remove(final)  # a folder the marker check refused
            partial.rename(final)
        except BaseException:
            _remove(partial)
            raise
        return final, True

    def _install(self, plan: _Plan, partial: Path, call: _Call, envs: Path) -> None:
        self._run([self.uv, "venv", "--python", plan.interpreter, str(partial)], call, envs, show=True)
        with tempfile.TemporaryDirectory(prefix="benchhand-sync-") as scratch:
            pinned = Path(scratch, "requirements.txt")
            pinned.write_text(plan.text, encoding="utf-8")
            command = [self.uv, "pip", "sync", "--python", str(partial / "bin" / "python")]
            self._run([*command, "--require-hashes", str(pinned)], call, envs, show=True)
        write_marker(partial, plan.key)  # last: a folder without it isn't finished


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with suppress(FileNotFoundError):
            path.unlink()


@contextmanager
def _build_lock(path: Path, wait_seconds: float, cancel: threading.Event):  # noqa: ANN202 - a generator context
    """Hold ``flock`` on ``path``, waiting up to ``wait_seconds``. The wait ends at once on a cancel. A wait that
    passes, or a cancel, is a failed build that leaves the state ``stopped``."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        due = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
            if cancel.is_set():
                raise EnvironmentBuildFailure(
                    "the build was cancelled while it waited for its lock", state="stopped"
                )
            if time.monotonic() >= due:
                raise EnvironmentBuildFailure(
                    f"another build of this environment held its lock for more than {wait_seconds:g} s",
                    state="stopped",
                )
            time.sleep(POLL_SECONDS)
        yield
    finally:
        os.close(descriptor)  # closing releases the flock

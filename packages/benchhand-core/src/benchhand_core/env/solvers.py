# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX steps of ``benchhand setup`` (design-v8.7 §6 Install, OA-19; M3.14).

``SolverSource`` plans one step for each of the two tools that a project with load cases needs and doesn't have: a
project with no ``[[load_case]]`` in any part plans none, so a plain FDM install fetches no FEA binary. A tool is
*there* when it starts and reports the pinned version, in full, from the managed folder or from an absolute entry of
``PATH``. That is what setup checks, and no more: setup doesn't say the tool can solve, and the provider calls a
version a tool reports of itself self-reported. So a tool setup finds or installs is *installed and unverified*,
never *available*: for a project with load cases the plan carries the ``setup.solver_unverified`` note, which names
each tool installed already, and an apply names FEA in ``unavailable`` whatever its steps did, until a check that
asks the tools to mesh and solve exists. Each version read runs under spec 004's supervisor, which ends the tool's
group when this process ends. A managed tool counts only when its path resolves inside the managed
folder. For a tool that isn't:

- on a host with a pinned upstream archive (``solver-pins.toml``) the step is automatic. It downloads the archive,
  checks its SHA-256, extracts the one executable in a staging folder, starts it there to see that it reports the
  pinned version, and publishes it with one rename to ``<managed folder>/<tool>-<version>/bin/<tool>``, where the
  provider looks (``providers/solver-calculix``). A destination that is already there is credited only when its tool
  starts and reports the version, and is never overwritten: otherwise the step fails and says what to remove;
  The plan shows the URL, the SHA-256 and the size, and the plan digest binds the first two. The planner runs the
  step only with the user's consent and the ``download_solver`` agreement (``setup.solver_declined`` otherwise);
- on any other host the step is manual: the user puts the tool on ``PATH``.

benchhand fetches the programs from upstream only at the user's request, and never bundles or rehosts one. A digest
that doesn't match, an archive member that escapes or is no regular file or doesn't start, and a download that fails each
leave nothing under the tool's name, and the step fails with its own code.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import platform
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import platformdirs
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_contracts.models.provider.manifest_schema import PinnedFile

from benchhand_core.env import limits
from benchhand_core.env.setup import (
    SOLVER_STEP_PREFIX,
    SOLVER_UNVERIFIED,
    SetupContext,
    StepDone,
    StepFailed,
    StepOutcome,
)
from benchhand_core.freecad.unpack import ExtractRefused, extract_tar
from benchhand_core.jobs.identity import Unsupported
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.project.load import load_part
from benchhand_core.providers.environments.downloads import (
    DownloadDigestMismatch,
    DownloadFailed,
    download_pinned,
)
from benchhand_core.providers.environments.runner import ToolStopped

__all__ = [
    "DOWNLOAD_FAILED",
    "REFUSED",
    "ROOT_VARIABLE",
    "UNUSABLE",
    "PartUnreadable",
    "Pin",
    "SolverHost",
    "SolverSource",
    "load_pins",
]

REFUSED = "setup.solver_refused"
"""A download whose SHA-256 doesn't match its pin, or an archive that isn't what the pin says."""
DOWNLOAD_FAILED = "setup.solver_download_failed"
"""A download that failed or passed its time limit."""
UNUSABLE = "setup.solver_unusable"
"""A destination that is already there and holds no tool that starts and reports the pinned version."""
ROOT_VARIABLE = "BENCHHAND_SOLVER_ROOT"
"""Replaces the managed folder itself, as the provider's lookup reads it."""

MAX_PARTS = 1000
"""The most part folders one plan reads: a project of a lamp has a few dozen."""
VERSION_SECONDS = 5.0
"""The longest a tool is given to print its version."""
VERSION_BYTES = 65_536
"""The most of its output read as a version: a tool that prints more is not read at all."""
REAP_SECONDS = 5.0
"""The longest a killed tool is waited for."""
_PINS_FILE = "solver-pins.toml"
_INSTALLED = "solver.installed"
"""The key in ``SetupContext.state`` of where each tool was found at plan time, by name."""
_VERSION_READS = {
    "gmsh": (("--version",), re.compile(r"\A\s*(\d+\.\d+\.\d+)\s*\Z")),
    "ccx": (("-v",), re.compile(r"^\s*This is Version (\d+(?:\.\d+)*)\s*$", re.MULTILINE)),
}
"""How each tool is asked for its version and where it says so, as ``catalogue`` of the provider has them."""
_X86_64 = {"x86_64", "amd64", "x64"}
_ARM64 = {"arm64", "aarch64"}
_REFUSED_FIX = (
    "Run benchhand setup again. If the download is refused again, report the tool's name and your platform: "
    "or put the tool on PATH yourself."
)
_WONT_START_FIX = (
    "The downloaded tool didn't start here, or didn't report the pinned version, so it wasn't kept. It may need "
    "system libraries this machine lacks (`ldd` on the tool lists them): install them and run benchhand setup "
    "again, or put the tool on PATH yourself."
)
_DOWNLOAD_FIX = "Check the network, then run benchhand setup again, or put the tool on PATH yourself."
_UNUSABLE_FIX = (
    "Remove the folder {folder}, which holds no working tool, then run benchhand setup again, "
    "or put the tool on PATH yourself."
)


class PartUnreadable(Exception):  # noqa: N818 - named for what it says, not as an error suffix.
    """A part file that can't be read as a document, so what the plan needs can't be told."""


@dataclass(frozen=True)
class HostPin:
    """One upstream archive and the executable inside it."""

    name: str
    url: str
    sha256: str
    size_bytes: int
    member: str


@dataclass(frozen=True)
class Pin:
    """One tool: its pinned version, what its licence obliges us to say, and its archive for each host."""

    name: str
    title: str
    version: str
    licence: str
    source: str
    hosts: Mapping[str, HostPin]


def load_pins() -> tuple[Pin, ...]:
    """The pins of ``solver-pins.toml``, in file order."""
    data = tomllib.loads((files("benchhand_core.env") / _PINS_FILE).read_text(encoding="utf-8"))
    return tuple(_pin(name, table) for name, table in data.items())


def _pin(name: str, table: Mapping[str, object]) -> Pin:
    hosts = table["hosts"]
    assert isinstance(hosts, Mapping)
    return Pin(
        name=name,
        title=str(table["title"]),
        version=str(table["version"]),
        licence=str(table["licence"]),
        source=str(table["source"]),
        hosts={key: HostPin(**entry) for key, entry in hosts.items()},
    )


@dataclass(frozen=True)
class SolverHost:
    """The machine the lookup runs on, injected so a test builds one by hand."""

    system: str
    machine: str
    environ: Mapping[str, str]
    data_dir: Path

    @classmethod
    def current(cls) -> SolverHost:
        system = {"darwin": "macos", "linux": "linux"}.get(sys.platform, sys.platform)
        return cls(system, platform.machine(), dict(os.environ), platformdirs.user_data_path("benchhand"))

    @property
    def key(self) -> str | None:
        """``linux-x86_64``, ``linux-aarch64``, ``macos-arm64`` or ``macos-x86_64``; None for another system."""
        machine = self.machine.lower()
        if machine in _X86_64:
            architecture = "x86_64"
        elif machine in _ARM64:
            architecture = "arm64" if self.system == "macos" else "aarch64"
        else:
            return None
        return f"{self.system}-{architecture}" if self.system in {"linux", "macos"} else None

    @property
    def managed_root(self) -> Path:
        """The managed folder, resolved. An override that isn't absolute is not used: the provider runs in another
        working folder than setup, and both must name one folder."""
        override = self.environ.get(ROOT_VARIABLE)
        chosen = Path(override) if override and os.path.isabs(override) else self.data_dir / "solvers"
        return chosen.resolve()

    def executable(self, pin: Pin) -> Path:
        """Where the managed copy of ``pin``'s tool is."""
        return self.managed_root / f"{pin.name}-{pin.version}" / "bin" / pin.name

    def managed(self, pin: Pin) -> Path | None:
        """The managed copy of ``pin``'s tool when it is a file whose resolved path stays inside the managed folder."""
        path = self.executable(pin)
        if not path.is_file():
            return None
        return path if path.resolve().is_relative_to(self.managed_root) else None


type Download = Callable[[PinnedFile, Path, int], None]
"""Fetches the pinned file into the folder, keeping it under its name only when its SHA-256 matches: the file, the
folder and the most bytes."""


def download_from_upstream(pinned: PinnedFile, folder: Path, max_bytes: int) -> None:
    download_pinned(
        pinned,
        folder,
        timeout_s=limits.DOWNLOAD_TIMEOUT_S,
        max_bytes=max_bytes,
        cancel=threading.Event(),
    )


def reported_version(name: str, program: str | Path, environ: Mapping[str, str]) -> str | None:
    """The full version ``program`` prints when asked, or None when it prints none, fails, prints more than
    ``VERSION_BYTES``, passes ``VERSION_SECONDS`` or can't be started. It runs under spec 004's supervisor
    (``jobs/process.py``), which is given this process's id when it starts and kills the tool's whole group when the
    tool ends or this process does, however abruptly, in a scratch working folder of its own. Its output is read in
    chunks up to that bound, standard error with standard output, since gmsh prints its version on standard error.
    Whatever it started is ended, and it is waited for no longer than ``REAP_SECONDS``."""
    args, pattern = _VERSION_READS[name]
    env = {key: environ[key] for key in ("PATH", "HOME") if key in environ}
    with tempfile.TemporaryDirectory(prefix="benchhand-version-") as work:
        try:
            process = SupervisedProcess([str(program), *args], cwd=Path(work), env=env, output=None)
        except (OSError, Unsupported):
            return None
        try:
            due = time.monotonic() + VERSION_SECONDS
            output = _read_capped(process, VERSION_BYTES, due)
            code = _exit_code(process, due) if output is not None else None
        finally:
            _end_group(process)
    found = pattern.search(output.decode("utf-8", "replace")) if output is not None else None
    return found.group(1) if code == 0 and found else None


_POLL_SECONDS = 0.05


def _read_capped(process: SupervisedProcess, limit: int, due: float) -> bytes | None:
    """All that ``process`` wrote before its command ended, or None when it wrote more than ``limit`` bytes or didn't
    end by ``due``, on the monotonic clock. Nothing past ``limit`` bytes is kept, and a descendant that keeps a pipe
    open after the command ended doesn't hold the read."""
    descriptors = {stream.fileno() for stream in (process.stdout, process.stderr) if stream is not None}
    body = bytearray()
    while True:
        wait = min(_POLL_SECONDS, due - time.monotonic())
        if wait <= 0:
            return None
        ended = process.command_exited()
        _take(descriptors, body, wait, limit + 1)
        if len(body) > limit:
            return None
        if not descriptors or ended:
            return bytes(body)


def _exit_code(process: SupervisedProcess, due: float) -> int | None:
    """The command's exit status, once the supervisor has ended its group, or None when that takes past ``due``."""
    try:
        return process.wait(max(due - time.monotonic(), 0.0))
    except subprocess.TimeoutExpired:
        return None


def _take(descriptors: set[int], body: bytearray, wait: float, cap: int) -> None:
    """Read into ``body`` what is there within ``wait`` seconds, up to ``cap`` bytes in all. A descriptor at the end
    of its stream leaves ``descriptors``."""
    while len(body) < cap and descriptors:
        ready, _, _ = select.select(sorted(descriptors), [], [], wait)
        if not ready:
            return
        for descriptor in ready:
            if len(body) >= cap:
                return
            chunk = os.read(descriptor, min(1 << 16, cap - len(body)))
            if not chunk:
                descriptors.discard(descriptor)
            body += chunk
        wait = 0.0


def _end_group(process: SupervisedProcess) -> None:
    """Have the supervisor kill the tool's whole group and reap it, waiting no longer than ``REAP_SECONDS``."""
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        process.kill(REAP_SECONDS)
    for stream in (process.stdin, process.stdout, process.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


class SolverSource:
    """Plans and runs the ``solver.<tool>`` steps. ``host``, ``pins`` and ``download`` are injected."""

    name = "solver.binaries"

    def __init__(
        self,
        host: SolverHost | None = None,
        pins: Sequence[Pin] | None = None,
        download: Download = download_from_upstream,
    ) -> None:
        self._host = SolverHost.current() if host is None else host
        self._pins = tuple(load_pins() if pins is None else pins)
        self._download = download

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        if not _has_load_cases(context.root):
            return []
        installed = {pin.name: self._installed(pin) for pin in self._pins}
        context.state[_INSTALLED] = installed
        return [self._step(pin, context) for pin in self._pins if installed[pin.name] is None]

    def notes(self, context: SetupContext) -> Sequence[Finding]:
        """For a project with load cases, the note that FEA stays unavailable however the tools got here: setup only
        reads the version each tool prints, so a tool it finds or installs is installed and unverified, never
        available."""
        installed = context.state.get(_INSTALLED)
        if not isinstance(installed, dict):
            return []
        return [_unverified_note(self._pins, installed)]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        pin = next(pin for pin in self._pins if _step_id(pin) == step.id)
        archive = self._archive(pin)
        if archive is None:
            raise ValueError(step.id)
        final = self._host.managed_root / f"{pin.name}-{pin.version}"
        try:
            self._publish(pin, archive, final)
        except (DownloadDigestMismatch, _Mismatch):
            return StepFailed(REFUSED, _REFUSED_FIX, refused_sha256=True)
        except _WontStart:
            return StepFailed(REFUSED, _WONT_START_FIX)
        except (ExtractRefused, _NotTheTool):
            return StepFailed(REFUSED, _REFUSED_FIX)
        except _Occupied:
            return StepFailed(UNUSABLE, _UNUSABLE_FIX.format(folder=context.display(final)))
        except (DownloadFailed, ToolStopped):
            return StepFailed(DOWNLOAD_FAILED, _DOWNLOAD_FIX)
        return StepDone((context.display(final),))

    def _archive(self, pin: Pin) -> HostPin | None:
        """``pin``'s archive for this host, None when upstream has none that benchhand has checked."""
        return None if self._host.key is None else pin.hosts.get(self._host.key)

    def _installed(self, pin: Pin) -> str | None:
        """Where the tool that reports the pinned version is, the managed folder or ``PATH``, or None when it is in
        neither."""
        managed = self._host.managed(pin)
        if managed is not None and self._reports(pin, managed):
            return "in the managed folder"
        on_path = shutil.which(pin.name, path=_absolute_path(self._host.environ))
        if on_path is not None and self._reports(pin, on_path):
            return "on PATH"
        return None

    def _reports(self, pin: Pin, program: str | Path) -> bool:
        """Whether ``program`` starts and reports ``pin``'s whole version."""
        return reported_version(pin.name, program, self._host.environ) == pin.version

    def _step(self, pin: Pin, context: SetupContext) -> SetupStep:
        archive = self._archive(pin)
        need = (
            f"A part has load cases, so its analysis needs {pin.title} {pin.version}, which is licensed "
            f"{pin.licence} and runs as a separate program. Upstream publishes its source at {pin.source}."
        )
        fields: dict[str, object] = {
            "id": _step_id(pin),
            "needs_freecad": False,
            "state": "planned",
        }
        if archive is None:
            fields |= {
                "title": f"Put {pin.title} {pin.version} on PATH yourself",
                "reason": f"{need} benchhand has no download for this machine: install it so that "
                f"`{pin.name}` on PATH reports version {pin.version}.",
                "kind": "manual",
            }
        else:
            fields |= {
                "title": f"Download {pin.title} {pin.version}",
                "reason": f"{need} benchhand fetches it from upstream and never bundles it.",
                "kind": "automatic",
                "destination": context.display(self._host.managed_root / f"{pin.name}-{pin.version}"),
                "downloads": [
                    {
                        "name": f"{pin.title} {pin.version}",
                        "url": archive.url,
                        "sha256": archive.sha256,
                        "size_bytes": archive.size_bytes,
                    }
                ],
            }
        return SetupStep.model_validate(fields)

    def _publish(self, pin: Pin, archive: HostPin, final: Path) -> None:
        """Download, check, extract, start and publish ``pin``'s executable at ``final`` with one rename, or raise
        and leave nothing under ``final``. A destination that is already there stands only when its tool starts and
        reports the version, and is never overwritten: ``_Occupied`` otherwise."""
        if final.exists():
            self._stands(pin, final)
            return
        root = final.parent
        root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
        try:
            self._stage(pin, archive, staging)
            try:
                os.rename(staging / "publish", final)
            except OSError:
                if not final.exists():
                    raise
                self._stands(pin, final)  # another run published meanwhile
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _stands(self, pin: Pin, final: Path) -> None:
        """Raise ``_Occupied`` unless the tool at ``final`` starts and reports ``pin``'s version from inside the
        managed folder."""
        program = self._host.managed(pin)
        if program is None or not self._reports(pin, program):
            raise _Occupied

    def _stage(self, pin: Pin, archive: HostPin, staging: Path) -> None:
        downloads, unpacked = staging / "download", staging / "unpacked"
        downloads.mkdir()
        unpacked.mkdir()
        pinned = PinnedFile(name=archive.name, url=archive.url, sha256=archive.sha256)
        self._download(pinned, downloads, archive.size_bytes)
        file = downloads / archive.name
        if _sha256(file) != archive.sha256:
            raise _Mismatch
        extract_tar(
            file, unpacked, sha256=archive.sha256, deadline=time.monotonic() + limits.DOWNLOAD_TIMEOUT_S
        )
        member = unpacked / archive.member
        if member.is_symlink() or not member.is_file():
            raise _NotTheTool
        target = staging / "publish" / "bin"
        target.mkdir(parents=True)
        os.replace(member, target / pin.name)
        (target / pin.name).chmod(0o755)
        if not self._reports(pin, target / pin.name):
            raise _WontStart


class _Mismatch(Exception):  # noqa: N818
    """The downloaded bytes don't hash to the pin."""


class _NotTheTool(Exception):  # noqa: N818
    """The archive's member is missing or isn't a regular file."""


class _WontStart(Exception):  # noqa: N818
    """The archive's member doesn't start here, or doesn't report the pinned version."""


class _Occupied(Exception):  # noqa: N818
    """The destination is already there and holds no tool that starts and reports the pinned version."""


def _step_id(pin: Pin) -> str:
    return f"{SOLVER_STEP_PREFIX}{pin.name}"


def _unverified_note(pins: Sequence[Pin], installed: Mapping[str, str | None]) -> Finding:
    """The ``setup.solver_unverified`` note, naming each tool that is installed already and where."""
    names = " and ".join(pin.name for pin in pins)
    there = "; ".join(
        f"{pin.title} {pin.version} {installed[pin.name]}" for pin in pins if installed.get(pin.name)
    )
    message = (
        f"FEA stays unavailable: setup reads only the version that {names} print, and no check has asked either to "
        "mesh or solve, so a tool found or installed here is installed and unverified, never available."
    )
    if there:
        message += f" Installed and unverified: {there}."
    return Finding.model_validate(
        {
            "code": SOLVER_UNVERIFIED,
            "severity": Severity.info,
            "message": message,
            "action": "Nothing to run in setup: FEA becomes available once a check of the solver exists and passes.",
            "subject": SolverSource.name,
        }
    )


def _absolute_path(environ: Mapping[str, str]) -> str:
    """The absolute entries of ``PATH``: an empty or relative entry would search the working folder."""
    entries = environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(entry for entry in entries if os.path.isabs(entry))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _part_names(parts: Path) -> list[str]:
    """The names of the folders in ``parts``, read no further than ``MAX_PARTS`` and one more: more than that raises."""
    names: list[str] = []
    with contextlib.closing(os.scandir(parts)) as entries:
        for entry in entries:
            if not entry.is_dir(follow_symlinks=False):
                continue
            if len(names) >= MAX_PARTS:
                raise PartUnreadable
            names.append(entry.name)
    return names


def _has_load_cases(root: Path) -> bool:
    """Whether any part of the project at ``root`` has a ``[[load_case]]``. A project with no ``parts`` folder has
    none. A part file that can't be read as a document, or more than ``MAX_PARTS`` parts, raises: what the plan
    needs can't be told, and it is never read as nothing."""
    parts = root / "parts"
    if not parts.is_dir():
        return False
    for name in sorted(_part_names(parts)):
        if not (parts / name / "part.toml").exists():
            continue
        document = load_part(root, name).document
        if document is None:
            raise PartUnreadable
        if document.get("load_case"):
            return True
    return False

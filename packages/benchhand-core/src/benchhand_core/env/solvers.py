# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX steps of ``benchhand setup`` (design-v8.7 §6 Install, OA-19; M3.14).

``SolverSource`` plans one step for each of the two tools that a project with load cases needs and doesn't have: a
project with no ``[[load_case]]`` in any part plans none, so a plain FDM install fetches no FEA binary. A tool is
*there* when the tool itself reports the pinned version, from the managed folder or from ``PATH``. For a tool that
isn't:

- on a host with a pinned upstream archive (``solver-pins.toml``) the step is automatic. It downloads the archive,
  checks its SHA-256, extracts the one executable in a staging folder and publishes it with one rename to
  ``<managed folder>/<tool>-<version>/bin/<tool>``, where the provider looks (``providers/solver-calculix``).
  The plan shows the URL, the SHA-256 and the size, and the plan digest binds the first two. The planner runs the
  step only with the user's consent and the ``download_solver`` agreement (``setup.solver_declined`` otherwise);
- on any other host the step is manual: the user puts the tool on ``PATH``.

benchhand fetches the programs from upstream only at the user's request, and never bundles or rehosts one. A digest
that doesn't match, an archive member that escapes or is no regular file, and a download that fails each leave nothing
under the tool's name, and the step fails with its own code.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import signal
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
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_contracts.models.provider.manifest_schema import PinnedFile

from benchhand_core.env import limits
from benchhand_core.env.setup import (
    SOLVER_STEP_PREFIX,
    SetupContext,
    StepDone,
    StepFailed,
    StepOutcome,
)
from benchhand_core.freecad.unpack import ExtractRefused, extract_tar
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
ROOT_VARIABLE = "BENCHHAND_SOLVER_ROOT"
"""Replaces the managed folder itself, as the provider's lookup reads it."""

MAX_PARTS = 1000
"""The most part folders one plan reads: a project of a lamp has a few dozen."""
VERSION_SECONDS = 5.0
"""The longest a tool is given to print its version."""
VERSION_BYTES = 65_536
"""The most of its output read as a version."""
_PINS_FILE = "solver-pins.toml"
_VERSION_READS = {
    "gmsh": (("--version",), re.compile(r"\A\s*(\d+\.\d+\.\d+)\s*\Z")),
    "ccx": (("-v",), re.compile(r"This is Version (\d+\.\d+)\b")),
}
"""How each tool is asked for its version and where it says so, as ``catalogue`` of the provider has them."""
_X86_64 = {"x86_64", "amd64", "x64"}
_ARM64 = {"arm64", "aarch64"}
_REFUSED_FIX = (
    "Run benchhand setup again. If the download is refused again, report the tool's name and your platform: "
    "or put the tool on PATH yourself."
)
_DOWNLOAD_FIX = "Check the network, then run benchhand setup again, or put the tool on PATH yourself."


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
        override = self.environ.get(ROOT_VARIABLE)
        return (Path(override) if override else self.data_dir / "solvers").absolute()

    def executable(self, pin: Pin) -> Path:
        """Where the managed copy of ``pin``'s tool is."""
        return self.managed_root / f"{pin.name}-{pin.version}" / "bin" / pin.name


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
    """The version ``program`` prints when asked, or None when it prints none, fails, passes ``VERSION_SECONDS`` or
    can't be started. Its output is read up to ``VERSION_BYTES``, standard error with standard output, since gmsh
    prints its version on standard error."""
    args, pattern = _VERSION_READS[name]
    env = {key: environ[key] for key in ("PATH", "HOME") if key in environ}
    try:
        process = subprocess.Popen(  # noqa: S603 - a resolved program and fixed arguments, never a shell
            [str(program), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        output, _ = process.communicate(timeout=VERSION_SECONDS)
    except subprocess.TimeoutExpired:
        return None
    finally:
        _end_group(process)
    found = pattern.search(output[:VERSION_BYTES].decode("utf-8", "replace"))
    return found.group(1) if process.returncode == 0 and found else None


def _end_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.communicate()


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
        return [self._step(pin, context) for pin in self._pins if not self._there(pin)]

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
        except (ExtractRefused, _NotTheTool):
            return StepFailed(REFUSED, _REFUSED_FIX)
        except (DownloadFailed, ToolStopped):
            return StepFailed(DOWNLOAD_FAILED, _DOWNLOAD_FIX)
        return StepDone((context.display(final),))

    def _archive(self, pin: Pin) -> HostPin | None:
        """``pin``'s archive for this host, None when upstream has none that benchhand has checked."""
        return None if self._host.key is None else pin.hosts.get(self._host.key)

    def _there(self, pin: Pin) -> bool:
        """Whether the tool reports the pinned version, from the managed folder or from ``PATH``."""
        managed = self._host.executable(pin)
        on_path = shutil.which(pin.name, path=_absolute_path(self._host.environ))
        programs = [*([managed] if managed.is_file() else []), *([on_path] if on_path else [])]
        return any(
            reported_version(pin.name, program, self._host.environ) == pin.version for program in programs
        )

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
        """Download, check, extract and publish ``pin``'s executable at ``final`` with one rename, or raise and
        leave nothing under ``final``. A tool published there meanwhile, by another run, stands."""
        if final.exists():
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
        finally:
            shutil.rmtree(staging, ignore_errors=True)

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


class _Mismatch(Exception):  # noqa: N818
    """The downloaded bytes don't hash to the pin."""


class _NotTheTool(Exception):  # noqa: N818
    """The archive's member is missing or isn't a regular file."""


def _step_id(pin: Pin) -> str:
    return f"{SOLVER_STEP_PREFIX}{pin.name}"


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


def _has_load_cases(root: Path) -> bool:
    """Whether any part of the project at ``root`` has a ``[[load_case]]``. A project with no ``parts`` folder has
    none. A part file that can't be read as a document, or more than ``MAX_PARTS`` parts, raises: what the plan
    needs can't be told, and it is never read as nothing."""
    parts = root / "parts"
    if not parts.is_dir():
        return False
    names = sorted(entry.name for entry in os.scandir(parts) if entry.is_dir(follow_symlinks=False))
    if len(names) > MAX_PARTS:
        raise PartUnreadable
    for name in names:
        if not (parts / name / "part.toml").exists():
            continue
        document = load_part(root, name).document
        if document is None:
            raise PartUnreadable
        if document.get("load_case"):
            return True
    return False

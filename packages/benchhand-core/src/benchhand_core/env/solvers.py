# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gmsh and CalculiX step of ``benchhand setup`` (design-v8.7 §6 Install, OA-19; M3.14; bead bhn-u9dh5).

``SolverSource`` plans a step for a project that needs gmsh and CalculiX and doesn't have them: a project with no
``[[load_case]]`` in any part plans none. benchhand never downloads the two tools on their own. Upstream's own Linux
programs link against system libraries that a stock host can lack (CalculiX wants ``libgfortran.so.4``, which no
current Ubuntu ships), so the tools come from the pinned FreeCAD install: FreeCAD 1.1.4 ships gmsh 4.15.0 and CalculiX
2.23 in the folder of its ``freecadcmd``, with their libraries in the ``lib`` folder beside it. Those bundled tools
have been run on Linux aarch64 only; on Linux x86-64 and macOS arm64 they haven't been run yet (``BUNDLE_VERIFIED``).

A managed install is a place the tools are taken from only when its ``install.json`` is a regular file within its cap
that the generated ``env/freecad-install`` schema accepts, its ``freecadcmd`` is an executable file inside it, and its
version, platform, archive kind, URL and sha256 are those that ``freecad-versions.toml`` pins for one of
``BUNDLE_VERSIONS`` on this host's platform. The list is the one the FreeCAD download source reads for the same plan
(``freecad_download.shipped_versions``): one read of the file, whose bytes the call's stamp names, so a pin that
changes between the review and the apply changes the plan. The installed tree isn't hashed again. Any other folder
with a record is skipped, and the ``setup.solver_unverified`` note names it and why, so ``PATH`` is tried next. The record is read with
``storage.inside.read_regular``, which refuses a FIFO before it opens it and opens it without waiting. A tool is
*there* when it starts and reports an accepted version, in full, from such an install or from an absolute entry of
``PATH``. No library path is set for it: the bundled tools load their libraries through their own RPATH, and one set
here would reach the supervisor's Python too. For a tool that isn't there, the step is manual: it names gmsh 4.15.0 or
5.0.0 and ccx 2.23 or 2.24 on ``PATH``, or FreeCAD 1.1.4, and which platforms its bundled tools have run on. Setup
installs FreeCAD itself in its own step, and runs nothing here.

That is all setup checks: it doesn't say the tool can solve, and the provider calls a version a tool reports of itself
self-reported. So a tool setup finds is *installed and unverified*, never *available*: for a project with load cases
the plan carries the ``setup.solver_unverified`` note, which names each tool found already, and an apply names FEA in
``unavailable`` whatever its steps did, until a check that asks the tools to mesh and solve exists. Each version read
runs under spec 004's supervisor, which ends the tool's group when this process ends.

gmsh and CalculiX are GPL programs that run as separate processes. benchhand never bundles or rehosts them: they come
in the FreeCAD download from upstream, which the user asks for, or from ``PATH``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.models.env.setup_schema import SetupStep
from pydantic import ValidationError

from benchhand_core.env.freecad_download import shipped_versions
from benchhand_core.env.setup import (
    SOLVER_STEP_PREFIX,
    SOLVER_UNVERIFIED,
    Opener,
    SetupContext,
    StepOutcome,
)
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import INSTALL_RECORD, INSTALL_SCHEMA_ID, runnable
from benchhand_core.freecad.versions import VersionList, download_for, shipped, version_key
from benchhand_core.jobs.identity import Unsupported
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.middleware.containment import InputOutsideRoots
from benchhand_core.project.load import PART, judge, load_part, part_file
from benchhand_core.project.read import TOML_CAP_BYTES, decode
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)

__all__ = [
    "BUNDLE_VERSIONS",
    "BUNDLE_VERIFIED",
    "SOLVER_STEP",
    "TOOLS",
    "PartUnreadable",
    "SolverSource",
    "Tool",
    "has_load_cases",
]

SOLVER_STEP = f"{SOLVER_STEP_PREFIX}freecad"
"""The id of the one manual step: FreeCAD installed, or the tools on ``PATH``."""
MAX_PARTS = 1000
"""The most part folders one plan reads: a project of a lamp has a few dozen."""
VERSION_SECONDS = 5.0
"""The longest a tool is given to print its version."""
VERSION_BYTES = 65_536
"""The most of its output read as a version: a tool that prints more is not read at all."""
REAP_SECONDS = 5.0
"""The longest a killed tool is waited for."""
_INSTALLED = "solver.installed"
"""The key in ``SetupContext.state`` of where each tool was found at plan time, by name."""
_SKIPPED = "solver.skipped"
"""The key in ``SetupContext.state`` of each install folder skipped at plan time, and why."""
BUNDLE_VERSIONS = ("1.1.4",)
"""The FreeCAD versions whose bundle carries gmsh 4.15.0 and CalculiX 2.23 beside ``freecadcmd``: the tools are taken
only from an install of one of these, from the archive ``freecad-versions.toml`` pins for it. The provider's
``catalogue.BUNDLES`` names the same archives, and ``tests/test_solver_calculix_pins.py`` holds them equal."""
BUNDLE_VERIFIED = ("linux-aarch64",)
"""The platforms where FreeCAD 1.1.4's bundled gmsh and ccx have been started and reported their versions with nothing
but ``PATH`` (bead bhn-u9dh5). On ``linux-x86_64`` and ``macos-arm64`` they were inspected, not run."""
_UNVERIFIED_PLATFORMS = "Linux x86-64 and macOS arm64"
_PATH_FALLBACK = "gmsh 4.15.0 or 5.0.0 and ccx 2.23 or 2.24 on PATH"
_VERSION_READS = {
    "gmsh": (("--version",), re.compile(r"\A\s*(\d+\.\d+\.\d+)\s*\Z"), (0,)),
    "ccx": (("-v",), re.compile(r"^\s*This is Version (\d+(?:\.\d+)*)\s*$", re.MULTILINE), (0, 201)),
}
"""How each tool is asked for its version, where it says so and which exit codes count, as ``catalogue`` of the
provider has them. FreeCAD's CalculiX exits with 201 after it prints its banner for ``-v``."""


@dataclass(frozen=True)
class Tool:
    """One tool: the versions it is accepted at, newest first, and what its licence obliges us to say. These are the
    provider's (``providers/solver-calculix``, ``catalogue``), and ``tests/test_solver_calculix_pins.py`` holds them
    equal."""

    name: str
    title: str
    versions: tuple[str, ...]
    licence: str
    source: str


TOOLS = (
    Tool("gmsh", "gmsh", ("5.0.0", "4.15.0"), "GPL-2.0-or-later with an exception", "https://gmsh.info/src/"),
    Tool("ccx", "CalculiX", ("2.24", "2.23"), "GPL-2.0", "https://www.dhondt.de/"),
)


class PartUnreadable(Exception):  # noqa: N818 - named for what it says, not as an error suffix.
    """A part file that can't be read as a document, so what the plan needs can't be told."""


def reported_version(name: str, program: str | Path, environ: Mapping[str, str]) -> str | None:
    """The full version ``program`` prints when asked, or None when it prints none, fails, prints more than
    ``VERSION_BYTES``, passes ``VERSION_SECONDS`` or can't be started. It runs under spec 004's supervisor
    (``jobs/process.py``), which is given this process's id when it starts and kills the tool's whole group when the
    tool ends or this process does, however abruptly, in a scratch working folder of its own. Its output is read in
    chunks up to that bound, standard error with standard output, since gmsh prints its version on standard error.
    Whatever it started is ended, and it is waited for no longer than ``REAP_SECONDS``. It gets ``PATH`` and
    ``HOME`` and nothing else, so no library path: the supervisor that starts it is Python, and a bundled tool finds
    its libraries through its own RPATH."""
    args, pattern, exit_codes = _VERSION_READS[name]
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
    return found.group(1) if code in exit_codes and found else None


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
    """Plans the ``solver.freecad`` step. ``host`` is the machine, as the FreeCAD lookup has it, injected."""

    name = "solver.binaries"

    def __init__(self, host: Host | None = None) -> None:
        self._host = Host.current() if host is None else host

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        if not has_load_cases(context.root, context.opener):
            return []
        bundles, skipped = pinned_installs(self._host, shipped_versions(context))
        installed = {tool.name: self._installed(tool, bundles) for tool in TOOLS}
        context.state[_INSTALLED] = installed
        context.state[_SKIPPED] = skipped
        missing = [tool for tool in TOOLS if installed[tool.name] is None]
        return [_step(missing)] if missing else []

    def notes(self, context: SetupContext) -> Sequence[Finding]:
        """For a project with load cases, the note that FEA stays unavailable however the tools got here: setup only
        reads the version each tool prints, so a tool it finds is installed and unverified, never available. It names
        each install folder that was skipped, and why."""
        installed = context.state.get(_INSTALLED)
        if not isinstance(installed, dict):
            return []
        skipped = context.state.get(_SKIPPED)
        return [_unverified_note(installed, skipped if isinstance(skipped, list) else [])]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        """The step is manual, and the planner never runs a manual step."""
        raise ValueError(step.id)

    def _installed(self, tool: Tool, bundles: Sequence[tuple[Path, Path]]) -> str | None:
        """What the tool that reports an accepted version is, and where: in a pinned FreeCAD install, an install
        folder and the folder of its ``freecadcmd`` in ``bundles``, or on ``PATH``, or None when it is in neither."""
        for folder, bin_folder in bundles:
            program = bin_folder / tool.name
            if not (program.is_file() and program.resolve().is_relative_to(folder.resolve())):
                continue
            if (version := reported_version(tool.name, program, self._host.environ)) in tool.versions:
                return f"{tool.title} {version} in the FreeCAD install"
        on_path = shutil.which(tool.name, path=_absolute_path(self._host.environ))
        version = None if on_path is None else reported_version(tool.name, on_path, self._host.environ)
        return f"{tool.title} {version} on PATH" if version in tool.versions else None


def pinned_installs(
    host: Host, listed: VersionList | None = None
) -> tuple[list[tuple[Path, Path]], list[str]]:
    """``(folder, folder of its freecadcmd)`` of each managed install that is a pinned bundle for ``host`` by the
    supported list ``listed`` (the shipped one when None), newest version first and then by folder name, and a line
    for each folder with a record that was skipped, naming it and why. A folder with no record at all is not an
    install, and is not named."""
    pins = shipped() if listed is None else listed
    try:
        folders = sorted((entry for entry in host.managed_root.iterdir() if entry.is_dir()), key=str)
    except OSError:
        return [], []
    found: list[tuple[str, Path, Path]] = []
    skipped: list[str] = []
    for folder in folders:
        outcome = _pinned_install(folder, host, pins)
        if isinstance(outcome, tuple):
            found.append(outcome)
        elif outcome is not None:
            skipped.append(f"{folder}: {outcome}")
    # A stable sort, so installs of one version keep their folder order.
    found.sort(key=lambda each: version_key(each[0]), reverse=True)
    return [(folder, bin_folder) for _, folder, bin_folder in found], skipped


def _pinned_install(folder: Path, host: Host, pins: VersionList) -> tuple[str, Path, Path] | str | None:
    """``(version, folder, folder of its freecadcmd)`` of the install in ``folder``, why it isn't one the tools are
    taken from, or None when it has no record."""
    record = _install_record(folder)
    if record is None or isinstance(record, str):
        return record
    if (problem := _unpinned(record, host, pins)) is not None:
        return problem
    command = folder / record.freecadcmd
    if not (_stays_inside(folder, record.freecadcmd) and runnable(command)):
        return f"its freecadcmd {record.freecadcmd} isn't an executable file inside it"
    return record.version, folder, command.parent


def _stays_inside(folder: Path, relative: str) -> bool:
    """Whether ``relative`` resolves inside ``folder``: a link out of the install is not its ``freecadcmd``."""
    try:
        inside(folder, relative)
    except (PathOutsideRootError, OSError):
        return False
    return True


def _install_record(folder: Path) -> FreecadInstall | str | None:
    """The record of ``folder`` as the ``env/freecad-install`` contract reads it, why it can't be read so, or None
    when there is none."""
    try:
        data = json.loads(read_regular(folder / INSTALL_RECORD, MAX_TEXT_BYTES))
    except FileNotFoundError:
        return None
    except NotRegularFileError:
        return f"its {INSTALL_RECORD} isn't a regular file"
    except FileOverCapError:
        return f"its {INSTALL_RECORD} is larger than {MAX_TEXT_BYTES} bytes"
    except OSError as error:
        return f"its {INSTALL_RECORD} can't be read ({error.strerror or type(error).__name__})"
    except (ValueError, RecursionError):
        return f"its {INSTALL_RECORD} isn't JSON"
    if found := violations(INSTALL_SCHEMA_ID, data):
        return f"its {INSTALL_RECORD} breaks the env/freecad-install contract at {found[0].pointer or '/'}"
    try:
        return FreecadInstall.model_validate(data)
    except ValidationError:
        return f"its {INSTALL_RECORD} breaks the env/freecad-install contract"


def _unpinned(record: FreecadInstall, host: Host, pins: VersionList) -> str | None:
    """Why ``record`` names no archive that ``freecad-versions.toml`` pins for one of ``BUNDLE_VERSIONS`` on
    ``host``'s platform, or None when it names one."""
    here = host.platform
    if here is None or record.platform is not here:
        shown = "not one FreeCAD ships for" if here is None else here.value
        return f"it is FreeCAD for {record.platform.value}, and this machine is {shown}"
    if record.version not in BUNDLE_VERSIONS:
        return f"it is FreeCAD {record.version}, and the tools are taken only from FreeCAD {', '.join(BUNDLE_VERSIONS)}"
    entry = pins.find(record.version)
    pin = None if entry is None else download_for(entry, here)
    if pin is None or (pin.kind, pin.url, pin.sha256) != (record.kind, record.url, record.sha256):
        return f"its archive kind, URL or sha256 isn't the one pinned for FreeCAD {record.version} on {here.value}"
    return None


def _step(missing: Sequence[Tool]) -> SetupStep:
    names = " and ".join(tool.name for tool in missing)
    licences = "; ".join(
        f"{tool.title} is licensed {tool.licence}, and upstream publishes its source at {tool.source}"
        for tool in missing
    )
    return SetupStep.model_validate(
        {
            "id": SOLVER_STEP,
            "title": f"Put {names} on PATH, or install FreeCAD 1.1.4 (about 1 GB), which carries {names}",
            "reason": (
                f"A part has load cases, so its analysis needs {names}. Put {_PATH_FALLBACK}, in your own build "
                "or package. Or install FreeCAD 1.1.4, about 1 GB, which carries both: its bundled tools have been "
                f"run on Linux aarch64 only, and not yet on {_UNVERIFIED_PLATFORMS}, so there they may not start. "
                f"Each runs as a separate program: {licences}."
            ),
            "kind": "manual",
            "needs_freecad": False,
            "state": "planned",
        }
    )


def _unverified_note(installed: Mapping[str, str | None], skipped: Sequence[str]) -> Finding:
    """The ``setup.solver_unverified`` note, naming each tool that is installed already, with its version and where,
    and each install folder skipped, with why."""
    names = " and ".join(tool.name for tool in TOOLS)
    there = "; ".join(found for tool in TOOLS if (found := installed.get(tool.name)))
    message = (
        f"FEA stays unavailable: setup reads only the version that {names} print, and no check has asked either to "
        "mesh or solve, so a tool found here is installed and unverified, never available."
    )
    if there:
        message += f" Installed and unverified: {there}."
    if skipped:
        message += f" Skipped FreeCAD installs, whose tools weren't run: {'; '.join(skipped)}."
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


def has_load_cases(root: Path, opener: Opener | None = None) -> bool:
    """Whether any part of the project at ``root`` has a ``[[load_case]]``. A project with no ``parts`` folder has
    none. Each part file it reads is read once, through ``opener`` in a tool call, so the stamp names the bytes that
    decided the plan (spec 009, FR-058). A part file that can't be read as a document, or more than ``MAX_PARTS``
    parts, raises: what the plan needs can't be told, and it is never read as nothing."""
    parts = root / "parts"
    if not parts.is_dir():
        return False
    for name in sorted(_part_names(parts)):
        if not (parts / name / "part.toml").exists():
            continue
        document = _part_document(root, name, opener)
        if document is None:
            raise PartUnreadable
        if document.get("load_case"):
            return True
    return False


def _part_document(root: Path, name: str, opener: Opener | None) -> dict[str, object] | None:
    """The document of the part ``name``, or None when it can't be read as one. Without ``opener`` the project's own
    loader reads it; with one, the file is placed inside the project as that loader places it, read once through
    ``opener`` within the loader's cap, and those bytes are parsed, so the stamp and the plan see one read."""
    if opener is None:
        return load_part(root, name).document
    relative = part_file(name)
    try:
        with opener(inside(root, relative)) as handle:
            data = handle.read(TOML_CAP_BYTES + 1)
    except (PathOutsideRootError, InputOutsideRoots, OSError):
        return None
    if len(data) > TOML_CAP_BYTES:
        return None
    text = decode(relative, data)
    return None if isinstance(text, Finding) else judge(relative, text, PART).document

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed FreeCAD download step (spec 015, FR-013 to FR-019, FR-044, FR-054, FR-064, FR-065; SC-004; research
R4; ADR-0005; ADR-0026; data-model.md, Download step; ported from the prior branch ``aa7591cd``).

Only spec 009's ``setup`` calls this module. No MCP tool or CLI command reaches it (FR-019); a test fails when a module
of ``benchhand_core.tools`` or the MCP middleware imports it.

``install_offered`` is setup's path: it installs the one version ``freecad-versions.toml`` offers for the host's
platform, the newest ``supported`` one with a download there (FR-014). ``install_pinned`` is the compatibility suite's
path (FR-054): it installs the archive that one entry, a ``supported`` or a ``candidate`` one, pins for the host's
platform, with consent and without the setup offer. The download is always the entry's own, so the bytes are checked
against that entry's sha256 (FR-015). Both take ``consent`` and fetch nothing, and open no connection, without it
(FR-013). The outcome is ``Installed``, ``AlreadyInstalled``, ``Unconfirmed`` or ``Failed`` with a finding; the step
doesn't raise for a refusal.

A run, under one deadline of ``DOWNLOAD_TIMEOUT_S`` that the extraction shares (FR-017):

1. take an exclusive lock on ``<root>/.<version>.lock``, waiting until the deadline, so that a second installer of one
   version finds the first one's install and changes nothing (FR-065); remove the abandoned staging folders whose
   version lock no other installer holds. A lock file is opened without following a link and must be a regular file,
   so a link there, dangling or not, creates nothing where it points: for this version it is
   ``freecad.install_conflict``, and an abandoned staging folder behind one stays, with a note;
2. a ``<root>/<version>`` folder with a valid ``install.json`` of the same version and sha256, whose recorded
   ``freecadcmd`` stays inside it and prints that version to the same ``--version`` read, is ``AlreadyInstalled``,
   with no transfer. One whose ``freecadcmd`` is gone or can't be started, any other folder, and a link there are
   ``freecad.install_conflict`` and stay as they are: a broken install is reported, never replaced;
3. stage in ``<root>/.staging-<version>-<random>``, inside the managed root so that the one rename stays on the
   destination's filesystem: stream the download through sha256, held to ``DOWNLOAD_MAX_BYTES`` and the deadline as
   the bytes arrive, and refuse it unless it has the listed sha256, before anything is unpacked (FR-015); unpack the
   tree into ``install/`` by the archive's kind under the extraction caps (FR-016, FR-064); find ``freecadcmd`` in it,
   a file the lookup can run (``lookup.runnable``), and run it once with ``--version`` by the lookup's own version
   read (``lookup.read_version_outcome``), under the probe's limits and the deadline: unless it prints the version
   being installed, the tree is refused as ``freecad.extract_refused`` and never published; sync every file and
   folder of the tree, with the deadline checked before each sync; write ``install.json`` last, by the atomic write,
   once the deadline is checked again;
4. check the deadline a last time, then rename ``install/`` to ``<root>/<version>`` once by the no-replace rename,
   which refuses anything there by then, an empty folder included, and sync the root (FR-065). A sync that fails after the rename is ``Unconfirmed``: the
   install is in place, but it may not survive a system crash.

A failure or an interrupt removes its staging and touches no install. A staging folder the extraction left unreadable
is made the owner's again and removed: each of its folders is opened from its parent's descriptor without following
a link and repaired through its own descriptor, so the repair changes nothing outside the folder. One whose folder
turns into a link while it is repaired, and one that still can't be removed, is left and reported in the outcome's
``notes`` as ``freecad.staging_left``. The step never writes into a FreeCAD it didn't install and never removes an
install (FR-018): a version already installed is never replaced.

A run killed after its rename and before it removed its staging leaves the archive in that folder beside a working
install, which a later run of the step would clear, though setup runs none for a FreeCAD that works.
``abandoned_staging`` lists such folders without changing anything, for setup's plan, and
``remove_abandoned_staging`` removes the ones the plan named whose version lock nobody holds, for its consented
step, and reports each that another installer has locked since.

The default transport is spec 010's bounded HTTPS stream (``downloads.open_https``): each socket operation waits at
most a second before the deadline is checked again, redirects are followed by hand, to ``https`` only, without reading
their bodies, a malformed one refused as ``freecad.download_failed``, and ``https_proxy`` is followed. A test passes a local transport, a callable that opens a stream for a
url and a deadline.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final, Protocol
from urllib.parse import urlsplit

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.models.env.freecad_versions_schema import (
    FreecadArchiveKind,
    FreecadPlatform,
    FreecadVersion,
    FreecadVersionStatus,
)
from pydantic import ValidationError

from benchhand_core.config import in_force
from benchhand_core.env import limits as env_limits
from benchhand_core.env.probe import ProbeLimits, ProbeOutcome
from benchhand_core.freecad import findings
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.limits import LIMITS
from benchhand_core.freecad.lookup import (
    INSTALL_RECORD,
    INSTALL_SCHEMA_ID,
    VERSION_READ_MAX_BYTES,
    read_record,
    read_version_outcome,
    runnable,
)
from benchhand_core.freecad.unpack import (
    FREECAD_EXTRACT_REFUSED,
    ExtractRefused,
    extract_appimage,
    extract_dmg,
)
from benchhand_core.freecad.versions import VersionList, download_for, shipped
from benchhand_core.providers.environments.downloads import DownloadFailed, open_https
from benchhand_core.providers.environments.runner import ToolStopped
from benchhand_core.storage.atomic import sync_file, sync_folder, write_atomic
from benchhand_core.storage.bundles import rename_noreplace
from benchhand_core.storage.inside import PathOutsideRootError, inside

DOWNLOAD_DIGEST_MISMATCH: Final = "freecad.download_digest_mismatch"
DOWNLOAD_LIMIT: Final = "freecad.download_limit"
DOWNLOAD_FAILED: Final = "freecad.download_failed"
INSTALL_UNCONFIRMED: Final = "freecad.install_unconfirmed"
STAGING_LEFT: Final = "freecad.staging_left"
DECLINED: Final = "setup.freecad_declined"

STAGING_PREFIX = ".staging-"
TREE_FOLDER = "install"
"""The folder of the staging folder that holds the unpacked install, the one that is renamed to ``<version>``."""
BLOCK_BYTES = 1 << 20
LOCK_POLL_S = 0.05

_STAGING = re.compile(rf"^{re.escape(STAGING_PREFIX)}(?P<version>[0-9]+\.[0-9]+\.[0-9]+)-[0-9a-f]{{16}}$")
_INSTALLABLE = (FreecadVersionStatus.supported, FreecadVersionStatus.candidate)
_LOCK_OPEN = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_NOT_A_FILE = frozenset({errno.ELOOP, errno.EMLINK, errno.EISDIR, errno.ENXIO})
"""What opening a lock gives for a link (``ELOOP``, ``EMLINK`` on some systems), a folder or a socket."""
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_OWN_FOLDER = _FOLDER | os.O_NOFOLLOW
_NOT_A_FOLDER = frozenset({errno.ELOOP, errno.ENOTDIR})
"""What a no-follow open of a folder gives for a link (``ELOOP``, or ``ENOTDIR`` with ``O_DIRECTORY``) or a file."""


class Readable(Protocol):
    def read(self, size: int, /) -> bytes: ...


Transport = Callable[[str, float], AbstractContextManager[Readable]]
"""Opens ``url`` for reading, bounded by the deadline it is given, a ``time.monotonic()`` value. A test passes a
local one."""


@dataclass(frozen=True)
class Installed:
    """A version this run installed and synced: its record and its folder. ``notes`` hold a staging folder that
    couldn't be removed."""

    record: FreecadInstall
    folder: Path
    notes: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class AlreadyInstalled:
    """A version that already had a valid record with the same sha256: nothing was fetched or changed."""

    record: FreecadInstall
    folder: Path
    notes: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Unconfirmed:
    """A version this run published, whose durability is unconfirmed: the rename put it in place, but the sync of
    the managed root after it failed, so a system crash may lose it. Not a success; ``finding``,
    ``freecad.install_unconfirmed``, says why."""

    record: FreecadInstall
    folder: Path
    finding: Finding
    notes: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Failed:
    """A step that installed nothing, with the finding that says why. Its staging is removed, or ``notes`` say it
    was left."""

    finding: Finding
    notes: tuple[Finding, ...] = ()


InstallResult = Installed | AlreadyInstalled | Unconfirmed | Failed


class _Stopped(Exception):
    """A refusal of the step, with its finding."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


class _NotALock(Exception):
    """A lock path that is a link or isn't a regular file."""


class _RepairStopped(Exception):
    """A folder of a staging folder under repair that turned into a link or a file: the repair stops there."""


@dataclass(frozen=True)
class _Plan:
    host: Host
    version: str
    download: FreecadPlatform
    transport: Transport
    probe: ProbeLimits
    """The limits of the ``--version`` read that checks the install starts, lowered to the deadline's time left."""

    @property
    def root(self) -> Path:
        return self.host.managed_root

    @property
    def final(self) -> Path:
        return self.root / self.version


def install_offered(
    host: Host,
    *,
    consent: bool,
    versions: VersionList | None = None,
    transport: Transport | None = None,
    probe: ProbeLimits | None = None,
) -> InstallResult:
    """Setup's path: install the version the list offers for ``host``'s platform, or fail with a finding when it
    offers none. A ``candidate``, ``deprecated`` or ``removed`` version is never offered (FR-014, FR-054).
    ``probe`` is the limits of the ``--version`` read that checks the install starts, the lookup's default when
    None; setup passes the doctor's."""
    listed = shipped() if versions is None else versions
    found = listed.offer(host.platform) if host.platform is not None else None
    if found is None:
        return Failed(_nothing_offered(host, listed))
    entry, download = found
    return _install(host, entry.version, download, consent, (transport, probe))


def install_pinned(
    host: Host,
    entry: FreecadVersion,
    *,
    consent: bool,
    transport: Transport | None = None,
    probe: ProbeLimits | None = None,
) -> InstallResult:
    """The compatibility suite's path (FR-054): install the archive that ``entry`` pins for this host's platform,
    whether ``entry`` is ``supported`` or a ``candidate``, checked against ``entry``'s sha256. It is not setup's
    offer, and no CLI command or MCP tool calls it. A ``deprecated`` or ``removed`` entry, and one without a download
    for this platform, are refused."""
    if entry.status not in _INSTALLABLE:
        return Failed(_not_installable(entry, f"is {entry.status.value}"))
    download = download_for(entry, host.platform) if host.platform is not None else None
    if download is None:
        named = host.platform.value if host.platform is not None else "this machine"
        return Failed(_not_installable(entry, f"has no download for {named}"))
    return _install(host, entry.version, download, consent, (transport, probe))


def _nothing_offered(host: Host, listed: VersionList) -> Finding:
    if listed.versions is None:
        return listed.findings[0]
    named = f"on {host.platform.value}" if host.platform is not None else "for this machine"
    return findings.error(
        findings.UNSUPPORTED_VERSION,
        None,
        f"no supported FreeCAD has a download {named}, so none was offered",
        action="set FREECADCMD to a supported FreeCAD",
    )


def _not_installable(entry: FreecadVersion, why: str) -> Finding:
    return findings.error(
        findings.UNSUPPORTED_VERSION,
        None,
        f"FreeCAD {entry.version} {why}, so it wasn't installed",
        action="install a supported FreeCAD with `benchhand setup`",
    )


def _install(
    host: Host,
    version: str,
    download: FreecadPlatform,
    consent: bool,
    means: tuple[Transport | None, ProbeLimits | None],
) -> InstallResult:
    if not consent:
        return Failed(
            findings.error(
                DECLINED,
                None,
                f"FreeCAD {version} wasn't downloaded: no consent was given, so nothing was fetched",
                action="run `benchhand setup` and agree to the download",
            )
        )
    transport, probe = means
    plan = _Plan(
        host,
        version,
        download,
        fetch_https if transport is None else transport,
        probe or ProbeLimits(timeout_s=in_force.value(LIMITS[0]), max_output_bytes=VERSION_READ_MAX_BYTES),
    )
    deadline = time.monotonic() + env_limits.DOWNLOAD_TIMEOUT_S
    notes: list[Finding] = []
    result: InstallResult
    try:
        result = _run(plan, deadline, notes)
    except _Stopped as refusal:
        result = Failed(refusal.finding)
    except ExtractRefused as refusal:
        result = Failed(_refused(plan, refusal))
    except (OSError, http.client.HTTPException) as failure:
        result = Failed(_failure(plan, failure, deadline))
    return replace(result, notes=tuple(notes)) if notes else result


def _refused(plan: _Plan, refusal: ExtractRefused) -> Finding:
    return findings.error(
        FREECAD_EXTRACT_REFUSED,
        str(plan.final),
        f"the download wasn't installed: {refusal}",
        action="run benchhand setup again; if it is refused again, report the FreeCAD version and platform",
    )


def _reason(failure: Exception) -> str:
    return getattr(failure, "strerror", None) or str(failure) or type(failure).__name__


def _failure(plan: _Plan, failure: Exception, deadline: float) -> Finding:
    if time.monotonic() >= deadline:
        return _deadline_passed(plan)
    return findings.error(
        DOWNLOAD_FAILED,
        str(plan.final),
        f"FreeCAD {plan.version} wasn't installed: {_reason(failure)}",
        action="check the network and the managed folder, then run `benchhand setup` again",
    )


def _deadline_passed(plan: _Plan) -> Finding:
    return findings.error(
        DOWNLOAD_LIMIT,
        str(plan.final),
        f"FreeCAD {plan.version} wasn't installed: the step passed its {env_limits.DOWNLOAD_TIMEOUT_S}-second limit",
        action="check the network, then run `benchhand setup` again",
    )


def _run(plan: _Plan, deadline: float, notes: list[Finding]) -> InstallResult:
    plan.root.mkdir(parents=True, exist_ok=True)
    with _version_lock(plan, deadline):
        _remove_abandoned(plan.root, plan.version, notes)
        if (existing := _existing(plan)) is not None:
            _check_existing(plan, existing, deadline)
            return AlreadyInstalled(existing, plan.final)
        staging = plan.root / f"{STAGING_PREFIX}{plan.version}-{secrets.token_hex(8)}"
        staging.mkdir(mode=0o700)
        try:
            record = _stage(plan, staging, deadline)
            return _publish(staging, record, plan, deadline)
        finally:
            _remove_owned(staging, notes)


# The version lock, the abandoned staging and its removal.


def _lock_path(root: Path, version: str) -> Path:
    return root / f".{version}.lock"


def _open_lock(path: Path) -> int:
    """The lock file ``path``, made when it is missing. It is opened without following a link, so a link there,
    dangling or not, makes nothing where it points; a link, or anything but a regular file, raises ``_NotALock``."""
    try:
        descriptor = os.open(path, _LOCK_OPEN, 0o600)
    except OSError as failure:
        if failure.errno in _NOT_A_FILE:
            raise _NotALock(str(path)) from None
        raise
    try:
        regular = stat.S_ISREG(os.fstat(descriptor).st_mode)
    except BaseException:
        os.close(descriptor)
        raise
    if not regular:
        os.close(descriptor)
        raise _NotALock(str(path))
    return descriptor


def _take(descriptor: int, deadline: float) -> bool:
    """Take an exclusive lock on ``descriptor``, polling until ``deadline``; always one try."""
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_POLL_S)
        else:
            return True


@contextlib.contextmanager
def _version_lock(plan: _Plan, deadline: float) -> Iterator[None]:
    path = _lock_path(plan.root, plan.version)
    try:
        descriptor = _open_lock(path)
    except _NotALock:
        raise _Stopped(_lock_refused(path)) from None
    try:
        if not _take(descriptor, deadline):
            raise _Stopped(_deadline_passed(plan))
        yield
    finally:
        os.close(descriptor)  # releases the lock, and so does the end of a killed process


def _lock_refused(path: Path) -> Finding:
    return findings.error(
        findings.INSTALL_CONFLICT,
        str(path),
        f"{path} is a link or not a regular file, so it can't be the version lock; FreeCAD wasn't installed and "
        "the path was left as it is",
        action="remove it yourself, then run `benchhand setup` again",
    )


def _remove_abandoned(root: Path, own: str, notes: list[Finding]) -> None:
    """Remove the staging folders of installers that are gone: those whose version lock nobody holds. ``own`` is held
    by the caller. It touches nothing else, an install included."""
    for entry in sorted(root.iterdir()):
        found = _STAGING.match(entry.name)
        if found is None:
            continue
        if found["version"] == own:
            _remove_owned(entry, notes)
        else:
            _remove_if_free(entry, _lock_path(root, found["version"]), notes)


def abandoned_staging(host: Host) -> list[Path]:
    """The staging folders under ``host``'s managed root that no installer holds: those a run left when it was
    killed, such as one killed after its rename and before it removed its staging, which still holds the archive.
    It only looks: a lock file that is missing is free and isn't made, and one that is a link, or isn't a regular
    file, leaves its folder out, as the removal would leave it."""
    try:
        entries = sorted(host.managed_root.iterdir())
    except OSError:
        return []
    return [
        entry
        for entry in entries
        if (found := _STAGING.match(entry.name)) is not None
        and _free(_lock_path(host.managed_root, found["version"]))
    ]


@dataclass(frozen=True)
class StagingRemoval:
    """What removing the planned staging folders did: ``notes`` name each folder that couldn't be removed, and
    ``busy`` each one that is still there because another installer holds its version lock."""

    notes: tuple[Finding, ...]
    busy: tuple[Path, ...]


def remove_abandoned_staging(host: Host, targets: Sequence[Path]) -> StagingRemoval:
    """Remove the staging folders ``targets``, those the plan named, whose version lock nobody holds, for setup's
    consented step. The folders are not looked up again, so one that an installer has locked since the plan is
    reported in ``busy``, never passed over. A target that is gone counts as removed. It touches nothing else, an
    install included. A target that isn't a staging folder of the managed root is ignored."""
    notes: list[Finding] = []
    busy: list[Path] = []
    for entry in targets:
        found = _STAGING.match(entry.name)
        if found is None or entry.parent != host.managed_root or not os.path.lexists(entry):
            continue
        if not _remove_if_free(entry, _lock_path(host.managed_root, found["version"]), notes):
            busy.append(entry)
    return StagingRemoval(tuple(notes), tuple(busy))


def _free(lock: Path) -> bool:
    """Whether nobody holds ``lock``, opened without making it or following a link."""
    try:
        descriptor = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return False
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    finally:
        os.close(descriptor)  # releases the lock it took


def _remove_if_free(staging: Path, lock: Path, notes: list[Finding]) -> bool:
    """Remove ``staging`` when nobody holds its version's ``lock``; False when another installer holds it, which
    leaves the folder. A lock that is a link or not a regular file leaves it, with a note."""
    try:
        descriptor = _open_lock(lock)
    except _NotALock:
        notes.append(_left(staging, f"its version lock {lock.name} is a link or not a regular file"))
        return True
    try:
        if not _take(descriptor, time.monotonic()):
            return False
        _remove_owned(staging, notes)
        return True
    finally:
        os.close(descriptor)


def _remove_owned(folder: Path, notes: list[Finding]) -> None:
    """Remove the staging ``folder``. When that fails, as it does for a folder an AppImage's extraction left
    unreadable or unwritable, every folder of it is made the owner's to read, write and enter, and the removal is
    tried once more. A folder that still can't be removed is noted in ``notes``, never passed over."""
    try:
        shutil.rmtree(folder)
    except OSError:
        pass
    else:
        return
    try:
        _make_writable(folder)
        shutil.rmtree(folder)
    except _RepairStopped as stopped:
        notes.append(
            _left(folder, f"its folder {stopped} turned into a link or a file while it was repaired")
        )
    except OSError as failure:
        if os.path.lexists(folder):
            notes.append(_left(folder, f"it couldn't be removed ({_reason(failure)})"))


def _make_writable(top: Path) -> None:
    """Give the owner read, write and search permission on every folder under ``top``, from the top down, so the
    folders below one that was locked can be listed. Every folder is reached from its parent's open descriptor and
    opened without following a link, its mode changed through its own descriptor, so a folder swapped for a link
    while the repair runs changes nothing outside: the repair stops there with ``_RepairStopped``."""
    parent = os.open(top.parent, _FOLDER)
    try:
        first = _open_own(parent, top.name)
    finally:
        os.close(parent)
    pending = [(first, _repair(first))]
    try:
        while pending:
            descriptor, children = pending[-1]
            name = next(children, None)
            if name is None:
                os.close(pending.pop()[0])
                continue
            child = _open_own(descriptor, name)
            try:
                pending.append((child, _repair(child)))
            except BaseException:
                os.close(child)
                raise
    finally:
        for descriptor, _children in pending:
            os.close(descriptor)


def _open_own(parent: int, name: str) -> int:
    """The folder ``name`` of the open folder ``parent``, opened without following a link. One its owner can't
    read is first made readable by a mode change that doesn't follow a link either. A link or a file there raises
    ``_RepairStopped``, and so does a system that can't change a mode without following a link."""
    try:
        return _open_folder(parent, name)
    except PermissionError:
        pass
    try:
        os.chmod(name, stat.S_IRWXU, dir_fd=parent, follow_symlinks=False)
    except (NotImplementedError, ValueError):  # a link there, or no mode change that doesn't follow one
        raise _RepairStopped(name) from None
    return _open_folder(parent, name)


def _open_folder(parent: int, name: str) -> int:
    try:
        return os.open(name, _OWN_FOLDER, dir_fd=parent)
    except OSError as failure:
        if failure.errno in _NOT_A_FOLDER:
            raise _RepairStopped(name) from None
        raise


def _repair(descriptor: int) -> Iterator[str]:
    """Make the open folder its owner's to read, write and enter, and give the names of the folders in it."""
    os.fchmod(descriptor, stat.S_IMODE(os.fstat(descriptor).st_mode) | stat.S_IRWXU)
    with os.scandir(descriptor) as listing:
        return iter([item.name for item in listing if item.is_dir(follow_symlinks=False)])


def _left(folder: Path, why: str) -> Finding:
    return findings.warning(
        STAGING_LEFT,
        str(folder),
        f"the staging folder {folder} was left: {why}",
        action="remove the folder yourself; no install depends on it",
    )


# The destination.


def _conflict(folder: Path, why: str) -> _Stopped:
    return _Stopped(
        findings.error(
            findings.INSTALL_CONFLICT,
            str(folder),
            f"{folder} {why}, so FreeCAD wasn't installed there and the folder was left as it is",
            action="move or remove the folder yourself, then run `benchhand setup` again",
        )
    )


def _existing(plan: _Plan) -> FreecadInstall | None:
    """The valid record of the version already installed with this download's sha256, None when nothing is at the
    destination. Anything else there, a link and an empty folder included, is a conflict."""
    try:
        mode = plan.final.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(mode):
        raise _conflict(plan.final, "is not a folder of an install")
    record = read_record(plan.final)
    if record is None:
        raise _conflict(plan.final, "holds no valid install record")
    if (record.version, record.sha256) != (plan.version, plan.download.sha256):
        raise _conflict(plan.final, "holds another download of this version")
    return record


def _check_existing(plan: _Plan, record: FreecadInstall, deadline: float) -> None:
    """Refuse the install already at the destination unless its recorded ``freecadcmd`` stays inside it and prints
    its version: a record alone doesn't show that FreeCAD starts. The install stays as it is."""
    try:
        inside(plan.final, record.freecadcmd)
    except PathOutsideRootError:
        raise _conflict(plan.final, f"names a freecadcmd {record.freecadcmd} outside it") from None
    except OSError:
        pass  # a freecadcmd that is gone: the version read says so
    why = _not_started(plan, plan.final / record.freecadcmd, deadline)
    if why is not None:
        raise _conflict(plan.final, f"holds FreeCAD {plan.version}, and its freecadcmd {why}")


def _not_started(plan: _Plan, command: Path, deadline: float) -> str | None:
    """Why ``command`` isn't a FreeCAD of this version, or None when its ``--version`` printed it. The read is the
    lookup's own, under the probe's limits and no longer than the deadline's time left."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Stopped(_deadline_passed(plan))
    limits = replace(plan.probe, timeout_s=min(plan.probe.timeout_s, left))
    try:
        read = read_version_outcome(command, plan.host.environ, limits)
    except OSError as error:
        return f"can't be started ({error.strerror or type(error).__name__})"
    _check(plan, deadline)
    if read.limit is ProbeOutcome.timeout:
        return "didn't end its --version within the probe's time limit"
    if read.limit is ProbeOutcome.output:
        return "wrote more than the probe's output cap to --version"
    if read.version != plan.version:
        return "printed no version" if read.version is None else f"reports FreeCAD {read.version}"
    return None


def _publish(staging: Path, record: FreecadInstall, plan: _Plan, deadline: float) -> Installed | Unconfirmed:
    """The one no-replace rename of the finished tree to ``<root>/<version>``, then a sync of the root. Whatever is
    there by then, an empty folder or a link made during the transfer included, refuses the publication and stays.
    A sync that fails after the rename gives ``Unconfirmed``: the install is in place, its durability is not."""
    _check(plan, deadline)
    try:
        _rename_new(staging, TREE_FOLDER, plan.root, plan.version)
    except FileExistsError:
        raise _conflict(plan.final, "appeared while the install was staged") from None
    try:
        sync_folder(plan.root)
    except OSError as failure:
        return Unconfirmed(record, plan.final, _unsynced(plan, failure))
    return Installed(record, plan.final)


def _rename_new(source: Path, name: str, target: Path, new_name: str) -> None:
    """Rename ``source/name`` to ``target/new_name``, never over anything there: ``FileExistsError`` for that."""
    source_fd = os.open(source, _FOLDER)
    try:
        target_fd = os.open(target, _FOLDER)
        try:
            rename_noreplace(source_fd, name, target_fd, new_name)
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)


def _unsynced(plan: _Plan, failure: OSError) -> Finding:
    return findings.error(
        INSTALL_UNCONFIRMED,
        str(plan.final),
        f"FreeCAD {plan.version} was published at {plan.final}, but the managed folder couldn't be synced after it "
        f"({_reason(failure)}), so the install may not survive a system crash",
        action="check the disk of the managed folder; if FreeCAD is missing after a restart, run `benchhand setup` "
        "again",
    )


# Staging: transfer, unpack, sync, record.


def _stage(plan: _Plan, staging: Path, deadline: float) -> FreecadInstall:
    archive = staging / f"download.{plan.download.kind.value}"
    _transfer(plan, archive, deadline)
    tree = staging / TREE_FOLDER
    tree.mkdir()
    _unpack(plan.download, archive, tree, deadline)
    command = _freecadcmd(tree)
    if (why := _not_started(plan, tree / command, deadline)) is not None:
        raise ExtractRefused(f"the archive unpacked, but its freecadcmd {why}")
    record = _record(plan, command)
    _sync_tree(plan, tree, deadline)
    _check(plan, deadline)
    write_atomic(
        tree / INSTALL_RECORD, (json.dumps(record.model_dump(mode="json"), indent=2) + "\n").encode()
    )
    return record


def _transfer(plan: _Plan, archive: Path, deadline: float) -> None:
    """Stream the download into ``archive`` through sha256, held to the byte cap and the deadline, and refuse it
    unless it has the listed sha256."""
    digest = hashlib.sha256()
    received = 0
    if time.monotonic() >= deadline:
        raise _Stopped(_deadline_passed(plan))
    with plan.transport(plan.download.url, deadline) as source, archive.open("xb") as out:
        while block := source.read(BLOCK_BYTES):
            received += len(block)
            if received > env_limits.DOWNLOAD_MAX_BYTES:
                raise _Stopped(_too_big(plan))
            if time.monotonic() >= deadline:
                raise _Stopped(_deadline_passed(plan))
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != plan.download.sha256:
        raise _Stopped(_mismatch(plan, digest.hexdigest()))


def _too_big(plan: _Plan) -> Finding:
    return findings.error(
        DOWNLOAD_LIMIT,
        str(plan.final),
        f"FreeCAD {plan.version} wasn't installed: the download is larger than {env_limits.DOWNLOAD_MAX_BYTES:,} bytes",
        action="report the FreeCAD version and platform; the list may be wrong",
    )


def _mismatch(plan: _Plan, actual: str) -> Finding:
    return findings.error(
        DOWNLOAD_DIGEST_MISMATCH,
        str(plan.final),
        f"the download of FreeCAD {plan.version} has sha256 {actual}, not the listed {plan.download.sha256}; "
        "nothing was unpacked",
        action="run `benchhand setup` again; if it fails again, report the FreeCAD version and platform",
    )


def _unpack(download: FreecadPlatform, archive: Path, tree: Path, deadline: float) -> None:
    if download.kind is FreecadArchiveKind.dmg:
        extract_dmg(archive, tree, sha256=download.sha256, deadline=deadline)
    else:
        extract_appimage(archive, tree, sha256=download.sha256, deadline=deadline)


def _freecadcmd(tree: Path) -> str:
    """The path of ``freecadcmd`` in the unpacked ``tree``, relative to it with ``/`` separators: a file called
    ``freecadcmd`` in a folder called ``bin``, nearest the top, that stays inside the tree once its links are followed
    and that the lookup can run (``lookup.runnable``), so that a recorded install is one the lookup selects. That is
    ``Contents/Resources/bin`` of an app bundle and ``usr/bin`` of an AppImage."""
    why = "it holds no bin/freecadcmd"
    for command in _bin_commands(tree):
        relative = command.relative_to(tree).as_posix()
        try:
            inside(tree, relative)
        except PathOutsideRootError:
            why = "its freecadcmd leaves the install folder"
            continue
        except OSError:
            continue
        if runnable(tree / relative):
            return relative
        why = "its freecadcmd is not an executable file"
    raise ExtractRefused(f"the archive unpacked, but {why}; its layout is not one benchhand knows")


def _bin_commands(tree: Path) -> list[Path]:
    """Every file called ``freecadcmd``, in any case, in a folder called ``bin`` under ``tree``, nearest first."""
    found = [
        Path(folder) / name
        for folder, _folders, names in os.walk(tree)
        if Path(folder).name == "bin"
        for name in names
        if name.lower() == "freecadcmd"
    ]
    return sorted(found, key=lambda path: len(path.parts))


def _sync_tree(plan: _Plan, tree: Path, deadline: float) -> None:
    """Flush every file and folder of the unpacked ``tree`` to disk before its record is written, so that after a
    system crash a record never outlives the files it describes. A link is a name in its folder, which the folder's
    sync covers. A folder that can't be listed fails the step, and so does the deadline, checked before each sync."""
    for folder, _folders, names in os.walk(tree, onerror=_raise):
        for name in names:
            path = Path(folder, name)
            if not path.is_symlink():
                _check(plan, deadline)
                sync_file(path)
        _check(plan, deadline)
        sync_folder(Path(folder))


def _check(plan: _Plan, deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise _Stopped(_deadline_passed(plan))


def _raise(failure: OSError) -> None:
    raise failure


def _record(plan: _Plan, freecadcmd: str) -> FreecadInstall:
    data = {
        "version": plan.version,
        "platform": plan.download.name.value,
        "kind": plan.download.kind.value,
        "url": plan.download.url,
        "sha256": plan.download.sha256,
        "freecadcmd": freecadcmd,
        "installed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    try:
        if violations(INSTALL_SCHEMA_ID, data):
            raise ValueError("the install record breaks its contract")
        return FreecadInstall.model_validate(data)
    except (ValueError, ValidationError) as failure:
        raise OSError(f"the install record can't be written: {failure}") from None


# The default transport.


@contextlib.contextmanager
def fetch_https(url: str, deadline: float) -> Iterator[Readable]:
    """The default transport: ``url`` over https by ``downloads.open_https``, each socket operation bounded so that
    a server that stalls or trickles ends at ``deadline``, redirects followed to https only without reading their
    bodies, and ``https_proxy`` followed. A url that isn't https is refused before any connection. Every failure is
    an ``OSError``, a ``TimeoutError`` once the deadline passes; the messages name the file, never its url."""
    try:
        name = PurePosixPath(urlsplit(url).path).name or "the FreeCAD download"
    except ValueError:  # a malformed url, which ``open_https`` refuses
        name = "the FreeCAD download"
    try:
        with open_https(url, name=name, due=deadline) as response:
            yield response
    except ToolStopped as stopped:
        raise TimeoutError(stopped.reason) from None
    except DownloadFailed as failed:
        raise OSError(str(failed)) from None

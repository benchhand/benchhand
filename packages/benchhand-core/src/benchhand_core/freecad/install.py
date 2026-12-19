# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed FreeCAD download step (spec 015, FR-013 to FR-019, FR-044, FR-054, FR-064, FR-065; SC-004; research
R4; ADR-0005; ADR-0026; data-model.md, Download step; ported from the prior branch ``aa7591cd``).

Only spec 009's ``setup`` calls this module. No MCP tool or CLI command reaches it (FR-019); a test fails when a module
of ``benchhand_core.tools`` or the MCP middleware imports it.

``install_offered`` is setup's path: it installs the one version ``freecad-versions.toml`` offers for the host's
platform, the newest ``supported`` one with a download there (FR-014). ``install_pinned`` is the compatibility suite's
path (FR-054): it installs the pinned archive of one entry, a ``supported`` or a ``candidate`` one, with consent and
without the setup offer. Both take ``consent`` and fetch nothing, and open no connection, without it (FR-013). The
outcome is ``Installed``, ``AlreadyInstalled`` or ``Failed`` with a finding; the step doesn't raise for a refusal.

A run, under one deadline of ``DOWNLOAD_TIMEOUT_S`` that the extraction shares (FR-017):

1. take an exclusive lock on ``<root>/.<version>.lock``, waiting until the deadline, so that a second installer of one
   version finds the first one's install and changes nothing (FR-065); remove the abandoned staging folders whose
   version lock no other installer holds;
2. a ``<root>/<version>`` folder with a valid ``install.json`` of the same version and sha256 is ``AlreadyInstalled``,
   with no transfer; any other folder, or a link, there is ``freecad.install_conflict`` and stays as it was;
3. stage in ``<root>/.staging-<version>-<random>``, inside the managed root so that the one rename stays on the
   destination's filesystem: stream the download through sha256, held to ``DOWNLOAD_MAX_BYTES``, and refuse it unless it
   has the listed sha256, before anything is unpacked (FR-015); unpack the tree into ``install/`` by the archive's kind
   under the extraction caps (FR-016, FR-064); find ``freecadcmd`` in it; write ``install.json`` last, by the atomic
   write;
4. look at the destination again, rename ``install/`` to ``<root>/<version>`` once and sync the root (FR-065).

A failure or an interrupt removes its staging and touches no install. The step never writes into a FreeCAD it didn't
install and never removes an install (FR-018): a version already installed is never replaced.

The default transport is ``https`` through the standard library, which follows ``https_proxy`` and refuses a redirect
that isn't to ``https``. A test passes a local transport, a callable that opens a stream for a url.
"""

from __future__ import annotations

import contextlib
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
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.env.freecad_install_schema import FreecadInstall
from benchhand_contracts.models.env.freecad_versions_schema import (
    FreecadArchiveKind,
    FreecadPlatform,
    FreecadVersion,
    FreecadVersionStatus,
)
from pydantic import ValidationError

from benchhand_core.env import limits as env_limits
from benchhand_core.freecad import findings
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import INSTALL_RECORD, INSTALL_SCHEMA_ID, read_record
from benchhand_core.freecad.unpack import (
    FREECAD_EXTRACT_REFUSED,
    ExtractRefused,
    extract_appimage,
    extract_dmg,
)
from benchhand_core.freecad.versions import VersionList, shipped
from benchhand_core.storage.atomic import sync_folder, write_atomic
from benchhand_core.storage.inside import PathOutsideRootError, inside

DOWNLOAD_DIGEST_MISMATCH: Final = "freecad.download_digest_mismatch"
DOWNLOAD_LIMIT: Final = "freecad.download_limit"
DOWNLOAD_FAILED: Final = "freecad.download_failed"
DECLINED: Final = "setup.freecad_declined"

STAGING_PREFIX = ".staging-"
TREE_FOLDER = "install"
"""The folder of the staging folder that holds the unpacked install, the one that is renamed to ``<version>``."""
BLOCK_BYTES = 1 << 20
NETWORK_STEP_S = 30.0
"""The longest one network operation of the default transport waits, in seconds. The deadline is checked between
reads."""
LOCK_POLL_S = 0.05
USER_AGENT = "benchhand"

_STAGING = re.compile(rf"^{re.escape(STAGING_PREFIX)}(?P<version>[0-9]+\.[0-9]+\.[0-9]+)-[0-9a-f]{{16}}$")
_INSTALLABLE = (FreecadVersionStatus.supported, FreecadVersionStatus.candidate)


class Readable(Protocol):
    def read(self, size: int, /) -> bytes: ...


Transport = Callable[[str, float], AbstractContextManager[Readable]]
"""Opens ``url`` for reading, each network operation waiting at most the given seconds. A test passes a local one."""


@dataclass(frozen=True)
class Installed:
    """A version this run installed: its record and its folder."""

    record: FreecadInstall
    folder: Path


@dataclass(frozen=True)
class AlreadyInstalled:
    """A version that already had a valid record with the same sha256: nothing was fetched or changed."""

    record: FreecadInstall
    folder: Path


@dataclass(frozen=True)
class Failed:
    """A step that installed nothing, with the finding that says why. Its staging is removed."""

    finding: Finding


InstallResult = Installed | AlreadyInstalled | Failed


class _Stopped(Exception):
    """A refusal of the step, with its finding."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


@dataclass(frozen=True)
class _Plan:
    host: Host
    version: str
    download: FreecadPlatform
    transport: Transport

    @property
    def root(self) -> Path:
        return self.host.managed_root

    @property
    def final(self) -> Path:
        return self.root / self.version


def install_offered(
    host: Host, *, consent: bool, versions: VersionList | None = None, transport: Transport | None = None
) -> InstallResult:
    """Setup's path: install the version the list offers for ``host``'s platform, or fail with a finding when it
    offers none. A ``candidate``, ``deprecated`` or ``removed`` version is never offered (FR-014, FR-054)."""
    listed = shipped() if versions is None else versions
    found = listed.offer(host.platform) if host.platform is not None else None
    if found is None:
        return Failed(_nothing_offered(host, listed))
    entry, download = found
    return _install(host, entry.version, download, consent, transport)


def install_pinned(
    host: Host,
    entry: FreecadVersion,
    download: FreecadPlatform,
    *,
    consent: bool,
    transport: Transport | None = None,
) -> InstallResult:
    """The compatibility suite's path (FR-054): install ``download``, the archive that ``entry`` pins for this
    host's platform, whether ``entry`` is ``supported`` or a ``candidate``. It is not setup's offer, and no CLI command
    or MCP tool calls it. A ``deprecated`` or ``removed`` entry, and a download for another platform, are refused."""
    if entry.status not in _INSTALLABLE:
        return Failed(_not_installable(entry, f"is {entry.status.value}"))
    if download.name is not host.platform:
        return Failed(_not_installable(entry, f"has a download for {download.name.value}, not this platform"))
    return _install(host, entry.version, download, consent, transport)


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
    host: Host, version: str, download: FreecadPlatform, consent: bool, transport: Transport | None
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
    plan = _Plan(host, version, download, fetch_https if transport is None else transport)
    deadline = time.monotonic() + env_limits.DOWNLOAD_TIMEOUT_S
    try:
        return _run(plan, deadline)
    except _Stopped as refusal:
        return Failed(refusal.finding)
    except ExtractRefused as refusal:
        return Failed(_refused(plan, refusal))
    except (OSError, http.client.HTTPException) as failure:
        return Failed(_failure(plan, failure, deadline))


def _refused(plan: _Plan, refusal: ExtractRefused) -> Finding:
    return findings.error(
        FREECAD_EXTRACT_REFUSED,
        str(plan.final),
        f"the download wasn't installed: {refusal}",
        action="run benchhand setup again; if it is refused again, report the FreeCAD version and platform",
    )


def _failure(plan: _Plan, failure: Exception, deadline: float) -> Finding:
    if time.monotonic() >= deadline:
        return _deadline_passed(plan)
    reason = getattr(failure, "strerror", None) or str(failure) or type(failure).__name__
    return findings.error(
        DOWNLOAD_FAILED,
        str(plan.final),
        f"FreeCAD {plan.version} wasn't installed: {reason}",
        action="check the network and the managed folder, then run `benchhand setup` again",
    )


def _deadline_passed(plan: _Plan) -> Finding:
    return findings.error(
        DOWNLOAD_LIMIT,
        str(plan.final),
        f"FreeCAD {plan.version} wasn't installed: the step passed its {env_limits.DOWNLOAD_TIMEOUT_S}-second limit",
        action="check the network, then run `benchhand setup` again",
    )


def _run(plan: _Plan, deadline: float) -> InstallResult:
    plan.root.mkdir(parents=True, exist_ok=True)
    with _version_lock(plan, deadline):
        _remove_abandoned(plan.root, own=plan.version)
        if (existing := _existing(plan)) is not None:
            return AlreadyInstalled(existing, plan.final)
        staging = plan.root / f"{STAGING_PREFIX}{plan.version}-{secrets.token_hex(8)}"
        staging.mkdir(mode=0o700)
        try:
            record = _stage(plan, staging, deadline)
            _publish(staging / TREE_FOLDER, plan)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return Installed(record, plan.final)


# The version lock and the abandoned staging.


def _lock_path(root: Path, version: str) -> Path:
    return root / f".{version}.lock"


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
def _locked(path: Path, deadline: float) -> Iterator[bool]:
    """Hold the lock file ``path`` while the block runs; gives whether it was taken by ``deadline``."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        yield _take(descriptor, deadline)
    finally:
        os.close(descriptor)  # releases the lock, and so does the end of a killed process


@contextlib.contextmanager
def _version_lock(plan: _Plan, deadline: float) -> Iterator[None]:
    with _locked(_lock_path(plan.root, plan.version), deadline) as taken:
        if not taken:
            raise _Stopped(_deadline_passed(plan))
        yield


def _remove_abandoned(root: Path, *, own: str) -> None:
    """Remove the staging folders of installers that are gone: those whose version lock nobody holds. ``own`` is held
    by the caller. It touches nothing else, an install included."""
    for entry in sorted(root.iterdir()):
        found = _STAGING.match(entry.name)
        if found is None:
            continue
        version = found["version"]
        if version == own:
            shutil.rmtree(entry, ignore_errors=True)
            continue
        with _locked(_lock_path(root, version), time.monotonic()) as taken:
            if taken:
                shutil.rmtree(entry, ignore_errors=True)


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


def _publish(tree: Path, plan: _Plan) -> None:
    """The one rename of the finished tree to ``<root>/<version>``, after a look at the destination once more, then a
    sync of the root. Whatever is there by then, even a link made during the transfer, refuses the publication."""
    if os.path.lexists(plan.final):
        raise _conflict(plan.final, "appeared while the install was staged")
    os.rename(tree, plan.final)
    with contextlib.suppress(OSError):  # the install is in place; only its durability is unconfirmed
        sync_folder(plan.root)


# Staging: transfer, unpack, record.


def _stage(plan: _Plan, staging: Path, deadline: float) -> FreecadInstall:
    archive = staging / f"download.{plan.download.kind.value}"
    _transfer(plan, archive, deadline)
    tree = staging / TREE_FOLDER
    tree.mkdir()
    _unpack(plan.download, archive, tree, deadline)
    record = _record(plan, _freecadcmd(tree))
    write_atomic(
        tree / INSTALL_RECORD, (json.dumps(record.model_dump(mode="json"), indent=2) + "\n").encode()
    )
    return record


def _step_timeout(deadline: float) -> float:
    return max(min(deadline - time.monotonic(), NETWORK_STEP_S), 0.001)


def _transfer(plan: _Plan, archive: Path, deadline: float) -> None:
    """Stream the download into ``archive`` through sha256, held to the byte cap and the deadline, and refuse it
    unless it has the listed sha256."""
    digest = hashlib.sha256()
    received = 0
    if time.monotonic() >= deadline:
        raise _Stopped(_deadline_passed(plan))
    with plan.transport(plan.download.url, _step_timeout(deadline)) as source, archive.open("xb") as out:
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
    ``freecadcmd`` in a folder called ``bin``, nearest the top, that stays inside the tree once its links are followed.
    That is ``Contents/Resources/bin`` of an app bundle and ``usr/bin`` of an AppImage."""
    found = sorted(
        (
            Path(folder) / name
            for folder, _folders, names in os.walk(tree)
            if Path(folder).name == "bin"
            for name in names
            if name.lower() == "freecadcmd"
        ),
        key=lambda path: len(path.parts),
    )
    for command in found:
        relative = command.relative_to(tree).as_posix()
        with contextlib.suppress(PathOutsideRootError, OSError):
            if inside(tree, relative).is_file():
                return relative
    why = "its freecadcmd leaves the install folder" if found else "it holds no bin/freecadcmd"
    raise ExtractRefused(f"the archive unpacked, but {why}; its layout is not one benchhand knows")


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


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # noqa: PLR0913 - the signature of the stdlib hook
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.lower().startswith("https://"):
            raise urllib.error.URLError("the download was redirected to a url that isn't https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)  # type: ignore[arg-type]


def fetch_https(url: str, timeout_s: float) -> AbstractContextManager[Readable]:
    """The default transport: ``url`` over https, which follows ``https_proxy`` and refuses a redirect to anything
    else. ``OSError`` for a failure."""
    if not url.lower().startswith("https://"):
        raise urllib.error.URLError("refusing to download a url that isn't https")
    opener = urllib.request.build_opener(_HttpsOnly)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - https checked above
    return contextlib.closing(opener.open(request, timeout=timeout_s))

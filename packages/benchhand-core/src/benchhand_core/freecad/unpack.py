# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Unpacking a managed FreeCAD download, and an addon's archive, inside a staging folder only (spec 015, FR-015 to
FR-017 and FR-021; SC-004; research R5; spec 009 FR-068; ADR-0026).

The caller makes an empty staging folder, checks the archive's sha256 before it calls any function here (FR-015),
and removes the staging folder after a refusal (FR-016). Each function writes inside ``staging`` only and holds the
fixed caps ``EXTRACT_MAX_BYTES`` and ``EXTRACT_MAX_ENTRIES`` of ``benchhand_core.env.limits`` while it writes,
read at each call:

- ``extract_tar``: a tar with the stdlib ``data`` filter, member by member, refused before a member that would pass
  a cap is written;
- ``extract_zip``: a zip refusing an escaping member name before anything is written, its bytes counted as they
  are written, since a member can hold more than its header says;
- ``extract_dmg``: a read-only ``hdiutil`` mount inside staging, benchhand's own counting copy of the one ``.app``
  out of it, and a detach on every path, bounded, with a forced detach after one that fails or times out;
- ``extract_appimage``: the AppImage's own ``--appimage-extract`` in staging, in a process group of its own, which
  a monitor measures every ``POLL_S`` and ends, whole, at a cap or at ``EXTRACT_TIMEOUT_S``. What the AppImage
  writes between two measurements passes the cap by that much.

A dmg's ``.app`` and an extracted AppImage may hold symbolic links, which are kept, but one that resolves out of the
extracted tree is refused. Every refusal is an ``ExtractRefused``, whose finding is ``freecad.extract_refused``. The
tar and zip rules serve the addon fetch (FR-021); the two managed formats are dmg and AppImage (research R5)."""

from __future__ import annotations

import contextlib
import os
import signal
import stat
import subprocess
import tarfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding

from benchhand_core.env import limits as env_limits
from benchhand_core.record.finding import error

FREECAD_EXTRACT_REFUSED = "freecad.extract_refused"
"""An archive that can't be extracted inside its staging folder within the fixed caps (FR-016, FR-017)."""

EXTRACT_TIMEOUT_S = 1800.0
"""The longest a dmg's copy or an AppImage's extraction may take, in seconds: 30 minutes, the download's own
bound (``DOWNLOAD_TIMEOUT_S``)."""
HDIUTIL_TIMEOUT_S = 120.0
"""The longest one ``hdiutil attach`` or ``detach`` may take, in seconds, before its process group is ended."""
POLL_S = 0.25
"""How often the monitor measures what an AppImage has written, in seconds."""
REAP_WAIT_S = 5.0
"""How long, after a group is killed, to wait for its last process to go, in seconds."""
BLOCK_BYTES = 1 << 20
"""The size of one read and write of a copy: 1 MiB."""
APPIMAGE_TREE = "squashfs-root"
"""The folder an AppImage's ``--appimage-extract`` writes in its working folder."""
MOUNT_FOLDER = ".mount"
"""The dmg's mount point inside staging."""


class ExtractRefused(Exception):
    """An archive refused: an escaping or special member, a link out of the tree, a cap passed, a deadline passed,
    or a tool that failed. Whatever it wrote stays inside staging, for the caller to remove."""

    code = FREECAD_EXTRACT_REFUSED

    def finding(self, path: str) -> Finding:
        """The refusal as a finding about the download at ``path``."""
        return error(
            FREECAD_EXTRACT_REFUSED,
            path,
            f"the download wasn't installed: {self}",
            action="run benchhand setup again; if it is refused again, report the FreeCAD version and platform",
        )


@dataclass
class _Tally:
    """The entries and bytes an extraction has written so far, against the fixed caps read at each check."""

    entries: int = 0
    written: int = 0

    def entry(self) -> None:
        self.entries += 1
        if self.entries > env_limits.EXTRACT_MAX_ENTRIES:
            raise ExtractRefused(f"the archive holds more than {env_limits.EXTRACT_MAX_ENTRIES:,} entries")

    def add(self, size: int) -> None:
        self.written += size
        if self.written > env_limits.EXTRACT_MAX_BYTES:
            raise ExtractRefused(f"the archive expands to more than {env_limits.EXTRACT_MAX_BYTES:,} bytes")


def extract_tar(archive: Path, staging: Path) -> None:
    """Extract the tar ``archive``, compressed or not, into ``staging`` with the stdlib ``data`` filter."""
    tally = _Tally()
    try:
        with tarfile.open(archive, "r:*") as bundle:
            for member in bundle:
                tally.entry()
                tally.add(member.size if member.isreg() else 0)
                bundle.extract(member, staging, filter="data")
    except tarfile.FilterError as refused:
        raise ExtractRefused(f"{archive.name} holds a member the data filter refuses: {refused}") from refused
    except (tarfile.TarError, OSError) as failed:
        raise ExtractRefused(f"{archive.name} can't be extracted: {failed}") from failed


def extract_zip(archive: Path, staging: Path) -> None:
    """Extract the zip ``archive`` into ``staging``. Every member name is checked before anything is written."""
    tally = _Tally()
    root = staging.resolve()
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            for member in members:
                _zip_destination(root, member.filename)
            for member in members:
                _extract_zip_member(bundle, member, root, tally)
    except (zipfile.BadZipFile, OSError) as failed:
        raise ExtractRefused(f"{archive.name} can't be extracted: {failed}") from failed


def _zip_destination(root: Path, name: str) -> Path:
    """Where member ``name`` goes under ``root``. An absolute name, a ``..`` part, a drive, a NUL, or a name that
    resolves out of ``root`` escapes, and is refused."""
    path = PurePosixPath(name.replace("\\", "/"))
    parts = [part for part in path.parts if part != "."]
    if path.is_absolute() or not parts or any(part == ".." or ":" in part or "\0" in part for part in parts):
        raise ExtractRefused(f"the zip member {name!r} escapes the staging folder")
    destination = root.joinpath(*parts)
    if not destination.resolve().is_relative_to(root):
        raise ExtractRefused(f"the zip member {name!r} escapes the staging folder")
    return destination


def _extract_zip_member(bundle: zipfile.ZipFile, member: zipfile.ZipInfo, root: Path, tally: _Tally) -> None:
    destination = _zip_destination(root, member.filename)
    tally.entry()
    if member.is_dir():
        destination.mkdir(parents=True, exist_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with bundle.open(member) as source, destination.open("xb") as out:
        while block := source.read(BLOCK_BYTES):
            tally.add(len(block))
            out.write(block)


def extract_dmg(archive: Path, staging: Path) -> Path:
    """Mount the disk image ``archive`` read-only inside ``staging``, copy its one ``.app`` bundle out into
    ``staging`` with the caps held while it writes, and detach. Gives the copied bundle."""
    mount = staging / MOUNT_FOLDER
    mount.mkdir()
    try:
        _attach(archive, mount)
        bundle = _copy_tree(_one_app(archive, mount), staging, time.monotonic() + EXTRACT_TIMEOUT_S)
    finally:
        detached = _detach(mount)
        if detached:
            with contextlib.suppress(OSError):
                mount.rmdir()
    if not detached:
        raise ExtractRefused(f"hdiutil couldn't detach {archive.name} from the staging folder")
    _refuse_escaping_links(bundle)
    return bundle


def _attach(archive: Path, mount: Path) -> None:
    attach = [
        "attach",
        "-nobrowse",
        "-noverify",
        "-readonly",
        "-noautoopen",
        "-mountpoint",
        str(mount),
        str(archive),
    ]
    status = _hdiutil(*attach)
    if status != 0:
        reason = "timed out" if status is None else f"failed with status {status}"
        raise ExtractRefused(f"hdiutil attach of {archive.name} {reason}")


def _detach(mount: Path) -> bool:
    """Detach ``mount``, and force it when the plain detach fails or times out."""
    return _hdiutil("detach", str(mount)) == 0 or _hdiutil("detach", str(mount), "-force") == 0


def _hdiutil(*arguments: str) -> int | None:
    """Run ``hdiutil`` in a group of its own, bounded by ``HDIUTIL_TIMEOUT_S``. Gives its exit status, or None
    when it couldn't start or timed out, its group ended."""
    try:
        process = subprocess.Popen(
            ["hdiutil", *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        return process.wait(timeout=HDIUTIL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None
    finally:
        _end_group(process)


def _one_app(archive: Path, mount: Path) -> Path:
    with os.scandir(mount) as listing:
        apps = [
            Path(item.path)
            for item in listing
            if item.name.endswith(".app") and item.is_dir(follow_symlinks=False)
        ]
    if len(apps) != 1:
        raise ExtractRefused(f"{archive.name} holds {len(apps)} .app bundles, not one")
    return apps[0]


def _copy_tree(source: Path, staging: Path, deadline: float) -> Path:
    """Copy the tree at ``source`` to ``staging/<its name>``, links as links, never following one. Each entry and
    each block is counted before it is written."""
    tally = _Tally()
    target = staging / source.name
    target.mkdir(mode=0o700)
    pending = [(source, target)]
    while pending:
        folder, copy = pending.pop()
        with os.scandir(folder) as listing:
            for item in listing:
                _check_deadline(deadline)
                tally.entry()
                child = _copy_entry(item, copy / item.name, tally, deadline)
                if child is not None:
                    pending.append((Path(item.path), child))
    return target


def _copy_entry(item: os.DirEntry[str], destination: Path, tally: _Tally, deadline: float) -> Path | None:
    """Copy one entry. Gives ``destination`` for a folder, whose entries are still to copy."""
    if item.is_symlink():
        os.symlink(os.readlink(item.path), destination)
        return None
    mode = stat.S_IMODE(item.stat(follow_symlinks=False).st_mode)
    if item.is_dir(follow_symlinks=False):
        destination.mkdir(mode=mode | 0o700)
        return destination
    if not item.is_file(follow_symlinks=False):
        raise ExtractRefused(f"{item.name} is not a file, a folder or a link")
    with open(item.path, "rb") as source, destination.open("xb") as out:  # noqa: PTH123
        while block := source.read(BLOCK_BYTES):
            _check_deadline(deadline)
            tally.add(len(block))
            out.write(block)
    destination.chmod((mode & 0o777) | 0o600)
    return None


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise ExtractRefused(f"the extraction did not finish within {EXTRACT_TIMEOUT_S:g} s")


def extract_appimage(archive: Path, staging: Path) -> Path:
    """Run the AppImage ``archive``'s own ``--appimage-extract`` in the empty ``staging`` folder, in a process group
    of its own that a monitor ends at a cap or at the deadline. Gives the extracted tree."""
    archive.chmod(stat.S_IMODE(archive.stat().st_mode) | stat.S_IRWXU)
    try:
        process = subprocess.Popen(
            [str(archive), "--appimage-extract"],
            cwd=staging,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as failed:
        raise ExtractRefused(f"{archive.name} couldn't be run: {failed}") from failed
    try:
        _monitor(process, staging, time.monotonic() + EXTRACT_TIMEOUT_S)
    finally:
        _end_group(process)
    _measure(staging)
    if process.returncode != 0:
        raise ExtractRefused(f"{archive.name} --appimage-extract failed with status {process.returncode}")
    tree = staging / APPIMAGE_TREE
    if tree.is_symlink() or not tree.is_dir():
        raise ExtractRefused(f"{archive.name} --appimage-extract wrote no {APPIMAGE_TREE} folder")
    _refuse_escaping_links(tree)
    return tree


def _monitor(process: subprocess.Popen[bytes], staging: Path, deadline: float) -> None:
    while True:
        try:
            process.wait(timeout=POLL_S)
            return
        except subprocess.TimeoutExpired:
            pass
        _measure(staging)
        _check_deadline(deadline)


def _measure(root: Path) -> None:
    """Count what ``root`` holds against the caps, links counted as entries and never followed."""
    tally = _Tally()
    for folder, folders, files in os.walk(root):
        for name in (*folders, *files):
            tally.entry()
            try:
                tally.add(os.lstat(os.path.join(folder, name)).st_size)  # noqa: PTH118
            except FileNotFoundError:
                continue


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """Kill ``process``'s group, reap the leader, and wait up to ``REAP_WAIT_S`` for the group's last process."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass
    process.kill()
    process.wait()
    give_up = time.monotonic() + REAP_WAIT_S
    while time.monotonic() < give_up:
        try:
            os.killpg(process.pid, 0)
        except OSError:
            return
        time.sleep(0.05)


def _refuse_escaping_links(root: Path) -> None:
    """Refuse a symbolic link under ``root`` that resolves out of it, through any other link."""
    base = root.resolve()
    for folder, folders, files in os.walk(root):
        for name in (*folders, *files):
            path = Path(folder, name)
            if path.is_symlink() and not Path(os.path.realpath(path)).is_relative_to(base):
                raise ExtractRefused(f"{path.relative_to(root)} links out of the extracted tree")

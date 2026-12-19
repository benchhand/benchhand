# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Unpacking a managed FreeCAD download, and an addon's archive, inside a staging folder only (spec 015, FR-015 to
FR-017, FR-021 and FR-064; SC-004; research R5; spec 009 FR-068; ADR-0026).

Each function takes the sha256 the caller checked against the pinned list (FR-015, FR-059) and the download
step's absolute deadline, a ``time.monotonic()`` value. It opens the archive without blocking and without following
a link, refuses anything but a regular file, hashes it again and refuses one that doesn't match before it reads a
member, mounts it or runs it, so it only ever unpacks a verified archive. A tar or a zip is read from the very handle
that was hashed; a dmg or an AppImage is named by the absolute path it was hashed at, made before the hash. The caller makes
an empty staging folder and removes it after a refusal (FR-016). Each function writes inside ``staging`` only and
holds the fixed caps ``EXTRACT_MAX_BYTES`` and ``EXTRACT_MAX_ENTRIES`` of ``benchhand_core.env.limits`` while it
writes, read at each call. Every folder an extraction makes counts as an entry, the ones a nested member implies
included, and so does every tar or zip member, a repeated one included. A tar or zip archive is refused before
anything is written when one member would land on a path another has: another name of it on a volume that ignores
case or Unicode normalization, such as ``Readme.md`` beside ``README.md``, a file written twice, or a path under a
file or a link. A folder named again is kept. That check folds names more widely than most volumes, but no fold
matches every volume's rules, so the destination itself is checked too: a file or a link is refused when
anything is already at its path in staging, which starts empty, so that only an alias the volume folded can be
there. A zip file is also opened with ``O_CREAT | O_EXCL``:

- ``extract_tar``: a tar whose member list, read once from the verified handle within the caps, holds a member
  that has an absolute or ``..`` name, a type other than a file, a folder or a link, or would pass a cap, is
  refused before anything is written; the stdlib ``data`` filter stays as a second check;
- ``extract_zip``: a zip refusing an escaping member name, a member whose Unix mode is a link or a special file,
  and more entries than the cap, before anything is written, its bytes counted, and the deadline checked, as each
  block is written, since a member can hold more than its header says;
- ``extract_dmg``: a read-only ``hdiutil`` mount inside staging, benchhand's own counting copy of the one ``.app``
  out of it, and a detach on every path, bounded by its own timeout so that it runs after the deadline too, with a
  forced detach after one that fails or times out;
- ``extract_appimage``: the AppImage's own ``--appimage-extract`` in staging, in a process group of its own, which
  a monitor measures every ``POLL_S`` and ends, whole, at a cap, at a special file, at a tree it can't read, or at
  the deadline. What the AppImage writes between two measurements passes the cap by that much.

A dmg's ``.app`` and an extracted AppImage may hold symbolic links, which are kept, but one that resolves out of the
extracted tree is refused, and so is an AppImage file hard-linked to one outside its tree. Every refusal is an
``ExtractRefused``, whose finding is ``freecad.extract_refused``. The tar and zip rules serve the addon fetch
(FR-021); the two managed formats are dmg and AppImage (research R5)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import signal
import stat
import subprocess
import tarfile
import time
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from benchhand_contracts import Finding

from benchhand_core.env import limits as env_limits
from benchhand_core.record.finding import error

FREECAD_EXTRACT_REFUSED = "freecad.extract_refused"
"""An archive that can't be extracted inside its staging folder within the fixed caps (FR-016, FR-017)."""

HDIUTIL_TIMEOUT_S = 120.0
"""The longest one ``hdiutil attach`` or ``detach`` may take, in seconds, before its process group is ended. An
attach is also held to the deadline; a detach isn't, so that it runs after a deadline has passed."""
POLL_S = 0.25
"""How often the monitor measures what an AppImage has written, in seconds."""
REAP_WAIT_S = 5.0
"""How long, after a group is killed, to wait for its leader and then its last process to go, in seconds."""
BLOCK_BYTES = 1 << 20
"""The size of one read and write of a copy or a hash: 1 MiB."""
APPIMAGE_TREE = "squashfs-root"
"""The folder an AppImage's ``--appimage-extract`` writes in its working folder."""
MOUNT_FOLDER = ".mount"
"""The dmg's mount point inside staging."""


class ExtractRefused(Exception):
    """An archive refused: one that isn't a regular file, a sha256 that doesn't match, an escaping or special
    member, a link out of the tree, a cap passed, a deadline passed, a tree that can't be read, or a tool that
    failed. Whatever it wrote stays inside staging, for the caller to remove."""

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
    """The entries and bytes an extraction has written so far, and the members it has read, against the fixed caps
    read at each check."""

    entries: int = 0
    members: int = 0
    written: int = 0
    paths: dict[str, tuple[PurePosixPath, bool]] = field(default_factory=dict)
    """Each path written so far, keyed by ``_alias_key``, with whether it is a folder."""

    def entry(self) -> None:
        self.entries += 1
        _cap_entries(self.entries)

    def member(self) -> None:
        """Count one tar or zip member, a repeat of a name already counted by ``path`` included."""
        self.members += 1
        _cap_entries(self.members)

    def add(self, size: int) -> None:
        self.written += size
        if self.written > env_limits.EXTRACT_MAX_BYTES:
            raise ExtractRefused(f"the archive expands to more than {env_limits.EXTRACT_MAX_BYTES:,} bytes")

    def path(self, relative: PurePosixPath, *, folder: bool) -> None:
        """Count ``relative``, a folder when ``folder`` holds, and each folder above it that isn't counted yet,
        before any of them is made. A path that would land on one already written is refused, before it is
        written: one that is another name of it on a volume that ignores case or Unicode normalization, a file
        written twice, a folder over a file, or one under a file or a link, which would write through the link."""
        for depth in range(1, len(relative.parts)):
            self._claim(PurePosixPath(*relative.parts[:depth]), relative, folder=True)
        self._claim(relative, relative, folder=folder)

    def _claim(self, path: PurePosixPath, member: PurePosixPath, *, folder: bool) -> None:
        """Count ``path``, ``member`` itself or a folder above it, unless it lands on a path already written."""
        key = _alias_key(path)
        seen = self.paths.get(key)
        if seen is None:
            self.entry()
            self.paths[key] = (path, folder)
            return
        if seen[0] != path:
            raise ExtractRefused(
                f"the member {member.as_posix()!r} lands on {seen[0].as_posix()!r} where case or Unicode "
                "normalization is ignored"
            )
        if not (folder and seen[1]):
            raise ExtractRefused(f"the member {member.as_posix()!r} would be written over or through another")


def _alias_key(path: PurePosixPath) -> str:
    """``path`` as a volume that ignores case and Unicode normalization sees it, folded more widely than any
    such volume, so that two names one of them would take as one always share a key."""
    return "/".join(
        unicodedata.normalize("NFKC", unicodedata.normalize("NFKD", part).casefold()) for part in path.parts
    )


def _cap_entries(count: int) -> None:
    if count > env_limits.EXTRACT_MAX_ENTRIES:
        raise ExtractRefused(f"the archive holds more than {env_limits.EXTRACT_MAX_ENTRIES:,} entries")


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise ExtractRefused("the extraction did not finish before the download step's deadline")


@contextlib.contextmanager
def _verified(archive: Path, sha256: str, deadline: float) -> Iterator[BinaryIO]:
    """Open ``archive``, not blocking on a pipe and not following a link, and refuse it unless it is a regular file
    whose bytes hash to ``sha256``, the value the caller checked against the list. Gives the open file, at its
    start, so that what is unpacked is what was hashed."""
    _check_deadline(deadline)
    try:
        descriptor = os.open(archive, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as failed:
        raise ExtractRefused(f"{archive.name} can't be read: {failed}") from failed
    with os.fdopen(descriptor, "rb") as source:
        _hash(source, archive.name, sha256, deadline)
        yield source


def _hash(source: BinaryIO, name: str, sha256: str, deadline: float) -> None:
    digest = hashlib.sha256()
    try:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ExtractRefused(f"{name} is not a regular file")
        os.set_blocking(source.fileno(), True)
        while block := source.read(BLOCK_BYTES):
            _check_deadline(deadline)
            digest.update(block)
        source.seek(0)
    except OSError as failed:
        raise ExtractRefused(f"{name} can't be read: {failed}") from failed
    if digest.hexdigest() != sha256.lower():
        raise ExtractRefused(f"{name} doesn't match the sha256 it was checked against")


def _verify(archive: Path, sha256: str, deadline: float) -> None:
    """Refuse ``archive`` unless ``_verified`` accepts it. For a dmg or an AppImage, which a tool reads by path."""
    with _verified(archive, sha256, deadline):
        return


def _member_path(kind: str, name: str, path: PurePosixPath) -> PurePosixPath:
    """The relative form of ``path``, member ``name``'s path. An absolute path, a ``..`` part, a drive, a NUL, or an
    empty path escapes, and is refused."""
    parts = [part for part in path.parts if part != "."]
    if path.is_absolute() or not parts or any(part == ".." or ":" in part or "\0" in part for part in parts):
        raise ExtractRefused(f"the {kind} member {name!r} escapes the staging folder")
    return PurePosixPath(*parts)


def extract_tar(archive: Path, staging: Path, *, sha256: str, deadline: float) -> None:
    """Extract the tar ``archive``, compressed or not, into ``staging``: every member checked by benchhand's own
    rules before any is written, then each file or link refused when its path is taken, and checked by the stdlib
    ``data`` filter, before it is written."""
    try:
        with (
            _verified(archive, sha256, deadline) as source,
            tarfile.open(fileobj=source, mode="r:*") as bundle,
        ):
            for member, relative in _tar_members(bundle, deadline):
                _check_deadline(deadline)
                if not member.isdir():
                    _refuse_existing(staging, relative, member.name)
                bundle.extract(member, staging, filter="data")
    except tarfile.FilterError as refused:
        raise ExtractRefused(f"{archive.name} holds a member the data filter refuses: {refused}") from refused
    except (tarfile.TarError, OSError) as failed:
        raise ExtractRefused(f"{archive.name} can't be extracted: {failed}") from failed


def _tar_members(bundle: tarfile.TarFile, deadline: float) -> list[tuple[tarfile.TarInfo, PurePosixPath]]:
    """Every member of ``bundle`` with its relative path, read once and checked by benchhand's own rules and the
    caps before any is written. The caps bound the list as it is read."""
    tally = _Tally()
    members = []
    for member in bundle:
        _check_deadline(deadline)
        _check_tar_member(member)
        tally.member()
        relative = _member_path("tar", member.name, PurePosixPath(member.name))
        tally.path(relative, folder=member.isdir())
        tally.add(member.size if member.isreg() else 0)
        members.append((member, relative))
    return members


def _refuse_existing(root: Path, relative: PurePosixPath, name: str) -> None:
    """Refuse member ``name`` when anything is already at its path ``relative`` under ``root``: staging starts
    empty and no two members share a path by ``_alias_key``, so what is there is another name of it that this
    volume folds and ``_alias_key`` doesn't."""
    try:
        root.joinpath(*relative.parts).lstat()
    except FileNotFoundError:
        return
    raise _landed(name)


def _landed(name: str) -> ExtractRefused:
    """The refusal of member ``name``, whose path another member's file or link already holds on this volume."""
    return ExtractRefused(
        f"the member {name!r} lands on a path already written, another name of it on this volume"
    )


def _check_tar_member(member: tarfile.TarInfo) -> None:
    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
        raise ExtractRefused(f"the tar member {member.name!r} is not a file, a folder or a link")


def extract_zip(archive: Path, staging: Path, *, sha256: str, deadline: float) -> None:
    """Extract the zip ``archive`` into ``staging``. Every member's name and type, and the entry count, are
    checked before anything is written."""
    tally = _Tally()
    root = staging.resolve()
    try:
        with _verified(archive, sha256, deadline) as source, zipfile.ZipFile(source) as bundle:
            members = bundle.infolist()
            destinations = []
            for member in members:
                _check_deadline(deadline)
                destinations.append(_zip_destination(root, member, tally))
            for member, destination in zip(members, destinations, strict=True):
                _check_deadline(deadline)
                _extract_zip_member(bundle, member, destination, tally, deadline)
    except (zipfile.BadZipFile, OSError) as failed:
        raise ExtractRefused(f"{archive.name} can't be extracted: {failed}") from failed


def _zip_destination(root: Path, member: zipfile.ZipInfo, tally: _Tally) -> Path:
    """Where ``member`` goes under ``root``, counted with the folders it implies. A name that escapes, or a Unix
    mode that is neither a file nor a folder, is refused."""
    name = member.filename
    kind = stat.S_IFMT(member.external_attr >> 16)
    if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ExtractRefused(f"the zip member {name!r} is not a file or a folder")
    relative = _member_path("zip", name, PurePosixPath(name.replace("\\", "/")))
    destination = root.joinpath(*relative.parts)
    if not destination.resolve().is_relative_to(root):
        raise ExtractRefused(f"the zip member {name!r} escapes the staging folder")
    tally.member()
    tally.path(relative, folder=member.is_dir())
    return destination


def _extract_zip_member(
    bundle: zipfile.ZipFile, member: zipfile.ZipInfo, destination: Path, tally: _Tally, deadline: float
) -> None:
    if member.is_dir():
        destination.mkdir(parents=True, exist_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        out = destination.open("xb")
    except FileExistsError:
        raise _landed(member.filename) from None
    with bundle.open(member) as source, out:
        while block := source.read(BLOCK_BYTES):
            _check_deadline(deadline)
            tally.add(len(block))
            out.write(block)


def extract_dmg(archive: Path, staging: Path, *, sha256: str, deadline: float) -> Path:
    """Mount the disk image ``archive`` read-only inside ``staging``, copy its one ``.app`` bundle out into
    ``staging`` with the caps held while it writes, and detach. Gives the copied bundle."""
    archive = archive.absolute()
    _verify(archive, sha256, deadline)
    mount = staging / MOUNT_FOLDER
    mount.mkdir()
    try:
        _attach(archive, mount, deadline)
        bundle = _copy_tree(_one_app(archive, mount, deadline), staging, deadline)
    finally:
        detached = _detach(mount)
        if detached:
            with contextlib.suppress(OSError):
                mount.rmdir()
    if not detached:
        raise ExtractRefused(f"hdiutil couldn't detach {archive.name} from the staging folder")
    _refuse_escaping_links(bundle, deadline)
    return bundle


def _attach(archive: Path, mount: Path, deadline: float) -> None:
    _check_deadline(deadline)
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
    status = _hdiutil(*attach, timeout=min(HDIUTIL_TIMEOUT_S, deadline - time.monotonic()))
    if status != 0:
        reason = "timed out" if status is None else f"failed with status {status}"
        raise ExtractRefused(f"hdiutil attach of {archive.name} {reason}")


def _detach(mount: Path) -> bool:
    """Detach ``mount``, and force it when the plain detach fails or times out. Each is bounded by its own
    ``HDIUTIL_TIMEOUT_S``, not by the deadline, so a mount is detached after a deadline has passed too."""
    return (
        _hdiutil("detach", str(mount), timeout=HDIUTIL_TIMEOUT_S) == 0
        or _hdiutil("detach", str(mount), "-force", timeout=HDIUTIL_TIMEOUT_S) == 0
    )


def _hdiutil(*arguments: str, timeout: float) -> int | None:
    """Run ``hdiutil`` in a group of its own, bounded by ``timeout``. Gives its exit status, or None when it
    couldn't start or timed out, its group ended."""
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
        return process.wait(timeout=max(timeout, 0.0))
    except subprocess.TimeoutExpired:
        return None
    finally:
        _end_group(process)


def _one_app(archive: Path, mount: Path, deadline: float) -> Path:
    _check_deadline(deadline)
    apps: list[Path] = []
    with os.scandir(mount) as listing:
        for item in listing:
            _check_deadline(deadline)
            if item.name.endswith(".app") and item.is_dir(follow_symlinks=False):
                apps.append(Path(item.path))
    if len(apps) != 1:
        raise ExtractRefused(f"{archive.name} holds {len(apps)} .app bundles, not one")
    return apps[0]


def _copy_tree(source: Path, staging: Path, deadline: float) -> Path:
    """Copy the tree at ``source`` to ``staging/<its name>``, links as links, never following one. Each entry, the
    bundle's own folder first, and each block is counted before it is written."""
    tally = _Tally()
    target = staging / source.name
    tally.entry()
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


def extract_appimage(archive: Path, staging: Path, *, sha256: str, deadline: float) -> Path:
    """Run the AppImage ``archive``'s own ``--appimage-extract`` in the empty ``staging`` folder, in a process group
    of its own that a monitor ends at a cap, a special file, a scan error or the deadline. Gives the extracted
    tree. ``archive`` is made absolute before it is hashed, so the file run in ``staging`` is the one hashed."""
    archive = archive.absolute()
    _verify(archive, sha256, deadline)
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
        _monitor(process, staging, deadline)
    finally:
        _end_group(process)
    _scan(staging, deadline)
    if process.returncode != 0:
        raise ExtractRefused(f"{archive.name} --appimage-extract failed with status {process.returncode}")
    tree = staging / APPIMAGE_TREE
    if tree.is_symlink() or not tree.is_dir():
        raise ExtractRefused(f"{archive.name} --appimage-extract wrote no {APPIMAGE_TREE} folder")
    _refuse_shared_files(_scan(tree, deadline), tree)
    _refuse_escaping_links(tree, deadline)
    return tree


def _monitor(process: subprocess.Popen[bytes], staging: Path, deadline: float) -> None:
    while True:
        try:
            process.wait(timeout=POLL_S)
            return
        except subprocess.TimeoutExpired:
            pass
        _scan(staging, deadline)
        _check_deadline(deadline)


def _scan(root: Path, deadline: float) -> Counter[tuple[int, int, int]]:
    """Count what ``root`` holds against the caps as each entry is read, links counted as entries and never
    followed. A special file, a passed deadline, or an entry that can't be read is refused, never skipped. Gives
    how many times each hard-linked file's inode was seen, with its link count, for ``_refuse_shared_files``."""
    tally = _Tally()
    shared: Counter[tuple[int, int, int]] = Counter()
    pending = [root]
    try:
        while pending:
            with os.scandir(pending.pop()) as listing:
                for item in listing:
                    _check_deadline(deadline)
                    tally.entry()
                    status = item.stat(follow_symlinks=False)
                    tally.add(status.st_size)
                    if _scanned_folder(item, status, shared):
                        pending.append(Path(item.path))
    except OSError as failed:
        raise ExtractRefused(f"the extracted tree can't be measured: {failed}") from failed
    return shared


def _scanned_folder(
    item: os.DirEntry[str], status: os.stat_result, shared: Counter[tuple[int, int, int]]
) -> bool:
    """Whether ``item`` is a folder to scan. A special file is refused; a hard-linked file is noted in
    ``shared``."""
    mode = status.st_mode
    if stat.S_ISDIR(mode):
        return True
    if stat.S_ISREG(mode):
        if status.st_nlink > 1:
            shared[(status.st_dev, status.st_ino, status.st_nlink)] += 1
        return False
    if not stat.S_ISLNK(mode):
        raise ExtractRefused(f"{item.name} in the extracted tree is not a file, a folder or a link")
    return False


def _refuse_shared_files(shared: Counter[tuple[int, int, int]], tree: Path) -> None:
    """Refuse a file of ``tree`` that has more hard links than ``tree`` holds: it shares its bytes with a file
    outside the tree."""
    for (_device, _inode, links), seen in shared.items():
        if seen < links:
            raise ExtractRefused(f"a file in {tree.name} is hard-linked to a file outside the extracted tree")


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """Kill ``process``'s group and reap the leader, each wait bounded by ``REAP_WAIT_S``, then wait up to
    ``REAP_WAIT_S`` for the group's last process."""
    with contextlib.suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=REAP_WAIT_S)
    give_up = time.monotonic() + REAP_WAIT_S
    while time.monotonic() < give_up:
        try:
            os.killpg(process.pid, 0)
        except OSError:
            return
        time.sleep(0.05)


def _refuse_escaping_links(root: Path, deadline: float) -> None:
    """Refuse a symbolic link under ``root`` that resolves out of it, through any other link."""
    base = root.resolve()
    for folder, folders, files in os.walk(root, onerror=_refuse_walk_error):
        for name in (*folders, *files):
            _check_deadline(deadline)
            path = Path(folder, name)
            if path.is_symlink() and not Path(os.path.realpath(path)).is_relative_to(base):
                raise ExtractRefused(f"{path.relative_to(root)} links out of the extracted tree")


def _refuse_walk_error(failed: OSError) -> None:
    raise ExtractRefused(f"the extracted tree can't be checked: {failed}") from failed

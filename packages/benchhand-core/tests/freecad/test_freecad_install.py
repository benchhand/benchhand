# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed FreeCAD download (spec 015, FR-013 to FR-019, FR-021, FR-044, FR-054, FR-064, FR-065; SC-004; spec 009
FR-068; ADR-0026).

The first half unpacks a download inside its staging folder: the tar and zip rules of the addon archive, the dmg's
counting copy out of a read-only mount with a detach on every path, and the AppImage's own extraction under a monitor.
Each call passes the archive's sha256 and an absolute deadline. A stand-in ``hdiutil`` on ``PATH`` and a stand-in
AppImage take the place of the real tools, so these run on Linux. Every refusal leaves nothing outside the staging
folder.

The second half, from "The download step", runs the step of ``benchhand_core.freecad.install`` against a local
transport: the offer, consent, the sha256 check before anything is unpacked, the bounds, one atomic publication, a
retry, two installers and a killed one."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import signal
import ssl
import stat
import subprocess
import sys
import tarfile
import threading
import time
import warnings
import zipfile
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import benchhand_core
import pytest
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.freecad_versions_schema import FreecadVersionStatus
from benchhand_core.env import limits as env_limits
from benchhand_core.freecad import install, unpack
from benchhand_core.freecad.host import ROOT_VARIABLE, Host
from benchhand_core.freecad.install import (
    AlreadyInstalled,
    Failed,
    Installed,
    install_offered,
    install_pinned,
)
from benchhand_core.freecad.lookup import PATH_NAMES, Absent, Selected, lookup
from benchhand_core.freecad.unpack import (
    ExtractRefused,
    extract_appimage,
    extract_dmg,
    extract_tar,
    extract_zip,
)
from benchhand_core.freecad.versions import VersionList, read_versions
from clock_support import SteppedClock
from wait_support import poll, wait_until

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the managed formats are macOS and Linux only")

STAND_IN_HDIUTIL = """\
import os, shutil, stat, sys, time
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["HDIUTIL_LOG"], "a") as log:
    log.write(" ".join(arg if arg.startswith("-") or arg in ("attach", "detach") else Path(arg).name
                       for arg in args) + "\\n")
if args[0] == "attach":
    time.sleep(float(os.environ.get("HDIUTIL_ATTACH_SLEEP", "0")))
    mount = Path(args[args.index("-mountpoint") + 1])
    source = Path(Path(args[-1]).read_text().strip())
    shutil.copytree(source, mount, symlinks=True, dirs_exist_ok=True)
    for folder, folders, files in os.walk(mount, topdown=False):
        for name in files:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                os.chmod(path, os.stat(path).st_mode & ~0o222)
        os.chmod(folder, 0o555)
    sys.exit(0)
mount = Path(args[1])
if "-force" not in args and os.environ.get("HDIUTIL_DETACH_HANGS"):
    time.sleep(60)
for folder, folders, files in os.walk(mount):
    os.chmod(folder, 0o755)
for item in list(mount.iterdir()):
    if item.is_dir() and not item.is_symlink():
        shutil.rmtree(item)
    else:
        item.unlink()
"""


def _files(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _outside(tmp_path: Path, staging: Path) -> list[str]:
    """Everything under ``tmp_path`` but the staging folder and what it holds."""
    return [name for name in _files(tmp_path) if not (tmp_path / name).is_relative_to(staging)]


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    folder = tmp_path / "staging"
    folder.mkdir()
    (tmp_path / "in").mkdir()
    return folder


@pytest.fixture
def unchanged_outside(tmp_path: Path, staging: Path) -> Iterator[None]:
    """Holds the test to leaving nothing new outside the staging folder."""
    yield
    assert [name for name in _outside(tmp_path, staging) if not name.startswith("in")] == []


def _tar(path: Path, *members: tuple[tarfile.TarInfo, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as bundle:
        for info, data in members:
            info.size = len(data) if info.isreg() else 0
            bundle.addfile(info, io.BytesIO(data) if info.isreg() else None)
    return path


def _member(name: str, kind: bytes = tarfile.REGTYPE, link: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    return info.replace(linkname=link, mode=0o644, deep=False)


def _zip(path: Path, *members: tuple[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in members:
            bundle.writestr(zipfile.ZipInfo(name), data)
    return path


def _bytes_in(root: Path) -> int:
    return sum(path.lstat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())


Extract = Callable[..., Any]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unpack(call: Extract, archive: Path, staging: Path, *, seconds: float = 60.0, sha256: str = "") -> Any:
    """``call`` on ``archive`` with its own sha256, or ``sha256``, and a deadline ``seconds`` from now."""
    return call(archive, staging, sha256=sha256 or _sha256(archive), deadline=time.monotonic() + seconds)


def _refused(
    call: Extract, archive: Path, staging: Path, *, seconds: float = 60.0, sha256: str = ""
) -> ExtractRefused:
    with pytest.raises(ExtractRefused) as refused:
        _unpack(call, archive, staging, seconds=seconds, sha256=sha256)
    assert refused.value.code == "freecad.extract_refused"
    return refused.value


# The tar and zip rules, for the addon archive (FR-021).


@pytest.mark.usefixtures("unchanged_outside")
def test_extract_escape_refused(tmp_path: Path, staging: Path) -> None:
    tar = _tar(tmp_path / "in" / "addon.tar.gz", (_member("../escape.txt"), b"out"))
    assert "escape" in str(_refused(extract_tar, tar, staging))

    flat = _zip(tmp_path / "in" / "addon.zip", ("ok.txt", b"in"), ("../escape.txt", b"out"))
    assert "'../escape.txt' escapes the staging folder" in str(_refused(extract_zip, flat, staging))
    assert _files(staging) == [], "a zip's names are all checked before anything is written"
    assert not (tmp_path / "escape.txt").exists()


NOT_A_FILE = "is not a file, a folder or a link"
ESCAPES = "escapes the staging folder"
FILTER = "data filter refuses"


@pytest.mark.parametrize(
    ("member", "reason"),
    [
        (_member("pipe", tarfile.FIFOTYPE), NOT_A_FILE),
        (_member("tty", tarfile.CHRTYPE), NOT_A_FILE),
        (_member("disk", tarfile.BLKTYPE), NOT_A_FILE),
        (_member("up", tarfile.SYMTYPE, "../../outside"), FILTER),
        (_member("abs", tarfile.SYMTYPE, "/etc/passwd"), FILTER),
        (_member("hard", tarfile.LNKTYPE, "../outside"), FILTER),
        (_member("a/../../outside"), ESCAPES),
        (_member("/outside"), ESCAPES),
        (_member("/Addon/init.py"), ESCAPES),
    ],
    ids=[
        "fifo",
        "char-device",
        "block-device",
        "link-up",
        "link-absolute",
        "hardlink-out",
        "dotdot-path",
        "leading-slash",
        "leading-slash-onto-a-member",
    ],
)
@pytest.mark.usefixtures("unchanged_outside")
def test_extract_filter_refused_for_a_tar(
    tmp_path: Path, staging: Path, member: tarfile.TarInfo, reason: str
) -> None:
    """Benchhand's own rules refuse a name and a type before anything is written; the ``data`` filter stays as
    the second check, and refuses a link out of staging as it comes to it. A leading slash is refused, not
    stripped."""
    tar = _tar(tmp_path / "in" / "addon.tar.gz", (_member("Addon/init.py"), b"x = 1\n"), (member, b"y"))

    message = str(_refused(extract_tar, tar, staging))

    assert reason in message
    assert not (tmp_path / "outside").exists()
    assert _files(staging) == (["Addon", "Addon/init.py"] if reason == FILTER else [])


@pytest.mark.parametrize(
    "name", ["../outside", "a/../../outside", "/outside", "C:/outside", "a\\..\\..\\outside"]
)
@pytest.mark.usefixtures("unchanged_outside")
def test_extract_filter_refused_for_a_zip(tmp_path: Path, staging: Path, name: str) -> None:
    flat = _zip(tmp_path / "in" / "addon.zip", ("Addon/init.py", b"x = 1\n"), (name, b"out"))

    assert f"{name!r} escapes the staging folder" in str(_refused(extract_zip, flat, staging))
    assert _files(staging) == []


@pytest.mark.parametrize(
    "mode",
    [stat.S_IFLNK | 0o777, stat.S_IFIFO | 0o644, stat.S_IFCHR | 0o644, stat.S_IFBLK | 0o644],
    ids=["link", "fifo", "char-device", "block-device"],
)
@pytest.mark.usefixtures("unchanged_outside")
def test_a_zip_member_whose_unix_mode_is_a_link_or_special_file_is_refused(
    tmp_path: Path, staging: Path, mode: int
) -> None:
    """A member is written as a regular file whatever its mode says, so one marked as a link or a special file is
    refused before anything is written."""
    flat = tmp_path / "in" / "addon.zip"
    with zipfile.ZipFile(flat, "w") as bundle:
        bundle.writestr(zipfile.ZipInfo("Addon/init.py"), b"x = 1\n")
        special = zipfile.ZipInfo("Addon/special")
        special.external_attr = mode << 16
        bundle.writestr(special, b"../../outside")

    assert "'Addon/special' is not a file or a folder" in str(_refused(extract_zip, flat, staging))
    assert _files(staging) == []


def test_a_tar_and_a_zip_within_the_rules_extract(tmp_path: Path, staging: Path) -> None:
    tar = _tar(
        tmp_path / "in" / "addon.tar.gz",
        (_member("Addon", tarfile.DIRTYPE), b""),
        (_member("Addon/init.py"), b"x = 1\n"),
        (_member("Addon/link.py", tarfile.SYMTYPE, "init.py"), b""),
    )
    _unpack(extract_tar, tar, staging / "t")
    assert _files(staging / "t") == ["Addon", "Addon/init.py", "Addon/link.py"]
    assert (staging / "t" / "Addon" / "link.py").read_bytes() == b"x = 1\n"

    _unpack(
        extract_zip,
        _zip(tmp_path / "in" / "addon.zip", ("Addon/", b""), ("Addon/init.py", b"x = 1\n")),
        staging,
    )
    assert (staging / "Addon" / "init.py").read_bytes() == b"x = 1\n"


@pytest.mark.usefixtures("unchanged_outside")
def test_extract_fixed_caps(tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixed caps of ``benchhand_core.env.limits``, patched small: the tar writes nothing when its members
    would pass a cap, and the zip writes nothing when it holds more entries than the cap, and stops at the block
    that passes the byte cap, since a member can hold more than its header says."""
    assert (env_limits.EXTRACT_MAX_BYTES, env_limits.EXTRACT_MAX_ENTRIES) == (8_589_934_592, 200_000)
    files = [(f"f{number}", b"x" * 4096) for number in range(4)]
    tar = _tar(tmp_path / "in" / "big.tar.gz", *((_member(name), data) for name, data in files))
    flat = _zip(tmp_path / "in" / "big.zip", *files)

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 10_000)
    assert "more than 10,000 bytes" in str(_refused(extract_tar, tar, staging / "tar-bytes"))
    assert not (staging / "tar-bytes").exists()
    assert "more than 10,000 bytes" in str(_refused(extract_zip, flat, staging / "zip-bytes"))
    assert _bytes_in(staging / "zip-bytes") == 8192

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 8_589_934_592)
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 3)
    assert "more than 3 entries" in str(_refused(extract_tar, tar, staging / "tar-entries"))
    assert not (staging / "tar-entries").exists()
    assert "more than 3 entries" in str(_refused(extract_zip, flat, staging / "zip-entries"))
    assert not (staging / "zip-entries").exists()


@pytest.mark.parametrize("kind", ["tar", "zip"])
@pytest.mark.usefixtures("unchanged_outside")
def test_a_nested_member_counts_the_folders_it_makes(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """One member ``a/b/c/d.txt`` makes four entries. Under a cap of three it is refused before anything is
    written; under a cap of four it extracts."""
    if kind == "tar":
        archive, call = _tar(tmp_path / "in" / "nested.tar.gz", (_member("a/b/c/d.txt"), b"x")), extract_tar
    else:
        archive, call = _zip(tmp_path / "in" / "nested.zip", ("a/b/c/d.txt", b"x")), extract_zip

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 3)
    assert "more than 3 entries" in str(_refused(call, archive, staging / "capped"))
    assert not (staging / "capped").exists()

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 4)
    _unpack(call, archive, staging / "fits")
    assert _files(staging / "fits") == ["a", "a/b", "a/b/c", "a/b/c/d.txt"]


@pytest.mark.parametrize("kind", ["tar", "zip", "dmg", "appimage"])
@pytest.mark.usefixtures("unchanged_outside")
def test_an_archive_that_does_not_match_its_sha256_is_not_unpacked(
    tmp_path: Path, staging: Path, hdiutil: Path, kind: str
) -> None:
    """Each function hashes the archive again, and refuses one whose bytes aren't the ones the caller checked
    before it reads a member, mounts the image or runs the AppImage."""
    archives: dict[str, tuple[Extract, Path]] = {
        "tar": (extract_tar, _tar(tmp_path / "in" / "addon.tar.gz", (_member("Addon/init.py"), b"x"))),
        "zip": (extract_zip, _zip(tmp_path / "in" / "addon.zip", ("Addon/init.py", b"x"))),
        "dmg": (extract_dmg, _image(tmp_path, {"Contents/Info.plist": b"<plist/>"})),
        "appimage": (extract_appimage, _appimage(tmp_path, "printf x > squashfs-root/AppRun")),
    }
    call, archive = archives[kind]

    message = str(_refused(call, archive, staging, sha256="0" * 64))

    assert message == f"{archive.name} doesn't match the sha256 it was checked against"
    assert _files(staging) == []
    assert not hdiutil.exists()


DEADLINE_PASSED = "the extraction did not finish before the download step's deadline"


NOT_REGULAR = "FreeCAD.download is not a regular file"
PIPE_CASES = {
    "tar": ("tar", 60.0, NOT_REGULAR),
    "zip": ("zip", 60.0, NOT_REGULAR),
    "dmg": ("dmg", 60.0, NOT_REGULAR),
    "appimage": ("appimage", 60.0, NOT_REGULAR),
    "deadline-passed": ("tar", -1.0, DEADLINE_PASSED),
}


@pytest.mark.parametrize("case", PIPE_CASES)
@pytest.mark.usefixtures("unchanged_outside")
def test_an_archive_that_is_a_pipe_with_no_writer_is_refused_without_waiting(
    tmp_path: Path, staging: Path, hdiutil: Path, case: str
) -> None:
    """A named pipe with no writer is refused at once, not waited on: the deadline is checked before the open,
    the open doesn't block, and anything but a regular file is refused."""
    kind, seconds, reason = PIPE_CASES[case]
    calls: dict[str, Extract] = {
        "tar": extract_tar,
        "zip": extract_zip,
        "dmg": extract_dmg,
        "appimage": extract_appimage,
    }
    pipe = tmp_path / "in" / "FreeCAD.download"
    os.mkfifo(pipe)
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            _unpack(calls[kind], pipe, staging, seconds=seconds, sha256="0" * 64)
            outcome.append(None)
        except BaseException as raised:  # noqa: BLE001 - handed to the test's thread
            outcome.append(raised)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=10)
    if worker.is_alive():
        os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(timeout=10)
        pytest.fail("opening a pipe with no writer blocked")

    assert isinstance(outcome[0], ExtractRefused)
    assert str(outcome[0]) == reason
    assert _files(staging) == []
    assert not hdiutil.exists()


@pytest.mark.parametrize("kind", ["tar", "zip"])
@pytest.mark.usefixtures("unchanged_outside")
def test_a_repeated_member_counts_toward_the_entry_cap(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Six records of the one folder ``Addon/`` make one folder, but are six members, past a cap of five."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        if kind == "tar":
            folder = (_member("Addon", tarfile.DIRTYPE), b"")
            archive, call = _tar(tmp_path / "in" / "repeated.tar.gz", *[folder] * 6), extract_tar
        else:
            archive, call = _zip(tmp_path / "in" / "repeated.zip", *[("Addon/", b"")] * 6), extract_zip
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 5)

    assert "more than 5 entries" in str(_refused(call, archive, staging / "capped"))

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 6)
    _unpack(call, archive, staging / "fits")
    assert _files(staging / "fits") == ["Addon"]


ALIASES = {
    "case": (("Addon/Readme.md", b"one"), ("Addon/README.md", b"two")),
    "case-of-a-folder": (("Addon/a.py", b"one"), ("ADDON/b.py", b"two")),
    "unicode-normalization": (("Addon/caf\u00e9.py", b"one"), ("Addon/cafe\u0301.py", b"two")),
    "a-file-twice": (("Addon/init.py", b"one"), ("Addon/init.py", b"two")),
    "under-a-file": (("Addon/init.py", b"one"), ("Addon/init.py/inner.py", b"two")),
}


@pytest.mark.parametrize("kind", ["tar", "zip"])
@pytest.mark.parametrize("first, second", ALIASES.values(), ids=ALIASES.keys())
@pytest.mark.usefixtures("unchanged_outside")
def test_a_member_that_lands_on_one_already_written_is_refused(
    tmp_path: Path, staging: Path, kind: str, first: tuple[str, bytes], second: tuple[str, bytes]
) -> None:
    """Two names a case- or normalization-insensitive volume takes as one, a file written twice, or a path under a
    file would overwrite a member, or fail on one volume only. The archive is refused before anything is written,
    on every volume."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        if kind == "tar":
            members = [(_member(name), data) for name, data in (first, second)]
            archive, call = _tar(tmp_path / "in" / "alias.tar.gz", *members), extract_tar
        else:
            archive, call = _zip(tmp_path / "in" / "alias.zip", first, second), extract_zip

    message = str(_refused(call, archive, staging))

    assert repr(second[0]) in message
    assert _files(staging) == []


@pytest.mark.usefixtures("unchanged_outside")
def test_a_tar_member_under_a_link_is_refused_so_nothing_is_written_through_it(
    tmp_path: Path, staging: Path
) -> None:
    """A link to a folder of the archive, then a member under the link: the ``data`` filter lets it through, since
    it stays in staging, and it would overwrite ``Addon/init.py``."""
    tar = _tar(
        tmp_path / "in" / "through.tar.gz",
        (_member("Addon", tarfile.DIRTYPE), b""),
        (_member("Addon/init.py"), b"good"),
        (_member("link", tarfile.SYMTYPE, "Addon"), b""),
        (_member("link/init.py"), b"evil"),
    )

    assert "'link/init.py' would be written over or through another" in str(
        _refused(extract_tar, tar, staging)
    )
    assert _files(staging) == []


REVERSED = {
    "a-file-then-a-link-of-its-name": (
        (_member("Addon/init.py"), b"one"),
        (_member("Addon/init.py", tarfile.SYMTYPE, "other.py"), b""),
    ),
    "a-member-beneath-then-a-file": (
        (_member("Addon/init.py/inner.py"), b"one"),
        (_member("Addon/init.py"), b"two"),
    ),
    "a-member-beneath-then-a-link": (
        (_member("Addon/link/init.py"), b"one"),
        (_member("Addon/link", tarfile.SYMTYPE, "."), b""),
    ),
}


@pytest.mark.parametrize("first, second", REVERSED.values(), ids=REVERSED.keys())
@pytest.mark.usefixtures("unchanged_outside")
def test_a_tar_file_or_link_after_a_member_at_or_beneath_its_path_is_refused_before_anything_is_written(
    tmp_path: Path, staging: Path, first: tuple[tarfile.TarInfo, bytes], second: tuple[tarfile.TarInfo, bytes]
) -> None:
    """The reverse orders of a file over a file and a member through a link: the later file or link, not the
    earlier member, is the one that conflicts, and the whole archive is still refused with nothing written."""
    tar = _tar(tmp_path / "in" / "reversed.tar.gz", first, second)

    assert repr(second[0].name) in str(_refused(extract_tar, tar, staging))
    assert _files(staging) == []


@pytest.mark.usefixtures("unchanged_outside")
def test_a_zip_file_after_a_member_beneath_its_path_is_refused_before_anything_is_written(
    tmp_path: Path, staging: Path
) -> None:
    archive = _zip(
        tmp_path / "in" / "reversed.zip", ("Addon/init.py/inner.py", b"one"), ("Addon/init.py", b"two")
    )

    assert "'Addon/init.py'" in str(_refused(extract_zip, archive, staging))
    assert _files(staging) == []


@pytest.mark.parametrize("kind", ["tar", "zip"])
@pytest.mark.usefixtures("unchanged_outside")
def test_an_explicit_folder_after_its_children_is_kept(tmp_path: Path, staging: Path, kind: str) -> None:
    """A folder named after the members beneath it, which its members already made, is the same folder."""
    if kind == "tar":
        archive = _tar(
            tmp_path / "in" / "late.tar.gz",
            (_member("Addon/sub/init.py"), b"one"),
            (_member("Addon/sub", tarfile.DIRTYPE), b""),
            (_member("Addon", tarfile.DIRTYPE), b""),
        )
        call: Extract = extract_tar
    else:
        archive = _zip(
            tmp_path / "in" / "late.zip", ("Addon/sub/init.py", b"one"), ("Addon/sub/", b""), ("Addon/", b"")
        )
        call = extract_zip

    _unpack(call, archive, staging)

    assert _files(staging) == ["Addon", "Addon/sub", "Addon/sub/init.py"]
    assert (staging / "Addon" / "sub" / "init.py").read_bytes() == b"one"


VOLUME_ALIAS = ("Addon/soft\u00adhyphen.py", "Addon/softhyphen.py")
"""Two names that Linux's casefold takes as one, since it drops a default-ignorable character such as the soft
hyphen U+00AD, and that Python's fold keeps apart."""


def _fold_on_volume(staging: Path) -> Callable[[str], None]:
    """Make the volume alias of ``VOLUME_ALIAS``: once the first name is written, the second resolves to its file,
    as on a volume whose fold ``_alias_key`` doesn't match."""

    def written(name: str) -> None:
        if name == VOLUME_ALIAS[0]:
            (staging / VOLUME_ALIAS[1]).hardlink_to(staging / VOLUME_ALIAS[0])

    return written


@pytest.mark.parametrize("second_kind", [tarfile.REGTYPE, tarfile.SYMTYPE], ids=["file", "link"])
@pytest.mark.usefixtures("unchanged_outside")
def test_a_tar_member_on_a_path_the_volume_folded_is_refused_not_written_over(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch, second_kind: bytes
) -> None:
    """Names fold differently on each volume, so the tally can't catch every alias. A file or a link whose path is
    already taken in the staging folder, which starts empty, is refused, and the first file keeps its bytes."""
    assert unpack._alias_key(PurePosixPath(VOLUME_ALIAS[0])) != unpack._alias_key(
        PurePosixPath(VOLUME_ALIAS[1])
    )
    tar = _tar(
        tmp_path / "in" / "folded.tar.gz",
        (_member(VOLUME_ALIAS[0]), b"one"),
        (_member(VOLUME_ALIAS[1], second_kind, "elsewhere.py"), b"two"),
    )
    written = _fold_on_volume(staging)
    extract = tarfile.TarFile.extract

    def extract_then_fold(
        bundle: tarfile.TarFile, member: tarfile.TarInfo, *args: Any, **kwargs: Any
    ) -> None:
        extract(bundle, member, *args, **kwargs)
        written(member.name)

    monkeypatch.setattr(tarfile.TarFile, "extract", extract_then_fold)

    message = str(_refused(extract_tar, tar, staging))

    assert f"{VOLUME_ALIAS[1]!r} lands on a path already written" in message
    assert (staging / VOLUME_ALIAS[0]).read_bytes() == b"one"
    assert not (staging / VOLUME_ALIAS[0]).is_symlink()


@pytest.mark.usefixtures("unchanged_outside")
def test_a_zip_member_on_a_path_the_volume_folded_is_refused_not_written_over(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The zip's own open of each file is exclusive, so a path the volume folded onto another's is refused too."""
    archive = _zip(tmp_path / "in" / "folded.zip", (VOLUME_ALIAS[0], b"one"), (VOLUME_ALIAS[1], b"two"))
    written = _fold_on_volume(staging)
    extract = unpack._extract_zip_member

    def extract_then_fold(bundle: zipfile.ZipFile, member: zipfile.ZipInfo, *args: Any) -> None:
        extract(bundle, member, *args)
        written(member.filename)

    monkeypatch.setattr(unpack, "_extract_zip_member", extract_then_fold)

    message = str(_refused(extract_zip, archive, staging))

    assert f"{VOLUME_ALIAS[1]!r} lands on a path already written" in message
    assert (staging / VOLUME_ALIAS[0]).read_bytes() == b"one"


def _clock(monkeypatch: pytest.MonkeyPatch, passed: Callable[[], bool]) -> None:
    """Gives ``unpack`` a clock that reads 0 until ``passed`` holds, then 100: past a deadline of 50."""
    clock = SimpleNamespace(monotonic=lambda: 100.0 if passed() else 0.0, sleep=time.sleep)
    monkeypatch.setattr(unpack, "time", clock)


@pytest.mark.usefixtures("unchanged_outside")
def test_a_zip_member_copy_stops_at_the_deadline(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline passes once the one large member's file is made; the copy stops at its next block."""
    monkeypatch.setattr(unpack, "BLOCK_BYTES", 4096)
    flat = _zip(tmp_path / "in" / "big.zip", ("big.bin", b"x" * 65_536))
    big = staging / "big.bin"
    _clock(monkeypatch, big.exists)

    with pytest.raises(ExtractRefused) as refused:
        extract_zip(flat, staging, sha256=_sha256(flat), deadline=50.0)

    assert str(refused.value) == DEADLINE_PASSED
    assert big.stat().st_size < 65_536


def test_a_dmg_mount_listing_stops_at_the_deadline(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline passes while the mount's root is listed: nothing is copied, and the image is detached."""
    image = _image(tmp_path, {"Contents/Info.plist": b"<plist/>"})
    mount = staging / ".mount"
    listed: list[str] = []
    scandir = os.scandir

    @contextlib.contextmanager
    def recorded(listing: Any) -> Iterator[Iterator[os.DirEntry[str]]]:
        def entries() -> Iterator[os.DirEntry[str]]:
            for item in listing:
                listed.append(item.name)
                yield item

        with listing:
            yield entries()

    def listing_of(path: Any) -> Any:
        return recorded(scandir(path)) if Path(path) == mount else scandir(path)

    # Scoped to the call: `os.scandir` is process-wide, so it must be restored before tmp_path's cleanup lists
    # directories by descriptor, which `listing_of` takes for a path.
    with monkeypatch.context() as patched:
        patched.setattr(os, "scandir", listing_of)
        _clock(patched, lambda: bool(listed))
        with pytest.raises(ExtractRefused) as refused:
            extract_dmg(image, staging, sha256=_sha256(image), deadline=50.0)

    assert str(refused.value) == DEADLINE_PASSED
    assert not (staging / "FreeCAD.app").exists()
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]


def test_a_refusal_gives_the_extract_refused_finding() -> None:
    finding = ExtractRefused("the archive holds more than 3 entries").finding(
        "FreeCAD_1.1.4-Linux-x86_64.AppImage"
    )

    assert finding.code == "freecad.extract_refused"
    assert finding.severity is Severity.error
    assert finding.path == "FreeCAD_1.1.4-Linux-x86_64.AppImage"
    assert finding.message == "the download wasn't installed: the archive holds more than 3 entries"


# The dmg: a read-only mount, benchhand's own counting copy, and a detach on every path.


@pytest.fixture
def hdiutil(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in ``hdiutil`` first on ``PATH``. ``attach`` copies the tree the image file names into the mount
    point and makes it read-only; ``detach`` empties it. Each call is logged, with paths by their last part."""
    bin_folder = tmp_path / "in" / "bin"
    bin_folder.mkdir(parents=True)
    tool = bin_folder / "hdiutil"
    tool.write_text(f"#!{sys.executable}\n{STAND_IN_HDIUTIL}", encoding="utf-8")
    tool.chmod(0o755)
    log = tmp_path / "in" / "hdiutil.log"
    monkeypatch.setenv("PATH", f"{bin_folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HDIUTIL_LOG", str(log))
    return log


def _image(tmp_path: Path, files: dict[str, bytes], links: dict[str, str] | None = None) -> Path:
    """A disk image for the stand-in: a file naming a tree that holds ``FreeCAD.app`` and an Applications link."""
    tree = tmp_path / "in" / "tree"
    app = tree / "FreeCAD.app"
    for name, data in files.items():
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_bytes(data)
    for name, target in (links or {}).items():
        (app / name).symlink_to(target)
    if not (tree / "Applications").is_symlink():
        (tree / "Applications").symlink_to("/Applications")
    image = tmp_path / "in" / "FreeCAD_1.1.4-macOS-arm64.dmg"
    image.write_text(str(tree), encoding="utf-8")
    return image


ATTACH = "attach -nobrowse -noverify -readonly -noautoopen -mountpoint .mount FreeCAD_1.1.4-macOS-arm64.dmg"


def test_a_dmg_is_copied_out_of_its_mount_and_detached(tmp_path: Path, staging: Path, hdiutil: Path) -> None:
    image = _image(
        tmp_path,
        {"Contents/MacOS/FreeCADCmd": b"#!/bin/sh\n", "Contents/Info.plist": b"<plist/>"},
        {"Contents/Resources": "MacOS"},
    )
    (tmp_path / "in" / "tree" / "FreeCAD.app" / "Contents" / "MacOS" / "FreeCADCmd").chmod(0o755)

    bundle = _unpack(extract_dmg, image, staging)

    assert bundle == staging / "FreeCAD.app"
    assert _files(staging) == [
        "FreeCAD.app",
        "FreeCAD.app/Contents",
        "FreeCAD.app/Contents/Info.plist",
        "FreeCAD.app/Contents/MacOS",
        "FreeCAD.app/Contents/MacOS/FreeCADCmd",
        "FreeCAD.app/Contents/Resources",
    ]
    assert os.readlink(bundle / "Contents" / "Resources") == "MacOS"
    assert os.access(bundle / "Contents" / "MacOS" / "FreeCADCmd", os.X_OK)
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]


@pytest.mark.usefixtures("unchanged_outside")
def test_dmg_copy_stops_at_caps(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stand-in mounts a tree past the patched byte cap, then one past the entry cap. The copy stops before
    the block or the entry that would pass each, the bundle's own folder counted, so the staging folder never
    holds more than the cap."""
    image = _image(tmp_path, {f"f{number:02}": b"x" * 4096 for number in range(4)})
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 10_000)

    assert "more than 10,000 bytes" in str(_refused(extract_dmg, image, staging))
    assert _bytes_in(staging) == 8192

    for item in (tmp_path / "in" / "tree" / "FreeCAD.app").iterdir():
        item.unlink()
    image = _image(tmp_path, {f"e{number:02}": b"x" for number in range(30)})
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 8_589_934_592)
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 10)
    entries = staging / "second"
    entries.mkdir()

    assert "more than 10 entries" in str(_refused(extract_dmg, image, entries))
    assert len(_files(entries)) == 10
    assert len(_files(entries / "FreeCAD.app")) == 9
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"] * 2


@pytest.mark.parametrize("target", ["../../outside", "/etc", "Contents/../../.."])
def test_dmg_link_out_of_bundle_refused(tmp_path: Path, staging: Path, hdiutil: Path, target: str) -> None:
    image = _image(tmp_path, {"Contents/Info.plist": b"<plist/>"}, {"Contents/escape": target})

    assert "Contents/escape links out of the extracted tree" in str(_refused(extract_dmg, image, staging))
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]
    assert [name for name in _outside(tmp_path, staging) if not name.startswith("in")] == []


def test_a_dmg_link_through_another_link_out_of_the_bundle_is_refused(
    tmp_path: Path, staging: Path, hdiutil: Path
) -> None:
    """``Contents/up`` stays in the bundle when read by its own text, and leaves it through ``Contents/deep``."""
    image = _image(
        tmp_path,
        {"Contents/Info.plist": b"<plist/>"},
        {"Contents/deep": "..", "Contents/up": "deep/.."},
    )

    assert "links out of the extracted tree" in str(_refused(extract_dmg, image, staging))


@pytest.mark.parametrize("path", ["good", "refused", "past-the-deadline"])
def test_dmg_detach_on_every_path(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """The attach is held to the caller's deadline: one slower than it is ended at the deadline, and the detach,
    bounded by its own timeout, still runs after it."""
    image = _image(
        tmp_path, {"Contents/Info.plist": b"<plist/>", "Contents/MacOS/FreeCADCmd": b"#!/bin/sh\n"}
    )
    if path == "refused":
        monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 2)
    if path == "past-the-deadline":
        monkeypatch.setenv("HDIUTIL_ATTACH_SLEEP", "20")

    if path == "good":
        _unpack(extract_dmg, image, staging)
    elif path == "refused":
        assert "more than 2 entries" in str(_refused(extract_dmg, image, staging))
    else:
        message = str(_refused(extract_dmg, image, staging, seconds=1.0))
        assert message == "hdiutil attach of FreeCAD_1.1.4-macOS-arm64.dmg timed out"

    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]
    assert list((staging / ".mount").iterdir() if (staging / ".mount").exists() else []) == []


def test_a_forced_detach_follows_a_detach_that_times_out(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = _image(tmp_path, {"Contents/Info.plist": b"<plist/>"})
    monkeypatch.setattr(unpack, "HDIUTIL_TIMEOUT_S", 3.0)
    monkeypatch.setenv("HDIUTIL_DETACH_HANGS", "1")

    bundle = _unpack(extract_dmg, image, staging)

    assert bundle == staging / "FreeCAD.app"
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount", "detach .mount -force"]
    assert not (staging / ".mount").exists()


# The AppImage: its own extraction, in its own process group, under a monitor.


def _appimage(tmp_path: Path, body: str) -> Path:
    """A stand-in AppImage: a shell script that, given ``--appimage-extract``, records its process group in
    ``pid`` in its working folder and then runs ``body``."""
    image = tmp_path / "in" / "FreeCAD_1.1.4-Linux-x86_64.AppImage"
    image.write_text(
        f'#!/bin/sh\n[ "$1" = "--appimage-extract" ] || exit 2\necho $$ > pid\nmkdir squashfs-root\n{body}\n',
        encoding="utf-8",
    )
    image.chmod(0o644)
    return image


def _group_gone(staging: Path) -> bool:
    try:
        os.killpg(int((staging / "pid").read_text()), 0)
    except ProcessLookupError:
        return True
    return False


WRITES_BYTES = (
    "sleep 600 &\ni=0\nwhile :; do i=$((i+1)); head -c 4096 /dev/zero > squashfs-root/f$i; sleep 0.01; done"
)
WRITES_ENTRIES = "sleep 600 &\ni=0\nwhile :; do i=$((i+1)); : > squashfs-root/e$i; sleep 0.01; done"


def test_an_appimage_extracts_itself_into_staging(tmp_path: Path, staging: Path) -> None:
    image = _appimage(
        tmp_path,
        "mkdir -p squashfs-root/usr/bin\nprintf 'x' > squashfs-root/usr/bin/freecadcmd\n"
        "ln -s usr/bin/freecadcmd squashfs-root/AppRun",
    )

    tree = _unpack(extract_appimage, image, staging)

    assert tree == staging / "squashfs-root"
    assert _files(tree) == ["AppRun", "usr", "usr/bin", "usr/bin/freecadcmd"]
    assert os.readlink(tree / "AppRun") == "usr/bin/freecadcmd"


def test_an_appimage_named_by_a_relative_path_extracts_in_staging(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The AppImage runs in ``staging``; one named relative to the caller's folder is still the one hashed."""
    image = _appimage(tmp_path, "printf x > squashfs-root/AppRun")
    monkeypatch.chdir(tmp_path)

    tree = _unpack(extract_appimage, image.relative_to(tmp_path), staging, sha256=_sha256(image))

    assert tree == staging / "squashfs-root"
    assert (tree / "AppRun").read_bytes() == b"x"


CAP_CASES = {
    "bytes": ("EXTRACT_MAX_BYTES", 65_536, WRITES_BYTES, "more than 65,536 bytes"),
    "entries": ("EXTRACT_MAX_ENTRIES", 20, WRITES_ENTRIES, "more than 20 entries"),
}


@pytest.mark.parametrize("case", CAP_CASES)
@pytest.mark.usefixtures("unchanged_outside")
def test_appimage_extract_stops_at_caps(
    tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """A stand-in that keeps writing, and starts a child that would outlive it, is ended by the monitor once the
    patched cap passes, and its whole group is gone."""
    cap, value, body, reason = CAP_CASES[case]
    monkeypatch.setattr(env_limits, cap, value)

    message = str(_refused(extract_appimage, _appimage(tmp_path, body), staging))

    assert reason in message
    assert _group_gone(staging)


@pytest.mark.usefixtures("unchanged_outside")
def test_appimage_extract_deadline(tmp_path: Path, staging: Path) -> None:
    message = str(
        _refused(extract_appimage, _appimage(tmp_path, "sleep 600 &\nsleep 600"), staging, seconds=1.0)
    )

    assert message == "the extraction did not finish before the download step's deadline"
    assert _group_gone(staging)


@pytest.mark.parametrize("target", ["/etc", "../../outside", "usr/../../.."])
@pytest.mark.usefixtures("unchanged_outside")
def test_a_link_out_of_an_extracted_appimage_tree_is_refused(
    tmp_path: Path, staging: Path, target: str
) -> None:
    image = _appimage(tmp_path, f"mkdir squashfs-root/usr\nln -s '{target}' squashfs-root/usr/escape")

    assert "usr/escape links out of the extracted tree" in str(_refused(extract_appimage, image, staging))


def test_an_appimage_that_fails_is_refused_with_its_status(tmp_path: Path, staging: Path) -> None:
    message = str(_refused(extract_appimage, _appimage(tmp_path, "exit 3"), staging))

    assert message == "FreeCAD_1.1.4-Linux-x86_64.AppImage --appimage-extract failed with status 3"


@pytest.mark.usefixtures("unchanged_outside")
def test_a_special_file_in_an_extracted_appimage_tree_is_refused(tmp_path: Path, staging: Path) -> None:
    image = _appimage(tmp_path, "mkdir squashfs-root/usr\nmkfifo squashfs-root/usr/pipe")

    message = str(_refused(extract_appimage, image, staging))

    assert message == "pipe in the extracted tree is not a file, a folder or a link"


def test_an_appimage_file_hard_linked_out_of_its_tree_is_refused(tmp_path: Path, staging: Path) -> None:
    """A file hard-linked to one outside the tree shares its bytes with it. A hard link inside the tree is kept."""
    (tmp_path / "in" / "outside.txt").write_bytes(b"theirs")
    inside = _appimage(tmp_path, "printf x > squashfs-root/a\nln squashfs-root/a squashfs-root/b")
    (staging / "inside").mkdir()
    tree = _unpack(extract_appimage, inside, staging / "inside")
    assert (tree / "b").read_bytes() == b"x"

    image = _appimage(tmp_path, "ln ../../in/outside.txt squashfs-root/hard")
    (staging / "outside").mkdir()

    message = str(_refused(extract_appimage, image, staging / "outside"))

    assert message == "a file in squashfs-root is hard-linked to a file outside the extracted tree"


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a folder of mode 000")
def test_an_appimage_tree_the_monitor_cannot_read_is_refused(tmp_path: Path, staging: Path) -> None:
    """A folder the scan can't open fails the extraction closed, and the monitor kills the writer, which is still
    running and still writing, with the child it started."""
    image = _appimage(
        tmp_path,
        # An entry exists before the folder is locked, so the tree the monitor can't read always has one in it.
        ": > squashfs-root/e0\nmkdir squashfs-root/locked\nchmod 000 squashfs-root/locked\n" + WRITES_ENTRIES,
    )
    try:
        message = str(_refused(extract_appimage, image, staging))
        written = len(list((staging / "squashfs-root").glob("e*")))
        time.sleep(0.5)  # a quiet period: a writer that wrongly lived on would add entries
        assert len(list((staging / "squashfs-root").glob("e*"))) == written
    finally:
        (staging / "squashfs-root" / "locked").chmod(0o755)

    assert message.startswith("the extracted tree can't be measured:")
    assert written > 0, "the writer was running when the monitor refused"
    assert _group_gone(staging)


class _StuckGroup:
    """A killed group's leader that is never reaped, as one stuck in the kernel after its kill would be, on a stepped
    clock. `gone_after` is when the group's last process ends, in seconds from the start; None, never."""

    pid = 424242

    def __init__(self, monkeypatch: pytest.MonkeyPatch, gone_after: float | None) -> None:
        self.clock = SteppedClock()
        self.began = self.clock.now
        self.gone_after = gone_after
        self.signals: list[int] = []
        self.waits: list[float | None] = []
        self.probes = 0

        def killpg(pid: int, number: int) -> None:
            assert pid == self.pid
            if number:
                self.signals.append(number)
                return
            self.probes += 1
            if self.gone_after is not None and self.clock.now - self.began >= self.gone_after:
                raise ProcessLookupError

        def runaway(_seconds: float) -> None:
            assert self.clock.now - self.began < 30, "the wait for the group's last process never ends"

        self.clock.on_wait = runaway
        monkeypatch.setattr(unpack, "os", SimpleNamespace(killpg=killpg))
        monkeypatch.setattr(unpack, "time", self.clock)
        monkeypatch.setattr(unpack, "REAP_WAIT_S", 0.2)

    def kill(self) -> None:
        pass

    def wait(self, timeout: float | None = None) -> int:
        self.waits.append(timeout)
        raise subprocess.TimeoutExpired("sleep", timeout or 0.0)

    def end(self) -> float:
        """Run ``_end_group``; the time it took on the stepped clock."""
        unpack._end_group(cast("subprocess.Popen[bytes]", self))  # noqa: SLF001
        return self.clock.now - self.began


def test_reaping_a_killed_group_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait for a killed leader is bounded by ``REAP_WAIT_S``, and so is the wait for the group's last process,
    so cleanup goes on after a stuck child."""
    group = _StuckGroup(monkeypatch, gone_after=None)

    took = group.end()

    assert group.signals == [signal.SIGKILL]
    assert group.waits == [0.2]  # the leader's wait is given its bound, never None
    assert group.probes > 1  # the group was looked at again and again
    assert 0.2 <= took < 0.2 + 0.1  # for the group's own budget of ``REAP_WAIT_S``, and no longer


def test_reaping_a_killed_group_returns_as_its_last_process_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    group = _StuckGroup(monkeypatch, gone_after=0.1)

    took = group.end()

    assert 0.1 <= took < 0.2  # not the whole budget: the group was gone


# The download step: ``benchhand_core.freecad.install`` against a local transport.

IMAGE = b"""#!/bin/sh
[ "$1" = "--appimage-extract" ] || exit 2
mkdir -p squashfs-root/usr/bin
echo '#!/bin/sh' > squashfs-root/usr/bin/freecadcmd
echo "echo 'FreeCAD 1.1.4, Libs: 1.1.4R39000'" >> squashfs-root/usr/bin/freecadcmd
chmod 755 squashfs-root/usr/bin/freecadcmd
"""
BROKEN_IMAGE = b"#!/bin/sh\nexit 3\n"
NO_COMMAND_IMAGE = b'#!/bin/sh\n[ "$1" = "--appimage-extract" ] || exit 2\nmkdir -p squashfs-root/usr/bin\n'
SPILLING_IMAGE = (
    b'#!/bin/sh\n[ "$1" = "--appimage-extract" ] || exit 2\nmkdir squashfs-root\ni=0\n'
    b"while :; do i=$((i+1)); : > squashfs-root/e$i; sleep 0.01; done\n"
)
LINUX_X86 = "linux-x86_64"
LINUX_URL = "https://example.com/1.1.4/linux-x86_64.appimage"
FREECADCMD = "squashfs-root/usr/bin/freecadcmd"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _entry(version: str, status: str, *downloads: tuple[str, str, str]) -> str:
    """The TOML of one list entry with a download ``(platform, kind, sha256)`` for each platform."""
    text = (
        f'[[versions]]\nversion = "{version}"\nstatus = "{status}"\nrelease_url = "https://example.com/{version}"\n'
        f'checksums_url = "https://example.com/{version}/"\n'
    )
    for name, kind, sha in downloads:
        text += (
            f'\n[[versions.platforms]]\nname = "{name}"\nkind = "{kind}"\n'
            f'url = "https://example.com/{version}/{name}.{kind}"\nsha256 = "{sha}"\n'
        )
    return text + "\n"


def _listing(*entries: str) -> VersionList:
    listed = read_versions("\n".join(entries).encode())
    assert listed.findings == ()
    return listed


def _listing_of(image: bytes, status: str = "supported") -> VersionList:
    return _listing(_entry("1.1.4", status, (LINUX_X86, "appimage", _sha(image))))


def _path_without_freecad() -> str:
    """``PATH`` less every folder that holds a ``freecadcmd``, so the lookup's PATH step finds only what a test
    installs. A host that has FreeCAD on its ``PATH`` (``~/.local/bin/freecadcmd``) must not change a result; the
    other folders stay, as the stand-in extractors and ``hdiutil`` need them."""
    folders = os.environ["PATH"].split(os.pathsep)
    return os.pathsep.join(
        folder for folder in folders if not any(os.path.lexists(Path(folder) / name) for name in PATH_NAMES)
    )


def _host(tmp_path: Path, *, system: str = "linux", machine: str = "x86_64", **environ: str) -> Host:
    return Host(
        system=system,
        machine=machine,
        home=tmp_path / "home",
        environ={"PATH": _path_without_freecad(), **environ},
        data_dir=tmp_path / "data",
    )


class _Blocks:
    def __init__(self, blocks: Iterator[bytes], pause: float) -> None:
        self.blocks = blocks
        self.pause = pause

    def read(self, size: int, /) -> bytes:
        time.sleep(self.pause)  # a deliberately slow transfer
        return next(self.blocks, b"")

    def close(self) -> None:
        pass


class Served:
    """A local transport: the blocks ``blocks()`` makes for each open, with ``pause`` seconds before each read, and
    ``on_open`` run at each open. It records the urls it was asked for."""

    def __init__(
        self,
        blocks: Callable[[], Iterator[bytes]] = lambda: iter([IMAGE]),
        *,
        pause: float = 0.0,
        on_open: Callable[[], None] | None = None,
    ) -> None:
        self.blocks = blocks
        self.pause = pause
        self.on_open = on_open
        self.opened: list[str] = []

    def __call__(self, url: str, timeout_s: float) -> contextlib.closing[_Blocks]:
        self.opened.append(url)
        if self.on_open is not None:
            self.on_open()
        return contextlib.closing(_Blocks(self.blocks(), self.pause))


def _served(data: bytes) -> Served:
    return Served(lambda: iter([data]))


def _names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


def _record_text(version: str, sha256: str = "ab" * 32) -> str:
    return json.dumps(
        {
            "version": version,
            "platform": LINUX_X86,
            "kind": "appimage",
            "url": f"https://example.com/{version}/linux-x86_64.appimage",
            "sha256": sha256,
            "freecadcmd": FREECADCMD,
            "installed_at": "2026-12-01T10:00:00Z",
        }
    )


def _existing_install(host: Host, version: str, sha256: str = "ab" * 32) -> Path:
    """An install of ``version`` that an earlier run published."""
    folder = host.managed_root / version
    command = folder / FREECADCMD
    command.parent.mkdir(parents=True)
    command.write_text(f"#!/bin/sh\necho 'FreeCAD {version}'\n", encoding="utf-8")
    command.chmod(0o755)
    (folder / "install.json").write_text(_record_text(version, sha256), encoding="utf-8")
    return folder


def _state(folder: Path) -> dict[str, tuple[str, int]]:
    """Every path under ``folder`` with its bytes or link target and its modification time."""
    found: dict[str, tuple[str, int]] = {}
    for path in sorted(folder.rglob("*")):
        content = os.readlink(path) if path.is_symlink() else "" if path.is_dir() else path.read_text()
        found[str(path.relative_to(folder))] = (content, path.lstat().st_mtime_ns)
    return found


def _failed(result: object, code: str) -> Failed:
    assert isinstance(result, Failed), result
    assert result.finding.code == code
    return result


def test_select_platform_version(tmp_path: Path) -> None:
    """FR-014: the newest ``supported`` version that has a download for this platform is the one fetched. A newer
    version with no download here, a ``candidate``, a ``deprecated`` and a ``removed`` one are not offered."""
    sha = _sha(IMAGE)
    listed = _listing(
        _entry("1.3.0", "supported", ("macos-arm64", "dmg", sha)),
        _entry("1.2.0", "candidate", (LINUX_X86, "appimage", sha)),
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", sha), ("linux-aarch64", "appimage", sha)),
        _entry("1.1.0", "supported", (LINUX_X86, "appimage", sha)),
        _entry("1.0.0", "deprecated", (LINUX_X86, "appimage", sha)),
        _entry("0.21.2", "removed", (LINUX_X86, "appimage", sha)),
    )
    on_x86 = _served(IMAGE)
    assert isinstance(
        install_offered(_host(tmp_path / "x86"), consent=True, versions=listed, transport=on_x86), Installed
    )
    assert on_x86.opened == [LINUX_URL]

    on_arm = _served(IMAGE)
    install_offered(
        _host(tmp_path / "arm", machine="aarch64"), consent=True, versions=listed, transport=on_arm
    )
    assert on_arm.opened == ["https://example.com/1.1.4/linux-aarch64.appimage"]

    on_mac = Served(lambda: iter([b"not a disk image"]))
    install_offered(
        _host(tmp_path / "mac", system="macos", machine="arm64"),
        consent=True,
        versions=listed,
        transport=on_mac,
    )
    assert on_mac.opened == ["https://example.com/1.3.0/macos-arm64.dmg"]

    nowhere = Served()
    refused = install_offered(
        _host(tmp_path / "risc", machine="riscv64"), consent=True, versions=listed, transport=nowhere
    )
    assert _failed(refused, "freecad.unsupported_version").finding.message == (
        "no supported FreeCAD has a download for this machine, so none was offered"
    )
    assert nowhere.opened == []


def test_install_location(tmp_path: Path) -> None:
    """FR-014, FR-044, research R4: ``<user data folder of benchhand>/freecad/<version>``, or under the folder that
    ``BENCHHAND_FREECAD_ROOT`` names. The record is the one the lookup reads, and it finds the install."""
    listed = _listing_of(IMAGE)
    host = _host(tmp_path)

    result = install_offered(host, consent=True, versions=listed, transport=_served(IMAGE))

    folder = tmp_path / "data" / "freecad" / "1.1.4"
    assert isinstance(result, Installed)
    assert result.folder == folder
    assert {**result.record.model_dump(mode="json"), "installed_at": ""} == {
        "version": "1.1.4",
        "platform": LINUX_X86,
        "kind": "appimage",
        "url": LINUX_URL,
        "sha256": _sha(IMAGE),
        "freecadcmd": FREECADCMD,
        "installed_at": "",
    }
    assert json.loads((folder / "install.json").read_text()) == result.record.model_dump(mode="json")
    assert _names(tmp_path / "data" / "freecad") == [".1.1.4.lock", "1.1.4"]
    found = lookup(host, versions=listed)
    assert isinstance(found, Selected)
    assert (found.executable, found.source.value, found.version) == (folder / FREECADCMD, "managed", "1.1.4")

    elsewhere = _host(tmp_path / "other", **{ROOT_VARIABLE: str(tmp_path / "shared")})
    moved = install_offered(elsewhere, consent=True, versions=listed, transport=_served(IMAGE))
    assert isinstance(moved, Installed)
    assert moved.folder == tmp_path / "shared" / "1.1.4"
    assert not (tmp_path / "other" / "data").exists()


def test_staging_lies_inside_the_managed_root(tmp_path: Path) -> None:
    """FR-065: the staging folder is a folder of the managed root, so the one rename stays on one filesystem; it
    is gone afterwards."""
    host = _host(tmp_path)
    seen: list[list[str]] = []
    served = Served(on_open=lambda: seen.append(_names(host.managed_root)))

    install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    assert len(seen) == 1
    assert len(seen[0]) == 2
    assert seen[0][0] == ".1.1.4.lock"
    assert seen[0][1].startswith(".staging-1.1.4-")
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]


def test_sha256_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-015, SC-004: a download that isn't the listed bytes is refused before anything is unpacked, and leaves no
    usable FreeCAD, whatever ``freecadcmd`` the machine running the test has on its ``PATH``."""
    decoy = tmp_path / "machine-bin"
    decoy.mkdir()
    (decoy / "freecadcmd").write_text("#!/bin/sh\necho FreeCAD 1.1.4\n", encoding="utf-8")
    (decoy / "freecadcmd").chmod(0o755)
    monkeypatch.setenv("PATH", f"{decoy}{os.pathsep}{os.environ['PATH']}")
    host = _host(tmp_path)
    ran: list[str] = []
    monkeypatch.setattr(install, "extract_appimage", lambda *args, **kwargs: ran.append("unpacked"))

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE + b"!"))

    refused = _failed(result, "freecad.download_digest_mismatch")
    assert refused.finding.message == (
        f"the download of FreeCAD 1.1.4 has sha256 {_sha(IMAGE + b'!')}, not the listed {_sha(IMAGE)}; "
        "nothing was unpacked"
    )
    assert ran == []
    assert _names(host.managed_root) == [".1.1.4.lock"]
    assert isinstance(lookup(host, versions=_listing_of(IMAGE)), Absent)


FAILURES = {
    "transport": (IMAGE, "freecad.download_failed"),
    "digest": (b"#!/bin/sh\nexit 0\n", "freecad.download_digest_mismatch"),
    "extraction": (BROKEN_IMAGE, "freecad.extract_refused"),
    "layout": (NO_COMMAND_IMAGE, "freecad.extract_refused"),
    "caps": (SPILLING_IMAGE, "freecad.extract_refused"),
}


@pytest.mark.parametrize("cause", FAILURES)
def test_failure_cleans_staging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cause: str) -> None:
    """FR-016: a failed step removes its staging and leaves the install of another version as it was. The causes
    are a transfer that breaks, a sha256 mismatch, an AppImage that fails, one without ``freecadcmd`` and one
    that writes past the fixed entry cap."""
    image, code = FAILURES[cause]
    host = _host(tmp_path)
    earlier = _existing_install(host, "1.1.3")
    before = _state(earlier)
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 20)

    def broken() -> Iterator[bytes]:
        yield image[:10]
        raise ConnectionResetError("connection reset by peer")

    served = Served(broken) if cause == "transport" else _served(image)
    listed = _listing(
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(IMAGE if cause == "digest" else image)))
    )
    if cause == "digest":
        served = _served(image)

    failed = _failed(install_offered(host, consent=True, versions=listed, transport=served), code)

    assert failed.finding.severity is Severity.error
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.3"]
    assert _state(earlier) == before


def test_transfer_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-017: the step's one deadline, ``DOWNLOAD_TIMEOUT_S``, ends a transfer that doesn't finish, and its staging is
    removed."""
    assert env_limits.DOWNLOAD_TIMEOUT_S == 1800
    monkeypatch.setattr(env_limits, "DOWNLOAD_TIMEOUT_S", 0.5)
    host = _host(tmp_path)
    slow = Served(lambda: iter(lambda: b"x" * 1024, b""), pause=0.1)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=slow)

    failed = _failed(result, "freecad.download_limit")
    assert "passed its 0.5-second limit" in failed.finding.message
    assert _names(host.managed_root) == [".1.1.4.lock"]


def test_a_second_installer_waits_for_the_version_lock_only_until_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    monkeypatch.setattr(env_limits, "DOWNLOAD_TIMEOUT_S", 0.3)
    host = _host(tmp_path)
    host.managed_root.mkdir(parents=True)
    served = Served()
    with (host.managed_root / ".1.1.4.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    _failed(result, "freecad.download_limit")
    assert served.opened == []
    assert _names(host.managed_root) == [".1.1.4.lock"]


def test_fetch_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-017: a download past ``DOWNLOAD_MAX_BYTES`` is stopped as the bytes arrive, whatever the server says, and a
    download of exactly the cap installs."""
    assert env_limits.DOWNLOAD_MAX_BYTES == 2_147_483_648
    host = _host(tmp_path)
    monkeypatch.setattr(env_limits, "DOWNLOAD_MAX_BYTES", 10_000)
    read: list[int] = []

    def endless() -> Iterator[bytes]:
        while True:
            read.append(1)
            yield b"x" * 1024

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=Served(endless))

    failed = _failed(result, "freecad.download_limit")
    assert "larger than 10,000 bytes" in failed.finding.message
    assert len(read) == 10
    assert _names(host.managed_root) == [".1.1.4.lock"]

    monkeypatch.setattr(env_limits, "DOWNLOAD_MAX_BYTES", len(IMAGE))
    assert isinstance(
        install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE)), Installed
    )


def test_publish_destination_link_refused(tmp_path: Path) -> None:
    """FR-065: a link at ``freecad/<version>`` is refused, before the transfer and again just before the rename, and
    what it points to is never written."""
    host = _host(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("mine")
    host.managed_root.mkdir(parents=True)
    destination = host.managed_root / "1.1.4"
    destination.symlink_to(elsewhere)
    served = Served()

    before = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    _failed(before, "freecad.install_conflict")
    assert served.opened == []
    assert destination.is_symlink()
    assert os.readlink(destination) == str(elsewhere)

    destination.unlink()
    during = Served(on_open=lambda: destination.symlink_to(elsewhere))
    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=during)

    refused = _failed(result, "freecad.install_conflict")
    assert "appeared while the install was staged" in refused.finding.message
    assert os.readlink(destination) == str(elsewhere)
    assert _names(elsewhere) == ["keep.txt"]
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]


def test_interrupted_publish_keeps_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-016, FR-018: a rename that fails leaves the install of another version as it was, publishes nothing and
    removes its staging."""
    host = _host(tmp_path)
    earlier = _existing_install(host, "1.1.3")
    before = _state(earlier)

    def refuse(*arguments: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(install, "rename_noreplace", refuse)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    failed = _failed(result, "freecad.download_failed")
    assert "No space left on device" in failed.finding.message
    assert _state(earlier) == before
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.3"]


def test_same_version_install_is_a_noop(tmp_path: Path) -> None:
    """FR-065: a version with a valid ``install.json`` of the same sha256 is ``already_installed``: nothing is
    fetched, and the install, its record and its times stay as they were."""
    host = _host(tmp_path)
    listed = _listing_of(IMAGE)
    first = install_offered(host, consent=True, versions=listed, transport=_served(IMAGE))
    assert isinstance(first, Installed)
    before = _state(first.folder)
    served = Served()

    again = install_offered(host, consent=True, versions=listed, transport=served)

    assert again == AlreadyInstalled(first.record, first.folder)
    assert served.opened == []
    assert _state(first.folder) == before
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]


@pytest.mark.parametrize("case", ["no-record", "bad-record", "other-sha256", "other-version", "a-file"])
def test_unrecorded_version_folder_refused(tmp_path: Path, case: str) -> None:
    """FR-065: a ``freecad/<version>`` that holds no valid record of this download is ``freecad.install_conflict``,
    names the folder, and stays as it is."""
    host = _host(tmp_path)
    folder = _existing_install(host, "1.1.4", sha256=_sha(b"another build"))
    record = folder / "install.json"
    if case == "no-record":
        record.unlink()
    elif case == "bad-record":
        record.write_text('{"version": "1.1.4"}')
    elif case == "other-version":
        record.write_text(_record_text("1.1.3", _sha(IMAGE)))
    elif case == "a-file":
        for path in sorted(folder.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        folder.rmdir()
        folder.write_text("not an install")
    before = _state(folder) if folder.is_dir() else folder.read_text()
    served = Served()

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    conflict = _failed(result, "freecad.install_conflict")
    assert str(folder) in conflict.finding.message
    assert conflict.finding.message.endswith(
        "so FreeCAD wasn't installed there and the folder was left as it is"
    )
    assert served.opened == []
    assert (_state(folder) if folder.is_dir() else folder.read_text()) == before


CHILD = """
import contextlib, fcntl, json, os, signal, sys, time
from pathlib import Path
from benchhand_core.freecad import install, unpack
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.versions import read_versions

args = json.loads(sys.argv[1])
host = Host(system="linux", machine="x86_64", home=Path(args["home"]), environ={"PATH": args["path"]},
            data_dir=Path(args["data"]))
listed = read_versions(Path(args["list"]).read_bytes())
image = Path(args["image"]).read_bytes()


class Source:
    sent = False

    def read(self, size, /):
        if self.sent:
            return b""
        Path(args["started"]).write_text("started")
        if args["gate"]:  # the transfer goes on once the test says so
            give_up = time.monotonic() + 60
            while not os.path.exists(args["gate"]) and time.monotonic() < give_up:
                time.sleep(0.01)
        else:
            time.sleep(args["pause"])
        self.sent = True
        return image

    def close(self):
        pass


flock = fcntl.flock


def noting_the_block(descriptor, operation):
    try:
        flock(descriptor, operation)
    except BlockingIOError:
        Path(args["blocked"]).write_text("blocked")  # another installer holds the version lock
        raise


fcntl.flock = noting_the_block


def transport(url, timeout_s):
    with open(args["opened"], "a") as log:
        log.write(url + "\\n")
    return contextlib.closing(Source())


if args["kill"] == "during":
    def monitor(process, staging, deadline):
        partial = Path(staging) / "squashfs-root" / "usr" / "bin" / "partial"
        while not partial.exists():
            time.sleep(0.05)
        Path(args["extractor"]).write_text(str(process.pid))  # its group, for the test's teardown
        os.kill(os.getpid(), signal.SIGKILL)

    unpack._monitor = monitor
elif args["kill"]:
    original = install._publish

    def publish(*arguments):
        if args["kill"] == "before":
            os.kill(os.getpid(), signal.SIGKILL)
        original(*arguments)
        os.kill(os.getpid(), signal.SIGKILL)

    install._publish = publish
print(type(install.install_offered(host, consent=True, versions=listed, transport=transport)).__name__)
"""


class Installer:
    """One process that runs the step with a local transport, its progress kept in files under ``tmp_path``."""

    def __init__(  # noqa: PLR0913 - one child's name, pause, kill point and image, each by keyword
        self,
        tmp_path: Path,
        name: str,
        *,
        pause: float = 0.0,
        gated: bool = False,
        kill: str = "",
        image_bytes: bytes = IMAGE,
    ) -> None:
        image = tmp_path / "image"
        image.write_bytes(image_bytes)
        listing = tmp_path / "list.toml"
        listing.write_text(_entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(image_bytes))))
        self.started = tmp_path / f"{name}.started"
        self.opened = tmp_path / f"{name}.opened"
        self.extractor = tmp_path / f"{name}.extractor"
        self.gate = tmp_path / f"{name}.gate"  # the transfer of a gated installer waits for this file
        self.blocked = tmp_path / f"{name}.blocked"  # written when the installer finds the version lock held
        arguments = {
            "home": str(tmp_path / "home"),
            "data": str(tmp_path / "data"),
            "list": str(listing),
            "image": str(image),
            "started": str(self.started),
            "opened": str(self.opened),
            "extractor": str(self.extractor),
            "gate": str(self.gate) if gated else "",
            "blocked": str(self.blocked),
            "path": _path_without_freecad(),
            "pause": pause,
            "kill": kill,
        }
        self.process = subprocess.Popen(
            [sys.executable, "-c", CHILD, json.dumps(arguments)],
            stdout=subprocess.PIPE,
            text=True,
        )

    def finish(self) -> tuple[int, str]:
        output, _ = self.process.communicate(timeout=120)
        return self.process.returncode, output.strip()

    def fetched(self) -> list[str]:
        return self.opened.read_text().split() if self.opened.exists() else []


def test_two_installers_one_version(tmp_path: Path) -> None:
    """FR-065: two processes install one version. The second waits for the first one's lock, finds its install and
    changes nothing: one transfer, one install, outcomes ``Installed`` and ``AlreadyInstalled``."""
    first = Installer(tmp_path, "first", gated=True)
    wait_until(first.started.exists, 60, what="the first installer to begin its transfer")
    second = Installer(tmp_path, "second")
    # the first transfer goes on only once the second has been refused the lock: the two really ran together
    wait_until(second.blocked.exists, 60, what="the second installer to find the version lock held")
    first.gate.touch()

    assert first.finish() == (0, "Installed")
    assert second.finish() == (0, "AlreadyInstalled")
    assert first.fetched() == [LINUX_URL]
    assert second.fetched() == []
    root = tmp_path / "data" / "freecad"
    assert _names(root) == [".1.1.4.lock", "1.1.4"]
    assert isinstance(lookup(_host(tmp_path), versions=_listing_of(IMAGE)), Selected)


@pytest.mark.parametrize("when", ["before", "after"])
def test_kill_before_and_after_publish(tmp_path: Path, when: str) -> None:
    """FR-065: a kill before the rename leaves the earlier state, and a kill after it leaves a usable install. A
    lookup follows each, and a rerun removes the abandoned staging."""
    host = _host(tmp_path)
    earlier = _existing_install(host, "1.1.3")
    before = _state(earlier)
    listed = _listing(
        _entry("1.1.3", "supported", (LINUX_X86, "appimage", _sha(IMAGE))),
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(IMAGE))),
    )

    killed = Installer(tmp_path, "killed", kill=when)
    assert killed.finish() == (-9, "")

    root = host.managed_root
    abandoned = [name for name in _names(root) if name.startswith(".staging-1.1.4-")]
    assert len(abandoned) == 1
    assert _state(earlier) == before
    found = lookup(host, versions=listed)
    assert isinstance(found, Selected)
    assert found.version == ("1.1.4" if when == "after" else "1.1.3")
    assert (root / "1.1.4").exists() is (when == "after")

    rerun = Installer(tmp_path, "rerun")

    assert rerun.finish() == (0, "Installed" if when == "before" else "AlreadyInstalled")
    assert rerun.fetched() == ([LINUX_URL] if when == "before" else [])
    assert _names(root) == [".1.1.4.lock", "1.1.3", "1.1.4"]
    assert _state(earlier) == before
    after = lookup(host, versions=listed)
    assert isinstance(after, Selected)
    assert after.version == "1.1.4"


PARTIAL_IMAGE = (
    b'#!/bin/sh\n[ "$1" = "--appimage-extract" ] || exit 2\nmkdir -p squashfs-root/usr/bin\n'
    b": > squashfs-root/usr/bin/partial\nsleep 20\n"
)
"""An AppImage that has written part of its tree and then stays running: the extraction is under way."""


def test_an_interrupt_during_the_extraction_removes_its_staging_and_leaves_the_install_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-016: an extraction cut short, here by a KeyboardInterrupt in the monitor's wait after the AppImage wrote
    part of its tree, ends the AppImage's group, removes the staging with the partial files in it and leaves the
    install of another version as it was."""
    host = _host(tmp_path)
    earlier = _existing_install(host, "1.1.3")
    before = _state(earlier)
    seen: dict[str, Any] = {}

    def interrupted(process: subprocess.Popen[bytes], staging: Path, deadline: float) -> None:
        partial = staging / "squashfs-root" / "usr" / "bin" / "partial"
        poll(partial.exists, 30)
        seen.update(pid=process.pid, partial=partial.exists(), staging=staging)
        raise KeyboardInterrupt

    monkeypatch.setattr(unpack, "_monitor", interrupted)

    with pytest.raises(KeyboardInterrupt):
        install_offered(
            host, consent=True, versions=_listing_of(PARTIAL_IMAGE), transport=_served(PARTIAL_IMAGE)
        )

    assert seen["partial"] is True, "the extraction had written part of its tree when it was interrupted"
    assert not seen["staging"].exists()
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.3"]
    assert _state(earlier) == before
    with pytest.raises(ProcessLookupError):
        os.killpg(seen["pid"], 0)


def _end_extractor(killed: Installer) -> None:
    """Kill the group of the AppImage a killed installer left running, in a session of its own, and wait a bounded
    time for it to go: the installer's own cleanup died with it."""
    if not killed.extractor.exists():
        return
    group = int(killed.extractor.read_text())
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)

    def gone() -> bool:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return True
        return False

    wait_until(gone, 10, what=f"the extractor's group {group} to end after its kill")


def test_a_kill_during_the_extraction_leaves_the_install_and_the_next_run_removes_the_partial_staging(
    tmp_path: Path,
) -> None:
    """FR-016, FR-065: an installer killed while the AppImage is extracting leaves its partial staging and touches
    no install. A lookup still finds the earlier install, and the next run removes the staging and installs."""
    host = _host(tmp_path)
    earlier = _existing_install(host, "1.1.3")
    before = _state(earlier)

    killed = Installer(tmp_path, "killed", kill="during", image_bytes=PARTIAL_IMAGE)
    try:
        assert killed.finish() == (-9, "")
        assert killed.extractor.is_file(), "the installer died while the AppImage was extracting"
    finally:
        _end_extractor(killed)

    root = host.managed_root
    abandoned = [name for name in _names(root) if name.startswith(".staging-1.1.4-")]
    assert len(abandoned) == 1
    assert (root / abandoned[0] / "install" / "squashfs-root" / "usr" / "bin" / "partial").is_file()
    assert _state(earlier) == before
    assert not (root / "1.1.4").exists()

    rerun = Installer(tmp_path, "rerun")

    assert rerun.finish() == (0, "Installed")
    assert _names(root) == [".1.1.4.lock", "1.1.3", "1.1.4"]
    assert _state(earlier) == before


def test_abandoned_staging_of_another_version_is_removed_only_when_its_lock_is_free(tmp_path: Path) -> None:
    import fcntl

    host = _host(tmp_path)
    root = host.managed_root
    root.mkdir(parents=True)
    free = root / f".staging-1.0.0-{'a' * 16}"
    busy = root / f".staging-1.0.1-{'b' * 16}"
    other = root / ".staging-notes"
    for folder in (free, busy, other):
        (folder / "inner").mkdir(parents=True)
    with (root / ".1.0.1.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert not free.exists()
    assert busy.exists()
    assert other.exists()


def test_a_call_without_consent_opens_no_connection(tmp_path: Path) -> None:
    """FR-013: with no consent the step fetches nothing and opens no connection, and writes nothing."""
    host = _host(tmp_path)
    listed = _listing_of(IMAGE)
    served = Served()
    entry = listed.find("1.1.4")
    assert entry is not None

    offered = install_offered(host, consent=False, versions=listed, transport=served)
    pinned = install_pinned(host, entry, consent=False, transport=served)

    for result in (offered, pinned):
        declined = _failed(result, "setup.freecad_declined")
        assert declined.finding.message == (
            "FreeCAD 1.1.4 wasn't downloaded: no consent was given, so nothing was fetched"
        )
    assert served.opened == []
    assert not (tmp_path / "data").exists()


def test_the_suite_installs_a_candidate_and_the_setup_offer_never_does(tmp_path: Path) -> None:
    """FR-054: the suite's install path takes a ``candidate`` entry with consent; the setup offer doesn't offer
    one. A ``deprecated`` or ``removed`` entry, and an entry with no download for this platform, are refused."""
    candidate = IMAGE.replace(b"1.1.4", b"1.2.0")  # its freecadcmd reports the version it is installed as
    sha = _sha(candidate)
    listed = _listing(
        _entry("1.2.0", "candidate", (LINUX_X86, "appimage", sha), ("linux-aarch64", "appimage", sha)),
        _entry("1.0.0", "deprecated", (LINUX_X86, "appimage", sha)),
        _entry("0.21.2", "removed", (LINUX_X86, "appimage", sha)),
        _entry("1.3.0", "candidate", ("macos-arm64", "dmg", sha)),
    )
    host = _host(tmp_path)
    assert listed.versions is not None
    by_version = {entry.version: entry for entry in listed.versions.versions}
    assert by_version["1.2.0"].status is FreecadVersionStatus.candidate
    served = Served(lambda: iter([candidate]))

    assert _failed(
        install_offered(host, consent=True, versions=listed, transport=served), "freecad.unsupported_version"
    )
    for version in ("1.0.0", "0.21.2"):
        _failed(
            install_pinned(host, by_version[version], consent=True, transport=served),
            "freecad.unsupported_version",
        )
    elsewhere = _failed(
        install_pinned(host, by_version["1.3.0"], consent=True, transport=served),
        "freecad.unsupported_version",
    )
    assert (
        elsewhere.finding.message == "FreeCAD 1.3.0 has no download for linux-x86_64, so it wasn't installed"
    )
    assert served.opened == []
    assert not host.managed_root.exists()

    result = install_pinned(host, by_version["1.2.0"], consent=True, transport=served)

    assert isinstance(result, Installed)
    assert result.record.version == "1.2.0"
    assert served.opened == ["https://example.com/1.2.0/linux-x86_64.appimage"]


def test_a_dmg_download_installs_through_the_stand_in_hdiutil(tmp_path: Path, hdiutil: Path) -> None:
    """FR-064: a macOS download is mounted and copied out by the dmg walk, and the record names the bundle's
    ``freecadcmd``."""
    command = b"#!/bin/sh\necho 'FreeCAD 1.1.4, Libs: 1.1.4R39000'\n"
    image = _image(tmp_path, {"Contents/Resources/bin/freecadcmd": command})
    (tmp_path / "in" / "tree" / "FreeCAD.app" / "Contents" / "Resources" / "bin" / "freecadcmd").chmod(0o755)
    data = image.read_bytes()
    listed = _listing(_entry("1.1.4", "supported", ("macos-arm64", "dmg", _sha(data))))
    host = _host(tmp_path, system="macos", machine="arm64")

    result = install_offered(host, consent=True, versions=listed, transport=_served(data))

    assert isinstance(result, Installed)
    assert (result.record.kind.value, result.record.freecadcmd) == (
        "dmg",
        "FreeCAD.app/Contents/Resources/bin/freecadcmd",
    )
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]
    assert _names(result.folder) == ["FreeCAD.app", "install.json"]
    found = lookup(host, versions=listed)
    assert isinstance(found, Selected)
    assert found.executable == result.folder / result.record.freecadcmd
    assert hdiutil.read_text().splitlines()[-1] == "detach .mount"


def test_the_default_transport_fetches_only_https() -> None:
    """The default transport refuses a url that isn't https before it opens any connection."""
    with (
        pytest.raises(OSError, match="the download of a.AppImage has a URL that isn't https"),
        install.fetch_https("http://127.0.0.1:9/a.AppImage", time.monotonic() + 1.0),
    ):
        pass


def test_the_default_transport_ends_at_the_deadline_while_the_resolver_stalls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-017: the DNS lookup is under the transfer's deadline too. A resolver that never answers ends the
    transport at the deadline with ``TimeoutError``, while the lookup still waits."""
    release = threading.Event()
    answered = threading.Event()

    def stalled(*arguments: object, **keywords: object) -> list[Any]:
        release.wait(30)  # bounds the wait of a transport that doesn't bound the lookup
        answered.set()
        raise OSError("the resolver gave up")

    monkeypatch.setattr("socket.getaddrinfo", stalled)
    for name in ("https_proxy", "HTTPS_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    try:
        with (
            pytest.raises(TimeoutError, match="passed its time limit"),
            install.fetch_https("https://freecad.invalid/a.AppImage", time.monotonic() + 0.3),
        ):
            pass
        assert not answered.is_set()
    finally:
        release.set()


# The review's round-one cases (#708): the pin, the lock links, a runnable record, durability, the transfer bounds,
# the no-replace rename and the cleanup of staging the extraction locked.


def test_the_suite_installs_the_download_its_own_entry_pins_when_two_releases_share_a_platform(
    tmp_path: Path,
) -> None:
    """FR-015, FR-054: the suite's path takes the entry alone and installs the download that entry lists for this
    platform, checked against that entry's sha256, so one release is never installed under another's version."""
    newer = IMAGE.replace(b"1.1.4", b"1.2.0")
    listed = _listing(
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(IMAGE))),
        _entry("1.2.0", "candidate", (LINUX_X86, "appimage", _sha(newer))),
    )
    host = _host(tmp_path)
    entry = listed.find("1.2.0")
    assert entry is not None
    served = Served(lambda: iter([newer]))

    result = install_pinned(host, entry, consent=True, transport=served)

    assert isinstance(result, Installed)
    assert served.opened == ["https://example.com/1.2.0/linux-x86_64.appimage"]
    assert (result.record.version, result.record.sha256) == ("1.2.0", _sha(newer))
    assert _names(host.managed_root) == [".1.2.0.lock", "1.2.0"]


def test_the_suite_refuses_the_other_releases_bytes_against_the_pinned_sha256(tmp_path: Path) -> None:
    """FR-015, FR-054: served the bytes of the 1.1.4 release that shares the platform, the suite's install of the
    1.2.0 entry checks them against 1.2.0's own sha256 and refuses them, so the other release is never installed as
    1.2.0."""
    newer = IMAGE + b"# 1.2.0\n"
    listed = _listing(
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(IMAGE))),
        _entry("1.2.0", "candidate", (LINUX_X86, "appimage", _sha(newer))),
    )
    host = _host(tmp_path)
    entry = listed.find("1.2.0")
    assert entry is not None
    served = _served(IMAGE)

    result = install_pinned(host, entry, consent=True, transport=served)

    refused = _failed(result, "freecad.download_digest_mismatch")
    assert refused.finding.message == (
        f"the download of FreeCAD 1.2.0 has sha256 {_sha(IMAGE)}, not the listed {_sha(newer)}; nothing was unpacked"
    )
    assert served.opened == ["https://example.com/1.2.0/linux-x86_64.appimage"]
    assert _names(host.managed_root) == [".1.2.0.lock"]


@pytest.mark.parametrize("case", ["dangling link", "pipe"])
def test_a_version_lock_that_is_not_a_regular_file_is_refused_and_nothing_is_made_through_it(
    tmp_path: Path, case: str
) -> None:
    """A ``.<version>.lock`` that is a link, even one to a missing file, or a pipe is ``freecad.install_conflict``:
    the lock is opened without following a link, so nothing is created where the link points, and the path stays."""
    host = _host(tmp_path)
    root = host.managed_root
    root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    lock = root / ".1.1.4.lock"
    if case == "pipe":
        os.mkfifo(lock)
    else:
        lock.symlink_to(outside / "made.lock")
    served = Served()

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    refused = _failed(result, "freecad.install_conflict")
    assert refused.finding.message.startswith(f"{lock} is a link or not a regular file")
    assert served.opened == []
    assert _names(outside) == []
    assert lock.is_symlink() if case == "dangling link" else stat.S_ISFIFO(lock.lstat().st_mode)
    assert _names(root) == [".1.1.4.lock"]


def test_an_abandoned_stage_whose_lock_is_a_dangling_link_is_left_and_nothing_is_made_through_it(
    tmp_path: Path,
) -> None:
    """The lock of an abandoned staging folder of another version is opened without following a link: a dangling
    link there makes no file where it points, and the folder stays, with a ``freecad.staging_left`` note."""
    host = _host(tmp_path)
    root = host.managed_root
    abandoned = root / f".staging-1.0.0-{'a' * 16}"
    (abandoned / "inner").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".1.0.0.lock").symlink_to(outside / "made.lock")

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert _names(outside) == []
    assert abandoned.is_dir()
    assert isinstance(result, Installed)
    assert [(note.code, note.severity) for note in result.notes] == [
        ("freecad.staging_left", Severity.warning)
    ]
    assert result.notes[0].message == (
        f"the staging folder {abandoned} was left: its version lock .1.0.0.lock is a link or not a regular file"
    )


NOT_EXECUTABLE_IMAGE = IMAGE.replace(b"chmod 755", b"chmod 644")


def test_a_freecadcmd_the_lookup_cannot_run_is_never_recorded(tmp_path: Path) -> None:
    """A correctly pinned download whose ``freecadcmd`` lost its execute bit is refused before the record is
    written, by the lookup's own test, so a retry downloads again rather than trusting a record the lookup skips."""
    host = _host(tmp_path)
    listed = _listing_of(NOT_EXECUTABLE_IMAGE)

    for _ in range(2):
        served = _served(NOT_EXECUTABLE_IMAGE)
        refused = _failed(
            install_offered(host, consent=True, versions=listed, transport=served), "freecad.extract_refused"
        )
        assert refused.finding.message == (
            "the download wasn't installed: the archive unpacked, but its freecadcmd is not an executable file; "
            "its layout is not one benchhand knows"
        )
        assert served.opened == [LINUX_URL]
        assert _names(host.managed_root) == [".1.1.4.lock"]


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="names each synced descriptor through /proc")
def test_every_file_and_folder_of_the_install_is_synced_before_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-065: each file and folder of the unpacked tree is synced while it is still in staging, so before the
    rename, and the managed root last, after it: after a system crash, a record never outlives its files."""
    host = _host(tmp_path)
    synced: list[Path] = []
    fsync = os.fsync

    def spy(descriptor: int) -> None:
        synced.append(Path(os.readlink(f"/proc/self/fd/{descriptor}")))
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", spy)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert isinstance(result, Installed)
    root = host.managed_root.resolve()
    assert synced[-1] == root
    (staging,) = {
        root / path.relative_to(root).parts[0]
        for path in synced
        if path.is_relative_to(root) and path != root
    }
    assert staging.name.startswith(".staging-1.1.4-")
    tree = result.folder
    payload = {
        staging / "install" / path.relative_to(tree)
        for path in [tree, *tree.rglob("*")]
        if not path.is_symlink() and path.name != "install.json"
    }
    assert staging / "install" / FREECADCMD in payload
    assert payload - set(synced) == set()


def test_a_sync_that_fails_after_the_rename_is_unconfirmed_not_a_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sync of the managed root that fails after the rename is neither ``Installed`` nor ``Failed``: the outcome
    is ``Unconfirmed``, whose ``freecad.install_unconfirmed`` error says the install is in place and why its
    durability is not confirmed."""
    host = _host(tmp_path)
    real = install.sync_folder

    def failing(folder: Path) -> None:
        if Path(folder) == host.managed_root:
            raise OSError(5, "Input/output error")
        real(folder)

    monkeypatch.setattr(install, "sync_folder", failing)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert type(result).__name__ == "Unconfirmed"
    assert isinstance(result, install.Unconfirmed)
    folder = host.managed_root / "1.1.4"
    assert (result.folder, result.finding.code, result.finding.severity) == (
        folder,
        "freecad.install_unconfirmed",
        Severity.error,
    )
    assert result.finding.message == (
        f"FreeCAD 1.1.4 was published at {folder}, but the managed folder couldn't be synced after it "
        "(Input/output error), so the install may not survive a system crash"
    )
    found = lookup(host, versions=_listing_of(IMAGE))
    assert isinstance(found, Selected)
    assert found.executable == folder / FREECADCMD


@pytest.fixture(scope="session")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1 and its key."""
    folder = tmp_path_factory.mktemp("certificate")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"]
        + ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    return cert, key


class HttpsServer:
    """A local HTTPS server on 127.0.0.1 whose ``routes`` answer each path; it records the paths asked for.
    ``release`` ends a route that holds its connection open."""

    def __init__(self, certificate: tuple[Path, Path]) -> None:
        self.routes: dict[str, Callable[[BaseHTTPRequestHandler], None]] = {}
        self.requests: list[str] = []
        self.release = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
                owner.requests.append(self.path)
                with contextlib.suppress(OSError):
                    owner.routes[self.path](self)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.socket = context.wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path: str) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}{path}"

    def serve(self, path: str, data: bytes) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

        self.routes[path] = route

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


@pytest.fixture
def https(certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[HttpsServer]:
    """The server, trusted by this process's default context and reached without a proxy."""
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    for name in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    server = HttpsServer(certificate)
    yield server
    server.close()


def _listing_at(url: str, data: bytes) -> VersionList:
    """A list whose one supported 1.1.4 has its linux-x86_64 download at ``url``, pinned to ``data``."""
    return _listing(
        _entry("1.1.4", "supported", (LINUX_X86, "appimage", _sha(data))).replace(
            "https://example.com/1.1.4/linux-x86_64.appimage", url
        )
    )


def test_the_default_transport_ends_a_trickling_download_at_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, https: HttpsServer
) -> None:
    """FR-017: a server that sends one byte every 50 ms, so that no single socket read ever times out, is ended at
    the step's deadline, not once a full block has arrived."""

    def trickle(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", "10000000")
        handler.end_headers()
        give_up = time.monotonic() + 10
        while time.monotonic() < give_up and not https.release.wait(0.05):  # a byte every 50 ms
            handler.wfile.write(b"x")
            handler.wfile.flush()

    https.routes["/FreeCAD.AppImage"] = trickle
    monkeypatch.setattr(env_limits, "DOWNLOAD_TIMEOUT_S", 1.5)
    host = _host(tmp_path)

    result = install_offered(host, consent=True, versions=_listing_at(https.url("/FreeCAD.AppImage"), IMAGE))

    _failed(result, "freecad.download_limit")
    assert _names(host.managed_root) == [".1.1.4.lock"]


def test_the_default_transport_reads_zero_bytes_of_a_redirects_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, https: HttpsServer
) -> None:
    """FR-017: a redirect is closed without draining it, which reads zero bytes of its body and so keeps within the
    bound on the bytes a download reads. One that announces a megabyte, sends ten bytes and holds its connection
    open is followed at once, so it can neither pass the byte cap uncounted nor stall the step."""

    def redirect(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(302)
        handler.send_header("Location", "/FreeCAD.AppImage")
        handler.send_header("Content-Length", "1000000")
        handler.end_headers()
        handler.wfile.write(b"r" * 10)
        handler.wfile.flush()
        https.release.wait(60)

    https.routes["/start"] = redirect
    https.serve("/FreeCAD.AppImage", IMAGE)
    monkeypatch.setattr(env_limits, "DOWNLOAD_TIMEOUT_S", 4.0)
    host = _host(tmp_path)

    result = install_offered(host, consent=True, versions=_listing_at(https.url("/start"), IMAGE))

    assert isinstance(result, Installed), result
    assert https.requests == ["/start", "/FreeCAD.AppImage"]


def test_the_default_transport_refuses_a_redirect_that_isnt_https(tmp_path: Path, https: HttpsServer) -> None:
    def redirect(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(302)
        handler.send_header("Location", f"http://127.0.0.1:{https.server.server_address[1]}/FreeCAD.AppImage")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    https.routes["/FreeCAD_1.1.4.AppImage"] = redirect
    host = _host(tmp_path)

    result = install_offered(
        host, consent=True, versions=_listing_at(https.url("/FreeCAD_1.1.4.AppImage"), IMAGE)
    )

    refused = _failed(result, "freecad.download_failed")
    assert refused.finding.message == (
        "FreeCAD 1.1.4 wasn't installed: the download of FreeCAD_1.1.4.AppImage was redirected to a URL that "
        "isn't https"
    )
    assert https.requests == ["/FreeCAD_1.1.4.AppImage"]


@pytest.mark.parametrize(
    "location",
    [
        "https://127.0.0.1:abc/FreeCAD.AppImage",
        "https://127.0.0.1:99999/FreeCAD.AppImage",
        "https://[::1/FreeCAD",
    ],
    ids=["port not a number", "port out of range", "host unclosed"],
)
def test_the_default_transport_refuses_a_malformed_redirect_with_a_message_free_of_its_url(
    tmp_path: Path, https: HttpsServer, location: str
) -> None:
    """A redirect to an ``https`` URL whose port or host the parser refuses is ``freecad.download_failed``, not an
    exception out of the step, and its message never quotes the URL."""

    def redirect(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(302)
        handler.send_header("Location", location)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    https.routes["/FreeCAD_1.1.4.AppImage"] = redirect
    host = _host(tmp_path)

    result = install_offered(
        host, consent=True, versions=_listing_at(https.url("/FreeCAD_1.1.4.AppImage"), IMAGE)
    )

    refused = _failed(result, "freecad.download_failed")
    assert refused.finding.message == (
        "FreeCAD 1.1.4 wasn't installed: the download of FreeCAD_1.1.4.AppImage was redirected to a malformed URL"
    )
    assert https.requests == ["/FreeCAD_1.1.4.AppImage"]
    assert _names(host.managed_root) == [".1.1.4.lock"]


def test_a_deadline_that_passes_during_the_last_sync_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-017: the deadline is checked before each sync of the tree and again before the record is written and the
    tree renamed, so a deadline that passes during the tree's last sync is ``freecad.download_limit``: nothing is
    published, and the staging is removed."""
    syncs: list[Path] = []
    passed: list[bool] = [False]
    last: list[int] = [0]

    def spied(sync: Callable[[Path], None]) -> Callable[[Path], None]:
        def spy(path: Path) -> None:
            sync(path)
            if ".staging-" in str(path):
                syncs.append(Path(path))
                passed[0] = passed[0] or len(syncs) == last[0]

        return spy

    monkeypatch.setattr(install, "sync_file", spied(install.sync_file))
    monkeypatch.setattr(install, "sync_folder", spied(install.sync_folder))
    counted = install_offered(
        _host(tmp_path / "counted"), consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE)
    )
    assert isinstance(counted, Installed)
    last[0], syncs[:] = len(syncs), []
    clock = SimpleNamespace(
        monotonic=lambda: time.monotonic() + (1e9 if passed[0] else 0.0), sleep=time.sleep
    )
    monkeypatch.setattr(install, "time", clock)
    host = _host(tmp_path / "run")

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    _failed(result, "freecad.download_limit")
    assert (len(syncs), passed[0]) == (last[0], True)
    assert _names(host.managed_root) == [".1.1.4.lock"]


def test_an_empty_folder_made_after_the_look_at_the_destination_is_never_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-065: the publication is a no-replace rename, so an empty ``<version>`` folder that appears after every
    look at the destination, here one that ``os.path.lexists`` is made to miss, refuses it with
    ``freecad.install_conflict`` and stays as it is."""
    host = _host(tmp_path)
    destination = host.managed_root / "1.1.4"
    lexists = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda path: Path(path) != destination and lexists(path))
    served = Served(on_open=destination.mkdir)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=served)

    refused = _failed(result, "freecad.install_conflict")
    assert "appeared while the install was staged" in refused.finding.message
    assert destination.is_dir()
    assert list(destination.iterdir()) == []
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]


LOCKING_IMAGE = (
    b'#!/bin/sh\n[ "$1" = "--appimage-extract" ] || exit 2\nmkdir -p squashfs-root/locked/inner\n'
    b": > squashfs-root/locked/inner/f\n: > squashfs-root/e0\nchmod 000 squashfs-root/locked\n"
    b"i=0\nwhile :; do i=$((i+1)); : > squashfs-root/e$i; sleep 0.01; done\n"
)
ROOT_READS_ALL = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a folder of mode 000"
)


@ROOT_READS_ALL
def test_staging_the_extraction_left_unreadable_is_removed(tmp_path: Path) -> None:
    """An AppImage that locks a folder of its tree fails the extraction closed, and the step itself makes the
    folder its owner's again and removes the staging: no test restores the permissions."""
    host = _host(tmp_path)

    result = install_offered(
        host, consent=True, versions=_listing_of(LOCKING_IMAGE), transport=_served(LOCKING_IMAGE)
    )

    refused = _failed(result, "freecad.extract_refused")
    assert "the extracted tree can't be measured" in refused.finding.message
    assert _names(host.managed_root) == [".1.1.4.lock"]
    assert refused.notes == ()


@ROOT_READS_ALL
def test_an_abandoned_staging_folder_left_unreadable_is_removed_by_the_next_run(tmp_path: Path) -> None:
    host = _host(tmp_path)
    locked = host.managed_root / f".staging-1.1.4-{'c' * 16}" / "install" / "squashfs-root" / "locked"
    (locked / "inner").mkdir(parents=True)
    (locked / "inner" / "f").write_text("x")
    locked.chmod(0)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert isinstance(result, Installed)
    assert result.notes == ()
    assert _names(host.managed_root) == [".1.1.4.lock", "1.1.4"]


@ROOT_READS_ALL
def test_a_staging_folder_swapped_for_a_link_while_it_is_repaired_is_left_and_the_links_target_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair of an abandoned staging folder opens each of its folders without following a link and changes a
    mode through no link: a locked folder of it that is renamed aside and replaced by a link to a folder outside, just
    before its mode is changed, leaves that folder's mode as it was. The staging folder is left, with a
    ``freecad.staging_left`` note."""
    host = _host(tmp_path)
    abandoned = host.managed_root / f".staging-1.1.4-{'c' * 16}"
    locked = abandoned / "install" / "locked"
    (locked / "inner").mkdir(parents=True)
    locked.chmod(0)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("x")
    outside.chmod(0o500)
    chmod = os.chmod

    def swap_then_chmod(path: Any, mode: int, *args: Any, **kwargs: Any) -> None:
        if Path(path).name == "locked" and not locked.is_symlink():
            locked.rename(
                locked.with_name("aside")
            )  # in its own folder: moving a locked folder elsewhere fails
            locked.symlink_to(outside)
        chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", swap_then_chmod)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    monkeypatch.undo()
    assert stat.S_IMODE(outside.stat().st_mode) == 0o500
    assert _names(outside) == ["kept"]
    assert locked.is_symlink()
    assert isinstance(result, Installed)
    assert [(note.code, note.message) for note in result.notes] == [
        (
            "freecad.staging_left",
            f"the staging folder {abandoned} was left: its folder locked turned into a link or a file while it was "
            "repaired",
        )
    ]
    for folder in (outside, locked.with_name("aside")):
        folder.chmod(0o700)


def test_staging_that_cannot_be_removed_is_reported_not_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A staging folder that still can't be removed once it is made writable is a ``freecad.staging_left`` note on
    the outcome, which stays what it was: here the install is in place."""
    host = _host(tmp_path)

    def refuse(path: object, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(install.shutil, "rmtree", refuse)

    result = install_offered(host, consent=True, versions=_listing_of(IMAGE), transport=_served(IMAGE))

    assert isinstance(result, Installed)
    (staging,) = [name for name in _names(host.managed_root) if name.startswith(".staging-1.1.4-")]
    assert [(note.code, note.message) for note in result.notes] == [
        (
            "freecad.staging_left",
            f"the staging folder {host.managed_root / staging} was left: it couldn't be removed (Permission denied)",
        )
    ]


def _imports_the_step(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import) and any(
            alias.name.endswith("freecad.install") for alias in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.endswith("freecad.install") or (
                module.endswith("freecad") and any(alias.name == "install" for alias in node.names)
            ):
                return True
    return False


def test_a_module_that_imports_the_download_step_is_found() -> None:
    assert _imports_the_step("import benchhand_core.freecad.install")
    assert _imports_the_step("from benchhand_core.freecad.install import install_offered")
    assert _imports_the_step("from benchhand_core.freecad import install")
    assert _imports_the_step("from benchhand_core.freecad import install as step")
    assert not _imports_the_step("from benchhand_core.freecad import lookup, unpack")
    assert not _imports_the_step("from benchhand_core.freecad.lookup import lookup")


def test_no_tool_or_mcp_module_imports_the_download_step() -> None:
    """FR-019: only spec 009's ``setup`` runs the step. No module under ``benchhand_core.tools`` and none of the
    middleware that dispatches MCP calls imports it."""
    package = Path(benchhand_core.__file__).parent
    scanned = [*(package / "tools").rglob("*.py"), *(package / "middleware").rglob("*.py")]
    assert len(scanned) > 10
    assert [str(path.relative_to(package)) for path in scanned if _imports_the_step(path.read_text())] == []

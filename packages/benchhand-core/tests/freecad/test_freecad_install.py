# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Unpacking a managed FreeCAD download inside its staging folder (spec 015, FR-015 to FR-017 and FR-021; SC-004;
spec 009 FR-068; ADR-0026): the tar and zip rules of the addon archive, the dmg's counting copy out of a read-only
mount with a detach on every path, and the AppImage's own extraction under a monitor. Each call passes the
archive's sha256 and an absolute deadline. A stand-in ``hdiutil`` on ``PATH`` and a stand-in AppImage take the
place of the real tools, so these run on Linux. Every refusal leaves nothing outside the staging folder."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import stat
import subprocess
import sys
import tarfile
import threading
import time
import warnings
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.env import limits as env_limits
from benchhand_core.freecad import unpack
from benchhand_core.freecad.unpack import (
    ExtractRefused,
    extract_appimage,
    extract_dmg,
    extract_tar,
    extract_zip,
)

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

    monkeypatch.setattr(os, "scandir", listing_of)
    _clock(monkeypatch, lambda: bool(listed))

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

    started = time.monotonic()
    if path == "good":
        _unpack(extract_dmg, image, staging)
    elif path == "refused":
        assert "more than 2 entries" in str(_refused(extract_dmg, image, staging))
    else:
        message = str(_refused(extract_dmg, image, staging, seconds=1.0))
        assert message == "hdiutil attach of FreeCAD_1.1.4-macOS-arm64.dmg timed out"

    assert time.monotonic() - started < 15
    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]
    assert list((staging / ".mount").iterdir() if (staging / ".mount").exists() else []) == []


def test_a_forced_detach_follows_a_detach_that_times_out(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = _image(tmp_path, {"Contents/Info.plist": b"<plist/>"})
    monkeypatch.setattr(unpack, "HDIUTIL_TIMEOUT_S", 3.0)
    monkeypatch.setenv("HDIUTIL_DETACH_HANGS", "1")

    started = time.monotonic()
    bundle = _unpack(extract_dmg, image, staging)

    assert time.monotonic() - started < 30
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
    started = time.monotonic()
    message = str(
        _refused(extract_appimage, _appimage(tmp_path, "sleep 600 &\nsleep 600"), staging, seconds=1.0)
    )

    assert message == "the extraction did not finish before the download step's deadline"
    assert time.monotonic() - started < 15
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
        time.sleep(0.5)
        assert len(list((staging / "squashfs-root").glob("e*"))) == written
    finally:
        (staging / "squashfs-root" / "locked").chmod(0o755)

    assert message.startswith("the extracted tree can't be measured:")
    assert written > 0, "the writer was running when the monitor refused"
    assert _group_gone(staging)


class _Unreaped(subprocess.Popen[bytes]):
    """A process whose leader never reaps, as one stuck in the kernel after its kill would."""

    def wait(self, timeout: float | None = None) -> int:
        if timeout is None:
            raise AssertionError("an unbounded wait for a killed process")
        raise subprocess.TimeoutExpired(self.args, timeout)


def test_reaping_a_killed_group_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait for a killed leader is bounded by ``REAP_WAIT_S``, so cleanup goes on after a stuck child."""
    monkeypatch.setattr(unpack, "REAP_WAIT_S", 0.2)
    process = _Unreaped(["sleep", "600"], start_new_session=True)
    try:
        started = time.monotonic()
        unpack._end_group(process)  # noqa: SLF001
        assert time.monotonic() - started < 5
    finally:
        subprocess.Popen.wait(process)

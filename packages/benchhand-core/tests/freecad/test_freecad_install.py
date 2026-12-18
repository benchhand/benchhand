# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Unpacking a managed FreeCAD download inside its staging folder (spec 015, FR-015 to FR-017 and FR-021; SC-004;
spec 009 FR-068; ADR-0026): the tar and zip rules of the addon archive, the dmg's counting copy out of a read-only
mount with a detach on every path, and the AppImage's own extraction under a monitor. A stand-in ``hdiutil`` on
``PATH`` and a stand-in AppImage take the place of the real tools, so these run on Linux. Every refusal leaves
nothing outside the staging folder."""

from __future__ import annotations

import io
import os
import sys
import tarfile
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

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
    info.linkname = link
    info.mode = 0o644
    return info


def _zip(path: Path, *members: tuple[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in members:
            bundle.writestr(zipfile.ZipInfo(name), data)
    return path


def _bytes_in(root: Path) -> int:
    return sum(path.lstat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())


def _refused(call: Callable[[Path, Path], object], *args: Path) -> ExtractRefused:
    with pytest.raises(ExtractRefused) as refused:
        call(*args)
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


@pytest.mark.parametrize(
    "member",
    [
        _member("pipe", tarfile.FIFOTYPE),
        _member("tty", tarfile.CHRTYPE),
        _member("disk", tarfile.BLKTYPE),
        _member("up", tarfile.SYMTYPE, "../../outside"),
        _member("abs", tarfile.SYMTYPE, "/etc/passwd"),
        _member("hard", tarfile.LNKTYPE, "../outside"),
        _member("a/../../outside"),
    ],
    ids=["fifo", "char-device", "block-device", "link-up", "link-absolute", "hardlink-out", "dotdot-path"],
)
@pytest.mark.usefixtures("unchanged_outside")
def test_extract_filter_refused_for_a_tar(tmp_path: Path, staging: Path, member: tarfile.TarInfo) -> None:
    tar = _tar(tmp_path / "in" / "addon.tar.gz", (_member("Addon/init.py"), b"x = 1\n"), (member, b""))

    message = str(_refused(extract_tar, tar, staging))

    assert "data filter refuses" in message
    assert not (tmp_path / "outside").exists()


@pytest.mark.parametrize(
    "name", ["../outside", "a/../../outside", "/outside", "C:/outside", "a\\..\\..\\outside"]
)
@pytest.mark.usefixtures("unchanged_outside")
def test_extract_filter_refused_for_a_zip(tmp_path: Path, staging: Path, name: str) -> None:
    flat = _zip(tmp_path / "in" / "addon.zip", ("Addon/init.py", b"x = 1\n"), (name, b"out"))

    assert f"{name!r} escapes the staging folder" in str(_refused(extract_zip, flat, staging))
    assert _files(staging) == []


def test_a_tar_and_a_zip_within_the_rules_extract(tmp_path: Path, staging: Path) -> None:
    tar = _tar(
        tmp_path / "in" / "addon.tar.gz",
        (_member("Addon", tarfile.DIRTYPE), b""),
        (_member("Addon/init.py"), b"x = 1\n"),
        (_member("Addon/link.py", tarfile.SYMTYPE, "init.py"), b""),
    )
    extract_tar(tar, staging / "t")
    assert _files(staging / "t") == ["Addon", "Addon/init.py", "Addon/link.py"]
    assert (staging / "t" / "Addon" / "link.py").read_bytes() == b"x = 1\n"

    extract_zip(_zip(tmp_path / "in" / "addon.zip", ("Addon/", b""), ("Addon/init.py", b"x = 1\n")), staging)
    assert (staging / "Addon" / "init.py").read_bytes() == b"x = 1\n"


@pytest.mark.usefixtures("unchanged_outside")
def test_extract_fixed_caps(tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixed caps of ``benchhand_core.env.limits``, patched small: the tar and the zip stop before the member
    that would pass a cap is written."""
    assert (env_limits.EXTRACT_MAX_BYTES, env_limits.EXTRACT_MAX_ENTRIES) == (8_589_934_592, 200_000)
    files = [(f"f{number}", b"x" * 4096) for number in range(4)]
    tar = _tar(tmp_path / "in" / "big.tar.gz", *((_member(name), data) for name, data in files))
    flat = _zip(tmp_path / "in" / "big.zip", *files)

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 10_000)
    assert "more than 10,000 bytes" in str(_refused(extract_tar, tar, staging / "tar-bytes"))
    assert _bytes_in(staging / "tar-bytes") == 8192
    assert "more than 10,000 bytes" in str(_refused(extract_zip, flat, staging / "zip-bytes"))
    assert _bytes_in(staging / "zip-bytes") == 8192

    monkeypatch.setattr(env_limits, "EXTRACT_MAX_BYTES", 8_589_934_592)
    monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 3)
    assert "more than 3 entries" in str(_refused(extract_tar, tar, staging / "tar-entries"))
    assert _files(staging / "tar-entries") == ["f0", "f1", "f2"]
    assert "more than 3 entries" in str(_refused(extract_zip, flat, staging / "zip-entries"))
    assert _files(staging / "zip-entries") == ["f0", "f1", "f2"]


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

    bundle = extract_dmg(image, staging)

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
    the block or the entry that would pass each, so the staging folder never holds more than the cap."""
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
    assert len(_files(entries / "FreeCAD.app")) == 10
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


@pytest.mark.parametrize("path", ["good", "refused", "timed-out"])
def test_dmg_detach_on_every_path(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    image = _image(
        tmp_path, {"Contents/Info.plist": b"<plist/>", "Contents/MacOS/FreeCADCmd": b"#!/bin/sh\n"}
    )
    if path == "refused":
        monkeypatch.setattr(env_limits, "EXTRACT_MAX_ENTRIES", 2)
    if path == "timed-out":
        monkeypatch.setattr(unpack, "EXTRACT_TIMEOUT_S", 0.0)

    if path == "good":
        extract_dmg(image, staging)
    else:
        message = str(_refused(extract_dmg, image, staging))
        assert ("more than 2 entries" if path == "refused" else "did not finish within 0 s") in message

    assert hdiutil.read_text().splitlines() == [ATTACH, "detach .mount"]
    assert list((staging / ".mount").iterdir() if (staging / ".mount").exists() else []) == []


def test_a_forced_detach_follows_a_detach_that_times_out(
    tmp_path: Path, staging: Path, hdiutil: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = _image(tmp_path, {"Contents/Info.plist": b"<plist/>"})
    monkeypatch.setattr(unpack, "HDIUTIL_TIMEOUT_S", 3.0)
    monkeypatch.setenv("HDIUTIL_DETACH_HANGS", "1")

    started = time.monotonic()
    bundle = extract_dmg(image, staging)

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

    tree = extract_appimage(image, staging)

    assert tree == staging / "squashfs-root"
    assert _files(tree) == ["AppRun", "usr", "usr/bin", "usr/bin/freecadcmd"]
    assert os.readlink(tree / "AppRun") == "usr/bin/freecadcmd"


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
    monkeypatch.setattr(unpack, "EXTRACT_TIMEOUT_S", 60.0)

    message = str(_refused(extract_appimage, _appimage(tmp_path, body), staging))

    assert reason in message
    assert _group_gone(staging)


@pytest.mark.usefixtures("unchanged_outside")
def test_appimage_extract_deadline(tmp_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unpack, "EXTRACT_TIMEOUT_S", 1.0)

    started = time.monotonic()
    message = str(_refused(extract_appimage, _appimage(tmp_path, "sleep 600 &\nsleep 600"), staging))

    assert "did not finish within 1 s" in message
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

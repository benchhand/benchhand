# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Install veraPDF and its Java runtime from ``verapdf-pins.toml`` into an empty folder, for the release gate's run of
the golden part sheets (``task verapdf``; bead bhn-hdcaj.31).

Each download is held to the sha256 the pin file names before anything is unpacked or run, and the installed
veraPDF must report the pinned version. The folder is the caller's: ``task verapdf`` makes it with ``mktemp -d`` and
deletes it, with the runtime inside, when the run ends. Nothing is installed anywhere else.

Usage: ``python tools/ci/install_verapdf.py <empty folder>``. Exit 0 prints the path of the ``verapdf`` launcher and
nothing else; any other exit prints why on standard error.
"""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from xml.sax.saxutils import escape

PINS = Path(__file__).with_name("verapdf-pins.toml")
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
CHUNK = 1024 * 1024
NETWORK_TIMEOUT_SECONDS = 60
INSTALL_TIMEOUT_SECONDS = 300
JRE_DIR = "jre"
VERAPDF_DIR = "verapdf"

Opener = Callable[[str], IO[bytes]]


class InstallError(Exception):
    """A pin that can't be read, a download that doesn't match its digest, or an install that didn't finish."""


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str


@dataclass(frozen=True)
class Pins:
    version: str
    installer: Download
    jre: Download


@dataclass(frozen=True)
class Layout:
    """Where the install puts things under its folder."""

    home: Path

    @property
    def java_home(self) -> Path:
        return self.home / JRE_DIR

    @property
    def launcher(self) -> Path:
        return self.home / VERAPDF_DIR / "verapdf"

    def environment(self) -> dict[str, str]:
        """The environment of a veraPDF run: the caller's, with this folder's runtime as the only Java."""
        return {**os.environ, "JAVA_HOME": str(self.java_home)}


def platform_key() -> str:
    """``linux-x86_64`` or ``linux-aarch64``, the keys of the JRE pins."""
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(
        platform.machine().lower(), platform.machine().lower()
    )
    return f"{platform.system().lower()}-{machine}"


def _download(table: Any, where: str) -> Download:
    if (
        not isinstance(table, dict)
        or not isinstance(table.get("url"), str)
        or not isinstance(table.get("sha256"), str)
    ):
        raise InstallError(f"{PINS.name}: {where} has no url and sha256")
    if not table["url"].startswith("https://"):
        raise InstallError(f"{PINS.name}: {where} is not an https URL")
    return Download(table["url"], table["sha256"])


def read_pins(text: str, key: str) -> Pins:
    """The pins for platform ``key`` in the text of the pin file; a platform with no JRE pin is refused."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InstallError(f"{PINS.name}: not valid TOML: {exc}") from exc
    version = data.get("verapdf", {}).get("version")
    if not isinstance(version, str) or not version:
        raise InstallError(f"{PINS.name}: [verapdf] has no version")
    jre = data.get("jre", {}).get(key)
    if jre is None:
        raise InstallError(f"{PINS.name}: no JRE is pinned for {key}")
    return Pins(
        version,
        _download(data["verapdf"].get("installer"), "[verapdf.installer]"),
        _download(jre, f"[jre.{key}]"),
    )


def fetch(download: Download, destination: Path, opener: Opener | None = None) -> None:
    """Download to ``destination`` within the size bound, and keep the file only if its sha256 is the pinned one."""
    open_url = opener or _open
    digest = hashlib.sha256()
    size = 0
    try:
        with open_url(download.url) as response, destination.open("wb") as out:
            while chunk := response.read(CHUNK):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise InstallError(f"{download.url} is over {MAX_DOWNLOAD_BYTES} bytes")
                digest.update(chunk)
                out.write(chunk)
    except OSError as exc:
        destination.unlink(missing_ok=True)
        raise InstallError(f"{download.url} could not be downloaded: {exc}") from exc
    except InstallError:
        destination.unlink(missing_ok=True)
        raise
    if digest.hexdigest() != download.sha256:
        destination.unlink(missing_ok=True)
        raise InstallError(
            f"{download.url} hashes to {digest.hexdigest()}, but the pin file says {download.sha256}"
        )


def _open(url: str) -> IO[bytes]:
    return urllib.request.urlopen(url, timeout=NETWORK_TIMEOUT_SECONDS)  # noqa: S310 - https only, see _download


def _unpack_jre(archive: Path, layout: Layout) -> None:
    scratch = layout.home / "jre-unpack"
    with tarfile.open(archive) as tar:
        tar.extractall(scratch, filter="data")
    tops = list(scratch.iterdir())
    if len(tops) != 1 or not (tops[0] / "bin" / "java").is_file():
        raise InstallError(f"{archive.name} doesn't unpack to one runtime folder with bin/java")
    tops[0].rename(layout.java_home)
    scratch.rmdir()


def _auto_install(target: Path) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<AutomatedInstallation langpack="eng">\n'
        '<com.izforge.izpack.panels.target.TargetPanel id="install_dir">'
        f"<installpath>{escape(str(target))}</installpath></com.izforge.izpack.panels.target.TargetPanel>\n"
        '<com.izforge.izpack.panels.install.InstallPanel id="install"/>\n'
        "</AutomatedInstallation>\n"
    )


def _run_installer(archive: Path, pins: Pins, layout: Layout) -> None:
    unpacked = layout.home / "installer"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(unpacked)
    jars = list(unpacked.glob("*/verapdf-izpack-installer-*.jar"))
    if len(jars) != 1:
        raise InstallError(f"{archive.name} holds {len(jars)} installer jars, not one")
    answers = layout.home / "auto-install.xml"
    answers.write_text(_auto_install(layout.home / VERAPDF_DIR), encoding="utf-8")
    done = subprocess.run(
        [str(layout.java_home / "bin" / "java"), "-jar", str(jars[0]), str(answers)],
        cwd=layout.home,
        capture_output=True,
        text=True,
        timeout=INSTALL_TIMEOUT_SECONDS,
        check=False,
    )
    if done.returncode != 0 or not layout.launcher.is_file():
        raise InstallError(f"veraPDF's installer failed (exit {done.returncode}): {done.stderr[-500:]}")


def _check_version(pins: Pins, layout: Layout) -> None:
    done = subprocess.run(
        [str(layout.launcher), "--version"],
        env=layout.environment(),
        capture_output=True,
        text=True,
        timeout=INSTALL_TIMEOUT_SECONDS,
        check=False,
    )
    first = done.stdout.splitlines()[0] if done.stdout else ""
    if done.returncode != 0 or first != f"veraPDF {pins.version}":
        raise InstallError(
            f"the installed veraPDF says {first!r} (exit {done.returncode}), not 'veraPDF {pins.version}'"
        )


def install(home: Path, pins: Pins, opener: Opener | None = None) -> Layout:
    """Install the pinned runtime and veraPDF into the empty folder ``home``."""
    if not home.is_dir() or any(home.iterdir()):
        raise InstallError(f"{home} is not an empty folder")
    layout = Layout(home)
    downloads = home / "downloads"
    downloads.mkdir()
    jre_archive, installer_archive = downloads / "jre.tar.gz", downloads / "installer.zip"
    fetch(pins.jre, jre_archive, opener)
    fetch(pins.installer, installer_archive, opener)
    _unpack_jre(jre_archive, layout)
    _run_installer(installer_archive, pins, layout)
    _check_version(pins, layout)
    return layout


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: install_verapdf.py <empty folder>", file=sys.stderr)
        return 2
    try:
        layout = install(Path(argv[1]), read_pins(PINS.read_text(encoding="utf-8"), platform_key()))
    except (InstallError, OSError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"install_verapdf: {exc}", file=sys.stderr)
        return 1
    print(layout.launcher)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD locator for spec 010's seam (spec 015, FR-010, FR-052, FR-057; plan X1) on fixture machines with
stand-in ``freecadcmd`` scripts: each outcome of the lookup gives the interpreter with its status, place and
version, or ``FreeCADNotFound`` with the lookup's reason and fix."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.locator import FreeCADLocator
from benchhand_core.freecad.lookup import Absent, Refused, lookup
from benchhand_core.freecad.versions import VersionList, read_versions
from benchhand_core.providers.environments.freecad import (
    FreeCADInterpreter,
    FreeCADNotFound,
    FreeCADPython,
)

LIST = """
[[versions]]
version = "1.1.4"
status = "supported"
release_url = "https://example.com/1.1.4"
checksums_url = "https://example.com/1.1.4/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.1.4/a.AppImage"
sha256 = "{sha}"

[[versions]]
version = "1.0.0"
status = "deprecated"
release_url = "https://example.com/1.0.0"
checksums_url = "https://example.com/1.0.0/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.0.0/a.AppImage"
sha256 = "{sha}"

[[versions]]
version = "0.21.2"
status = "removed"
release_url = "https://example.com/0.21.2"
checksums_url = "https://example.com/0.21.2/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/0.21.2/a.AppImage"
sha256 = "{sha}"
""".replace("{sha}", "ab" * 32)

SUPPORTED = (
    "use a supported FreeCAD (supported: 1.1.4): run `benchhand setup` to download the managed FreeCAD, "
    "or set FREECADCMD to one"
)


@pytest.fixture(scope="module")
def listed() -> VersionList:
    result = read_versions(LIST.encode("utf-8"))
    assert result.findings == ()
    return result


def machine(tmp_path: Path) -> Host:
    """A fixture machine: its own home and data folder, and a PATH of one empty folder."""
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    return Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / ".local" / "share" / "benchhand",
    )


def stand_in(path: Path, version: str) -> Path:
    """A ``freecadcmd`` that prints its version line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho 'FreeCAD {version}, Libs: {version}R39000'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def managed(host: Host, version: str) -> Path:
    """A managed install of ``version`` with its record, and its executable."""
    folder = host.managed_root / version
    command = stand_in(folder / "squashfs-root" / "usr" / "bin" / "freecadcmd", version)
    record = {
        "version": version,
        "platform": "linux-x86_64",
        "kind": "appimage",
        "url": f"https://example.com/{version}/a.AppImage",
        "sha256": "ab" * 32,
        "freecadcmd": "squashfs-root/usr/bin/freecadcmd",
        "installed_at": "2026-12-01T10:00:00Z",
    }
    (folder / "install.json").write_text(json.dumps(record), encoding="utf-8")
    return command


def test_a_supported_freecad_gives_its_executable_with_status_place_and_version(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    command = managed(host, "1.1.4")
    locator: FreeCADPython = FreeCADLocator(host, versions=listed)

    assert locator.find() == FreeCADInterpreter(command, status="supported", place="managed", version="1.1.4")


def test_a_deprecated_freecad_gives_status_deprecated(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "1.0.0")

    assert FreeCADLocator(host, versions=listed).find() == FreeCADInterpreter(
        command, status="deprecated", place="path", version="1.0.0"
    )


def test_an_unlisted_freecad_under_allow_unsupported_gives_status_unlisted(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "0.19.4")

    found = FreeCADLocator(host, versions=listed, allow_unsupported=True).find()

    assert found == FreeCADInterpreter(command, status="unlisted", place="path", version="0.19.4")
    assert FreeCADLocator(host, versions=listed).find() == FreeCADNotFound(
        reason=f"FreeCAD 0.19.4 at {command} is not on the supported list.", fix=SUPPORTED
    )


def test_a_refused_freecad_gives_the_lookups_reason_and_fix(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "0.21.2")

    found = FreeCADLocator(host, versions=listed, allow_unsupported=True).find()

    refused = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(refused, Refused)
    assert found == FreeCADNotFound(reason=refused.findings[0].message, fix=refused.fix)
    assert found == FreeCADNotFound(
        reason=f"FreeCAD 0.21.2 at {command} was removed from the supported list.", fix=SUPPORTED
    )


def test_an_absent_freecad_gives_the_lookups_reason_and_fix(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)

    found = FreeCADLocator(host, versions=listed).find()

    absent = lookup(host, versions=listed)
    assert isinstance(absent, Absent)
    assert found == FreeCADNotFound(reason=absent.findings[0].message, fix=absent.fix)
    assert found == FreeCADNotFound(
        reason=(
            "No FreeCAD was found: FREECADCMD is not set, and neither benchhand's managed install, PATH nor "
            "the usual install places have one."
        ),
        fix="run `benchhand setup` to install FreeCAD, or set FREECADCMD to a supported FreeCAD",
    )


def test_the_current_machine_is_looked_up_at_each_call(
    tmp_path: Path, listed: VersionList, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = machine(tmp_path)
    monkeypatch.setattr(Host, "current", classmethod(lambda cls: host))
    locator = FreeCADLocator(versions=listed)
    assert isinstance(locator.find(), FreeCADNotFound)

    command = managed(host, "1.1.4")

    assert locator.find() == FreeCADInterpreter(command, status="supported", place="managed", version="1.1.4")

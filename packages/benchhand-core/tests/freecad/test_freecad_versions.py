# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped ``freecad-versions.toml`` and the reader that guards it (spec 015, FR-001 to FR-004, FR-014, FR-054,
FR-063; ADR-0005). Ported from the prior branch ``aa7591cd``, minus Windows and the Intel Mac."""

from __future__ import annotations

import re
import urllib.request
from importlib.resources import files

import pytest
from benchhand_contracts.models.env.freecad_versions_schema import FreecadPlatformName, FreecadVersionStatus
from benchhand_core.freecad import versions
from benchhand_core.freecad.versions import (
    VersionList,
    download_for,
    downloads,
    read_versions,
    shipped,
    version_key,
)

SHIPPED = (files("benchhand_core.freecad") / "freecad-versions.toml").read_text(encoding="utf-8")
RELEASE = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/"
ALL_PLATFORMS = list(FreecadPlatformName)


def _entry(version: str, status: str, platform: str = "linux-x86_64", sha256: str = "ab" * 32) -> str:
    kind = "dmg" if platform == "macos-arm64" else "appimage"
    return f"""
[[versions]]
version = "{version}"
status = "{status}"
release_url = "https://example.com/{version}"
checksums_url = "https://example.com/{version}/"

[[versions.platforms]]
name = "{platform}"
kind = "{kind}"
url = "https://example.com/{version}/{platform}.{kind}"
sha256 = "{sha256}"
"""


def _read(text: str) -> VersionList:
    return read_versions(text.encode("utf-8"), "freecad-versions.toml")


def test_the_shipped_list_holds_1_1_4_as_supported_with_its_checksums_url() -> None:
    listed = shipped()
    assert listed.findings == ()
    entry = listed.find("1.1.4")
    assert entry is not None
    assert entry.status is FreecadVersionStatus.supported
    assert entry.release_url == "https://github.com/FreeCAD/FreeCAD/releases/tag/1.1.4"
    assert entry.checksums_url == RELEASE
    assert [
        (download.name.value, download.kind.value, download.url, download.sha256)
        for download in downloads(entry)
    ] == [
        (
            "macos-arm64",
            "dmg",
            f"{RELEASE}FreeCAD_1.1.4-macOS-arm64-py311.dmg",
            "071343b4abb70492b75c973f41eaf1d2528f9b9c7ea018d22a4f46ae14d27ac0",
        ),
        (
            "linux-x86_64",
            "appimage",
            f"{RELEASE}FreeCAD_1.1.4-Linux-x86_64-py311.AppImage",
            "f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434",
        ),
        (
            "linux-aarch64",
            "appimage",
            f"{RELEASE}FreeCAD_1.1.4-Linux-aarch64-py311.AppImage",
            "675d1a4295b2183e0e1d816a4b5557dcb63aeced4e60aaa28d6c3686f4c71dc9",
        ),
    ]


@pytest.mark.parametrize("platform", ALL_PLATFORMS)
def test_candidate_is_not_offered(platform: FreecadPlatformName) -> None:
    """FR-054: a candidate is never offered, so 1.1.4 as it shipped before its qualification offered nothing."""
    candidate = _read(SHIPPED.replace('status = "supported"', 'status = "candidate"'))
    assert candidate.findings == ()
    assert candidate.offered(platform) == []
    assert candidate.offer(platform) is None


@pytest.mark.parametrize("platform", ALL_PLATFORMS)
def test_a_supported_1_1_4_is_offered_on_each_platform_it_lists(platform: FreecadPlatformName) -> None:
    promoted = shipped()
    assert promoted.findings == ()
    offer = promoted.offer(platform)
    assert offer is not None
    entry, download = offer
    assert entry.version == "1.1.4"
    assert download.name is platform
    assert download is download_for(entry, platform)


@pytest.mark.parametrize("status", ["deprecated", "removed", "candidate"])
def test_no_entry_but_a_supported_one_is_offered(status: str) -> None:
    listed = _read(_entry("1.2.0", status) + _entry("1.1.4", "supported"))
    assert listed.findings == ()
    assert [entry.version for entry, _ in listed.offered(FreecadPlatformName.linux_x86_64)] == ["1.1.4"]
    alone = _read(_entry("1.2.0", status))
    assert alone.offered(FreecadPlatformName.linux_x86_64) == []


def test_the_newest_supported_version_with_a_download_for_the_platform_is_the_offer() -> None:
    listed = _read(
        _entry("1.9.0", "supported")
        + _entry("1.10.0", "supported")
        + _entry("1.11.0", "supported", platform="linux-aarch64")
    )
    linux = FreecadPlatformName.linux_x86_64
    assert [entry.version for entry, _ in listed.offered(linux)] == ["1.10.0", "1.9.0"]
    offer = listed.offer(linux)
    assert offer is not None
    assert offer[0].version == "1.10.0"
    assert listed.offer(FreecadPlatformName.macos_arm64) is None
    assert version_key("1.10.0") > version_key("1.9.0")


def test_a_removed_entry_is_named() -> None:
    """FR-003: removed stays listed so the lookup can name it, though nothing offers it."""
    listed = _read(_entry("1.0.2", "removed") + _entry("1.1.4", "supported"))
    removed = listed.find("1.0.2")
    assert removed is not None
    assert removed.status is FreecadVersionStatus.removed
    assert listed.find("0.21.2") is None


def test_a_platform_twice_in_one_entry_gives_a_finding_instead_of_raising() -> None:
    doubled = _entry("1.1.4", "supported") + (
        "\n[[versions.platforms]]\n"
        'name = "linux-x86_64"\n'
        'kind = "appimage"\n'
        'url = "https://example.com/other.AppImage"\n'
        f'sha256 = "{"cd" * 32}"\n'
    )
    listed = _read(doubled)
    assert listed.versions is None
    assert [(finding.code, finding.path) for finding in listed.findings] == [
        ("freecad.version_list_invalid", "freecad-versions.toml")
    ]
    assert listed.offered(FreecadPlatformName.linux_x86_64) == []


@pytest.mark.parametrize(
    ("text", "pointer"),
    [
        (_entry("1.1.4", "supported", sha256="AB" * 32), "/versions/0/platforms/0/sha256"),
        (_entry("1.1.4", "supported", sha256="ab" * 31), "/versions/0/platforms/0/sha256"),
    ],
)
def test_a_bad_sha256_gives_a_finding_instead_of_raising(text: str, pointer: str) -> None:
    listed = _read(text)
    assert listed.versions is None
    [finding] = listed.findings
    assert finding.code == "freecad.version_list_invalid"
    assert finding.pointer == pointer
    assert finding.message == f"the FreeCAD version list breaks its contract at {pointer}"
    assert listed.find("1.1.4") is None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            _entry("1.1.4", "supported") + _entry("1.1.4", "deprecated"),
            "the FreeCAD version list lists 1.1.4 twice",
        ),
        (
            _entry("1.1.4", "supported").replace('status = "supported"', 'status = "latest"'),
            "the FreeCAD version list breaks its contract at /versions/0/status",
        ),
        (
            _entry("1.1.4", "supported", platform="windows-x86_64"),
            "the FreeCAD version list breaks its contract at /versions/0/platforms/0/name",
        ),
        ("versions = []", "the FreeCAD version list breaks its contract at /versions"),
    ],
)
def test_a_list_that_breaks_its_contract_gives_a_finding(text: str, message: str) -> None:
    [finding] = _read(text).findings
    assert (finding.code, finding.message) == ("freecad.version_list_invalid", message)


def test_a_list_that_is_not_toml_gives_a_finding() -> None:
    [finding] = read_versions(b"not toml [").findings
    assert finding.code == "freecad.version_list_invalid"
    assert finding.message.startswith("the FreeCAD version list isn't valid TOML: ")


CHECKSUM_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *](\S+)$")
FETCH_TIMEOUT_S = 60


def _fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "benchhand-freecad-compat"})  # noqa: S310 - https
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as answer:  # noqa: S310 - https only
        return answer.read(1 << 20).decode("utf-8")


def _published(checksums_url: str, download_url: str) -> str | None:
    """The sha256 FreeCAD publishes for the file at ``download_url``: from ``<file>-SHA256.txt`` in the release's
    download folder when ``checksums_url`` is that folder, else from the checksum asset at ``checksums_url``."""
    name = download_url.rsplit("/", 1)[1]
    if checksums_url.endswith("/"):
        assert download_url == f"{checksums_url}{name}", "the download isn't in the release's download folder"
        text = _fetch_text(f"{checksums_url}{name}-SHA256.txt")
    else:
        text = _fetch_text(checksums_url)
    found = [match for line in text.splitlines() if (match := CHECKSUM_LINE.match(line.strip()))]
    return next((match[1].lower() for match in found if match[2] == name), None)


@pytest.mark.freecad_compat
@pytest.mark.enable_socket  # fetches the published checksum file: runs only when selected with -m freecad_compat
def test_list_matches_published_checksums() -> None:
    """FR-063: each entry's sha256 is the one its release publishes at its checksums_url. The freecad-compat
    workflow runs this nightly and on every change to the list; the PR job leaves it out (it uses the network)."""
    listed = versions.shipped()
    assert listed.versions is not None, listed.findings
    for entry in listed.versions.versions:
        for download in downloads(entry):
            published = _published(entry.checksums_url, download.url)
            assert published == download.sha256, (entry.version, download.name.value, published)

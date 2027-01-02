# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD lookup on fixture machines with stand-in ``freecadcmd`` scripts (spec 015, FR-005 to FR-009, FR-011,
FR-042, FR-044, FR-054, FR-057, FR-067; SC-001, SC-002; research R11). Ported from the prototype's
``test_preflight.py`` cases and the prior branch ``aa7591cd``'s ``probe.py``, by their new names."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_contracts.models.env.freecad_probe_schema import FreecadListedStatus, FreecadLookupSource
from benchhand_core.env.probe import ProbeLimits, ProbeOutcome
from benchhand_core.freecad import host as host_module
from benchhand_core.freecad.host import ROOT_VARIABLE, Host
from benchhand_core.freecad.lookup import (
    Absent,
    Refused,
    Selected,
    lookup,
    present,
    read_version,
)
from benchhand_core.freecad.versions import VersionList, read_versions, shipped

SOURCE = FreecadLookupSource
LIST = """
[[versions]]
version = "1.2.0"
status = "supported"
release_url = "https://example.com/1.2.0"
checksums_url = "https://example.com/1.2.0/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.2.0/a.AppImage"
sha256 = "{sha}"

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

[[versions]]
version = "1.3.0"
status = "candidate"
release_url = "https://example.com/1.3.0"
checksums_url = "https://example.com/1.3.0/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.3.0/a.AppImage"
sha256 = "{sha}"
""".replace("{sha}", "ab" * 32)


@pytest.fixture(scope="module")
def listed() -> VersionList:
    result = read_versions(LIST.encode("utf-8"))
    assert result.findings == ()
    return result


@pytest.fixture
def probe_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The temp folder the version read runs in, made a known one for the test."""
    folder = tmp_path / "probe-temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def stand_in(path: Path, version: str | None = "1.1.4", *, line: str | None = None) -> Path:
    """A ``freecadcmd`` that prints its version line, or nothing when ``version`` is None."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = line if line is not None else (f"FreeCAD {version}, Libs: {version}R39000" if version else "")
    # Like the real one, it answers only exactly ``--version``.
    guard = '[ "$#" = 1 ] && [ "$1" = "--version" ] || exit 2\n'
    path.write_text(f"#!/bin/sh\n{guard}echo '{text}'\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def script(path: Path, body: str) -> Path:
    """A ``freecadcmd`` written in Python, for the stand-ins that look at their own process."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def record_of(version: str, freecadcmd: str = "squashfs-root/usr/bin/freecadcmd") -> str:
    """The text of a valid ``install.json`` for ``version``."""
    return json.dumps(
        {
            "version": version,
            "platform": "linux-x86_64",
            "kind": "appimage",
            "url": f"https://example.com/{version}/a.AppImage",
            "sha256": "ab" * 32,
            "freecadcmd": freecadcmd,
            "installed_at": "2026-11-30T09:14:02Z",
        }
    )


def install(root: Path, version: str, *, record: bool = True) -> Path:
    """A managed install of ``version`` under ``root``, with its record, and its executable."""
    folder = root / version
    command = stand_in(folder / "squashfs-root" / "usr" / "bin" / "freecadcmd", version)
    if record:
        (folder / "install.json").write_text(record_of(version), encoding="utf-8")
    return command


def machine(tmp_path: Path, *, system: str = "linux", **environ: str) -> Host:
    """A fixture machine: its own home, data folder and an empty PATH folder, and nothing of the real one."""
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir(exist_ok=True)
    return Host(
        system=system,
        machine="x86_64" if system == "linux" else "arm64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home), **environ},
        data_dir=home / ".local" / "share" / "benchhand",
        applications=(home / "Applications", tmp_path / "Applications") if system == "macos" else (),
    )


def places(tmp_path: Path, host: Host, version: str = "1.1.4") -> dict[FreecadLookupSource, Path]:
    """One stand-in at each searched place of ``host``, all of ``version``."""
    return {
        SOURCE.managed: install(host.managed_root, version),
        SOURCE.path: stand_in(tmp_path / "bin" / "freecadcmd", version),
        SOURCE.macos_app: stand_in(
            host.home / "Applications" / "FreeCAD.app/Contents/Resources/bin/freecadcmd", version
        ),
        SOURCE.appimage: stand_in(host.home / ".local" / "bin" / "freecadcmd", version),
    }


def test_freecadcmd_wins_over_every_place(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path, system="macos")
    found = places(tmp_path, host, "1.1.4")
    chosen = stand_in(tmp_path / "mine" / "FreeCADCmd", "1.2.0")
    host = machine(tmp_path, system="macos", FREECADCMD=str(chosen))
    result = lookup(host, versions=listed)
    assert result == Selected(chosen, SOURCE.environment, "1.2.0", FreecadListedStatus.supported)
    assert all(path.exists() for path in found.values())


@pytest.mark.parametrize("allow", [False, True])
def test_unusable_freecadcmd_is_refused_without_fallback(
    tmp_path: Path, listed: VersionList, allow: bool
) -> None:
    places(tmp_path, machine(tmp_path))
    missing = tmp_path / "nowhere" / "freecadcmd"
    result = lookup(machine(tmp_path, FREECADCMD=str(missing)), versions=listed, allow_unsupported=allow)
    assert isinstance(result, Refused)
    assert result.candidate.executable == missing
    assert result.candidate.source is SOURCE.environment
    assert [f.code for f in result.findings] == ["freecad.unusable_override"]
    assert "does not exist" in result.findings[0].message
    assert "benchhand setup" in result.fix
    plain = tmp_path / "plain" / "freecadcmd"
    plain.parent.mkdir()
    plain.write_text("#!/bin/sh\necho 'FreeCAD 1.1.4'\n", encoding="utf-8")
    plain.chmod(0o644)
    second = lookup(machine(tmp_path, FREECADCMD=str(plain)), versions=listed, allow_unsupported=allow)
    assert isinstance(second, Refused)
    assert "is not an executable file" in second.findings[0].message


def test_unsupported_freecadcmd_is_refused_without_fallback(tmp_path: Path, listed: VersionList) -> None:
    places(tmp_path, machine(tmp_path))
    old = stand_in(tmp_path / "old" / "freecadcmd", "0.21.2")
    result = lookup(machine(tmp_path, FREECADCMD=str(old)), versions=listed)
    assert isinstance(result, Refused)
    assert (result.candidate.version, result.status) == ("0.21.2", "removed")
    assert result.findings[0].code == "freecad.unsupported_version"


def test_managed_then_path_then_bundle_then_appimage(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path, system="macos")
    found = places(tmp_path, host)
    install(host.managed_root, "1.2.0")
    newest = host.managed_root / "1.2.0" / "squashfs-root" / "usr" / "bin" / "freecadcmd"
    expected = [
        (SOURCE.managed, newest, "1.2.0"),
        (SOURCE.managed, found[SOURCE.managed], "1.1.4"),
        (SOURCE.path, found[SOURCE.path], "1.1.4"),
        (SOURCE.macos_app, found[SOURCE.macos_app], "1.1.4"),
        (SOURCE.appimage, found[SOURCE.appimage], "1.1.4"),
    ]
    for source, command, version in expected:
        result = lookup(host, versions=listed)
        assert isinstance(result, Selected)
        assert (result.source, result.executable, result.version) == (source, command, version)
        command.unlink()


def test_the_macos_bundle_is_searched_in_each_applications_folder_and_only_on_macos(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path, system="macos")
    system_wide = stand_in(tmp_path / "Applications" / "FreeCAD.app/Contents/Resources/bin/freecadcmd")
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert (result.source, result.executable) == (SOURCE.macos_app, system_wide)
    linux = Host(**{**host.__dict__, "system": "linux"})
    assert isinstance(lookup(linux, versions=listed), Absent)


def test_path_finds_the_capitalised_name_too(tmp_path: Path, listed: VersionList) -> None:
    command = stand_in(tmp_path / "bin" / "FreeCADCmd", "1.2.0")
    result = lookup(machine(tmp_path), versions=listed)
    assert result == Selected(command, SOURCE.path, "1.2.0", FreecadListedStatus.supported)


def test_freecad_outside_the_searched_places_is_not_found(tmp_path: Path, listed: VersionList) -> None:
    stand_in(tmp_path / "opt" / "FreeCAD" / "bin" / "freecadcmd")
    stand_in(tmp_path / "home" / "Downloads" / "freecadcmd")
    stand_in(tmp_path / "home" / ".local" / "share" / "other" / "freecad" / "1.1.4" / "freecadcmd")
    for system in ("linux", "macos"):
        assert isinstance(lookup(machine(tmp_path, system=system), versions=listed), Absent)


def test_absent_freecad_fix_names_setup(tmp_path: Path, listed: VersionList) -> None:
    result = lookup(machine(tmp_path), versions=listed)
    assert isinstance(result, Absent)
    assert "`benchhand setup`" in result.fix
    assert [(f.code, f.severity.value, f.action) for f in result.findings] == [
        ("freecad.absent", "error", result.fix)
    ]


def test_a_supported_managed_install_beats_an_unsupported_path_freecad(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    stand_in(tmp_path / "bin" / "freecadcmd", "0.19.4")
    install(host.managed_root, "1.1.4")
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert (result.source, result.version) == (SOURCE.managed, "1.1.4")


def test_a_supported_freecad_later_in_the_order_beats_an_earlier_unsupported_one(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    install(host.managed_root, "0.19.4")
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    for allow in (False, True):
        result = lookup(host, versions=listed, allow_unsupported=allow)
        assert isinstance(result, Selected)
        assert (result.source, result.status) == (SOURCE.path, FreecadListedStatus.supported)


def test_with_no_supported_candidate_the_first_found_is_refused_with_its_version(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    first = install(host.managed_root, "0.19.4")
    stand_in(tmp_path / "bin" / "freecadcmd", "0.21.2")
    result = lookup(host, versions=listed)
    assert isinstance(result, Refused)
    assert (result.candidate.executable, result.candidate.source, result.candidate.version) == (
        first,
        SOURCE.managed,
        "0.19.4",
    )
    assert result.status == "unlisted"
    assert result.fix == (
        "use a supported FreeCAD (supported: 1.2.0, 1.1.4): run `benchhand setup` to download the managed "
        "FreeCAD, or set FREECADCMD to one"
    )
    assert [(f.code, f.severity.value, f.action) for f in result.findings] == [
        ("freecad.unsupported_version", "error", result.fix)
    ]
    assert result.findings[0].message == f"FreeCAD 0.19.4 at {first} is not on the supported list."


def test_an_unlisted_version_is_refused_without_allow_unsupported_and_selected_as_unlisted_with_it(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "0.19.4")
    assert isinstance(lookup(host, versions=listed), Refused)
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.version, result.status) == (
        command,
        "0.19.4",
        FreecadListedStatus.unlisted,
    )
    assert [(f.code, f.severity.value) for f in result.findings] == [
        ("freecad.unsupported_version", "warning")
    ]
    assert "--allow-unsupported" in result.findings[0].message


def test_a_removed_version_is_refused_with_and_without_allow_unsupported(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    stand_in(tmp_path / "bin" / "freecadcmd", "0.21.2")
    for allow in (False, True):
        result = lookup(host, versions=listed, allow_unsupported=allow)
        assert isinstance(result, Refused)
        assert result.status == "removed"
        assert result.findings[0].message.endswith("was removed from the supported list.")


def test_allow_unsupported_skips_a_removed_candidate_for_a_later_unlisted_one(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    install(host.managed_root, "0.21.2")
    later = stand_in(tmp_path / "bin" / "freecadcmd", "0.19.4")
    refused = lookup(host, versions=listed)
    assert isinstance(refused, Refused)
    assert refused.candidate.version == "0.21.2"
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.status) == (later, FreecadListedStatus.unlisted)


def test_a_candidate_entry_is_treated_as_unlisted(tmp_path: Path, listed: VersionList) -> None:
    """FR-054: 1.3.0 is a ``candidate`` here and the shipped 1.1.4 is one too."""
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "1.3.0")
    refused = lookup(host, versions=listed)
    assert isinstance(refused, Refused)
    assert refused.status == "unlisted"
    assert "is a candidate under qualification" in refused.findings[0].message
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.version, result.status) == (
        command,
        "1.3.0",
        FreecadListedStatus.unlisted,
    )
    shipped_result = lookup(host, versions=shipped())
    assert isinstance(shipped_result, Refused)
    assert shipped_result.status == "unlisted"


def test_an_explicit_unlisted_freecadcmd_is_selected_under_allow_unsupported(
    tmp_path: Path, listed: VersionList
) -> None:
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    mine = stand_in(tmp_path / "mine" / "freecadcmd", "0.19.4")
    host = machine(tmp_path, FREECADCMD=str(mine))
    assert isinstance(lookup(host, versions=listed), Refused)
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.source, result.status) == (
        mine,
        SOURCE.environment,
        FreecadListedStatus.unlisted,
    )


def test_an_explicit_removed_freecadcmd_is_refused_with_and_without_allow_unsupported_and_never_falls_back(
    tmp_path: Path, listed: VersionList
) -> None:
    """FR-006, FR-009: the option lets an explicit unlisted build through, never a removed one, and a supported
    FreeCAD on PATH is not the answer to either."""
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    old = stand_in(tmp_path / "old" / "freecadcmd", "0.21.2")
    host = machine(tmp_path, FREECADCMD=str(old))
    for allow in (False, True):
        result = lookup(host, versions=listed, allow_unsupported=allow)
        assert isinstance(result, Refused)
        assert (result.candidate.executable, result.candidate.source, result.candidate.version) == (
            old,
            SOURCE.environment,
            "0.21.2",
        )
        assert result.status == "removed"


def test_an_explicit_freecadcmd_that_gives_no_version_is_refused_and_under_allow_unsupported_selected_as_unlisted(
    tmp_path: Path, listed: VersionList
) -> None:
    """FR-009's "unreadable": a FreeCAD that runs and prints no version is usable under the option, as an explicit
    FREECADCMD, with no fallback to the supported one on PATH."""
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    mute = stand_in(tmp_path / "mine" / "freecadcmd", None)
    host = machine(tmp_path, FREECADCMD=str(mute))
    refused = lookup(host, versions=listed)
    assert isinstance(refused, Refused)
    assert (refused.candidate.executable, refused.candidate.version, refused.status) == (
        mute,
        None,
        "unlisted",
    )
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.source, result.version, result.status) == (
        mute,
        SOURCE.environment,
        None,
        FreecadListedStatus.unlisted,
    )


def test_with_several_unsupported_candidates_allow_unsupported_selects_the_first_unlisted_one_in_search_order(
    tmp_path: Path, listed: VersionList
) -> None:
    """The tie-break of the lookup table: managed, then PATH, then the macOS bundle, then the user AppImage link. A
    removed candidate ahead of them is skipped, and without the option the first one found is the one refused."""
    host = machine(tmp_path, system="macos")
    install(host.managed_root, "0.21.2")
    path_one = stand_in(tmp_path / "bin" / "freecadcmd", "0.19.4")
    stand_in(host.home / "Applications" / "FreeCAD.app/Contents/Resources/bin/freecadcmd", "0.20.0")
    stand_in(host.home / ".local" / "bin" / "freecadcmd", "0.18.0")
    refused = lookup(host, versions=listed)
    assert isinstance(refused, Refused)
    assert (refused.candidate.source, refused.candidate.version) == (SOURCE.managed, "0.21.2")
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.source, result.executable, result.version) == (SOURCE.path, path_one, "0.19.4")
    path_one.unlink()
    again = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(again, Selected)
    assert (again.source, again.version) == (SOURCE.macos_app, "0.20.0")


def test_deprecated_selection_warns(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    command = stand_in(tmp_path / "bin" / "freecadcmd", "1.0.0")
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert (result.executable, result.version, result.status) == (
        command,
        "1.0.0",
        FreecadListedStatus.deprecated,
    )
    assert [(f.code, f.severity.value) for f in result.findings] == [
        ("freecad.version_deprecated", "warning")
    ]
    assert result.findings[0].message == (
        f"FreeCAD 1.0.0 at {command} still works but is deprecated (supported: 1.2.0, 1.1.4)."
    )


def test_selected_carries_the_place_and_the_version(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    command = install(host.managed_root, "1.1.4")
    result = lookup(host, versions=listed)
    assert result == Selected(command, SOURCE.managed, "1.1.4", FreecadListedStatus.supported)
    assert host.shown(command) == "~/.local/share/benchhand/freecad/1.1.4/squashfs-root/usr/bin/freecadcmd"


def test_timed_out_version_read_counts_as_unreadable(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    hang = script(tmp_path / "bin" / "freecadcmd", "import time\ntime.sleep(60)\n")
    refused = lookup(host, versions=listed, version_read_timeout_s=0.5)
    assert isinstance(refused, Refused)
    assert (refused.candidate.version, refused.status) == (None, "unlisted")
    # the read ended at its time limit, not when the script finished
    assert refused.candidate.limit == ProbeOutcome.timeout
    assert refused.findings[0].message == f"FreeCAD at {hang} gave no version."
    result = lookup(host, versions=listed, allow_unsupported=True, version_read_timeout_s=0.5)
    assert isinstance(result, Selected)
    assert (result.version, result.status) == (None, FreecadListedStatus.unlisted)


def test_a_read_past_the_probe_time_limit_keeps_the_limit_it_passed(
    tmp_path: Path, listed: VersionList
) -> None:
    """The doctor's probe policy (spec 009, FR-066): ``probe`` replaces the read's limits, so a 60 s default is
    ignored, and the candidate and the selection say it was the time limit, not a FreeCAD with no version."""
    host = machine(tmp_path)
    script(tmp_path / "bin" / "freecadcmd", "import time\ntime.sleep(60)\n")
    probe = ProbeLimits(timeout_s=0.5, max_output_bytes=65_536)
    refused = lookup(host, versions=listed, version_read_timeout_s=60, probe=probe)
    assert isinstance(refused, Refused)
    assert (refused.candidate.version, refused.candidate.limit) == (None, ProbeOutcome.timeout)
    result = lookup(host, versions=listed, allow_unsupported=True, probe=probe)
    assert isinstance(result, Selected)
    assert (result.version, result.limit) == (None, ProbeOutcome.timeout)


def test_a_read_past_the_probe_output_cap_keeps_the_limit_it_passed(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    script(tmp_path / "bin" / "freecadcmd", "import sys\nsys.stdout.write('x' * 70000)\n")
    probe = ProbeLimits(timeout_s=5, max_output_bytes=65_536)
    refused = lookup(host, versions=listed, probe=probe)
    assert isinstance(refused, Refused)
    assert (refused.candidate.version, refused.candidate.limit) == (None, ProbeOutcome.output)
    result = lookup(host, versions=listed, allow_unsupported=True, probe=probe)
    assert isinstance(result, Selected)
    assert result.limit is ProbeOutcome.output


def test_a_read_that_prints_no_version_passes_no_limit(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    script(tmp_path / "bin" / "freecadcmd", "print('no number here')\n")
    refused = lookup(host, versions=listed)
    assert isinstance(refused, Refused)
    assert (refused.candidate.version, refused.candidate.limit) == (None, None)


@pytest.mark.parametrize(
    "body",
    [
        "print('no number here')\n",
        "print('FreeCAD 1.1.4')\nraise SystemExit(3)\n",
        "import sys\nsys.exit(0)\n",
    ],
)
def test_a_read_that_fails_or_prints_no_version_counts_as_unreadable(
    tmp_path: Path, listed: VersionList, body: str
) -> None:
    host = machine(tmp_path)
    command = script(tmp_path / "bin" / "freecadcmd", body)
    assert read_version(command, host.environ, 5) is None
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.version, result.status) == (None, FreecadListedStatus.unlisted)


def test_the_first_three_part_version_of_the_output_is_read(tmp_path: Path) -> None:
    host = machine(tmp_path)
    command = stand_in(
        tmp_path / "bin" / "freecadcmd",
        line="FreeCAD 1.10.2 Libs: 1.9.3R41000 (Git) Build type: Release Python 3.11.9",
    )
    assert read_version(command, host.environ, 5) == "1.10.2"


def test_version_read_environment(tmp_path: Path, listed: VersionList, probe_folder: Path) -> None:
    """FR-067: stdin from /dev/null, the temp folder as the working folder, and no PYTHON* or FreeCAD path
    variable of the server in the child."""
    seen = tmp_path / "seen.json"
    body = (
        "import json, os, sys\n"
        f"seen = {str(seen)!r}\n"
        "null = os.stat('/dev/null')\n"
        "stdin = os.fstat(0)\n"
        "json.dump({'env': dict(os.environ), 'cwd': os.getcwd(), 'argv': sys.argv[1:],\n"
        "           'stdin_is_null': (stdin.st_rdev, stdin.st_mode) == (null.st_rdev, null.st_mode)},\n"
        "          open(seen, 'w'))\n"
        "print('FreeCAD 1.1.4')\n"
    )
    command = script(tmp_path / "bin" / "freecadcmd", body)
    host = machine(
        tmp_path,
        PYTHONPATH="/fixture/site",
        PYTHONHOME="/fixture/home",
        FREECAD_USER_HOME="/fixture/user",
        FREECAD_USER_DATA="/fixture/data",
        FREECADPATH="/fixture/lib",
        BENCHHAND_FIXTURE="kept",
        SECRET_TOKEN="hunter2",
        LC_ALL="C",
    )
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert result.executable == command
    report = json.loads(seen.read_text(encoding="utf-8"))
    assert report["argv"] == ["--version"]
    assert report["stdin_is_null"] is True
    assert report["cwd"] == os.path.realpath(probe_folder)
    assert report["env"] == {
        "PATH": str(tmp_path / "bin"),
        "HOME": str(tmp_path / "home"),
        "BENCHHAND_FIXTURE": "kept",
        "LC_ALL": "C",
    }


def test_a_managed_install_in_a_folder_others_can_write_is_still_used(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    command = install(host.managed_root, "1.1.4")
    for folder in (host.managed_root, host.managed_root / "1.1.4", command.parent):
        folder.chmod(0o777)
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert (result.source, result.executable) == (SOURCE.managed, command)


def test_a_folder_without_a_valid_record_is_not_an_install(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    install(host.managed_root, "1.1.4", record=False)
    broken = install(host.managed_root, "1.2.0")
    (broken.parents[3] / "install.json").write_text("{not json", encoding="utf-8")
    assert isinstance(lookup(host, versions=listed), Absent)


def test_benchhand_freecad_root_replaces_the_managed_root(tmp_path: Path, listed: VersionList) -> None:
    plain = machine(tmp_path)
    assert plain.managed_root == tmp_path / "home" / ".local" / "share" / "benchhand" / "freecad"
    install(plain.managed_root, "1.2.0")
    shared = tmp_path / "shared" / "freecad-here"
    moved = machine(tmp_path, **{ROOT_VARIABLE: str(shared)})
    assert moved.managed_root == shared
    assert isinstance(lookup(moved, versions=listed), Absent)
    command = install(shared, "1.1.4")
    result = lookup(moved, versions=listed)
    assert isinstance(result, Selected)
    assert (result.source, result.executable) == (SOURCE.managed, command)


def test_a_relative_freecadcmd_runs_the_file_in_the_callers_folder(
    tmp_path: Path, listed: VersionList, probe_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two same-named stand-ins: the caller's ``mine/freecadcmd`` and one in the read's temp folder."""
    here = tmp_path / "here"
    mine = stand_in(here / "mine" / "freecadcmd", "1.2.0")
    stand_in(probe_folder / "mine" / "freecadcmd", "0.19.4")
    monkeypatch.chdir(here)
    result = lookup(machine(tmp_path, FREECADCMD="mine/freecadcmd"), versions=listed)
    assert result == Selected(mine, SOURCE.environment, "1.2.0", FreecadListedStatus.supported)


def test_a_bare_freecadcmd_is_found_on_path_once_by_the_lookup(
    tmp_path: Path, listed: VersionList, probe_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare name is looked up on PATH, not in the caller's folder, and the file found is the one read."""
    here = tmp_path / "here"
    stand_in(here / "freecadcmd", "0.19.4")
    on_path = stand_in(tmp_path / "bin" / "freecadcmd", "1.2.0")
    monkeypatch.chdir(here)
    host = machine(tmp_path, FREECADCMD="freecadcmd")
    assert lookup(host, versions=listed) == Selected(
        on_path, SOURCE.environment, "1.2.0", FreecadListedStatus.supported
    )
    on_path.unlink()
    refused = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(refused, Refused)
    assert (refused.candidate.executable, refused.status) == (Path("freecadcmd"), None)
    assert [f.code for f in refused.findings] == ["freecad.unusable_override"]
    assert refused.findings[0].message == (
        "FREECADCMD points to freecadcmd, which names no executable file on PATH. No other FreeCAD is tried."
    )


@pytest.mark.parametrize("override", [True, False], ids=["freecadcmd-variable", "path-search"])
@pytest.mark.parametrize("current", [".", ""], ids=["dot-entry", "empty-entry"])
def test_the_version_read_runs_the_checked_absolute_path_not_its_basename(
    tmp_path: Path,
    listed: VersionList,
    probe_folder: Path,
    current: str,
    override: bool,
) -> None:
    """The child's ``PATH`` holds an entry for its working folder, which the lookup's own search ignores, and a
    decoy ``freecadcmd`` lies in that folder. The read must run the absolute path the lookup checked: a read that
    passed the basename would run the decoy, which the child's ``PATH`` finds first."""
    checked = script(
        tmp_path / "bin" / "freecadcmd",
        f"import pathlib, sys\npathlib.Path({str(tmp_path / 'ran')!r}).write_text(sys.argv[0])\n"
        "print('FreeCAD 1.2.0')\n",
    )
    decoy = script(
        probe_folder / "freecadcmd",
        f"import pathlib\npathlib.Path({str(tmp_path / 'decoy-ran')!r}).write_text('ran')\nprint('FreeCAD 0.19.4')\n",
    )
    host = machine(tmp_path, **({"FREECADCMD": "freecadcmd"} if override else {}))
    host = replace(host, environ={**host.environ, "PATH": f"{current}{os.pathsep}{tmp_path / 'bin'}"})
    result = lookup(host, versions=listed)

    assert decoy.is_file()
    assert not (tmp_path / "decoy-ran").exists()
    assert (tmp_path / "ran").read_text(encoding="utf-8") == str(checked)
    source = SOURCE.environment if override else SOURCE.path
    assert result == Selected(checked, source, "1.2.0", FreecadListedStatus.supported)


def test_a_relative_freecad_root_is_taken_in_the_callers_folder(
    tmp_path: Path, listed: VersionList, probe_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = tmp_path / "here"
    command = install(here / "shared", "1.1.4")
    stand_in(probe_folder / "shared" / "1.1.4" / "squashfs-root" / "usr" / "bin" / "freecadcmd", "0.19.4")
    monkeypatch.chdir(here)
    host = machine(tmp_path, **{ROOT_VARIABLE: "shared"})
    result = lookup(host, versions=listed)
    assert result == Selected(command, SOURCE.managed, "1.1.4", FreecadListedStatus.supported)
    assert host.managed_root == here / "shared"


@pytest.mark.parametrize("escape", ["../outside/freecadcmd", "squashfs-root/../../outside/freecadcmd"])
def test_a_record_with_a_dotdot_segment_is_not_an_install(
    tmp_path: Path, listed: VersionList, escape: str
) -> None:
    host = machine(tmp_path)
    install(host.managed_root, "1.1.4")
    (host.managed_root / "1.1.4" / "install.json").write_text(record_of("1.1.4", escape), encoding="utf-8")
    stand_in(host.managed_root / "outside" / "freecadcmd", "1.2.0")
    result = lookup(host, versions=listed)
    assert isinstance(result, Absent)
    assert [f.code for f in result.findings] == ["freecad.absent"]


def test_a_managed_executable_that_leads_out_of_its_install_is_refused_with_a_finding(
    tmp_path: Path, listed: VersionList
) -> None:
    host = machine(tmp_path)
    command = install(host.managed_root, "1.1.4")
    elsewhere = stand_in(tmp_path / "elsewhere" / "freecadcmd", "1.2.0")
    command.unlink()
    command.symlink_to(elsewhere)
    folder = host.managed_root / "1.1.4"
    absent = lookup(host, versions=listed)
    assert isinstance(absent, Absent)
    assert [(f.code, f.severity.value) for f in absent.findings] == [
        ("freecad.absent", "error"),
        ("freecad.install_conflict", "warning"),
    ]
    assert absent.findings[1].message == (
        f"The managed install at {folder} names squashfs-root/usr/bin/freecadcmd, which leads out of the "
        "install. It is skipped."
    )
    on_path = stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    result = lookup(host, versions=listed)
    assert isinstance(result, Selected)
    assert (result.executable, result.source) == (on_path, SOURCE.path)
    assert [f.code for f in result.findings] == ["freecad.install_conflict"]


def test_a_managed_executable_linked_inside_its_install_is_used(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    command = install(host.managed_root, "1.1.4")
    real = command.parents[2] / "AppRun"
    command.rename(real)
    command.symlink_to(Path("..") / ".." / "AppRun")
    result = lookup(host, versions=listed)
    assert result == Selected(command, SOURCE.managed, "1.1.4", FreecadListedStatus.supported)


def test_a_fifo_record_is_refused_promptly(tmp_path: Path, listed: VersionList) -> None:
    """A FIFO with no writer as ``install.json`` is not read, so it can't hang the lookup."""
    host = machine(tmp_path)
    install(host.managed_root, "1.1.4")
    record = host.managed_root / "1.1.4" / "install.json"
    record.unlink()
    os.mkfifo(record)
    results: list[object] = []
    worker = threading.Thread(target=lambda: results.append(lookup(host, versions=listed)), daemon=True)
    worker.start()
    worker.join(5)
    try:
        assert not worker.is_alive()
        assert len(results) == 1 and isinstance(results[0], Absent)
    finally:
        if worker.is_alive():  # release a reader blocked on the FIFO, so the thread ends
            os.close(os.open(record, os.O_WRONLY | os.O_NONBLOCK))
            worker.join(5)


def test_an_oversized_record_is_refused(tmp_path: Path, listed: VersionList) -> None:
    """A record past the 4 MiB text cap is refused unread, even when it is valid JSON."""
    host = machine(tmp_path)
    install(host.managed_root, "1.1.4")
    record = host.managed_root / "1.1.4" / "install.json"
    record.write_text(record_of("1.1.4") + " " * (4 * 1024 * 1024), encoding="utf-8")
    assert isinstance(lookup(host, versions=listed), Absent)


@pytest.mark.parametrize("order", ["sorted", "reversed"])
def test_managed_installs_of_one_version_are_tried_in_folder_order(
    tmp_path: Path, listed: VersionList, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    """A copied install with the same recorded version: the folders are tried by name, whatever order the
    filesystem lists them in."""
    host = machine(tmp_path)
    command = install(host.managed_root, "1.1.4")
    shutil.copytree(host.managed_root / "1.1.4", host.managed_root / "1.1.4-copy")
    listing = Path.iterdir
    monkeypatch.setattr(
        Path, "iterdir", lambda self: iter(sorted(listing(self), reverse=order == "reversed"))
    )
    result = lookup(host, versions=listed)
    assert result == Selected(command, SOURCE.managed, "1.1.4", FreecadListedStatus.supported)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"#!/nonexistent/interpreter\necho 'FreeCAD 1.1.4'\n", "No such file or directory"),
        (b"\x00\x01\x02 not a program\n", "Exec format error"),
    ],
)
def test_an_override_that_cannot_start_is_refused_even_with_allow_unsupported(
    tmp_path: Path, listed: VersionList, content: bytes, reason: str
) -> None:
    broken = tmp_path / "mine" / "freecadcmd"
    broken.parent.mkdir()
    broken.write_bytes(content)
    broken.chmod(0o755)
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    host = machine(tmp_path, FREECADCMD=str(broken))
    for allow in (False, True):
        result = lookup(host, versions=listed, allow_unsupported=allow)
        assert isinstance(result, Refused)
        assert (result.candidate.executable, result.candidate.version, result.status) == (broken, None, None)
        assert [f.code for f in result.findings] == ["freecad.unusable_override"]
        assert result.findings[0].message == (
            f"FREECADCMD points to {broken}, which cannot be started ({reason}). No other FreeCAD is tried."
        )


def test_a_found_freecad_that_cannot_start_is_never_selected(tmp_path: Path, listed: VersionList) -> None:
    host = machine(tmp_path)
    broken = tmp_path / "bin" / "freecadcmd"
    broken.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
    broken.chmod(0o755)
    refused = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(refused, Refused)
    assert (refused.candidate.executable, refused.status) == (broken, None)
    assert (
        refused.findings[0].message == f"FreeCAD at {broken} cannot be started (No such file or directory)."
    )
    later = stand_in(host.home / ".local" / "bin" / "freecadcmd", "0.19.4")
    result = lookup(host, versions=listed, allow_unsupported=True)
    assert isinstance(result, Selected)
    assert (result.executable, result.status) == (later, FreecadListedStatus.unlisted)


def test_on_a_machine_without_freecad_the_lookup_starts_no_process_and_opens_no_socket(
    tmp_path: Path, listed: VersionList, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-002: no process (so no provider) and no socket."""
    started: list[object] = []
    opened: list[object] = []

    def popen(*args: object, **kwargs: object) -> None:
        started.append(args)
        raise AssertionError("the lookup started a process")

    def sock(*args: object, **kwargs: object) -> None:
        opened.append(args)
        raise AssertionError("the lookup opened a socket")

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(socket, "socket", sock)
    host = machine(tmp_path)
    result = lookup(host, versions=listed)
    assert isinstance(result, Absent)
    assert (started, opened) == ([], [])


def test_a_broken_version_list_selects_nothing_and_says_so(tmp_path: Path) -> None:
    stand_in(tmp_path / "bin" / "freecadcmd", "1.1.4")
    broken = read_versions(b"versions = 3")
    result = lookup(machine(tmp_path), versions=broken)
    assert isinstance(result, Absent)
    assert [f.code for f in result.findings] == ["freecad.version_list_invalid"]


def test_the_host_shows_the_home_folder_as_a_tilde(tmp_path: Path) -> None:
    host = machine(tmp_path)
    assert host.shown(host.home) == "~"
    assert host.shown(host.home / "a" / "b") == "~/a/b"
    assert host.shown(tmp_path / "elsewhere") == str(tmp_path / "elsewhere")
    assert host.shown(Path(str(host.home) + "-other")) == str(host.home) + "-other"


@pytest.mark.parametrize(
    ("system", "machine_name", "expected"),
    [
        ("macos", "arm64", "macos-arm64"),
        ("linux", "x86_64", "linux-x86_64"),
        ("linux", "AMD64", "linux-x86_64"),
        ("linux", "aarch64", "linux-aarch64"),
        ("macos", "x86_64", None),
        ("linux", "riscv64", None),
        ("freebsd", "x86_64", None),
    ],
)
def test_the_host_names_its_download_platform(
    tmp_path: Path, system: str, machine_name: str, expected: str | None
) -> None:
    host = Host(system, machine_name, tmp_path, {}, tmp_path)
    assert (host.platform.value if host.platform else None) == expected


def test_a_test_reads_no_managed_freecad_of_the_machine_it_runs_on() -> None:
    """The suite's own data folder: a FreeCAD installed on the host, or ``BENCHHAND_FREECAD_ROOT`` or ``FREECADCMD``
    set in the run's environment, is not the one the test sees (bead bhn-2w2vg)."""
    host = Host.current()
    assert host.managed_root == Path.home() / ".local" / "share" / "benchhand" / "freecad"
    assert "FREECADCMD" not in host.environ
    assert ROOT_VARIABLE not in host.environ


def test_the_current_host_reads_the_machine_through_platformdirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_module.sys, "platform", "darwin")
    monkeypatch.setattr(host_module.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(host_module.platformdirs, "user_data_path", lambda name: tmp_path / "data" / name)
    host = Host.current()
    assert host.system == "macos"
    assert host.data_dir == tmp_path / "data" / "benchhand"
    assert host.managed_root == tmp_path / "data" / "benchhand" / "freecad"
    assert host.applications == (tmp_path / "Applications", Path("/Applications"))


def test_present_answers_without_running_any_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``present`` is the listing's passive read (PR #1816 review r1, P2): it finds the candidates ``lookup`` would
    find and runs none of them, so a stand-in that would print a version is never started."""
    host = machine(tmp_path)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: pytest.fail("present ran a program"))

    assert present(host) is False
    stand_in(
        tmp_path / "bin" / "freecadcmd", "0.9.0"
    )  # an unlisted version: present says only that it is there
    assert present(host) is True


def test_present_with_freecadcmd_set_looks_only_at_what_it_names(tmp_path: Path) -> None:
    named = tmp_path / "elsewhere" / "freecadcmd"
    stand_in(tmp_path / "bin" / "freecadcmd")

    assert present(machine(tmp_path, FREECADCMD=str(named))) is False
    stand_in(named)
    assert present(machine(tmp_path, FREECADCMD=str(named))) is True

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider's lock: its sha256 check, its hash-pinned packages, its addon archive entries, FreeCAD's
Python tags and the wheel pick by those tags (spec 015, F4; FR-022, FR-046, FR-061; ruling D1; data-model.md,
Provider lock).

The install tests run the real `uv`, offline, over wheels of synthetic packages in a folder of their own, for a
FreeCAD Python that a stand-in interpreter reports: it runs the real tag script, then reports CPython 3.11 on the
platform the test names, as FreeCAD 1.1.4's Python would."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from api.wheel_support import served_folder, served_index
from benchhand_core.freecad import python_tags
from benchhand_core.freecad.lock import AddonArchive, FreecadLock, read_lock
from benchhand_core.freecad.python_tags import InstallerTarget, PythonTags, read_python_tags
from benchhand_core.freecad.site_packages import LockAbiMismatch, install_packages, installer_command
from benchhand_core.providers.environments.builder import EnvironmentBuildFailure
from benchhand_core.providers.environments.runner import Bounds
from benchhand_core.providers.environments.sources import uv_sources

COMMIT = "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c"
ARCHIVE_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0"
SHEETMETAL = "https://github.com/shaise/FreeCAD_SheetMetal"
CODELOAD = f"https://codeload.github.com/shaise/FreeCAD_SheetMetal/tar.gz/{COMMIT}"
LINUX = {"platform": "linux-x86_64", "libc": "glibc 2.35"}
MACOS = {"platform": "macosx-11.0-arm64", "libc": None, "macos": "15.1"}
STAND_IN = """\
#!{python}
import ast, json, re, sys
print("FreeCAD 1.1.4, Libs: 1.1.4R20260101 (Git)")
source = open(sys.argv[1], encoding="utf-8").read()
exec(compile(source, sys.argv[1], "exec"), {{"__name__": "__main__"}})
out = ast.literal_eval(re.search(r"with open\\((.+?), \\"w\\"", source).group(1))
tags = json.load(open(out, encoding="utf-8"))
tags.update({{"implementation": "cpython", "version": [3, 11], "abiflags": ""}}, **{override!r})
json.dump(tags, open(out, "w", encoding="utf-8"))
"""
"""A stand-in for `freecadcmd`: it prints FreeCAD's banner, runs the tag script with the real interpreter, then
reports FreeCAD 1.1.4's CPython 3.11 on the platform the test names."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_wheel(folder: Path, name: str, version: str, tag: str, body: str = "") -> str:
    """A wheel of a synthetic package whose module names its wheel's tag, followed by ``body``; its sha256."""
    dist = f"{name}-{version}.dist-info"
    purelib = "true" if tag.endswith("-any") else "false"
    files = {
        f"{name}/__init__.py": f"TAG = {tag!r}\n{body}",
        f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{dist}/WHEEL": f"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: {purelib}\nTag: {tag}\n",
    }
    record = ""
    for member, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record += f"{member},sha256={digest},{len(text.encode())}\n"
    path = folder / f"{name}-{version}-{tag}.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for member, text in files.items():
            archive.writestr(member, text)
        archive.writestr(f"{dist}/RECORD", record + f"{dist}/RECORD,,\n")
    return sha(path.read_bytes())


@pytest.fixture
def wheels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty wheel folder, `uv`'s only source: offline, no index, no config."""
    folder = tmp_path / "wheels"
    folder.mkdir()
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    return folder


def uv() -> str:
    found = shutil.which("uv")
    assert found is not None, "these tests run the real uv"
    return found


def bounds() -> Bounds:
    return Bounds(time.monotonic() + 120, threading.Event())


def stand_in(tmp_path: Path, override: dict[str, Any]) -> Path:
    path = tmp_path / "freecadcmd"
    path.write_text(STAND_IN.format(python=sys.executable, override=override), encoding="utf-8")
    path.chmod(0o755)
    return path


def freecad_tags(tmp_path: Path, override: dict[str, Any]) -> PythonTags:
    return read_python_tags(stand_in(tmp_path, override), bounds=bounds(), cwd=tmp_path)


def lock_of(text: str) -> FreecadLock:
    data = text.encode()
    return read_lock(data, expected_sha256=sha(data))


def install(tmp_path: Path, text: str, override: dict[str, Any], wheelhouse: Path | None = None) -> Path:
    site = tmp_path / "site"
    tags = freecad_tags(tmp_path, override)
    install_packages(lock_of(text), tags, site, uv=uv(), bounds=bounds(), cwd=tmp_path, wheelhouse=wheelhouse)
    return site


def installed_tag(site: Path, name: str) -> str:
    namespace: dict[str, Any] = {}
    exec((site / name / "__init__.py").read_text(encoding="utf-8"), namespace)  # noqa: S102 - the test's own wheel
    return namespace["TAG"]


@pytest.fixture
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "Popen", refuse)


# ------------------------------------------------------------------------------------------------ reading the lock


@pytest.mark.usefixtures("no_process")
def test_a_lock_with_one_byte_changed_is_refused_before_any_install() -> None:
    data = f"networkx==3.4.2 --hash=sha256:{ARCHIVE_SHA}\n".encode()
    changed = data.replace(b"3.4.2", b"3.4.3")
    with pytest.raises(EnvironmentBuildFailure) as refused:
        read_lock(changed, expected_sha256=sha(data))
    assert refused.value.code == "infra.provider.environment_failed"
    assert refused.value.message == (
        f"the provider's lock has sha256 {sha(changed)}, but its manifest pins {sha(data)}; nothing was installed"
    )


@pytest.mark.usefixtures("no_process")
def test_a_package_line_without_a_hash_is_refused() -> None:
    data = f"networkx==3.4.2 --hash=sha256:{ARCHIVE_SHA}\npydantic==2.11.7\n".encode()
    with pytest.raises(EnvironmentBuildFailure) as refused:
        read_lock(data, expected_sha256=sha(data))
    assert (
        refused.value.message
        == "the provider's lock can't be read: the lock pins pydantic without a sha256 hash"
    )


@pytest.mark.usefixtures("no_process")
def test_the_addon_entries_are_returned_and_absent_from_the_installers_requirements() -> None:
    lock = lock_of(
        f"freecad-sheetmetal @ {CODELOAD} --hash=sha256:{ARCHIVE_SHA}\n"
        f"networkx==3.4.2 --hash=sha256:{'a' * 64} --hash=sha256:{'b' * 64}\n"
    )
    assert lock.addons == (AddonArchive(SHEETMETAL, COMMIT, ARCHIVE_SHA),)
    assert lock.addon(SHEETMETAL, COMMIT).sha256 == ARCHIVE_SHA
    assert lock.installer_requirements() == (  # no index: the lock names none, the installer's option does
        f"networkx==3.4.2 --hash=sha256:{'a' * 64} --hash=sha256:{'b' * 64}\n"
    )


@pytest.mark.usefixtures("no_process")
def test_an_addon_the_lock_does_not_pin_is_refused() -> None:
    lock = lock_of(f"freecad-sheetmetal @ {CODELOAD} --hash=sha256:{ARCHIVE_SHA}\n")
    other = "0" * 40
    with pytest.raises(EnvironmentBuildFailure) as refused:
        lock.addon(SHEETMETAL, other)
    assert refused.value.message == f"the lock pins no commit archive for the addon {SHEETMETAL} at {other}"


@pytest.mark.usefixtures("no_process")
def test_an_addon_archive_with_two_hashes_is_refused() -> None:
    data = f"freecad-sheetmetal @ {CODELOAD} --hash=sha256:{ARCHIVE_SHA} --hash=sha256:{'c' * 64}\n".encode()
    with pytest.raises(EnvironmentBuildFailure) as refused:
        read_lock(data, expected_sha256=sha(data))
    assert refused.value.message == (
        f"the lock's addon archive {CODELOAD} needs exactly one sha256, no marker and no extras"
    )


# ------------------------------------------------------------------------------------------------ FreeCAD's tags


def test_freecads_python_tags_are_read_by_running_its_interpreter(tmp_path: Path) -> None:
    real = read_python_tags(Path(sys.executable), bounds=bounds(), cwd=tmp_path)
    assert (real.tag, real.platform) == (
        f"cp{sys.version_info[0]}{sys.version_info[1]}",
        sysconfig.get_platform(),
    )
    freecad = freecad_tags(tmp_path, LINUX)
    assert freecad == PythonTags("cp", (3, 11), "linux-x86_64", (2, 35))
    assert (freecad.tag, freecad.installer_target()) == (
        "cp311",
        InstallerTarget(("--python-platform", "x86_64-manylinux_2_35")),
    )
    assert freecad_tags(tmp_path, MACOS).macos == (15, 1)


def test_the_tag_read_gets_no_python_or_freecad_variable_of_the_server_and_its_own_user_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-067: the ABI read runs FreeCAD with a whole environment of its own. A ``PYTHONPATH``, a ``PYTHON*``
    setting, the user's FreeCAD folders and a variable outside spec 010's allowlist, all set in the server, don't
    reach it; FreeCAD's user, data and temp folders point at folders of the read, which exist while it runs."""
    users = tmp_path / "users-freecad"
    users.mkdir()
    for variable in ("FREECAD_USER_HOME", "FREECAD_USER_DATA", "FREECAD_USER_TEMP"):
        monkeypatch.setenv(variable, str(users))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("PYTHONSTARTUP", str(tmp_path / "startup.py"))
    monkeypatch.setenv("UNLISTED_SETTING", "of the server")
    record = tmp_path / "seen.json"
    dump = (
        "import ast, json, os, re, sys\n"
        "json.dump({'environ': dict(os.environ), 'folders': {name: os.path.isdir(value) for name, value in "
        f"os.environ.items() if name.startswith('FREECAD_USER_')}}}}, open({str(record)!r}, 'w'))\n"
    )
    script = stand_in(tmp_path, LINUX)
    script.write_text(script.read_text().replace("import ast, json, re, sys\n", dump, 1))

    tags = read_python_tags(script, bounds=bounds(), cwd=tmp_path)

    assert tags == PythonTags("cp", (3, 11), "linux-x86_64", (2, 35))
    seen = json.loads(record.read_text())
    environ = seen["environ"]
    assert [name for name in environ if name.startswith("PYTHON")] == []
    assert "UNLISTED_SETTING" not in environ
    assert environ["PATH"] == os.environ["PATH"]
    assert seen["folders"] == dict.fromkeys(
        ("FREECAD_USER_HOME", "FREECAD_USER_DATA", "FREECAD_USER_TEMP"), True
    )
    for variable in seen["folders"]:
        assert not Path(environ[variable]).is_relative_to(users)
        assert Path(environ[variable]).parent.parent.name.startswith("benchhand-freecad-tags-")
        assert not Path(environ[variable]).exists(), "the read's folders go with it"


@pytest.mark.parametrize(
    ("tags", "wheel_platform"),
    [
        (PythonTags("cp", (3, 11), "linux-x86_64", (2, 35)), "manylinux_2_35_x86_64"),
        (PythonTags("cp", (3, 11), "linux-x86_64", (2, 17)), "manylinux_2_17_x86_64"),
        (PythonTags("cp", (3, 11), "linux-aarch64", (2, 28)), "manylinux_2_28_aarch64"),
        (PythonTags("cp", (3, 11), "macosx-11.0-arm64", macos=(15, 1)), "macosx_15_0_arm64"),
        (PythonTags("cp", (3, 11), "macosx-11.0-arm64", macos=(14, 6)), "macosx_14_0_arm64"),
    ],
)
def test_the_wheel_platform_names_the_glibc_or_the_macos_version_the_installer_targets(
    tags: PythonTags, wheel_platform: str
) -> None:
    """The key's platform: one ``sysconfig`` platform with another glibc or another running macOS version takes
    other wheels, so it is another platform."""
    assert tags.wheel_platform == wheel_platform


def test_an_interpreter_that_fails_gives_no_tags(tmp_path: Path) -> None:
    failing = tmp_path / "freecadcmd"
    failing.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    failing.chmod(0o755)
    with pytest.raises(EnvironmentBuildFailure) as refused:
        read_python_tags(failing, bounds=bounds(), cwd=tmp_path)
    assert refused.value.message == f"FreeCAD's Python {failing} ended with status 3 while its tags were read"


@pytest.mark.parametrize(
    ("platform", "glibc", "target"),
    [
        ("linux-x86_64", (2, 35), "x86_64-manylinux_2_35"),
        ("linux-aarch64", (2, 17), "aarch64-manylinux_2_17"),
        ("linux-x86_64", (2, 40), "x86_64-manylinux_2_40"),
    ],
)
def test_the_installer_target_follows_freecads_platform(
    platform: str, glibc: tuple[int, int] | None, target: str
) -> None:
    assert PythonTags("cp", (3, 11), platform, glibc).installer_target() == InstallerTarget(
        ("--python-platform", target)
    )


def test_the_macos_target_keeps_the_running_macos_version() -> None:
    """FR-061: a Python built for macOS 11 on macOS 15 takes macosx_15_0 wheels, beyond uv's default target."""
    tags = PythonTags("cp", (3, 11), "macosx-11.0-arm64", macos=(15, 1))
    assert tags.installer_target() == InstallerTarget(
        ("--python-platform", "aarch64-apple-darwin"), {"MACOSX_DEPLOYMENT_TARGET": "15.0"}
    )


@pytest.mark.skipif(
    sysconfig.get_platform() != "linux-x86_64", reason="installs a linux-x86_64 wheel for the host"
)
def test_a_glibc_past_uvs_newest_target_reads_the_hosts_own(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-061: glibc 2.41 takes manylinux_2_41 wheels, which no named uv target does, so the installer reads the
    host's platform, which FreeCAD's Python shares on Linux, from benchhand's own interpreter."""
    monkeypatch.setattr(python_tags, "host_platform", lambda: "linux-x86_64")
    monkeypatch.setattr(python_tags, "host_glibc", lambda: (2, 41))
    tags = PythonTags("cp", (3, 11), "linux-x86_64", (2, 41))
    assert tags.installer_target() == InstallerTarget(("--python", sys.executable))
    command = installer_command("uv", tags, Path("site"), Path("requirements.txt"))
    assert command[command.index("--python-version") :] == [
        "--python-version",
        "3.11",
        "--python",
        sys.executable,
        "-r",
        "requirements.txt",
    ]
    assert "--python-platform" not in command
    ours = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    freecads = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-manylinux_2_17_x86_64")
    hosts = make_wheel(wheels, "fastcore", "1.0", f"{ours}-{ours}-manylinux_2_17_x86_64")
    text = f"--find-links {wheels}\nfastcore==1.0 --hash=sha256:{freecads} --hash=sha256:{hosts}\n"
    site = install(tmp_path, text, {"platform": "linux-x86_64", "libc": "glibc 2.41"})
    assert installed_tag(site, "fastcore") == "cp311-cp311-manylinux_2_17_x86_64", "FreeCAD's 3.11, not ours"


def test_a_glibc_past_uvs_newest_target_off_the_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(python_tags, "host_platform", lambda: "linux-x86_64")
    monkeypatch.setattr(python_tags, "host_glibc", lambda: (2, 34))
    with pytest.raises(EnvironmentBuildFailure) as refused:
        PythonTags("cp", (3, 11), "linux-x86_64", (2, 41)).installer_target()
    assert "linux-x86_64 with glibc 2.41, which has no installer target" in refused.value.message


@pytest.mark.parametrize(
    ("platform", "glibc"),
    [
        ("macosx-10.13-x86_64", None),
        ("macosx-11.0-arm64", None),
        ("linux-x86_64", (2, 12)),
        ("linux-x86_64", None),
        ("win-amd64", None),
    ],
)
def test_a_platform_without_an_installer_target_is_refused(
    platform: str, glibc: tuple[int, int] | None
) -> None:
    with pytest.raises(EnvironmentBuildFailure):
        PythonTags("cp", (3, 11), platform, glibc).installer_target()


# ------------------------------------------------------------------------------------------------ the install


def test_a_wheel_for_the_running_macos_installs(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-061: FreeCAD's Python on macOS 15 takes a macosx_15_0 wheel, which uv's default macOS target leaves out.
    The user's own MACOSX_DEPLOYMENT_TARGET doesn't narrow it."""
    monkeypatch.setenv("MACOSX_DEPLOYMENT_TARGET", "12.0")
    recent = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-macosx_15_0_arm64")
    site = install(tmp_path, f"--find-links {wheels}\nfastcore==1.0 --hash=sha256:{recent}\n", MACOS)
    assert installed_tag(site, "fastcore") == "cp311-cp311-macosx_15_0_arm64"


def test_mixed_lock_with_universal_wheel_builds(tmp_path: Path, wheels: Path) -> None:
    compiled = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-manylinux_2_17_x86_64")
    universal = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    site = install(
        tmp_path,
        f"--find-links {wheels}\nfastcore==1.0 --hash=sha256:{compiled}\npurepkg==2.0 --hash=sha256:{universal}\n",
        LINUX,
    )
    assert installed_tag(site, "fastcore") == "cp311-cp311-manylinux_2_17_x86_64"
    assert installed_tag(site, "purepkg") == "py3-none-any"


@pytest.mark.enable_socket  # a loopback index
def test_a_lock_with_no_index_installs_for_freecad_from_an_index_whose_url_holds_its_credentials(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1581 review, P2: the installer's requirements named the configured index without its user name and
    password, the form the key holds, so an index that needs them refused the install. The installer now gets the
    index as given, by option, and the lock names none; the key still holds no credential."""
    universal = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    served_index(wheels, tmp_path / "index")
    monkeypatch.delenv("UV_OFFLINE")
    data = f"purepkg==2.0 --hash=sha256:{universal}\n".encode()
    site = tmp_path / "site"
    tags = freecad_tags(tmp_path, LINUX)
    with served_folder(tmp_path / "index", credentials="someone:s3cret-token") as url:
        host = url.removeprefix("http://")
        sources = uv_sources(
            {"UV_DEFAULT_INDEX": f"http://someone:s3cret-token@{host}/", "UV_NO_CONFIG": "1"}, cwd=tmp_path
        )
        lock = read_lock(data, expected_sha256=sha(data), default_index=sources.keyed)
        assert "s3cret-token" not in lock.installer_requirements()
        installer = sources.call(names_index=lock.names_index)
        install_packages(lock, tags, site, uv=uv(), bounds=bounds(), cwd=tmp_path, sources=installer)
    assert installed_tag(site, "purepkg") == "py3-none-any"
    assert sources.keyed == f"http://{host}/"


def test_cp312_only_lock_refused(tmp_path: Path, wheels: Path) -> None:
    compiled = make_wheel(wheels, "fastcore", "1.0", "cp312-cp312-manylinux_2_17_x86_64")
    universal = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    text = f"--find-links {wheels}\nfastcore==1.0 --hash=sha256:{compiled}\npurepkg==2.0 --hash=sha256:{universal}\n"
    with pytest.raises(LockAbiMismatch) as refused:
        install(tmp_path, text, LINUX)
    finding = refused.value.finding
    assert finding.model_dump(mode="json", exclude_none=True) == {
        "code": "freecad.lock_abi_mismatch",
        "severity": "error",
        "message": "the provider's lock has no wheel that FreeCAD's Python cp311 on linux-x86_64 accepts for: fastcore",
        "action": "Lock fastcore with wheels for cp311 (linux-x86_64), abi3 or py3-none-any.",
        "subject": "FreeCAD Python cp311",
    }
    assert refused.value.code == "infra.provider.environment_failed"
    assert not (tmp_path / "site" / "purepkg").exists(), "nothing is installed from a refused lock"


def test_a_pin_on_no_index_installs_from_the_wheelhouse_and_fails_without_it(
    tmp_path: Path, wheels: Path
) -> None:
    """An installed candidate's lock pins benchhand's own wheels, which no index has and which carry no
    ``--find-links`` line: the downloaded wheelhouse is where the installer finds them by their sha256."""
    compiled = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-manylinux_2_17_x86_64")
    make_wheel(wheels, "stray", "1.0", "py3-none-any")
    text = f"fastcore==1.0 --hash=sha256:{compiled}\n"
    with pytest.raises(EnvironmentBuildFailure) as refused:
        install(tmp_path, text, LINUX)
    assert not isinstance(refused.value, LockAbiMismatch)
    assert not (tmp_path / "site" / "fastcore").exists()
    site = install(tmp_path, text, LINUX, wheelhouse=wheels)
    assert installed_tag(site, "fastcore") == "cp311-cp311-manylinux_2_17_x86_64"
    assert sorted(path.name for path in site.iterdir()) == [".lock", "fastcore", "fastcore-1.0.dist-info"]


def test_a_wheelhouse_wheel_for_another_abi_is_still_the_lock_abi_mismatch(
    tmp_path: Path, wheels: Path
) -> None:
    """The diagnostic retry of each distribution reads the wheelhouse too: a pin whose only wheel there is for
    cp312 is named as the ABI mismatch, not reported as an install that found nothing."""
    compiled = make_wheel(wheels, "fastcore", "1.0", "cp312-cp312-manylinux_2_17_x86_64")
    with pytest.raises(LockAbiMismatch) as refused:
        install(tmp_path, f"fastcore==1.0 --hash=sha256:{compiled}\n", LINUX, wheelhouse=wheels)
    assert "fastcore" in refused.value.message


@pytest.mark.parametrize(
    ("override", "picked"),
    [(LINUX, "cp311-cp311-manylinux_2_17_x86_64"), (MACOS, "cp311-cp311-macosx_11_0_arm64")],
)
def test_lock_for_two_platforms_installs_the_hosts(
    tmp_path: Path, wheels: Path, override: dict[str, Any], picked: str
) -> None:
    linux = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-manylinux_2_17_x86_64")
    macos = make_wheel(wheels, "fastcore", "1.0", "cp311-cp311-macosx_11_0_arm64")
    site = install(
        tmp_path,
        f"--find-links {wheels}\nfastcore==1.0 --hash=sha256:{linux} --hash=sha256:{macos}\n",
        override,
    )
    assert installed_tag(site, "fastcore") == picked
    assert sorted(path.name for path in site.iterdir()) == [".lock", "fastcore", "fastcore-1.0.dist-info"]


def test_an_addon_archive_never_reaches_the_installer(tmp_path: Path, wheels: Path) -> None:
    """Offline, uv would fail to fetch the codeload archive if it were handed one."""
    universal = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    site = install(
        tmp_path,
        f"--find-links {wheels}\nfreecad-sheetmetal @ {CODELOAD} --hash=sha256:{ARCHIVE_SHA}\n"
        f"purepkg==2.0 --hash=sha256:{universal}\n",
        LINUX,
    )
    assert sorted(path.name for path in site.iterdir()) == [".lock", "purepkg", "purepkg-2.0.dist-info"]


@pytest.mark.parametrize("route", ["find-links line", "wheelhouse"])
def test_a_wheel_whose_hash_the_lock_does_not_pin_is_refused(
    tmp_path: Path, wheels: Path, route: str
) -> None:
    """A wheel of the pinned name and version, for FreeCAD's tags, is refused when its sha256 isn't the pin's,
    whether the lock's ``--find-links`` line or the builder's wheelhouse is where it lies; nothing is installed. The
    same lock with the wheel's own sha256 installs it from there, so the digest alone refused it."""
    own = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    line, house = (f"--find-links {wheels}\n", None) if route == "find-links line" else ("", wheels)
    with pytest.raises(EnvironmentBuildFailure) as refused:
        install(tmp_path, f"{line}purepkg==2.0 --hash=sha256:{'d' * 64}\n", LINUX, wheelhouse=house)
    assert not isinstance(refused.value, LockAbiMismatch)
    assert refused.value.message.startswith("uv pip install ended with status 1 while it installed the lock")
    assert list(tmp_path.glob("site/purepkg*")) == []
    site = install(tmp_path, f"{line}purepkg==2.0 --hash=sha256:{own}\n", LINUX, wheelhouse=house)
    assert installed_tag(site, "purepkg") == "py3-none-any"


def test_tags_reported_by_a_stand_in_are_written_by_the_tag_script(tmp_path: Path) -> None:
    """The stand-in runs the real script: its platform comes from the script unless the test names one."""
    tags = freecad_tags(tmp_path, {})
    assert (tags.tag, tags.platform) == ("cp311", sysconfig.get_platform())
    assert json.dumps(tags.version) == "[3, 11]"

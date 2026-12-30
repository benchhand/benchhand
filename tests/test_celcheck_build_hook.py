# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand-celcheck wheel's build hook (tools/celcheck/hatch_build.py; ADR-0020, bead bhn-mol-rk7c.6): one
validated target gives the wheel's tag and Go's GOOS and GOARCH, every inherited Go setting is replaced, and only the
Go that mise.toml pins builds it, with no VCS stamp. The hook runs against a stand-in `go` that records each call;
the real build, its install and its run are `task celcheck-wheel`'s."""

from __future__ import annotations

import importlib.util
import json
import os
import struct
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest
from release_gate.pypi import WHEEL_PLATFORM_ENV, WHEEL_PLATFORMS

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "tools" / "celcheck" / "hatch_build.py"

# A stand-in `go`: it records its argv and its Go environment, answers `go env GOVERSION` with STANDIN_GOVERSION and
# writes the `-o` file of a build: for GOOS=darwin a Mach-O whose LC_BUILD_VERSION names STANDIN_MACOS (13.0, Go
# 1.27's, by default), or STANDIN_BINARY's bytes when that is set.
STANDIN_GO = """\
import json, os, pathlib, struct, sys
here = pathlib.Path(__file__).parent
with (here / "go-calls").open("a") as log:
    seen = {key: value for key, value in os.environ.items() if key.startswith(("GO", "CGO_"))}
    log.write(json.dumps({"argv": sys.argv[1:], "env": seen}) + "\\n")
if sys.argv[1:] == ["env", "GOVERSION"]:
    print(os.environ["STANDIN_GOVERSION"])
elif sys.argv[1] == "build":
    data = b"binary"
    if os.environ.get("GOOS") == "darwin":
        major, minor, patch = (int(part) for part in (os.environ.get("STANDIN_MACOS", "13.0") + ".0").split(".")[:3])
        uuid = struct.pack("<II", 0x1B, 24) + bytes(16)
        build = struct.pack("<IIIIII", 0x32, 24, 1, major << 16 | minor << 8 | patch, 26 << 16, 0)
        data = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 2, 48, 0, 0) + uuid + build
    if "STANDIN_BINARY" in os.environ:
        data = os.environ["STANDIN_BINARY"].encode()
    pathlib.Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(data)
"""


class Interface:
    """hatchling's BuildHookInterface, as far as the hook reads it: the workspace has no hatchling."""

    def __init__(self, root: str, target_name: str) -> None:
        self.root = root
        self.target_name = target_name


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """hatch_build.py, loaded the way hatchling loads it, against the stand-in interface."""
    for name in (
        "hatchling",
        "hatchling.builders",
        "hatchling.builders.hooks",
        "hatchling.builders.hooks.plugin",
    ):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    interface = types.ModuleType("hatchling.builders.hooks.plugin.interface")
    interface.BuildHookInterface = Interface  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, interface.__name__, interface)
    spec = importlib.util.spec_from_file_location("hatch_build", HOOK)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The stand-in `go`, alone on PATH, with the call log beside it."""
    folder = tmp_path / "go-bin"
    folder.mkdir()
    (folder / "go").write_text(f"#!{sys.executable}\n{STANDIN_GO}", encoding="utf-8")
    (folder / "go").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return folder / "go-calls"


def calls(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def build(hook: types.ModuleType, platform: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The hook's build data for a wheel on ``platform``."""
    monkeypatch.setattr(hook.sysconfig, "get_platform", lambda: platform)
    data: dict[str, Any] = {"shared_scripts": {}}
    builder = hook.BuildToolHook(str(HOOK.parent), "wheel")
    try:
        builder.initialize("standard", data)
    finally:
        builder.finalize("standard", data, "")
    return data


def test_the_hook_builds_with_the_go_that_mise_pins(hook: types.ModuleType) -> None:
    pinned = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"]["go"]
    assert hook.GO_VERSION == pinned


def test_an_inherited_goarch_never_picks_the_binary_under_the_wheels_tag(
    hook: types.ModuleType, go: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An x86-64 host whose environment asks Go for arm64, a newer microarchitecture, a CGO build, VCS stamping and
    # another user config file.
    monkeypatch.setenv("STANDIN_GOVERSION", f"go{hook.GO_VERSION}")
    for key in [key for key in os.environ if key.startswith(("GO", "CGO_"))]:
        monkeypatch.delenv(key)
    for key, value in {
        "GOARCH": "arm64",
        "GOOS": "darwin",
        "GOAMD64": "v4",
        "CGO_ENABLED": "1",
        "GOFLAGS": "-buildvcs=true",
        "GOENV": "/elsewhere/go.env",
        "GOMODCACHE": "/cache/mod",
    }.items():
        monkeypatch.setenv(key, value)

    data = build(hook, "linux-x86_64", monkeypatch)

    assert data["tag"] == "py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.musllinux_1_1_x86_64"
    assert data["pure_python"] is False
    version, compile_ = calls(go)
    assert version["argv"] == ["env", "GOVERSION"]
    assert compile_["argv"][:4] == ["build", "-trimpath", "-buildvcs=false", "-ldflags=-buildid="]
    for call in (version, compile_):
        assert call["env"] == {
            "GOOS": "linux",
            "GOARCH": "amd64",
            "CGO_ENABLED": "0",
            "GOTOOLCHAIN": "local",
            "GOENV": "off",
            "GOMODCACHE": "/cache/mod",
        }


@pytest.mark.parametrize("found", ["go1.27.4", "go1.28.0", "devel go1.28-abc"])
def test_a_go_other_than_the_pinned_one_builds_nothing(
    hook: types.ModuleType, go: Path, monkeypatch: pytest.MonkeyPatch, found: str
) -> None:
    monkeypatch.setenv("STANDIN_GOVERSION", found)

    with pytest.raises(hook.TargetError, match=f"go{hook.GO_VERSION}"):
        build(hook, "linux-x86_64", monkeypatch)

    assert [call["argv"][0] for call in calls(go)] == ["env"]


@pytest.mark.parametrize(
    ("platform", "machine", "target"),
    [
        (
            "linux-x86_64",
            None,
            ("manylinux_2_17_x86_64.manylinux2014_x86_64.musllinux_1_1_x86_64", "linux", "amd64"),
        ),
        (
            "linux-aarch64",
            None,
            ("manylinux_2_17_aarch64.manylinux2014_aarch64.musllinux_1_1_aarch64", "linux", "arm64"),
        ),
        ("macosx-11.0-arm64", None, ("macosx_13_0_arm64", "darwin", "arm64")),
        ("macosx-14.2-x86_64", None, ("macosx_14_2_x86_64", "darwin", "amd64")),
        # A universal2 interpreter builds one architecture, the machine's, and the tag says which.
        ("macosx-10.13-universal2", "arm64", ("macosx_13_0_arm64", "darwin", "arm64")),
        ("macosx-10.13-universal2", "x86_64", ("macosx_13_0_x86_64", "darwin", "amd64")),
    ],
)
def test_one_target_gives_the_wheels_tag_and_gos_target(
    hook: types.ModuleType, platform: str, machine: str | None, target: tuple[str, str, str]
) -> None:
    assert tuple(hook.target(platform, machine)) == target


@pytest.mark.parametrize(
    ("platform", "machine"),
    [
        ("linux-armv7l", None),
        ("linux-i686", None),
        ("win-amd64", None),
        ("macosx-11.0-ppc64", None),
        ("macosx-10.13-universal2", "ppc"),
        ("macosx-eleven-arm64", None),
        # Strict versions: int() would read each of these as a number.
        ("macosx-1_3.0-arm64", None),
        ("macosx-\u0661\u0663.0-arm64", None),
        ("macosx-13-arm64", None),
        ("macosx- 13.0-arm64", None),
    ],
)
def test_a_platform_outside_the_supported_targets_is_refused(
    hook: types.ModuleType, platform: str, machine: str | None
) -> None:
    with pytest.raises(hook.TargetError):
        hook.target(platform, machine)


def test_the_wheel_platform_variable_cross_compiles_for_the_platform_it_names(
    hook: types.ModuleType, go: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Linux x86-64 host building release.yml's Apple silicon wheel (bhn-qffyw): the variable, not the interpreter,
    # picks the tag and Go's target.
    monkeypatch.setenv("STANDIN_GOVERSION", f"go{hook.GO_VERSION}")
    monkeypatch.setenv(hook.PLATFORM_ENV, "macosx-13.0-arm64")

    data = build(hook, "linux-x86_64", monkeypatch)

    assert data["tag"] == "py3-none-macosx_13_0_arm64"
    _, compile_ = calls(go)
    assert (compile_["env"]["GOOS"], compile_["env"]["GOARCH"], compile_["env"]["CGO_ENABLED"]) == (
        "darwin",
        "arm64",
        "0",
    )


def test_the_hook_reads_the_variable_release_gate_sets_and_builds_every_release_platform(
    hook: types.ModuleType,
) -> None:
    assert hook.PLATFORM_ENV == WHEEL_PLATFORM_ENV
    release = WHEEL_PLATFORMS["benchhand-celcheck"]
    assert {platform: hook.target(platform).tag for platform in release} == release


def test_an_empty_wheel_platform_variable_is_refused_not_read_as_unset(
    hook: types.ModuleType, go: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STANDIN_GOVERSION", f"go{hook.GO_VERSION}")
    monkeypatch.setenv(hook.PLATFORM_ENV, "")

    with pytest.raises(hook.TargetError, match="set but empty"):
        build(hook, "linux-x86_64", monkeypatch)

    assert calls(go) == []


@pytest.mark.parametrize(
    ("standin", "says"),
    [
        ({"STANDIN_MACOS": "12.0"}, "needs macOS 12.0"),  # a Go whose floor is lower than the hook's
        (
            {"STANDIN_MACOS": "14.0"},
            "needs macOS 14.0",
        ),  # a Go that needs a later macOS than the wheel's tag says
        ({"STANDIN_MACOS": "13.0.1"}, "needs macOS 13.0.1"),  # a patch release past the tag's 13.0
        ({"STANDIN_BINARY": "binary"}, "not a 64-bit Mach-O"),
    ],
    ids=["older-floor", "later-than-the-tag", "later-patch", "not-mach-o"],
)
def test_a_macos_binary_whose_minimum_isnt_the_wheels_tag_ships_no_wheel(
    hook: types.ModuleType, go: Path, monkeypatch: pytest.MonkeyPatch, standin: dict[str, str], says: str
) -> None:
    # The hook reads LC_BUILD_VERSION back from the cross-built executable, on Linux as on macOS (bhn-qffyw review).
    del go
    monkeypatch.setenv("STANDIN_GOVERSION", f"go{hook.GO_VERSION}")
    monkeypatch.setenv(hook.PLATFORM_ENV, "macosx-13.0-arm64")
    for key, value in standin.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(hook.TargetError, match=says):
        build(hook, "linux-x86_64", monkeypatch)


def test_the_hook_reads_the_minimum_macos_of_a_mach_o_after_its_other_load_commands(
    hook: types.ModuleType,
) -> None:
    uuid = struct.pack("<II", 0x1B, 24) + bytes(16)
    build_version = struct.pack("<IIIIII", 0x32, 24, 1, 13 << 16 | 4 << 8 | 1, 26 << 16, 0)
    header = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 2, 48, 0, 0)
    assert hook.macho_minimum(header + uuid + build_version) == (13, 4, 1)
    with pytest.raises(hook.TargetError, match="no LC_BUILD_VERSION"):
        hook.macho_minimum(struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, 24, 0, 0) + uuid)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's tools for setup and the solver-calculix provider's accepted tools say the same thing.

``benchhand setup`` (``benchhand_core.env.solvers``) credits the versions that the provider's lookup accepts
(``providers/solver-calculix/.../catalogue.py``), asks each tool for its version the same way, finds the FreeCAD
installs in the same folder, and both name the same licence and source in what they tell the user. The provider has its
own environment, so its catalogue is read from its file, not installed.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
from benchhand_core.env.solvers import _VERSION_READS, BUNDLE_VERIFIED, BUNDLE_VERSIONS, TOOLS
from benchhand_core.freecad.host import _SYSTEMS, ROOT_VARIABLE, Host
from benchhand_core.freecad.versions import downloads, shipped

CATALOGUE = (
    Path(__file__).resolve().parents[1]
    / "providers"
    / "solver-calculix"
    / "src"
    / "benchhand_solver_calculix"
    / "catalogue.py"
)


def _catalogue():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location("solver_calculix_catalogue", CATALOGUE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_each_tool_of_setup_is_one_the_provider_accepts_at_the_same_versions_with_the_same_licence_and_source() -> (
    None
):
    accepted = {tool.name: tool for tool in _catalogue().TOOLS}
    assert sorted(tool.name for tool in TOOLS) == sorted(accepted)
    for tool in TOOLS:
        other = accepted[tool.name]
        assert (tool.title, tool.versions, tool.licence, tool.source) == (
            other.title,
            other.versions,
            other.licence,
            other.source,
        )


def test_setup_and_the_provider_ask_each_tool_for_its_version_the_same_way() -> None:
    for tool in _catalogue().TOOLS:
        args, pattern, exit_codes = _VERSION_READS[tool.name]
        assert (args, exit_codes) == (tool.version_args, tool.version_exit_codes)
        assert (pattern.pattern, pattern.flags) == (tool.version_pattern.pattern, tool.version_pattern.flags)
        assert isinstance(pattern, re.Pattern)


def test_setup_and_the_provider_name_one_folder_of_freecad_installs_for_each_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absolute override, a relative one and none: the folder whose installs setup reads is the one the provider
    reads, whichever working folder each runs in."""
    catalogue = _catalogue()
    monkeypatch.chdir(tmp_path)
    assert catalogue.FREECAD_ROOT_VARIABLE == ROOT_VARIABLE
    data = tmp_path / "data"
    for environ in ({}, {ROOT_VARIABLE: str(tmp_path / "abs")}, {ROOT_VARIABLE: "relative/installs"}):
        host = Host("linux", "x86_64", tmp_path, environ, data)
        assert host.managed_root == catalogue.freecad_root(environ, data), environ


def test_the_install_record_is_the_file_the_core_writes() -> None:
    from benchhand_core.freecad.lookup import INSTALL_RECORD  # noqa: PLC0415

    assert _catalogue().INSTALL_RECORD == INSTALL_RECORD


def test_the_provider_takes_the_tools_from_the_archives_setup_does_as_freecad_versions_toml_pins_them() -> (
    None
):
    """Setup and the provider skip the same installs: one whose record names another FreeCAD or another archive."""
    pinned = set()
    for version in BUNDLE_VERSIONS:
        entry = shipped().find(version)
        assert entry is not None
        pinned |= {(version, pin.name.value, pin.kind.value, pin.url, pin.sha256) for pin in downloads(entry)}
    bundles = {(b.version, b.platform, b.kind, b.url, b.sha256) for b in _catalogue().BUNDLES}
    assert bundles == pinned
    assert _catalogue().BUNDLE_VERIFIED == BUNDLE_VERIFIED


@pytest.mark.parametrize("system", ["linux", "darwin", "win32", "freebsd14"])
@pytest.mark.parametrize("machine", ["x86_64", "AMD64", "x64", "arm64", "aarch64", "riscv64", "i686"])
def test_the_provider_names_the_platform_of_a_machine_as_the_freecad_lookup_does(
    system: str, machine: str
) -> None:
    host = Host(_SYSTEMS.get(system, system), machine, Path("/home"), {}, Path("/data"))
    expected = None if host.platform is None else host.platform.value
    assert _catalogue().host_platform(system, machine) == expected

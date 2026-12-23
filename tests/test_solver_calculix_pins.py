# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's download pins and the solver-calculix provider's accepted tools say the same thing.

``benchhand setup`` (``benchhand_core.env.solvers``) downloads the version that the provider's lookup accepts
(``providers/solver-calculix/.../catalogue.py``), and both name the same licence and source in what they tell the
user. The provider has its own environment, so its catalogue is read from its file, not installed.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

from benchhand_core.env.solvers import _VERSION_READS, ROOT_VARIABLE, SolverHost, load_pins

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


def test_each_pinned_download_is_the_one_version_the_provider_accepts_with_the_same_licence_and_source() -> (
    None
):
    accepted = {tool.name: tool for tool in _catalogue().TOOLS}
    pinned = {pin.name: pin for pin in load_pins()}
    assert sorted(pinned) == sorted(accepted)
    for name, pin in pinned.items():
        tool = accepted[name]
        assert (pin.title, (pin.version,), pin.licence, pin.source) == (
            tool.title,
            tool.versions,
            tool.licence,
            tool.source,
        )


def test_setup_and_the_provider_ask_each_tool_for_its_version_the_same_way() -> None:
    for tool in _catalogue().TOOLS:
        args, pattern = _VERSION_READS[tool.name]
        assert args == tool.version_args
        assert (pattern.pattern, pattern.flags) == (tool.version_pattern.pattern, tool.version_pattern.flags)
        assert isinstance(pattern, re.Pattern)


def test_setup_and_the_provider_name_one_managed_folder_for_each_override(tmp_path: Path) -> None:
    """A link, an absolute override, a relative override and none: the folder setup fills is the one the provider
    reads, whichever working folder each runs in."""
    catalogue = _catalogue()
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    data = tmp_path / "data"
    assert catalogue.ROOT_VARIABLE == ROOT_VARIABLE
    for environ in (
        {},
        {ROOT_VARIABLE: str(real)},
        {ROOT_VARIABLE: str(tmp_path / "link")},
        {ROOT_VARIABLE: "relative/managed"},
        {ROOT_VARIABLE: ""},
    ):
        host = SolverHost("linux", "x86_64", environ, data)
        assert host.managed_root == catalogue.managed_root(environ, data), environ

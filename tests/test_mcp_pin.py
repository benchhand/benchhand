# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The MCP SDK is pinned exactly in the one package that serves MCP, and no other package depends on it
(spec 014 plan, Technical Context; research R10)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PYPROJECTS = sorted((REPO_ROOT / "packages").glob("*/pyproject.toml"))
MCP_REQUIREMENT = re.compile(r"^mcp(?![\w.-])")
EXACT_PIN = re.compile(r"mcp==\d+\.\d+\.\d+")
BENCHHAND_PYPROJECT = REPO_ROOT / "packages" / "benchhand" / "pyproject.toml"


def _mcp_requirements(pyproject: Path) -> list[str]:
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    requirements = list(project.get("dependencies", []))
    for group in project.get("optional-dependencies", {}).values():
        requirements.extend(group)
    return [item.replace(" ", "") for item in requirements if MCP_REQUIREMENT.match(item.strip())]


def test_the_benchhand_package_pins_mcp_exactly() -> None:
    [requirement] = _mcp_requirements(BENCHHAND_PYPROJECT)
    assert EXACT_PIN.fullmatch(requirement), requirement


def test_no_other_package_depends_on_mcp() -> None:
    others = {
        path.parent.name: found
        for path in PYPROJECTS
        if path.parent.name != "benchhand" and (found := _mcp_requirements(path))
    }
    assert others == {}


def test_the_lock_resolves_mcp_to_the_pinned_version() -> None:
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    versions = [item["version"] for item in lock["package"] if item["name"] == "mcp"]
    assert [f"mcp=={version}" for version in versions] == _mcp_requirements(BENCHHAND_PYPROJECT)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry loads from freshly built wheels installed in a clean venv, outside this checkout (spec 011, FR-070;
research R19; CWE-345). The drift check protects the source tree; this checks what a user installs. A contracts
wheel built with a generated tool loads it, and the same wheel built without one of its bundled schemas is refused.

Marked ``wheel``: the default run skips it, and CI's ``wheels`` job runs it (``task test-wheel``)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_core.middleware.registry import SCHEMA_MISSING
from contracts_gen.normalise import LiftedTool
from contracts_gen.sources import MODELS_OUT, REPO_ROOT, SCHEMAS_OUT, load_contracts
from contracts_gen.tools import write_tool_registry

PACKAGES = REPO_ROOT / "packages"
CONTRACTS_PACKAGE = PACKAGES / "benchhand-contracts"
TOOLS_DIR = Path("src") / "benchhand_contracts" / "tools"
UV = shutil.which("uv")
SMOKE_TOOL = "smoke.read"
REFUSED_EXIT = 3

# Runs in the clean venv, from a directory outside the checkout: bind a body to every entry the installed
# registry.json names and load it from the installed package. Prints the loaded tool names, or exits REFUSED_EXIT
# with each refusal's code and subject. The entries' own flags stand in for flags.yaml, which the benchhand
# package ships and this venv doesn't install.
LOAD_SCRIPT = f"""
import json
import sys

import benchhand_contracts
import benchhand_core
from benchhand_core.middleware import RegistryRefused, Surface, ToolRegistry
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER

for module in (benchhand_contracts, benchhand_core):
    assert not module.__file__.startswith(sys.argv[1]), module.__file__
entries = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
names = [entry["descriptor"]["name"] for entry in entries]
flags = {{entry["descriptor"]["flag"] for entry in entries if "flag" in entry["descriptor"]}}
try:
    registry = ToolRegistry.load(dict.fromkeys(names, lambda call: None), defined_flags=flags, enabled_flags=flags)
except RegistryRefused as refused:
    print(json.dumps([[finding.code, finding.subject] for finding in refused.findings]))
    sys.exit({REFUSED_EXIT})
print(json.dumps(sorted(registry.view(Surface.cli))))
"""


@pytest.fixture(scope="module")
def dependency_wheels(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    """The built benchhand-provider, benchhand-sdk and benchhand-core wheels."""
    assert UV is not None
    dist = tmp_path_factory.mktemp("dist")
    for package in ("benchhand-provider", "benchhand-sdk", "benchhand-core"):
        _run(dist, UV, "build", "--wheel", "--quiet", "--out-dir", dist, PACKAGES / package)
    return sorted(dist.glob("*.whl"))


def contracts_wheel(root: Path, tools: Callable[[Path], None] | None = None) -> Path:
    """The benchhand-contracts wheel, built from a copy of its source whose generated tools folder ``tools``
    rewrites, or as it is when ``tools`` is ``None``."""
    source, dist = root / "benchhand-contracts", root / "dist"
    shutil.copytree(CONTRACTS_PACKAGE, source, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if tools is not None:
        shutil.rmtree(source / TOOLS_DIR)
        tools(source / TOOLS_DIR)
    assert UV is not None
    _run(root, UV, "build", "--wheel", "--quiet", "--out-dir", dist, source)
    (wheel,) = dist.glob("*.whl")
    return wheel


def load_installed(root: Path, wheels: list[Path]) -> subprocess.CompletedProcess[str]:
    """``LOAD_SCRIPT``'s run in a clean venv with ``wheels`` installed."""
    assert UV is not None
    venv = root / "venv"
    _run(root, UV, "venv", "--quiet", "--python", sys.executable, venv)
    python = venv / "bin" / "python"
    _run(root, UV, "pip", "install", "--quiet", "--python", python, *wheels)
    outside = root / "elsewhere"
    outside.mkdir()
    return subprocess.run(
        [python, "-c", LOAD_SCRIPT, str(REPO_ROOT)],
        cwd=outside,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def write_smoke_registry(folder: Path) -> None:
    """The generator's registry and bundles for one read tool over the ``NoArguments`` and ``NoPayload``
    contracts, built from the packaged contracts."""
    descriptor = ToolDescriptor(
        name=SMOKE_TOOL,
        title=SMOKE_TOOL,
        description="The installed-registry smoke tool.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    ).model_dump(mode="json", exclude_none=True)
    tool = LiftedTool("tool/descriptor.schema.json", "NoArguments", descriptor, "#/$defs/NoPayload")
    write_tool_registry([tool], load_contracts(REPO_ROOT / SCHEMAS_OUT), REPO_ROOT / MODELS_OUT, folder)


def without_output_schema(folder: Path) -> None:
    write_smoke_registry(folder)
    (folder / f"{SMOKE_TOOL}.output.schema.json").unlink()


def _clean_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}


def _run(cwd: Path, *command: str | Path) -> None:
    result = subprocess.run(command, cwd=cwd, env=_clean_env(), capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"{command}:\n{result.stdout}{result.stderr}"


@pytest.mark.wheel
@pytest.mark.xdist_group("installed-registry")
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_shipped_registry_loads_from_freshly_built_wheels(
    dependency_wheels: list[Path], tmp_path: Path
) -> None:
    shipped = json.loads((CONTRACTS_PACKAGE / TOOLS_DIR / "registry.json").read_text())["tools"]

    result = load_installed(tmp_path, [contracts_wheel(tmp_path), *dependency_wheels])

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == sorted(entry["descriptor"]["name"] for entry in shipped)


@pytest.mark.wheel
@pytest.mark.xdist_group("installed-registry")
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_wheel_with_a_generated_tool_loads_it(dependency_wheels: list[Path], tmp_path: Path) -> None:
    result = load_installed(tmp_path, [contracts_wheel(tmp_path, write_smoke_registry), *dependency_wheels])

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == [SMOKE_TOOL]


@pytest.mark.wheel
@pytest.mark.xdist_group("installed-registry")
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_wheel_missing_a_bundled_schema_is_refused(dependency_wheels: list[Path], tmp_path: Path) -> None:
    result = load_installed(tmp_path, [contracts_wheel(tmp_path, without_output_schema), *dependency_wheels])

    assert result.returncode == REFUSED_EXIT, result.stdout + result.stderr
    assert json.loads(result.stdout) == [[SCHEMA_MISSING, SMOKE_TOOL]]

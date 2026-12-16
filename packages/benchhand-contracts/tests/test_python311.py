# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-contracts installs and imports under Python 3.11, the floor of benchhand-provider, which depends on
it: a provider loads the generated models under its own interpreter, such as FreeCAD 1.1.4's Python 3.11 (spec
015, X10). One copy of the generated shapes serves both floors (ADR-0017)."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PROVIDER_DIR = PACKAGE_DIR.parent / "benchhand-provider"
SOURCE = PACKAGE_DIR / "src" / "benchhand_contracts"
UV = shutil.which("uv")

# Runs in the fresh Python 3.11 venv, from a directory outside the checkout. It imports every module of both
# installed packages and prints their names, then validates a packaged example through a generated model.
IMPORT_SCRIPT = """
import importlib
import json
import pkgutil
import sys
from importlib.resources import files

assert sys.version_info[:2] == (3, 11), sys.version
import benchhand_contracts
import benchhand_provider

for package in (benchhand_contracts, benchhand_provider):
    assert not package.__file__.startswith(sys.argv[1]), package.__file__
    print(package.__name__)
    for module in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
        importlib.import_module(module.name)
        print(module.name)

from benchhand_contracts import validate
from benchhand_contracts.models.provider import manifest_schema

contracts = "https://benchhand.github.io/benchhand/contracts"
manifest = json.loads((files("benchhand_contracts") / "schemas" / "provider" / "manifest.schema.json").read_text())
validate(f"{contracts}/provider/manifest.schema.json", manifest["examples"][0])
manifest_schema.Manifest.model_validate(manifest["examples"][0])
"""


def _module_names(source: Path, package: str) -> set[str]:
    """The dotted name of every module in the source tree ``source`` of ``package``."""
    names = set()
    for path in source.rglob("*.py"):
        parts = path.relative_to(source).with_suffix("").parts
        names.add(
            ".".join((package, *parts[:-1])) if parts[-1] == "__init__" else ".".join((package, *parts))
        )
    return names


def test_no_module_of_benchhand_contracts_uses_syntax_newer_than_python_3_11() -> None:
    newer = []
    for path in sorted(SOURCE.rglob("*.py")):
        try:
            ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=(3, 11))
        except SyntaxError as error:
            newer.append(f"{path.relative_to(PACKAGE_DIR)}:{error.lineno}: {error.msg}")
    assert newer == []


def test_benchhand_contracts_declares_the_python_floor_of_benchhand_provider() -> None:
    contracts = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    provider = tomllib.loads((PROVIDER_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert contracts["requires-python"] == ">=3.11"
    assert provider["requires-python"] == ">=3.11"
    assert provider["dependencies"] == ["benchhand-contracts", "msgspec>=0.23"]


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_benchhand_provider_installs_with_benchhand_contracts_and_imports_every_module_on_python_3_11(
    tmp_path: Path,
) -> None:
    assert UV is not None
    dist, venv = tmp_path / "dist", tmp_path / "venv"
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}

    def run(*command: str | Path) -> str:
        result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
        assert result.returncode == 0, f"{command}:\n{result.stdout}{result.stderr}"
        return result.stdout

    for package in (PACKAGE_DIR, PROVIDER_DIR):
        run(UV, "build", "--wheel", "--quiet", "--out-dir", dist, package)
    # uv finds an installed Python 3.11 or downloads one, as the wheels job in CI does.
    run(UV, "venv", "--quiet", "--python", "3.11", venv)
    python = venv / "bin" / "python"
    run(UV, "pip", "install", "--quiet", "--python", python, *dist.glob("*.whl"))
    imported = set(run(python, "-c", IMPORT_SCRIPT, PACKAGE_DIR.parents[1]).split())
    # The recursion limit cuts a deep body inside the fallback decoder only on 3.11, so the sweep runs there.
    cutoff = run(python, PROVIDER_DIR / "tests" / "recursion_cutoff.py")
    assert "recursion cutoff ok" in cutoff, cutoff
    expected = _module_names(SOURCE, "benchhand_contracts")
    expected |= _module_names(PROVIDER_DIR / "src" / "benchhand_provider", "benchhand_provider")
    assert imported == expected
    assert {"benchhand_contracts.models.provider.manifest_schema", "benchhand_provider.provider"} <= imported

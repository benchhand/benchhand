# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-sdk's distribution (spec 016, FR-054; research R15): MPL-2.0 with PyPI metadata and no dependency of
its own, and benchhand depends on it. The wheel's signature listing is generated when the wheel is built, so an
installed wheel's listing is its own functions' even when the committed one is stale."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
PACKAGES = PACKAGE.parent

DRAFT = (
    "from __future__ import annotations\n"
    '__all__ = ["printed_thread"]\n'
    '__kernels__ = ("build123d",)\n'
    "def printed_thread(diameter_mm: float, pitch_mm: float, *, profile: str) -> object:\n"
    '    """A printed thread."""\n'
)
"""A public module the committed listing doesn't name."""

# Runs in the fresh venv, from outside the checkout: the installed listing is what the installed SDK's functions
# give, and it prints the functions it names.
INSTALLED_LISTING = """
import json, sys
from importlib.resources import files
import benchhand_sdk
from benchhand_sdk import describe
assert not benchhand_sdk.__file__.startswith(sys.argv[1]), benchhand_sdk.__file__
shipped = (files("benchhand_sdk") / "describe.json").read_bytes()
assert shipped == describe.render(), shipped.decode()
print(json.dumps([[entry["module"], entry["name"]] for entry in json.loads(shipped)["functions"]]))
"""


def _run(cwd: Path, *command: str | Path) -> str:
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}
    result = subprocess.run(
        command, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=300
    )
    assert result.returncode == 0, f"{command}:\n{result.stdout}{result.stderr}"
    return result.stdout


def test_the_wheel_of_benchhand_sdk_says_mpl_2_0_and_lists_no_dependency(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    assert uv is not None
    subprocess.run(
        [uv, "build", "--wheel", "--quiet", "--out-dir", str(tmp_path), str(PACKAGE)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    (wheel,) = tmp_path.glob("*.whl")
    assert wheel.name == "benchhand_sdk-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read("benchhand_sdk-0.0.0.dist-info/METADATA").decode("utf-8")
        names = archive.namelist()
    headers = metadata.split("\n\n", 1)[0].splitlines()
    assert "Name: benchhand-sdk" in headers
    assert "License-Expression: MPL-2.0" in headers
    assert "License-File: LICENSE" in headers
    assert "Requires-Python: >=3.11" in headers
    assert "Classifier: License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)" in headers
    assert (
        "Project-URL: Source, https://github.com/benchhand/benchhand-next/tree/main/packages/benchhand-sdk"
        in headers
    )
    assert [line for line in headers if line.startswith("Requires-Dist:")] == []
    assert metadata.split("\n\n", 1)[1].startswith("# benchhand-sdk\n")
    assert "benchhand_sdk-0.0.0.dist-info/licenses/LICENSE" in names
    assert {
        "benchhand_sdk/__init__.py",
        "benchhand_sdk/_occ.py",
        "benchhand_sdk/components.py",
        "benchhand_sdk/describe.json",
        "benchhand_sdk/describe.py",
        "benchhand_sdk/fillets.py",
        "benchhand_sdk/fonts.py",
        "benchhand_sdk/holes.py",
        "benchhand_sdk/safe.py",
        "benchhand_sdk/threads.py",
        "benchhand_sdk/warnings.py",
    } <= set(names)


def test_benchhand_and_benchhand_kernel_depend_on_benchhand_sdk() -> None:
    for project in (PACKAGES / "benchhand", PACKAGES.parent / "providers" / "kernel"):
        declared = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
        assert "benchhand-sdk" in declared["project"]["dependencies"], project.name
        assert declared["tool"]["uv"]["sources"]["benchhand-sdk"] == {"workspace": True}, project.name


@pytest.mark.wheel
def test_an_installed_wheel_lists_the_functions_it_ships_though_the_committed_listing_is_stale(
    tmp_path: Path,
) -> None:
    uv = shutil.which("uv")
    assert uv is not None
    source = tmp_path / "benchhand-sdk"
    shutil.copytree(PACKAGE, source, ignore=shutil.ignore_patterns("tests", "__pycache__", ".venv", "dist"))
    (source / "src" / "benchhand_sdk" / "threads_draft.py").write_text(DRAFT, encoding="utf-8")
    assert "threads_draft" not in (source / "src" / "benchhand_sdk" / "describe.json").read_text(
        encoding="utf-8"
    )
    dist, venv = tmp_path / "dist", tmp_path / "venv"
    _run(tmp_path, uv, "build", "--wheel", "--quiet", "--out-dir", dist, source)
    _run(tmp_path, uv, "venv", "--quiet", "--python", sys.executable, venv)
    python = venv / "bin" / "python"
    _run(tmp_path, uv, "pip", "install", "--quiet", "--python", python, *dist.glob("*.whl"))

    listed = json.loads(_run(tmp_path, python, "-c", INSTALLED_LISTING, str(PACKAGE.parents[1])))

    assert listed == [
        ["benchhand_sdk.components", "bind"],
        ["benchhand_sdk.components", "check_points"],
        ["benchhand_sdk.components", "overlaps"],
        ["benchhand_sdk.components", "solids"],
        ["benchhand_sdk.fillets", "fillet_edge"],
        ["benchhand_sdk.fonts", "font_path"],
        ["benchhand_sdk.guards", "mm3"],
        ["benchhand_sdk.holes", "bore_walls"],
        ["benchhand_sdk.holes", "holes"],
        ["benchhand_sdk.report", "collected"],
        ["benchhand_sdk.report", "report"],
        ["benchhand_sdk.report", "reset"],
        ["benchhand_sdk.safe", "safe_cut"],
        ["benchhand_sdk.safe", "safe_fuse"],
        ["benchhand_sdk.safe", "safe_intersect"],
        ["benchhand_sdk.threads", "printed_thread"],
        ["benchhand_sdk.threads_draft", "printed_thread"],
        ["benchhand_sdk.warnings", "carry_warnings"],
        ["benchhand_sdk.warnings", "clear"],
        ["benchhand_sdk.warnings", "collect_warnings"],
        ["benchhand_sdk.warnings", "collecting"],
        ["benchhand_sdk.warnings", "record"],
        ["benchhand_sdk.warnings", "recorded"],
    ]

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-sdk's distribution (spec 016, FR-054; research R15): MPL-2.0 with PyPI metadata and no dependency of
its own, and benchhand depends on it."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
PACKAGES = PACKAGE.parent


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

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A tree with a package of every PyPI project of benchhand, and the wheels and sdists a release of it builds.

The release tests (test_release_pypi.py, test_release_workflows.py) check the PyPI inventory against it, since the
repository's own tree doesn't yet have a package of every project (docs/release/candidates.md, "Known gaps").
"""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile
from pathlib import Path

from release_gate.pypi import PROJECTS

WORKSPACE = (
    "benchhand",
    "benchhand-core",
    "benchhand-contracts",
    "benchhand-sdk",
    "benchhand-provider",
    "benchhand-kernel",
    "benchhand-freecad",
)
OWN_VERSIONS = {
    "benchhand-celcheck": "1.0.0",
    "benchhand-flatmat": "1.1.0",
    "benchhand-solver-calculix": "0.1.0",
    "benchhand-topopt-scikit": "1.0.0",
    "benchhand-dynamics-mujoco": "1.0.0",
}
"""The projects built from a folder of their own, each at the version its pyproject.toml gives."""


def write_tree(root: Path, without: str | None = None) -> Path:
    """A tree at `root` with a pyproject.toml for every project of PROJECTS but `without`, the workspace members at
    the placeholder version, as committed."""
    members = ", ".join(f'"{PROJECTS[name].as_posix()}"' for name in WORKSPACE)
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(f"[tool.uv.workspace]\nmembers = [{members}]\n", encoding="utf-8")
    for name, folder in PROJECTS.items():
        if name == without:
            continue
        (root / folder).mkdir(parents=True, exist_ok=True)
        version = OWN_VERSIONS.get(name, "0.0.0")
        text = f'[project]\nname = "{name}"\nversion = "{version}"\ndependencies = []\n'
        (root / folder / "pyproject.toml").write_text(text, encoding="utf-8")
    return root


# Fixed times, so the same project and version always give the same bytes, as a reproducible build does.
def wheel_bytes(name: str, version: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as wheel:
        member = zipfile.ZipInfo(
            f"{name.replace('-', '_')}-{version}.dist-info/METADATA", (1980, 1, 1, 0, 0, 0)
        )
        wheel.writestr(member, f"Name: {name}\nVersion: {version}\n")
    return buffer.getvalue()


def sdist_bytes(name: str, version: str) -> bytes:
    buffer, info = io.BytesIO(), f"Name: {name}\nVersion: {version}\n".encode()
    with (
        gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as packed,
        tarfile.open(fileobj=packed, mode="w") as sdist,
    ):
        member = tarfile.TarInfo(f"{name.replace('-', '_')}-{version}/PKG-INFO")
        member.size = len(info)
        sdist.addfile(member, io.BytesIO(info))
    return buffer.getvalue()


def project_files(name: str, version: str, folder: str = "dist") -> dict[str, bytes]:
    """The wheel and the sdist of `name` at `version`, by their path under `folder`."""
    stem = name.replace("-", "_")
    return {
        f"{folder}/{stem}-{version}-py3-none-any.whl": wheel_bytes(name, version),
        f"{folder}/{stem}-{version}.tar.gz": sdist_bytes(name, version),
    }


def release_files(version: str, without: str | None = None, folder: str = "dist") -> dict[str, bytes]:
    """The wheels and sdists a release at `version` builds from write_tree's tree: the workspace members at
    `version`, the others at their own."""
    files: dict[str, bytes] = {}
    for name in PROJECTS:
        if name != without:
            files |= project_files(name, OWN_VERSIONS.get(name, version), folder)
    return files


def put(root: Path, files: dict[str, bytes]) -> None:
    for path, data in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)

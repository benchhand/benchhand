# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release tags, version stamping and the dist check (tools/release/release_gate/tags.py and dist.py)."""

from __future__ import annotations

import io
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
from contracts_gen.breaking import last_release_tag
from release_gate.dist import check_dist, stamp, stamp_text, workspace_packages
from release_gate.tags import RC, STABLE, parse_tag

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {"benchhand", "benchhand-core"}


# --- tags ---


@pytest.mark.parametrize(
    ("name", "kind", "version", "prerelease"),
    [
        ("rc/v0.3.0-rc.1", RC, "0.3.0rc1", True),
        ("rc/v1.20.3-rc.10", RC, "1.20.3rc10", True),
        ("v0.3.0", STABLE, "0.3.0", False),
    ],
)
def test_a_tag_gives_its_python_version(name: str, kind: str, version: str, prerelease: bool) -> None:
    tag = parse_tag(name)
    assert (tag.kind, tag.python_version, tag.prerelease) == (kind, version, prerelease)


@pytest.mark.parametrize(
    "name",
    [
        "rc/v0.3.0-rc.0",
        "rc/v0.3.0-rc.01",
        "rc/v0.03.0-rc.1",
        "v0.3",
        "v0.3.0-rc.1",
        "refs/tags/v0.3.0",
        "0.3.0",
        "",
    ],
)
def test_anything_else_is_not_a_release_tag(name: str) -> None:
    with pytest.raises(ValueError, match="neither"):
        parse_tag(name)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_a_candidate_tag_never_becomes_the_breaking_change_baseline(tmp_path: Path) -> None:
    # contracts_gen compares the contracts with the nearest `v*` tag. A candidate tag sits on a newer commit, and the
    # baseline must stay the last stable release.
    _git(tmp_path, "init", "-q")
    for name in ("one", "two"):
        _git(
            tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", name
        )
        _git(tmp_path, "tag", "v0.3.0" if name == "one" else "rc/v0.4.0-rc.1")
    assert last_release_tag(tmp_path) == "v0.3.0"


# --- stamping ---


PYPROJECT = """[project]
name = "benchhand"
version = "0.0.0"
dependencies = [
  "benchhand-core",
  "pyyaml>=6.0",
]

[tool.uv.sources]
benchhand-core = { workspace = true }
"""


def test_stamping_sets_the_version_and_pins_each_workspace_dependency() -> None:
    stamped = stamp_text(PYPROJECT, "0.3.0rc1", PACKAGES)
    assert 'version = "0.3.0rc1"' in stamped
    assert '"benchhand-core==0.3.0rc1"' in stamped
    assert '"pyyaml>=6.0"' in stamped
    assert "benchhand-core = { workspace = true }" in stamped


def test_stamping_refuses_a_version_that_is_not_the_placeholder() -> None:
    with pytest.raises(ValueError, match="not '0.0.0'"):
        stamp_text(PYPROJECT.replace("0.0.0", "0.2.0"), "0.3.0rc1", PACKAGES)


def test_the_workspace_stamps_every_package_and_nothing_else(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for package in (ROOT / "packages").iterdir():
        if (package / "pyproject.toml").is_file():
            (tmp_path / "packages" / package.name).mkdir(parents=True)
            source = (package / "pyproject.toml").read_text(encoding="utf-8")
            (tmp_path / "packages" / package.name / "pyproject.toml").write_text(source, encoding="utf-8")
    written = stamp(tmp_path, "0.3.0rc1")
    assert {path.parent.name for path in written} == {
        p.name for p in (ROOT / "packages").iterdir() if p.is_dir()
    }
    assert '"benchhand-core==0.3.0rc1"' in (tmp_path / "packages/benchhand/pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert 'version = "0.0.0"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert set(workspace_packages(ROOT)) >= {"benchhand", "benchhand-core", "benchhand-contracts"}


# --- the dist check ---


def _metadata(name: str, version: str, requires: list[str]) -> str:
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    return "\n".join(lines + [f"Requires-Dist: {r}" for r in requires]) + "\n"


def _wheel(dist: Path, name: str, version: str, requires: list[str]) -> None:
    stem = f"{name.replace('-', '_')}-{version}"
    with zipfile.ZipFile(dist / f"{stem}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", _metadata(name, version, requires))


def _sdist(dist: Path, name: str, version: str) -> None:
    stem = f"{name.replace('-', '_')}-{version}"
    data = _metadata(name, version, []).encode()
    with tarfile.open(dist / f"{stem}.tar.gz", "w:gz") as sdist:
        info = tarfile.TarInfo(f"{stem}/PKG-INFO")
        info.size = len(data)
        sdist.addfile(info, io.BytesIO(data))


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A directory holding a right release of the two packages."""
    _wheel(tmp_path, "benchhand", "0.3.0rc1", ["benchhand-core==0.3.0rc1", "pyyaml>=6.0"])
    _wheel(tmp_path, "benchhand-core", "0.3.0rc1", ["pyyaml>=6.0"])
    for name in PACKAGES:
        _sdist(tmp_path, name, "0.3.0rc1")
    (tmp_path / ".gitignore").write_text("*\n", encoding="utf-8")
    return tmp_path


def test_a_right_release_directory_passes(dist: Path) -> None:
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == []


def test_a_wheel_of_another_version_fails(dist: Path) -> None:
    assert check_dist(dist, "0.3.0", PACKAGES) != []
    assert "benchhand_core-0.3.0rc1.tar.gz: version 0.3.0rc1, not 0.3.0" in check_dist(
        dist, "0.3.0", PACKAGES
    )


def test_an_unpinned_workspace_dependency_fails(dist: Path) -> None:
    _wheel(dist, "benchhand", "0.3.0rc1", ["benchhand-core", "pyyaml>=6.0"])
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == [
        "benchhand-0.3.0rc1-py3-none-any.whl: 'benchhand-core' is not pinned to ==0.3.0rc1"
    ]


def test_a_missing_sdist_or_a_stray_file_fails(dist: Path) -> None:
    (dist / "benchhand_core-0.3.0rc1.tar.gz").unlink()
    (dist / "notes.txt").write_text("", encoding="utf-8")
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == [
        "notes.txt: neither a wheel nor an sdist",
        "benchhand-core: expected one wheel and one sdist, found ['wheel']",
    ]


def test_a_wheel_of_a_package_outside_the_workspace_fails(dist: Path) -> None:
    _wheel(dist, "benchhand-extra", "0.3.0rc1", [])
    assert (
        "benchhand_extra-0.3.0rc1-py3-none-any.whl: benchhand-extra is not a workspace package"
        in check_dist(dist, "0.3.0rc1", PACKAGES)
    )

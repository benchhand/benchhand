# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stamp a release version into the workspace packages, and check the built distributions.

The committed ``packages/*/pyproject.toml`` keep ``version = "0.0.0"``. A release run stamps the tag's version into
its own checkout before ``uv build``, and pins each dependency on another workspace package to that exact
version, so a built ``benchhand`` wheel can only be installed with the ``benchhand-core`` wheel of the same
release, never with a same-named package from an index (none of these names is registered on PyPI).
"""

from __future__ import annotations

import re
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

PLACEHOLDER = "0.0.0"
# A METADATA or PKG-INFO file is a few kilobytes; a larger one is refused rather than read.
_METADATA_CAP = 1 << 20


def workspace_packages(root: Path) -> dict[str, Path]:
    """Each workspace member's project name and its pyproject.toml, from the root's [tool.uv.workspace]."""
    workspace = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    members = workspace["tool"]["uv"]["workspace"]["members"]
    packages: dict[str, Path] = {}
    for pattern in members:
        for pyproject in sorted(root.glob(f"{pattern}/pyproject.toml")):
            name = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"]
            packages[name] = pyproject
    return packages


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def stamp_text(text: str, version: str, internal: set[str]) -> str:
    """`text` (a pyproject.toml) with its version set to `version` and each bare dependency on an `internal`
    package pinned to it. Raises ValueError unless the version was the placeholder and the result reads back."""
    project = tomllib.loads(text)["project"]
    if project.get("version") != PLACEHOLDER:
        raise ValueError(f"{project.get('name')}: version is {project.get('version')!r}, not {PLACEHOLDER!r}")
    stamped, count = re.subn(
        rf'^version = "{re.escape(PLACEHOLDER)}"$', f'version = "{version}"', text, count=1, flags=re.M
    )
    if count != 1:
        raise ValueError(f'{project["name"]}: no `version = "{PLACEHOLDER}"` line to stamp')
    for dependency in project.get("dependencies", []):
        if _normalise(dependency) in internal:
            stamped = stamped.replace(f'"{dependency}"', f'"{dependency}=={version}"', 1)
    check = tomllib.loads(stamped)["project"]
    pinned = [d for d in check.get("dependencies", []) if _normalise(d.split("==")[0]) in internal]
    if check["version"] != version or any(not d.endswith(f"=={version}") for d in pinned):
        raise ValueError(f"{project['name']}: the stamped file doesn't read back as {version}")
    return stamped


def stamp(root: Path, version: str) -> list[Path]:
    """Stamp every workspace package under `root`; returns the files written."""
    packages = workspace_packages(root)
    internal = {_normalise(name) for name in packages}
    texts = {
        path: stamp_text(path.read_text(encoding="utf-8"), version, internal) for path in packages.values()
    }
    for path, text in texts.items():  # every file is checked before any is written
        path.write_text(text, encoding="utf-8")
    return list(texts)


def _metadata(raw: bytes, what: str) -> tuple[str, str, list[str]]:
    message = BytesParser().parsebytes(raw)
    name, version = message.get("Name"), message.get("Version")
    if not name or not version:
        raise ValueError(f"{what}: metadata names no Name or Version")
    return name, version, message.get_all("Requires-Dist") or []


def _read_capped(data: bytes | None, what: str) -> bytes:
    if data is None or len(data) > _METADATA_CAP:
        raise ValueError(f"{what}: metadata missing or over {_METADATA_CAP} bytes")
    return data


def wheel_metadata(path: Path) -> tuple[str, str, list[str]]:
    with zipfile.ZipFile(path) as wheel:
        names = [n for n in wheel.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
        if len(names) != 1 or wheel.getinfo(names[0]).file_size > _METADATA_CAP:
            raise ValueError(f"{path.name}: expected one .dist-info/METADATA")
        return _metadata(wheel.read(names[0]), path.name)


def sdist_metadata(path: Path) -> tuple[str, str, list[str]]:
    with tarfile.open(path, "r:gz") as sdist:
        members = [m for m in sdist.getmembers() if re.fullmatch(r"[^/]+/PKG-INFO", m.name) and m.isfile()]
        if len(members) != 1 or members[0].size > _METADATA_CAP:
            raise ValueError(f"{path.name}: expected one top-level PKG-INFO")
        handle = sdist.extractfile(members[0])
        return _metadata(_read_capped(handle.read() if handle else None, path.name), path.name)


def _pin_problems(what: str, requires: list[str], version: str, internal: set[str]) -> list[str]:
    problems = []
    for requirement in requires:
        name = _normalise(re.split(r"[ ;<>=!~\[(]", requirement, maxsplit=1)[0])
        if name in internal and requirement.replace(" ", "") != f"{name}=={version}":
            problems.append(f"{what}: {requirement!r} is not pinned to =={version}")
    return problems


def _artifact_problems(path: Path, version: str, internal: set[str]) -> tuple[str | None, list[str]]:
    """The project an artifact is of, and what is wrong with it."""
    try:
        reader = wheel_metadata if path.suffix == ".whl" else sdist_metadata
        name, found, requires = reader(path)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, tarfile.TarError) as err:
        return None, [f"{path.name}: unreadable ({err})"]
    problems = [] if found == version else [f"{path.name}: version {found}, not {version}"]
    if _normalise(name) not in internal:
        problems.append(f"{path.name}: {name} is not a workspace package")
    return _normalise(name), problems + _pin_problems(path.name, requires, version, internal)


def check_dist(dist: Path, version: str, packages: set[str]) -> list[str]:
    """What is wrong with `dist`: it must hold exactly one wheel and one sdist of each package, nothing else, each
    at `version` and pinning the other packages to it. An empty list means the directory is right."""
    internal = {_normalise(name) for name in packages}
    problems: list[str] = []
    seen: dict[str, list[str]] = {}
    for path in sorted(dist.iterdir()):
        if path.name == ".gitignore":  # uv build writes one into its output directory
            continue
        if path.suffix != ".whl" and not path.name.endswith(".tar.gz"):
            problems.append(f"{path.name}: neither a wheel nor an sdist")
            continue
        name, found = _artifact_problems(path, version, internal)
        problems += found
        if name is not None:
            seen.setdefault(name, []).append("wheel" if path.suffix == ".whl" else "sdist")
    for name in sorted(internal):
        if sorted(seen.get(name, [])) != ["sdist", "wheel"]:
            problems.append(f"{name}: expected one wheel and one sdist, found {sorted(seen.get(name, []))}")
    return problems

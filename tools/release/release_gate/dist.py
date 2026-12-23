# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stamp a release version into the workspace packages, and check the built distributions.

The committed ``packages/*/pyproject.toml`` keep ``version = "0.0.0"``. A release run stamps the tag's version into
its own checkout before ``uv build``, and pins each dependency on another workspace package to that exact
version, so a built ``benchhand`` wheel can only be installed with the ``benchhand-core`` wheel of the same
release, never with a same-named package from an index (none of these names is registered on PyPI).

The FreeCAD provider's built-in manifest, package data of ``benchhand-core``, is stamped with its provider project,
``benchhand-freecad`` (spec 015, FR-060): its ``version``, and its lock's pins of the workspace packages that run
under FreeCAD, each set to the version and the sha256 of its wheel, built from the stamped checkout. The wheels are
reproducible, so ``uv build --all-packages`` gives the same bytes, and ``check_freecad_dist`` checks that the built
``benchhand-core`` wheel's manifest and lock agree with the built wheels.

The sheet-flatmat provider's built-in manifest and lock are stamped too (design-v8.7 §6 Sheet metal, C-15). Its
distribution, ``benchhand-flatmat``, is a uv project of its own outside the workspace, at a version of its own that
the stamp leaves as it is; the lock's pins of ``benchhand-contracts`` and ``benchhand-provider`` are set to the
release version, and each of the three pins to the sha256 of its wheel. ``check_flatmat_dist`` checks the built
``benchhand-core`` wheel's sheet-flatmat manifest and lock against the built wheels, and ``check_dist`` takes the
``benchhand-flatmat`` wheel and sdist at that version, as it takes each PyPI project built from a folder of its own.

Before it writes anything, ``stamp`` refuses a lock whose bytes don't hash to the sha256 the manifest's
``[environment.lock]`` declares, so a changed lock is never blessed with a new digest. ``check_freecad_dist`` reads
the lock with the runtime's own parser (``benchhand_core.freecad.lock.read_lock``), so it needs ``benchhand-core``
importable; ``python -m release_gate check-dist`` runs itself under ``uv run`` in the workspace when it isn't.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from collections.abc import Callable
from email.parser import BytesParser
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the runtime's types; benchhand_core imports only in the workspace (check_freecad_dist)
    from benchhand_core.providers.environments.key import ResolvedDistribution

PLACEHOLDER = "0.0.0"
FREECAD_PROJECT = "benchhand-freecad"
FREECAD_BUILTIN = "benchhand_core/providers/builtin/freecad"
"""The FreeCAD provider's built-in folder, inside the ``benchhand-core`` package and its wheel."""
CORE_SOURCE = Path("packages/benchhand-core/src")
MANIFEST_FILE = "benchhand-provider.toml"
LOCK_FILE = "requirements.lock"
WHEEL_BUILD_TIMEOUT_S = 600
FLATMAT_PROJECT = "benchhand-flatmat"
FLATMAT_FOLDER = Path("providers/sheet-flatmat")
FLATMAT_BUILTIN = "benchhand_core/providers/builtin/sheet-flatmat"
"""The sheet-flatmat provider's built-in folder, inside the ``benchhand-core`` package and its wheel."""
FLATMAT_LOCK_FILE = "requirements.txt"
FLATMAT_PINS = ("benchhand-contracts", "benchhand-flatmat", "benchhand-provider")
"""benchhand's own distributions the sheet-flatmat lock pins, as ``benchhand_core.freecad.workspace`` names them."""
_LOCK_PIN = re.compile(
    r"^(?P<name>[a-z][a-z0-9-]*)==(?P<version>\S+) --hash=sha256:(?P<sha256>[0-9a-f]{64})$", re.M
)
FREECAD_PINS = ("benchhand-contracts", "benchhand-freecad", "benchhand-provider")
"""The workspace packages the FreeCAD lock pins (FR-060), as ``benchhand_core.freecad.lock`` names them."""
_UNREADABLE = (OSError, ValueError, KeyError, UnicodeDecodeError, zipfile.BadZipFile, tomllib.TOMLDecodeError)
WheelSha256 = Callable[[Path, str], str]
"""The sha256 of the wheel of the workspace package named, built from the checkout at the path."""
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


def stamp(root: Path, version: str, *, wheel_sha256: WheelSha256 | None = None) -> list[Path]:
    """Stamp every workspace package under `root`, and the FreeCAD provider's manifest and lock when `root` has
    them; returns the files written. `wheel_sha256` gives the lock each pinned wheel's sha256, by default from a
    ``uv build`` of the stamped checkout."""
    packages = workspace_packages(root)
    internal = {_normalise(name) for name in packages}
    texts = {
        path: stamp_text(path.read_text(encoding="utf-8"), version, internal) for path in packages.values()
    }
    builtin = root / CORE_SOURCE / FREECAD_BUILTIN
    manifest = builtin / MANIFEST_FILE
    flatmat = root / CORE_SOURCE / FLATMAT_BUILTIN
    if manifest.is_file():
        texts[manifest] = stamp_manifest_version(manifest.read_text(encoding="utf-8"), version)
        declared_lock_sha256(builtin)  # refused before any file is written
        lock_pins(_read(builtin / LOCK_FILE), internal)
    if (flatmat / MANIFEST_FILE).is_file():
        declared_lock_sha256(flatmat, FLATMAT_LOCK_FILE, "sheet-flatmat")
        flatmat_lock_lines(_read(flatmat / FLATMAT_LOCK_FILE), flatmat_version(root), PLACEHOLDER)
    for path, text in texts.items():  # every file is checked before any is written
        path.write_text(text, encoding="utf-8")
    written = list(texts)
    if manifest.is_file():
        stamp_freecad_lock(root, builtin, version, wheel_sha256 or built_wheel_sha256)
        written.append(builtin / LOCK_FILE)
    if (flatmat / MANIFEST_FILE).is_file():
        stamp_flatmat_lock(root, flatmat, version, wheel_sha256 or built_wheel_sha256)
        written += [flatmat / MANIFEST_FILE, flatmat / FLATMAT_LOCK_FILE]
    return written


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def stamp_manifest_version(text: str, version: str) -> str:
    """The FreeCAD manifest `text` with its version set to `version`, as its provider project's is."""
    found = tomllib.loads(text).get("version")
    if found != PLACEHOLDER:
        raise ValueError(f"the FreeCAD manifest's version is {found!r}, not {PLACEHOLDER!r}")
    stamped = re.sub(
        rf'^version = "{re.escape(PLACEHOLDER)}"$', f'version = "{version}"', text, count=1, flags=re.M
    )
    if tomllib.loads(stamped).get("version") != version:
        raise ValueError(f"the stamped FreeCAD manifest doesn't read back as {version}")
    return stamped


def declared_lock_sha256(builtin: Path, lock_file: str = LOCK_FILE, what: str = "FreeCAD") -> str:
    """The sha256 the ``what`` manifest's ``[environment.lock]`` declares. Refuses a lock path other than
    ``lock_file``, and a lock whose bytes have another sha256: stamping never blesses a changed lock."""
    declared = tomllib.loads(_read(builtin / MANIFEST_FILE)).get("environment", {}).get("lock", {})
    if declared.get("path") != lock_file:
        raise ValueError(f"the {what} manifest's lock path is {declared.get('path')!r}, not {lock_file!r}")
    actual = hashlib.sha256((builtin / lock_file).read_bytes()).hexdigest()
    if actual != declared.get("sha256"):
        raise ValueError(
            f"the {what} lock has sha256 {actual}, but its manifest declares {declared.get('sha256')}; "
            "nothing was stamped"
        )
    return actual


def set_lock_sha256(text: str, old: str, new: str) -> str:
    """The FreeCAD manifest `text` with its ``[environment.lock]`` sha256 changed from `old` to `new`, and nothing
    else. Raises ValueError unless exactly that one field changed."""
    stamped, count = re.subn(rf'^sha256 = "{old}"$', f'sha256 = "{new}"', text, flags=re.M)
    expected = tomllib.loads(text)
    expected["environment"]["lock"]["sha256"] = new
    if count != 1 or tomllib.loads(stamped) != expected:
        raise ValueError("the FreeCAD manifest's [environment.lock] sha256 can't be stamped on its own")
    return stamped


def lock_pins(text: str, internal: set[str]) -> list[str]:
    """The workspace packages the FreeCAD lock pins at the placeholder version. Refuses a lock that pins one at
    another version, or pins none."""
    pins = [found for found in _LOCK_PIN.finditer(text) if found["name"] in internal]
    wrong = [f"{found['name']}=={found['version']}" for found in pins if found["version"] != PLACEHOLDER]
    if wrong or not pins:
        raise ValueError(f"the FreeCAD lock pins no workspace package at {PLACEHOLDER!r}: {wrong}")
    return [found["name"] for found in pins]


def stamp_freecad_lock(root: Path, builtin: Path, version: str, wheel_sha256: WheelSha256) -> None:
    """Pin each workspace package of the FreeCAD lock at `version` and its wheel's sha256, and set the manifest's
    lock sha256 to the stamped lock's."""
    lock = builtin / LOCK_FILE
    old = declared_lock_sha256(builtin)
    text = _read(lock)
    internal = {_normalise(name) for name in workspace_packages(root)}
    for name in lock_pins(text, internal):
        line = re.compile(
            rf"^{re.escape(name)}=={re.escape(PLACEHOLDER)} --hash=sha256:[0-9a-f]{{64}}$", re.M
        )
        text = line.sub(f"{name}=={version} --hash=sha256:{wheel_sha256(root, name)}", text, count=1)
    manifest = builtin / MANIFEST_FILE
    stamped = set_lock_sha256(_read(manifest), old, hashlib.sha256(text.encode()).hexdigest())
    lock.write_text(text, encoding="utf-8")
    manifest.write_text(stamped, encoding="utf-8")


def flatmat_version(root: Path) -> str:
    """benchhand-flatmat's own version, from its ``pyproject.toml`` under `root`."""
    return tomllib.loads(_read(root / FLATMAT_FOLDER / "pyproject.toml"))["project"]["version"]


def flatmat_lock_lines(text: str, own: str, shared: str) -> dict[str, re.Match[str]]:
    """The sheet-flatmat lock's one pin of each of ``FLATMAT_PINS``: benchhand-flatmat at its `own` version, the
    other two at `shared`. Refuses a lock that pins one of them at another version, twice or not at all."""
    found: dict[str, list[re.Match[str]]] = {}
    for pin in _LOCK_PIN.finditer(text):
        if pin["name"] in FLATMAT_PINS:
            found.setdefault(pin["name"], []).append(pin)
    wrong = [
        name
        for name in FLATMAT_PINS
        if [pin["version"] for pin in found.get(name, [])] != [own if name == FLATMAT_PROJECT else shared]
    ]
    if wrong:
        raise ValueError(
            f"the sheet-flatmat lock doesn't pin {', '.join(wrong)} once, at {FLATMAT_PROJECT} {own} and the "
            f"others at {shared}"
        )
    return {name: pins[0] for name, pins in found.items()}


def stamp_flatmat_lock(root: Path, builtin: Path, version: str, wheel_sha256: WheelSha256) -> None:
    """Pin benchhand-contracts and benchhand-provider of the sheet-flatmat lock at `version`, benchhand-flatmat at
    its own version, each at its wheel's sha256, and set the manifest's lock sha256 to the stamped lock's."""
    lock = builtin / FLATMAT_LOCK_FILE
    old = declared_lock_sha256(builtin, FLATMAT_LOCK_FILE, "sheet-flatmat")
    text = _read(lock)
    own = flatmat_version(root)
    for name, pin in sorted(
        flatmat_lock_lines(text, own, PLACEHOLDER).items(), key=lambda item: -item[1].start()
    ):
        after = own if name == FLATMAT_PROJECT else version
        line = f"{name}=={after} --hash=sha256:{wheel_sha256(root, name)}"
        text = text[: pin.start()] + line + text[pin.end() :]
    manifest = builtin / MANIFEST_FILE
    stamped = set_lock_sha256(_read(manifest), old, hashlib.sha256(text.encode()).hexdigest())
    lock.write_text(text, encoding="utf-8")
    manifest.write_text(stamped, encoding="utf-8")


def built_wheel_sha256(root: Path, name: str) -> str:
    """The sha256 of the wheel of `name` that ``uv build`` makes from `root`, as the release's build does.
    benchhand-flatmat is outside the workspace, so its folder is built by path."""
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("uv isn't on PATH, so the FreeCAD lock's wheels can't be hashed")
    with tempfile.TemporaryDirectory(prefix="release-gate-wheel-") as scratch:
        try:
            done = subprocess.run(  # noqa: S603 - a fixed argument list
                [uv, "build", *_build_target(root, name), "--quiet", "--out-dir", scratch],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=WHEEL_BUILD_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError(f"the wheel of {name} didn't build in {WHEEL_BUILD_TIMEOUT_S} s") from None
        wheels = sorted(Path(scratch).glob("*.whl"))
        if done.returncode != 0 or len(wheels) != 1:
            raise ValueError(f"the wheel of {name} didn't build: {done.stderr.strip()[-2000:]}")
        return hashlib.sha256(wheels[0].read_bytes()).hexdigest()


def _build_target(root: Path, name: str) -> list[str]:
    """What ``uv build`` names to build `name` from `root`: the folder of benchhand-flatmat, or a workspace package."""
    return [str(root / FLATMAT_FOLDER), "--wheel"] if name == FLATMAT_PROJECT else ["--package", name]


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


def _artifact_problems(
    path: Path, version: str, internal: set[str], own: dict[str, str]
) -> tuple[str | None, list[str]]:
    """The project an artifact is of, and what is wrong with it. A project of `own`, built from a folder of its own, is
    checked at its own version alone: benchhand-flatmat's dependencies are pinned by the sheet-flatmat lock."""
    try:
        reader = wheel_metadata if path.suffix == ".whl" else sdist_metadata
        name, found, requires = reader(path)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, tarfile.TarError) as err:
        return None, [f"{path.name}: unreadable ({err})"]
    if _normalise(name) in own:
        expected = own[_normalise(name)]
        return _normalise(name), [] if found == expected else [
            f"{path.name}: version {found}, not {expected}"
        ]
    problems = [] if found == version else [f"{path.name}: version {found}, not {version}"]
    if _normalise(name) not in internal:
        problems.append(f"{path.name}: {name} is not a workspace package")
    return _normalise(name), problems + _pin_problems(path.name, requires, version, internal)


def check_dist(dist: Path, version: str, packages: set[str], own: dict[str, str] | None = None) -> list[str]:
    """What is wrong with `dist`: it must hold exactly one wheel and one sdist of each package, nothing else, each
    at `version` and pinning the other packages to it, and of each project of `own` (built from a folder of its own,
    such as benchhand-flatmat), at its own version there. An empty list means the directory is right."""
    own = {_normalise(name): found for name, found in (own or {}).items()}
    internal = {_normalise(name) for name in packages}
    problems: list[str] = []
    seen: dict[str, list[str]] = {}
    for path in sorted(dist.iterdir()):
        if path.name == ".gitignore":  # uv build writes one into its output directory
            continue
        if path.suffix != ".whl" and not path.name.endswith(".tar.gz"):
            problems.append(f"{path.name}: neither a wheel nor an sdist")
            continue
        name, found = _artifact_problems(path, version, internal, own)
        problems += found
        if name is not None:
            seen.setdefault(name, []).append("wheel" if path.suffix == ".whl" else "sdist")
    for name in sorted(internal | set(own)):
        if sorted(seen.get(name, [])) != ["sdist", "wheel"]:
            problems.append(f"{name}: expected one wheel and one sdist, found {sorted(seen.get(name, []))}")
    return problems


def _wheels_by_name(dist: Path) -> dict[str, Path]:
    return {_normalise(path.name.split("-", 1)[0]): path for path in sorted(dist.glob("*.whl"))}


def _core_member(wheel: Path, name: str, folder: str = FREECAD_BUILTIN) -> str:
    with zipfile.ZipFile(wheel) as archive:
        member = f"{folder}/{name}"
        if member not in archive.namelist() or archive.getinfo(member).file_size > _METADATA_CAP:
            raise ValueError(f"{wheel.name}: no {member} of at most {_METADATA_CAP} bytes")
        return archive.read(member).decode("utf-8")


def _pin_problem(
    name: str, entries: list[ResolvedDistribution], version: str, wheel: Path | None, what: str = "FreeCAD"
) -> str | None:
    """What is wrong with the lock's `entries` of the workspace package `name`: there must be one, an exact pin
    from the index at `version`, with the sha256 of the built `wheel` alone, no marker and no extras."""
    from benchhand_core.providers.environments.key import IndexSource

    if wheel is None:
        return f"dist: no {name} wheel for the {what} lock to pin"
    if not entries:
        return f"the {what} lock doesn't pin {name}"
    expected = (version, (hashlib.sha256(wheel.read_bytes()).hexdigest(),), "", (), True)
    found = [
        (entry.version, entry.sha256, entry.marker, entry.extras, isinstance(entry.source, IndexSource))
        for entry in entries
    ]
    if found == [expected]:
        return None
    pins = ", ".join(
        f"{name}=={entry.version}" if entry.version else f"{name} @ {entry.source}" for entry in entries
    )
    return f"the {what} lock pins {pins}, not {wheel.name}"


def _lock_problems(lock: bytes, declared: object, version: str, wheels: dict[str, Path]) -> list[str]:
    """What is wrong with the FreeCAD `lock`, read as the runtime reads it: it must hash to the `declared` sha256
    and pin each of ``FREECAD_PINS`` once, at `version` and its built wheel's sha256, and no other workspace
    package."""
    from benchhand_core.freecad.lock import read_lock  # the runtime's parser: needs the workspace
    from benchhand_core.providers.environments.builder import EnvironmentBuildFailure

    try:
        packages = read_lock(lock, expected_sha256=str(declared)).packages
    except EnvironmentBuildFailure as err:
        return [f"the FreeCAD lock is refused as the runtime reads it: {err}"]
    problems = [
        f"the FreeCAD lock pins the workspace package {package.name}, which runs under no FreeCAD"
        for package in packages
        if package.name in wheels and package.name not in FREECAD_PINS
    ]
    for name in FREECAD_PINS:
        entries = [package for package in packages if package.name == name]
        problem = _pin_problem(name, entries, version, wheels.get(name))
        problems += [problem] if problem else []
    return problems


def check_freecad_dist(dist: Path, version: str) -> list[str]:
    """What is wrong with the FreeCAD provider in `dist` (FR-060): the built ``benchhand-core`` wheel's manifest must
    be at the version of the built ``benchhand-freecad`` wheel, which is `version`, and name ``requirements.lock``;
    that lock, read by the runtime's parser, must hash to the manifest's lock sha256 and pin each of
    ``FREECAD_PINS`` once, at `version` and the sha256 of its wheel in `dist`. An empty list means they agree."""
    wheels = _wheels_by_name(dist)
    if "benchhand-core" not in wheels or FREECAD_PROJECT not in wheels:
        return [f"dist: no benchhand-core or {FREECAD_PROJECT} wheel"]
    try:
        manifest = tomllib.loads(_core_member(wheels["benchhand-core"], MANIFEST_FILE))
        lock = _core_member(wheels["benchhand-core"], LOCK_FILE).encode()
        _, provider_version, _ = wheel_metadata(wheels[FREECAD_PROJECT])
    except _UNREADABLE as err:
        return [f"the FreeCAD manifest or lock is unreadable ({err})"]
    problems = []
    if not manifest.get("version") == provider_version == version:
        problems.append(
            f"the FreeCAD manifest is at {manifest.get('version')}, {wheels[FREECAD_PROJECT].name} at "
            f"{provider_version}, the release at {version}"
        )
    declared = manifest.get("environment", {}).get("lock", {})
    if declared.get("path") != LOCK_FILE:
        problems.append(f"the FreeCAD manifest's lock path is {declared.get('path')!r}, not {LOCK_FILE!r}")
    return problems + _lock_problems(lock, declared.get("sha256"), version, wheels)


def check_flatmat_dist(dist: Path, version: str, own: str) -> list[str]:
    """What is wrong with the sheet-flatmat provider in `dist` (C-15): the built ``benchhand-core`` wheel's manifest
    must be at the built ``benchhand-flatmat`` wheel's version, `own`, and name ``requirements.txt``; that lock, read
    by the runtime's parser, must hash to the manifest's lock sha256 and pin each of ``FLATMAT_PINS`` once, from the
    index, at the sha256 of its wheel in `dist`: benchhand-flatmat at `own`, the other two at `version`. An empty list
    means they agree."""
    from benchhand_core.freecad.lock import read_lock  # the runtime's parser: needs the workspace
    from benchhand_core.providers.environments.builder import EnvironmentBuildFailure

    wheels = _wheels_by_name(dist)
    if "benchhand-core" not in wheels or FLATMAT_PROJECT not in wheels:
        return [f"dist: no benchhand-core or {FLATMAT_PROJECT} wheel"]
    try:
        manifest = tomllib.loads(_core_member(wheels["benchhand-core"], MANIFEST_FILE, FLATMAT_BUILTIN))
        lock = _core_member(wheels["benchhand-core"], FLATMAT_LOCK_FILE, FLATMAT_BUILTIN).encode()
        _, provider_version, _ = wheel_metadata(wheels[FLATMAT_PROJECT])
    except _UNREADABLE as err:
        return [f"the sheet-flatmat manifest or lock is unreadable ({err})"]
    problems = []
    if not manifest.get("version") == provider_version == own:
        problems.append(
            f"the sheet-flatmat manifest is at {manifest.get('version')}, {wheels[FLATMAT_PROJECT].name} at "
            f"{provider_version}, its project at {own}"
        )
    declared = manifest.get("environment", {}).get("lock", {})
    if declared.get("path") != FLATMAT_LOCK_FILE:
        problems.append(
            f"the sheet-flatmat manifest's lock path is {declared.get('path')!r}, not {FLATMAT_LOCK_FILE!r}"
        )
    try:
        packages = read_lock(lock, expected_sha256=str(declared.get("sha256"))).packages
    except EnvironmentBuildFailure as err:
        return [*problems, f"the sheet-flatmat lock is refused as the runtime reads it: {err}"]
    for name in FLATMAT_PINS:
        entries = [package for package in packages if package.name == name]
        expected = own if name == FLATMAT_PROJECT else version
        problem = _pin_problem(name, entries, expected, wheels.get(name), "sheet-flatmat")
        problems += [problem] if problem else []
    return problems

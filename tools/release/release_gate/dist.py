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

The built-in manifests and locks of the providers whose code is a uv project of its own (``OWN_PROVIDERS``:
sheet-flatmat, design-v8.7 §6 Sheet metal, C-15; solver-calculix and topopt-scikit, bhn-mlgww; dynamics-mujoco,
M6.9b) are stamped too. Each one's distribution, such as ``benchhand-flatmat``, lies outside the workspace, at a version of its own that the stamp
leaves as it is; the lock's pins of ``benchhand-contracts`` and ``benchhand-provider`` are set to the release version,
and each of the three pins to the sha256 of its wheel. ``check_own_dist`` checks the built ``benchhand-core`` wheel's
manifest and lock of each against the built wheels, and ``check_dist`` takes each distribution's wheel and sdist at
its own version, as it takes each PyPI project built from a folder of its own.

The kernel providers' manifests and locks ship inside the ``benchhand-kernel`` wheel (spec 016, FR-063), so a lock
can't pin that wheel's sha256: its bytes are part of the wheel. The stamp sets each manifest's ``version`` and its
``benchhand-kernel`` pin to the release version, and each of the lock's placeholder pins of benchhand's own
distributions (``KERNEL_PINS``) to that version, keeping the empty file's sha256; an installed host takes each of
those wheels from the release's wheelhouse, checked against its ``SHA256SUMS`` (lead ruling of 2026-12-23,
bhn-qhi2r; ``benchhand_core.freecad.workspace``, ``INSTALLED_PROVIDERS``). The stamp reads each lock once, for its
sha256 and its stamp, and writes the kernel files only while each still holds the bytes it read, line endings and
all. ``check_kernel_dist`` checks the manifests and locks the built ``benchhand-kernel`` wheel ships: the builder
installs from a lock, never from a manifest's ``dependencies``, so only this check sees a stale ``benchhand-kernel``
pin there. It checks each lock's placeholder lines with the runtime's own check
(``benchhand_core.freecad.workspace.placeholder_form_problem``), so it passes only a lock the host starts.

Before it writes anything, ``stamp`` refuses a lock whose bytes don't hash to the sha256 the manifest's
``[environment.lock]`` declares, so a changed lock is never blessed with a new digest. It writes each stamped lock
and its manifest only while both still hold the text it read before it built the wheels, so an edit made in between
is refused, not overwritten. ``check_freecad_dist`` reads the lock with the runtime's own parser
(``benchhand_core.freecad.lock.read_lock``), so it needs ``benchhand-core`` importable; ``python -m release_gate
check-dist`` runs itself under ``uv run`` in the workspace when it isn't.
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
from dataclasses import dataclass
from email.parser import BytesParser
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the runtime's types; benchhand_core imports only in the workspace (check_freecad_dist)
    from benchhand_core.providers.environments.key import ResolvedDistribution

PLACEHOLDER = "0.0.0"
FREECAD_PROJECT = "benchhand-freecad"
BUILTIN_PACKAGE = "benchhand_core/providers/builtin"
"""The built-in providers' package, inside ``benchhand-core`` and its wheel: one folder of each provider."""
FREECAD_BUILTIN = f"{BUILTIN_PACKAGE}/freecad"
"""The FreeCAD provider's built-in folder, inside the ``benchhand-core`` package and its wheel."""
CORE_SOURCE = Path("packages/benchhand-core/src")
MANIFEST_FILE = "benchhand-provider.toml"
LOCK_FILE = "requirements.lock"
WHEEL_BUILD_TIMEOUT_S = 600
OWN_LOCK_FILE = "requirements.txt"
"""The lock each of ``OWN_PROVIDERS`` names, beside its built-in manifest."""
SHARED_PINS = ("benchhand-contracts", "benchhand-provider")
"""The workspace packages each of ``OWN_PROVIDERS``' locks pins at the release version."""


@dataclass(frozen=True)
class OwnProvider:
    """A built-in ``uv`` provider whose distribution, ``project``, is a uv project of its own in ``folder``, outside
    the workspace, at a version of its own. Its manifest and lock are package data of ``benchhand-core``."""

    name: str
    project: str
    folder: Path

    @property
    def builtin(self) -> str:
        """The provider's built-in folder, inside the ``benchhand-core`` package and its wheel."""
        return f"{BUILTIN_PACKAGE}/{self.name}"

    @property
    def pins(self) -> tuple[str, ...]:
        """benchhand's own distributions the lock pins, sorted as ``benchhand_core.freecad.workspace`` names them."""
        return tuple(sorted((*SHARED_PINS, self.project)))


FLATMAT = OwnProvider("sheet-flatmat", "benchhand-flatmat", Path("providers/flatmat"))
OWN_PROVIDERS = (
    FLATMAT,
    OwnProvider("solver-calculix", "benchhand-solver-calculix", Path("providers/solver-calculix")),
    OwnProvider("topopt-scikit", "benchhand-topopt-scikit", Path("providers/topopt-scikit")),
    OwnProvider("dynamics-mujoco", "benchhand-dynamics-mujoco", Path("providers/dynamics-mujoco")),
)
"""Each built-in provider the stamp pins in its lock with the wheel of its own folder and the two it needs."""
KERNEL_MANIFESTS = Path("providers/kernel/manifests")
"""The folder of the kernel providers' manifests, whose locks are under ``locks/`` beside them."""
KERNEL_PROVIDERS = ("kernel-build123d", "kernel-cadquery")
KERNEL_PINS = ("benchhand-contracts", "benchhand-kernel", "benchhand-provider", "benchhand-sdk")
"""benchhand's own distributions each kernel lock pins at the placeholder, as ``kernel_env.locks`` names them."""
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
"""The sha256 of a placeholder pin, the empty file's: no wheel has it."""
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


def _project(requirement: str) -> str:
    """The normalised project name a requirement string names, whitespace around it ignored."""
    found = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    return _normalise(found[1]) if found else ""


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
    own = [provider for provider in OWN_PROVIDERS if (_own_builtin(root, provider) / MANIFEST_FILE).is_file()]
    if manifest.is_file():
        texts[manifest] = stamp_manifest_version(manifest.read_text(encoding="utf-8"), version)
        declared_lock_sha256(builtin)  # refused before any file is written
        lock_pins(_read(builtin / LOCK_FILE), internal)
    for provider in own:
        builtin_dir = _own_builtin(root, provider)
        declared_lock_sha256(builtin_dir, OWN_LOCK_FILE, provider.name)
        own_lock_lines(_read(builtin_dir / OWN_LOCK_FILE), provider, own_version(root, provider), PLACEHOLDER)
    kernels: dict[Path, tuple[str, str]] = {}
    for name in KERNEL_PROVIDERS:
        if (root / KERNEL_MANIFESTS / f"{name}.toml").is_file():
            kernels.update(stamp_kernel(root / KERNEL_MANIFESTS, name, version))
    _write_unchanged(kernels, "kernel", "read it", exact=True)  # checked before any file is written
    for path, text in texts.items():
        path.write_text(text, encoding="utf-8")
    written = [*kernels, *texts]
    if manifest.is_file():
        stamp_freecad_lock(root, builtin, version, wheel_sha256 or built_wheel_sha256)
        written.append(builtin / LOCK_FILE)
    for provider in own:
        builtin_dir = _own_builtin(root, provider)
        stamp_own_lock(root, builtin_dir, version, wheel_sha256 or built_wheel_sha256, provider)
        written += [builtin_dir / MANIFEST_FILE, builtin_dir / OWN_LOCK_FILE]
    return written


def stamp_kernel(folder: Path, name: str, version: str) -> dict[Path, tuple[str, str]]:
    """The text read from the kernel manifest ``name`` in ``folder`` and from its lock, and the stamped text of each,
    by path: the manifest's ``version`` and ``benchhand-kernel`` pin at `version` and its lock sha256 the stamped
    lock's; the lock's one pin of each of ``KERNEL_PINS``, ``<name>==0.0.0 --hash=sha256:<the empty file's>``, at
    `version` with that sha256. The lock is read once, for its sha256 and its stamp, so an edit can't be blessed.
    Refuses a lock that doesn't hash to the manifest's sha256 and a manifest or lock that isn't at the placeholder."""
    manifest = folder / f"{name}.toml"
    before = _exact(manifest)
    declared = tomllib.loads(before).get("environment", {})
    if declared.get("lock", {}).get("path") != f"locks/{name}.txt":
        raise ValueError(f"the {name} manifest's lock path isn't locks/{name}.txt")
    lock = folder / "locks" / f"{name}.txt"
    raw = lock.read_bytes()
    old = hashlib.sha256(raw).hexdigest()
    if old != declared["lock"].get("sha256"):
        raise ValueError(f"the {name} lock doesn't hash to its manifest's sha256; nothing was stamped")
    read = raw.decode("utf-8")
    text = read
    for pin in KERNEL_PINS:
        text, count = re.subn(
            rf"^{re.escape(pin)}=={re.escape(PLACEHOLDER)} --hash=sha256:{UNPUBLISHED_SHA256}$",
            f"{pin}=={version} --hash=sha256:{UNPUBLISHED_SHA256}",
            text,
            flags=re.M,
        )
        if count != 1:
            raise ValueError(f"the {name} lock doesn't pin {pin} once at the placeholder {PLACEHOLDER}")
    stamped = stamp_manifest_version(before, version, name)
    pinned = f'"benchhand-kernel=={PLACEHOLDER}"'
    if declared.get("dependencies", []).count(pinned.strip('"')) != 1 or stamped.count(pinned) != 1:
        raise ValueError(f"the {name} manifest doesn't pin benchhand-kernel once at {PLACEHOLDER}")
    stamped = stamped.replace(pinned, f'"benchhand-kernel=={version}"')
    stamped = set_lock_sha256(stamped, old, hashlib.sha256(text.encode()).hexdigest())
    return {manifest: (before, stamped), lock: (read, text)}


def _own_builtin(root: Path, provider: OwnProvider) -> Path:
    return root / CORE_SOURCE / provider.builtin


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _exact(path: Path) -> str:
    """``path``'s text as its bytes hold it: line endings are kept, so a conversion is a change."""
    return path.read_bytes().decode("utf-8")


def stamp_manifest_version(text: str, version: str, what: str = "FreeCAD") -> str:
    """The ``what`` manifest `text` with its version set to `version`, as its provider project's is."""
    found = tomllib.loads(text).get("version")
    if found != PLACEHOLDER:
        raise ValueError(f"the {what} manifest's version is {found!r}, not {PLACEHOLDER!r}")
    stamped = re.sub(
        rf'^version = "{re.escape(PLACEHOLDER)}"$', f'version = "{version}"', text, count=1, flags=re.M
    )
    if tomllib.loads(stamped).get("version") != version:
        raise ValueError(f"the stamped {what} manifest doesn't read back as {version}")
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
    lock, manifest = builtin / LOCK_FILE, builtin / MANIFEST_FILE
    old = declared_lock_sha256(builtin)
    text, before = _read(lock), _read(manifest)
    read = text
    internal = {_normalise(name) for name in workspace_packages(root)}
    for name in lock_pins(text, internal):
        line = re.compile(
            rf"^{re.escape(name)}=={re.escape(PLACEHOLDER)} --hash=sha256:[0-9a-f]{{64}}$", re.M
        )
        text = line.sub(f"{name}=={version} --hash=sha256:{wheel_sha256(root, name)}", text, count=1)
    stamped = set_lock_sha256(before, old, hashlib.sha256(text.encode()).hexdigest())
    _write_unchanged({lock: (read, text), manifest: (before, stamped)}, "FreeCAD")


def own_version(root: Path, provider: OwnProvider) -> str:
    """The ``provider``'s distribution's own version, from its ``pyproject.toml`` under `root`."""
    return tomllib.loads(_read(root / provider.folder / "pyproject.toml"))["project"]["version"]


def own_lock_lines(text: str, provider: OwnProvider, own: str, shared: str) -> dict[str, re.Match[str]]:
    """The ``provider``'s lock's one pin of each of its ``pins``: its own distribution at its `own` version, the
    other two at `shared`. Refuses a lock that pins one of them at another version, twice or not at all."""
    found: dict[str, list[re.Match[str]]] = {}
    for pin in _LOCK_PIN.finditer(text):
        if pin["name"] in provider.pins:
            found.setdefault(pin["name"], []).append(pin)
    wrong = [
        name
        for name in provider.pins
        if [pin["version"] for pin in found.get(name, [])] != [own if name == provider.project else shared]
    ]
    if wrong:
        raise ValueError(
            f"the {provider.name} lock doesn't pin {', '.join(wrong)} once, at {provider.project} {own} and the "
            f"others at {shared}"
        )
    return {name: pins[0] for name, pins in found.items()}


def stamp_own_lock(
    root: Path, builtin: Path, version: str, wheel_sha256: WheelSha256, provider: OwnProvider
) -> None:
    """Pin benchhand-contracts and benchhand-provider of the ``provider``'s lock in `builtin` at `version`, its own
    distribution at its own version, each at its wheel's sha256, and set the manifest's lock sha256 to the stamped
    lock's."""
    lock, manifest = builtin / OWN_LOCK_FILE, builtin / MANIFEST_FILE
    old = declared_lock_sha256(builtin, OWN_LOCK_FILE, provider.name)
    text, before = _read(lock), _read(manifest)
    read = text
    own = own_version(root, provider)
    for name, pin in sorted(
        own_lock_lines(text, provider, own, PLACEHOLDER).items(), key=lambda item: -item[1].start()
    ):
        after = own if name == provider.project else version
        line = f"{name}=={after} --hash=sha256:{wheel_sha256(root, name)}"
        text = text[: pin.start()] + line + text[pin.end() :]
    stamped = set_lock_sha256(before, old, hashlib.sha256(text.encode()).hexdigest())
    _write_unchanged({lock: (read, text), manifest: (before, stamped)}, provider.name)


def _write_unchanged(
    files: dict[Path, tuple[str, str]], what: str, during: str = "built its wheels", *, exact: bool = False
) -> None:
    """Write each of ``files`` its stamped text, once each still holds the text the stamp read from it: an edit
    made while the stamp built the wheels (or did what ``during`` says) is refused, never overwritten. With
    ``exact``, the text was read as its bytes hold it (``_exact``), so the recheck and the write are byte for byte
    too, and a change of line endings alone is refused as well."""
    held = _exact if exact else _read
    changed = [path.name for path, (read, _) in files.items() if held(path) != read]
    if changed:
        raise ValueError(
            f"the {what} {' and '.join(changed)} changed while the stamp {during}; it was left as it is"
        )
    for path, (_, stamped) in files.items():
        if exact:
            path.write_bytes(stamped.encode("utf-8"))
        else:
            path.write_text(stamped, encoding="utf-8")


def built_wheel_sha256(root: Path, name: str) -> str:
    """The sha256 of the wheel of `name` that ``uv build`` makes from `root`, as the release's build does.
    A distribution of ``OWN_PROVIDERS`` is outside the workspace, so its folder is built by path."""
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
    """What ``uv build`` names to build `name` from `root`: the folder of a distribution of ``OWN_PROVIDERS``, or a
    workspace package."""
    folders = {provider.project: provider.folder for provider in OWN_PROVIDERS}
    return [str(root / folders[name]), "--wheel"] if name in folders else ["--package", name]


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


def _pin_problems(what: str, requires: list[str], pins: dict[str, str], conditional: set[str]) -> list[str]:
    """What is wrong with the requirements `requires` of one artifact: each on a project of `pins` (normalised name to
    the version it must be pinned to) must read exactly ``name==<version>``. Only a project of `conditional` (benchhand's
    celcheck pin applies where a wheel ships) may carry an environment marker after a ``;``; on another project, or
    with a direct reference (``name @ url``) or any other specifier, the whole string is held to the pin."""
    problems = []
    for requirement in requires:
        name = _project(requirement)
        text = requirement.split(";", 1)[0] if name in conditional else requirement
        if name in pins and text.replace(" ", "") != f"{name}=={pins[name]}":
            problems.append(f"{what}: {requirement!r} is not pinned to =={pins[name]}")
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
    pins = {**dict.fromkeys(internal, version), **own}
    return _normalise(name), problems + _pin_problems(path.name, requires, pins, set(own))


def check_dist(
    dist: Path,
    version: str,
    packages: set[str],
    own: dict[str, str] | None = None,
    platforms: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    """What is wrong with `dist`: it must hold exactly one wheel and one sdist of each package, nothing else, each
    at `version` and pinning the other packages to it, and of each project of `own` (built from a folder of its own,
    such as benchhand-flatmat), at its own version there; a package that requires a project of `own` (benchhand's
    benchhand-celcheck) pins it to that version. A project of `platforms` (pypi.WHEEL_PLATFORMS) has exactly
    one wheel for each of its platforms instead (platform_wheels_problem). An empty list means the directory is
    right."""
    own = {_normalise(name): found for name, found in (own or {}).items()}
    internal = {_normalise(name) for name in packages}
    problems: list[str] = []
    seen: dict[str, list[str]] = {}
    names: dict[str, list[str]] = {}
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
            names.setdefault(name, []).append(path.name)
    tags = {_normalise(name): found for name, found in (platforms or {}).items()}
    per_package = (
        _files_problem(name, seen.get(name, []), names.get(name, []), tags.get(name))
        for name in sorted(internal | set(own))
    )
    return problems + [problem for problem in per_package if problem is not None]


def _files_problem(name: str, kinds: list[str], names: list[str], tags: dict[str, str] | None) -> str | None:
    """What is wrong with the files of one package in check_dist's directory, given their `kinds` and `names`: one
    wheel and one sdist, or for a project of `tags` one wheel per platform (platform_wheels_problem)."""
    if tags is not None:
        return platform_wheels_problem(name, names, tags)
    if sorted(kinds) != ["sdist", "wheel"]:
        return f"{name}: expected one wheel and one sdist, found {sorted(kinds)}"
    return None


def platform_wheels_problem(project: str, names: list[str], tags: dict[str, str]) -> str | None:
    """The one check of a project that ships one wheel per platform (pypi.WHEEL_PLATFORMS gives `tags`, each platform
    with its wheel's platform tag), shared by check-dist, check-published and the complete check-pypi. `names`, the
    file names of its wheels and sdists, must be one sdist and exactly one ``py3-none-<tag>`` wheel of each platform:
    a wheel of another tag, a second one of a platform (a build tag included) or a missing one is a problem. None when
    they are right."""
    sdists = [name for name in names if name.endswith(".tar.gz")]
    wheels = sorted(_wheel_tags(name) for name in names if name.endswith(".whl"))
    if len(sdists) == 1 and wheels == sorted(f"py3-none-{tag}" for tag in tags.values()):
        return None
    return f"{project}: expected one sdist and one wheel for each of {', '.join(tags)}, found {sorted(names)}"


def _wheel_tags(name: str) -> str:
    """A wheel file name's ``<python>-<abi>-<platform>`` tags. A build tag before them is left out, so a second
    wheel of a platform that differs only in its build tag counts twice."""
    return "-".join(name.removesuffix(".whl").split("-")[-3:])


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


def check_own_dist(dist: Path, version: str, own: str, provider: OwnProvider) -> list[str]:
    """What is wrong with the ``provider`` in `dist`: the built ``benchhand-core`` wheel's manifest must be at the
    version of the built wheel of its distribution, `own`, and name ``requirements.txt``; that lock, read by the
    runtime's parser, must hash to the manifest's lock sha256 and pin each of its ``pins`` once, from the index, at the
    sha256 of its wheel in `dist`: its own distribution at `own`, the other two at `version`. An empty list means
    they agree."""
    from benchhand_core.freecad.lock import read_lock  # the runtime's parser: needs the workspace
    from benchhand_core.providers.environments.builder import EnvironmentBuildFailure

    wheels = _wheels_by_name(dist)
    if "benchhand-core" not in wheels or provider.project not in wheels:
        return [f"dist: no benchhand-core or {provider.project} wheel"]
    try:
        manifest = tomllib.loads(_core_member(wheels["benchhand-core"], MANIFEST_FILE, provider.builtin))
        lock = _core_member(wheels["benchhand-core"], OWN_LOCK_FILE, provider.builtin).encode()
        _, provider_version, _ = wheel_metadata(wheels[provider.project])
    except _UNREADABLE as err:
        return [f"the {provider.name} manifest or lock is unreadable ({err})"]
    problems = []
    if not manifest.get("version") == provider_version == own:
        problems.append(
            f"the {provider.name} manifest is at {manifest.get('version')}, {wheels[provider.project].name} at "
            f"{provider_version}, its project at {own}"
        )
    declared = manifest.get("environment", {}).get("lock", {})
    if declared.get("path") != OWN_LOCK_FILE:
        problems.append(
            f"the {provider.name} manifest's lock path is {declared.get('path')!r}, not {OWN_LOCK_FILE!r}"
        )
    try:
        packages = read_lock(lock, expected_sha256=str(declared.get("sha256"))).packages
    except EnvironmentBuildFailure as err:
        return [*problems, f"the {provider.name} lock is refused as the runtime reads it: {err}"]
    for name in provider.pins:
        entries = [package for package in packages if package.name == name]
        expected = own if name == provider.project else version
        problem = _pin_problem(name, entries, expected, wheels.get(name), provider.name)
        problems += [problem] if problem else []
    return problems


KERNEL_PROJECT = "benchhand-kernel"
KERNEL_PACKAGE = "benchhand_kernel"
"""The import package of ``benchhand-kernel``, whose folder of each kernel holds its manifest and lock (FR-063)."""


def kernel_member(name: str) -> str:
    """The folder of the kernel provider ``name``'s manifest inside the ``benchhand-kernel`` wheel."""
    return f"{KERNEL_PACKAGE}/{name.removeprefix('kernel-')}"


def check_kernel_dist(dist: Path, version: str) -> list[str]:
    """What is wrong with the kernel providers in `dist` (spec 016, FR-063): the built ``benchhand-kernel`` wheel
    must be at `version` and ship each of ``KERNEL_PROVIDERS``' manifests, each at `version` with its one pin of
    benchhand's own, ``benchhand-kernel==<version>``, and its lock, which must hash to the manifest's sha256 and pin
    each of ``KERNEL_PINS`` once, at `version` with the empty file's sha256 alone on a line of its own, and no other
    distribution at that sha256 or of benchhand's. An empty list means they agree."""
    wheel = _wheels_by_name(dist).get(KERNEL_PROJECT)
    if wheel is None:
        return [f"dist: no {KERNEL_PROJECT} wheel"]
    try:
        _, found, _ = wheel_metadata(wheel)
    except _UNREADABLE as err:
        return [f"{wheel.name}: unreadable ({err})"]
    problems = [] if found == version else [f"{wheel.name}: version {found}, not {version}"]
    for name in KERNEL_PROVIDERS:
        problems += _kernel_problems(wheel, name, version)
    return problems


def _kernel_problems(wheel: Path, name: str, version: str) -> list[str]:
    """What is wrong with the kernel provider ``name``'s manifest and lock in the ``benchhand-kernel`` `wheel`."""
    folder = kernel_member(name)
    where = f"{wheel.name}: {folder}/{MANIFEST_FILE}"
    try:
        manifest = tomllib.loads(_core_member(wheel, MANIFEST_FILE, folder))
    except _UNREADABLE as err:
        return [f"the {name} manifest is unreadable ({err})"]
    environment = manifest.get("environment", {})
    problems = [] if manifest.get("version") == version else [f"{where} is at {manifest.get('version')!r}"]
    own = [pin for pin in environment.get("dependencies", []) if _project(pin).startswith("benchhand")]
    if own != [f"{KERNEL_PROJECT}=={version}"]:
        problems.append(f"{where} pins {own}, not {KERNEL_PROJECT}=={version} alone (FR-063)")
    declared = environment.get("lock", {})
    if declared.get("path") != f"locks/{name}.txt":
        return [*problems, f"{where} names the lock {declared.get('path')!r}, not 'locks/{name}.txt'"]
    try:
        lock = _core_member(wheel, f"locks/{name}.txt", folder).encode()
    except _UNREADABLE as err:
        return [*problems, f"the {name} lock is unreadable ({err})"]
    if hashlib.sha256(lock).hexdigest() != declared.get("sha256"):
        return [*problems, f"{wheel.name}: {folder}/locks/{name}.txt doesn't hash to {where}'s lock sha256"]
    return problems + _kernel_lock_problems(
        lock.decode(), f"{wheel.name}: {folder}/locks/{name}.txt", version
    )


def _kernel_lock_problems(text: str, where: str, version: str) -> list[str]:
    """What is wrong with a kernel lock's pins of benchhand's own, read as the runtime reads them: each of
    ``KERNEL_PINS`` once, at `version` and the empty file's sha256 alone, and no other pin at that sha256 or of
    benchhand's; once those agree, each placeholder pin on a line of the one form the runtime replaces."""
    from benchhand_core.freecad.workspace import placeholder_form_problem
    from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
    from benchhand_core.providers.environments.sources import DEFAULT_INDEX

    try:
        resolved = parse_resolved_set(text, default_index=DEFAULT_INDEX)
    except ResolvedSetError as err:
        return [f"{where} is refused as the runtime reads it: {err}"]
    own = sorted(
        (_normalise(d.name), d.version, d.sha256)
        for d in resolved
        if UNPUBLISHED_SHA256 in d.sha256 or _normalise(d.name).startswith("benchhand")
    )
    expected = [(name, version, (UNPUBLISHED_SHA256,)) for name in KERNEL_PINS]
    if own == expected:
        problem = placeholder_form_problem(text, resolved)  # the runtime's own check of the line form
        return [] if problem is None else [f"{where} is refused as the runtime reads it: {problem}"]
    pins = ", ".join(
        f"{name}=={found}" + (" (placeholder)" if UNPUBLISHED_SHA256 in sha else "")
        for name, found, sha in own
    )
    return [
        f"{where} pins {pins}, not each of {', '.join(KERNEL_PINS)} at {version} and the placeholder sha256"
    ]

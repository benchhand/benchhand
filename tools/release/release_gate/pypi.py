# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The PyPI projects a stable release uploads, and what PyPI already holds of them (docs/release/candidates.md,
"PyPI").

``PROJECTS`` is the one list of the projects the owner reserved on PyPI, each with the folder its package is built
from. release.yml reads it through ``python -m release_gate pypi-inventory``, which says for each project whether
it is a workspace member (built at the release version by ``uv build --all-packages``), a uv project of its own
(built from its folder at the version its ``pyproject.toml`` gives), a uv project of its own that is build-only (CI
builds it, a release never does: ``BUILD_ONLY_KEY``) or has no package on the tree.
``check_pypi`` reads the same list: every built file must be a wheel or an sdist of one of them, at its expected
version, and a complete check (the stable release, before its draft) also needs every project, each with its
sdist and at least one wheel.

Before any upload, ``plan`` asks PyPI's JSON API what it holds of each project's version. A file PyPI already has
with the same sha256 is left out of the upload, a file it has with another sha256 or a file it has that this build
lacks stops the whole upload, and only the files PyPI lacks go up. ``confirm`` then asks again: PyPI must hold
exactly the built files of each version, byte for byte.
"""

from __future__ import annotations

import json
import re
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .dist import _normalise, platform_wheels_problem, sdist_metadata, wheel_metadata, workspace_packages

PROJECTS: dict[str, Path] = {
    "benchhand": Path("packages/benchhand"),
    "benchhand-core": Path("packages/benchhand-core"),
    "benchhand-contracts": Path("packages/benchhand-contracts"),
    "benchhand-sdk": Path("packages/benchhand-sdk"),
    "benchhand-provider": Path("packages/benchhand-provider"),
    "benchhand-kernel": Path("providers/kernel"),
    "benchhand-freecad": Path("providers/freecad"),
    "benchhand-celcheck": Path("tools/celcheck"),
    "benchhand-flatmat": Path("providers/flatmat"),
    "benchhand-solver-calculix": Path("providers/solver-calculix"),
    "benchhand-topopt-scikit": Path("providers/topopt-scikit"),
    # M6.9b: the owner registered it on PyPI on 2026-12-25.
    "benchhand-dynamics-mujoco": Path("providers/dynamics-mujoco"),
}
"""The PyPI projects the owner reserved, each with the pending trusted publisher of release.yml's `pypi` job, and
the folder its package is built from. A file of any other project would fail at PyPI after the files before it
went up, so ``check_pypi`` refuses it first."""

WORKSPACE, OWN, BUILD_ONLY, NONE = "workspace", "own", "build-only", "none"
WHEEL_PLATFORMS: dict[str, dict[str, str]] = {
    "benchhand-celcheck": {
        "linux-x86_64": "manylinux_2_17_x86_64.manylinux2014_x86_64.musllinux_1_1_x86_64",
        "linux-aarch64": "manylinux_2_17_aarch64.manylinux2014_aarch64.musllinux_1_1_aarch64",
        "macosx-13.0-arm64": "macosx_13_0_arm64",
    },
}
"""The projects of their own that ship one wheel per platform, each with its platforms in
``sysconfig.get_platform()``'s form and the platform tag of each one's wheel: benchhand's Linux on x86-64 and arm64,
and macOS on Apple silicon from 13.0, the oldest the pinned Go's binaries run on. A build of one (release.yml's build
job, ``published.build_project``) makes its sdist, then one wheel per platform with WHEEL_PLATFORM_ENV set to it,
which tools/celcheck/hatch_build.py cross-compiles for and tags (tests/test_celcheck_build_hook.py holds its tags to
these). check-dist, check-published and the complete check-pypi need exactly these wheels
(``dist.platform_wheels_problem``). Every other project builds one wheel on the building host."""
WHEEL_PLATFORM_ENV = "BENCHHAND_WHEEL_PLATFORM"
"""The variable that picks the platform of a WHEEL_PLATFORMS project's wheel (tools/celcheck/hatch_build.py)."""
BUILD_ONLY_KEY = ("tool", "benchhand", "release", "build-only")
"""The key of a project's ``pyproject.toml`` that keeps it out of a release while CI builds it: its value says why.
A project that has it is kind BUILD_ONLY, so the tag builds, which select kind OWN, never build it, ``check_pypi``
refuses a file of it, and the complete check still names it as missing."""
JSON_API = "https://pypi.org/pypi"
FETCH_TIMEOUT_S = 30
FETCH_CAP = 8 << 20
"""A release's JSON answer is a few kilobytes; a larger one is refused rather than read."""
CONFIRM_ATTEMPTS, CONFIRM_WAIT_S = 6, 10
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Source:
    """Where a PyPI project's package comes from on a tree: `kind` is WORKSPACE, OWN, BUILD_ONLY or NONE. `version`
    is an OWN or BUILD_ONLY project's own version; `why` says why a NONE project has no package, or why a BUILD_ONLY
    one isn't released."""

    project: str
    kind: str
    folder: Path
    version: str | None = None
    why: str = ""


def _own_source(root: Path, project: str, folder: Path) -> Source:
    pyproject = root / folder / "pyproject.toml"
    if not pyproject.is_file():
        return Source(project, NONE, folder, why=f"{folder / 'pyproject.toml'} doesn't exist")
    document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    declared = document.get("project", {})
    name, version = declared.get("name"), declared.get("version")
    if not isinstance(name, str) or _normalise(name) != project:
        return Source(project, NONE, folder, why=f"{folder / 'pyproject.toml'} names {name}, not {project}")
    if not isinstance(version, str):
        return Source(project, NONE, folder, why=f"{folder / 'pyproject.toml'} gives no static version")
    marker = _build_only(document)
    if marker is not None:
        return Source(project, BUILD_ONLY, folder, version, why=marker)
    return Source(project, OWN, folder, version)


def _build_only(document: dict[str, object]) -> str | None:
    """Why the project is build-only, or None when it may be released. Any value of the key keeps it out, so a
    malformed marker never releases the project."""
    value: object = document
    for key in BUILD_ONLY_KEY:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value if isinstance(value, str) and value else f"{'.'.join(BUILD_ONLY_KEY)} is set"


def inventory(root: Path) -> list[Source]:
    """Each project of PROJECTS and where its package comes from on the tree at `root`."""
    members = {
        _normalise(name): path.parent.relative_to(root) for name, path in workspace_packages(root).items()
    }
    return [
        Source(project, WORKSPACE, members[project])
        if project in members
        else _own_source(root, project, folder)
        for project, folder in PROJECTS.items()
    ]


@dataclass(frozen=True)
class Artifact:
    path: Path
    project: str
    version: str
    kind: str  # "wheel" or "sdist"


def read_artifact(path: Path) -> Artifact:
    """The project and version a wheel or sdist is of. Raises ValueError for any other file, or an unreadable one."""
    if path.suffix != ".whl" and not path.name.endswith(".tar.gz"):
        raise ValueError(f"{path.name}: neither a wheel nor an sdist")
    try:
        name, version, _ = (wheel_metadata if path.suffix == ".whl" else sdist_metadata)(path)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, tarfile.TarError) as err:
        raise ValueError(f"{path.name}: unreadable ({err})") from err
    return Artifact(path, _normalise(name), version, "wheel" if path.suffix == ".whl" else "sdist")


def _files(dist: Path) -> list[Path]:
    return sorted(path for path in dist.iterdir() if path.name != ".gitignore")


def _artifact_problems(artifact: Artifact, expected: dict[str, Source], version: str) -> list[str]:
    source = expected.get(artifact.project)
    name = artifact.path.name
    if artifact.project not in PROJECTS:
        return [f"{name}: {artifact.project} is not a PyPI project of benchhand ({', '.join(PROJECTS)})"]
    if source is None or source.kind == NONE:
        return [f"{name}: {artifact.project} has no package on this tree"]
    if source.kind == BUILD_ONLY:
        return [f"{name}: {artifact.project} is build-only on this tree, never released: {source.why}"]
    want = version if source.kind == WORKSPACE else source.version
    return [] if artifact.version == want else [f"{name}: version {artifact.version}, not {want}"]


def _missing(sources: list[Source], seen: dict[str, list[Artifact]]) -> list[str]:
    """What a complete upload lacks: each project needs one sdist and at least one wheel, a project of
    WHEEL_PLATFORMS exactly one wheel for each of its platforms."""
    problems = []
    for source in sources:
        artifacts = seen.get(source.project, [])
        kinds = [artifact.kind for artifact in artifacts]
        reason = f": no package on this tree, {source.why}" if source.kind == NONE else ""
        if source.kind == BUILD_ONLY:
            reason = f": build-only on this tree, {source.why}"
        if source.project in WHEEL_PLATFORMS:
            names = [artifact.path.name for artifact in artifacts]
            if problem := platform_wheels_problem(source.project, names, WHEEL_PLATFORMS[source.project]):
                problems.append(f"{problem}{reason}")
            continue
        if kinds.count("sdist") == 1 and "wheel" in kinds:
            continue
        problems.append(f"{source.project}: expected one sdist and a wheel, found {sorted(kinds)}{reason}")
    return problems


def check_pypi(dist: Path, version: str, root: Path, *, complete: bool = False) -> list[str]:
    """What keeps `dist` from going to PyPI: every file must be a wheel or an sdist of a project in PROJECTS that
    has a package on the tree at `root`, at `version` for a workspace member and at its own version otherwise.
    `complete` also needs every project of PROJECTS, each with one sdist and a wheel. An empty list means the
    upload may start."""
    files = _files(dist)
    if not files and not complete:
        return [f"{dist}: no wheel or sdist to upload"]
    sources = inventory(root)
    expected = {source.project: source for source in sources}
    problems: list[str] = []
    seen: dict[str, list[Artifact]] = {}
    for path in files:
        try:
            artifact = read_artifact(path)
        except ValueError as err:
            problems.append(str(err))
            continue
        problems += _artifact_problems(artifact, expected, version)
        seen.setdefault(artifact.project, []).append(artifact)
    return problems + (_missing(sources, seen) if complete else [])


# --- what PyPI holds ---

Fetch = Callable[[str, str], "dict[str, str] | None"]
"""The files PyPI holds of a project's version, by name with their sha256; None when it has no such version."""


def _held(answer: object, what: str) -> dict[str, str]:
    urls = answer.get("urls") if isinstance(answer, dict) else None
    if not isinstance(urls, list):
        raise ValueError(f"{what}: the answer has no list of files")
    held: dict[str, str] = {}
    for item in urls:
        name = item.get("filename") if isinstance(item, dict) else None
        digests = item.get("digests") if isinstance(item, dict) else None
        digest = digests.get("sha256") if isinstance(digests, dict) else None
        if not isinstance(name, str) or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError(f"{what}: a file without a name and a sha256")
        if name in held:
            # Which of two sha256 is PyPI's can't be told, so neither gets credit.
            raise ValueError(f"{what}: {name} is listed more than once")
        held[name] = digest
    return held


_NOT_FOUND = {"message": "Not Found"}
"""PyPI's own answer to a project or version it lacks, as JSON. A mistyped route or base answers 404 in another form
(an HTML page, or a server's own text), which is never "PyPI lacks that version"."""


def _get(url: str) -> tuple[int, bytes]:
    """The status (200 or 404) and the body, capped, of a GET. Raises RuntimeError for any other status, a request
    that fails, or a body over the cap."""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - https or a test's
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as answer:  # noqa: S310
            status, body = answer.status, answer.read(FETCH_CAP + 1)
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise RuntimeError(f"{url}: HTTP {err.code}") from err
        status, body = 404, err.read(FETCH_CAP + 1)
    except (urllib.error.URLError, OSError) as err:
        raise RuntimeError(f"{url}: {err}") from err
    if len(body) > FETCH_CAP:
        raise RuntimeError(f"{url}: the answer is over {FETCH_CAP} bytes")
    return status, body


def _says_not_found(body: bytes) -> bool:
    try:
        return json.loads(body) == _NOT_FOUND
    except ValueError:
        return False


def _project_answers(url: str) -> bool:
    """Whether the project route `url` is PyPI's answer: the project's own JSON, or PyPI's "Not Found" for a project
    with no release yet (it answers that for a registered project that has no file too)."""
    status, body = _get(url)
    if status == 404:
        return _says_not_found(body)
    try:
        document = json.loads(body)
    except ValueError:
        return False
    return isinstance(document, dict) and isinstance(document.get("info"), dict)


def json_api(base: str | None = None) -> Fetch:
    """A Fetch that asks PyPI's JSON API at `base` (JSON_API when None), bounded in time and size. Raises
    RuntimeError when the question can't be answered, so a failed request never reads as "nothing there". A 404 for
    the version means "nothing there" only when PyPI itself said so, and its route for the project answers too; a
    base that is wrong answers 404 to every route and so fails."""
    base = base or JSON_API

    def fetch(project: str, version: str) -> dict[str, str] | None:
        url = f"{base}/{project}/{version}/json"
        status, body = _get(url)
        if status == 404:
            if not (_says_not_found(body) and _project_answers(f"{base}/{project}/json")):
                raise RuntimeError(
                    f"{url}: HTTP 404 that is not PyPI's answer for a missing version; is {base} PyPI's JSON API?"
                )
            return None
        try:
            return _held(json.loads(body), url)
        except (ValueError, UnicodeDecodeError) as err:
            raise RuntimeError(str(err)) from err

    return fetch


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _releases(dist: Path) -> dict[tuple[str, str], dict[str, Path]]:
    """The built files grouped by the project version they are of."""
    groups: dict[tuple[str, str], dict[str, Path]] = {}
    for path in _files(dist):
        artifact = read_artifact(path)
        groups.setdefault((artifact.project, artifact.version), {})[path.name] = path
    return groups


@dataclass(frozen=True)
class Plan:
    upload: list[Path]
    present: list[Path]
    problems: list[str]


def _compare(key: tuple[str, str], built: dict[str, Path], held: dict[str, str]) -> Plan:
    project, version = key
    upload, present, problems = [], [], []
    for name, path in sorted(built.items()):
        if name not in held:
            upload.append(path)
        elif held[name] == _digest(path):
            present.append(path)
        else:
            problems.append(
                f"PyPI holds {name} with sha256 {held[name]}, and this build's is {_digest(path)}"
            )
    problems += [
        f"PyPI holds {name} of {project} {version}, which this build doesn't have"
        for name in held
        if name not in built
    ]
    return Plan(upload, present, problems)


def plan(dist: Path, fetch: Fetch) -> Plan:
    """Which built files go to PyPI: those it lacks. A file it holds with the same sha256 is left out, and one it
    holds with another sha256, or a file of the same version this build lacks, is a problem that stops the whole
    upload, and so is an empty `dist`. Raises RuntimeError when PyPI can't be asked."""
    releases = _releases(dist)
    if not releases:
        return Plan([], [], [f"{dist}: no wheel or sdist to upload"])
    upload, present, problems = [], [], []
    for key, built in sorted(releases.items()):
        part = _compare(key, built, fetch(*key) or {})
        upload += part.upload
        present += part.present
        problems += part.problems
    return Plan(upload, present, problems)


def confirm(
    dist: Path, fetch: Fetch, *, attempts: int = CONFIRM_ATTEMPTS, wait_s: float = CONFIRM_WAIT_S
) -> list[str]:
    """What keeps PyPI from holding exactly the built files, byte for byte; empty when it does. PyPI's JSON answer
    can trail an upload, so a file it doesn't list yet is asked again, up to `attempts` times; a file with another
    sha256 fails at once."""
    problems: list[str] = []
    for attempt in range(attempts):
        found = plan(dist, fetch)
        problems = found.problems + [f"PyPI doesn't hold {path.name} yet" for path in found.upload]
        if found.problems or not found.upload:
            return problems
        if attempt + 1 < attempts:
            time.sleep(wait_s)
    return problems

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The suites of ``providers/kernel`` and their locks (spec 016, FR-006; research R1).

Each suite has a small uv project under ``locks/<suite>/`` whose ``uv.lock`` pins every distribution of its
environment for CPython 3.12, with the sha256 of each file. ``write_locks`` locks each project and exports it with
``uv export --frozen``: the suite's lock, which a manifest names, and its test lock, the same set plus the ``test``
group. A manifest's lock lives in ``manifests/locks/``, so its path, ``locks/<manifest>.txt``, is relative to the
manifest's folder, where spec 010's loader reads it, in the checkout and in the wheel alike; the test locks stay in
``locks/``. An export leaves out every package that ``uv.lock`` takes from a folder (the project itself and the
workspace packages), which aren't published: ``environments.py`` adds them as wheels built from the checkout. A
manifest's lock ships inside the ``benchhand-kernel`` wheel, so it can't pin that wheel's sha256: it pins each of
``SHIPPED_PINS`` at the package's version and the empty file's sha256, the unpublished placeholder, on a line of its
own. A release stamps their version and keeps the placeholder; an installed host takes the release's own wheel of
each from its wheelhouse (``benchhand_core.freecad.workspace``, ``INSTALLED_PROVIDERS``; lead ruling of 2026-12-23,
bhn-qhi2r).

``drift`` gives every way the committed files differ from what ``write_locks`` would write: a lock or test lock
that isn't the export, a manifest whose lock sha256 isn't the lock's, a manifest whose ``requires-python`` isn't its
project's and its ``uv.lock``'s, a manifest whose dependencies aren't its project's with ``benchhand-kernel``
pinned at the package's version, a manifest ``==`` pin its lock doesn't pin at that version, and, when ``locked``
is set, a ``uv.lock`` that no longer matches its project (``uv lock --check``, which may read the index).
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.freecad.lock import UNPUBLISHED_SHA256

REPO_ROOT = Path(__file__).resolve().parents[3]
KERNEL_ROOT = REPO_ROOT / "providers" / "kernel"
PACKAGE = "benchhand-kernel"
EXPORT_TIMEOUT_S = 120
LOCK_TIMEOUT_S = 600
_SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)
_EXPORTED_PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+)", re.MULTILINE)
_FOLDER_SOURCES = ("directory", "editable", "path", "virtual")
SHIPPED_PINS = ("benchhand-contracts", "benchhand-kernel", "benchhand-provider", "benchhand-sdk")
"""benchhand's own distributions a kernel environment runs, which a manifest's lock pins at the placeholder: the
provider, the protocol and contracts it speaks, and the SDK the part models import (FR-043)."""


@dataclass(frozen=True)
class Suite:
    """One suite of ``providers/kernel``: its lock project, the manifest that names its lock (None for the
    standalone suite, which no provider runs), and the tests ``kernel-test`` runs by default."""

    name: str
    manifest: str | None
    tests: str

    def project(self, root: Path) -> Path:
        return root / "locks" / self.name

    def lock(self, root: Path) -> Path | None:
        return None if self.manifest is None else root / "manifests" / "locks" / f"{self.manifest}.txt"

    def test_lock(self, root: Path) -> Path:
        return root / "locks" / f"{self.manifest or self.name}.test.txt"

    def manifest_path(self, root: Path) -> Path | None:
        return None if self.manifest is None else root / "manifests" / f"{self.manifest}.toml"


SUITES = {
    suite.name: suite
    for suite in (
        Suite("cadquery", "kernel-cadquery", "providers/kernel/tests/kernel"),
        Suite("build123d", "kernel-build123d", "providers/kernel/tests/kernel"),
        Suite("standalone", None, "providers/kernel/tests/standalone"),
    )
}


class LockError(RuntimeError):
    """A uv command that failed, with the end of its output."""


def _uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise LockError("uv isn't on PATH")
    return uv


def _run(arguments: list[str], timeout: int) -> str:
    done = subprocess.run(  # noqa: S603 - a fixed argv
        [_uv(), *arguments], capture_output=True, text=True, timeout=timeout, check=False
    )
    if done.returncode != 0:
        raise LockError(f"uv {arguments[0]} failed: {done.stderr.strip()[-2000:]}")
    return done.stdout


def folder_packages(project: Path) -> dict[str, Path]:
    """Each package ``uv.lock`` takes from a folder, the workspace packages, by name, with its folder; the project
    itself, which is virtual, is left out."""
    lock = tomllib.loads((project / "uv.lock").read_text(encoding="utf-8"))
    found: dict[str, Path] = {}
    for package in lock.get("package", []):
        source = package.get("source", {})
        kind = next((key for key in _FOLDER_SOURCES if key in source), None)
        if kind is not None and kind != "virtual":
            found[package["name"]] = (project / source[kind]).resolve()
    return found


def _header(suite: Suite, test: bool) -> str:
    what = f"the test lock of the {suite.name} suite" if test else f"the lock of {suite.manifest}"
    head = f"# {what[0].upper()}{what[1:]}, exported by `task kernel-lock` from locks/{suite.name}/uv.lock for CPython 3.12.\n"
    if test or suite.manifest is None:
        return (
            head
            + "# The workspace packages are left out: `task kernel-env` adds each as a wheel built from the checkout.\n"
        )
    return head + (
        "# benchhand's own distributions are pinned at the unpublished placeholder: `task kernel-env` builds each\n"
        "# from the checkout, and an installed host takes each from the release's wheelhouse (README.md, Locks).\n"
    )


def placeholder_pins(root: Path) -> str:
    """The lines of a manifest's lock that pin each of ``SHIPPED_PINS`` at the package's version and the empty
    file's sha256."""
    version = _package_version(root)
    return "".join(f"{name}=={version} --hash=sha256:{UNPUBLISHED_SHA256}\n" for name in SHIPPED_PINS)


def export(suite: Suite, root: Path, *, test: bool) -> str:
    """The lock text ``write_locks`` writes for ``suite``: its export, or with ``test`` its test export."""
    project = suite.project(root)
    left_out = [
        argument for name in sorted(folder_packages(project)) for argument in ("--no-emit-package", name)
    ]
    groups = ["--group", "test"] if test else []
    arguments = ["export", "--frozen", "--no-default-groups", *groups, "--no-emit-project", *left_out]
    arguments += ["--no-header", "--format", "requirements-txt", "--project", str(project)]
    pins = "" if test or suite.manifest is None else placeholder_pins(root)
    return _header(suite, test) + pins + _run(arguments, EXPORT_TIMEOUT_S)


def _package_version(root: Path) -> str:
    return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def manifest_dependencies(suite: Suite, root: Path) -> list[str]:
    """The dependencies a suite's manifest declares: its project's, with benchhand-kernel pinned at the version of
    ``providers/kernel/pyproject.toml`` (FR-063)."""
    declared = tomllib.loads((suite.project(root) / "pyproject.toml").read_text(encoding="utf-8"))
    pin = f"{PACKAGE}=={_package_version(root)}"
    return [pin if name == PACKAGE else name for name in declared["project"]["dependencies"]]


def write_locks(root: Path = KERNEL_ROOT) -> None:
    """Lock each suite's project, write its lock and test lock, and set its manifest's lock sha256."""
    for suite in SUITES.values():
        _run(["lock", "--project", str(suite.project(root))], LOCK_TIMEOUT_S)
        suite.test_lock(root).write_text(export(suite, root, test=True), encoding="utf-8")
        lock, manifest = suite.lock(root), suite.manifest_path(root)
        if lock is None or manifest is None:
            continue
        body = export(suite, root, test=False).encode()
        lock.write_bytes(body)
        digest = hashlib.sha256(body).hexdigest()
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(_SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


def _file_drift(path: Path, expected: str) -> list[str]:
    if not path.is_file():
        return [f"{path.name} is missing"]
    if path.read_text(encoding="utf-8") != expected:
        return [f"{path.name} isn't the export of its uv.lock"]
    return []


def _environment(path: Path) -> dict[str, object]:
    """A manifest's ``[environment]`` table, or an empty one when it has none."""
    environment = tomllib.loads(path.read_text(encoding="utf-8")).get("environment")
    return environment if isinstance(environment, dict) else {}


def project_requires_python(suite: Suite, root: Path) -> str:
    """The Python constraint of the suite's lock project, which its ``uv.lock`` was resolved for."""
    declared = tomllib.loads((suite.project(root) / "pyproject.toml").read_text(encoding="utf-8"))
    return declared["project"]["requires-python"]


def _locked_requires_python(suite: Suite, root: Path) -> object:
    return tomllib.loads((suite.project(root) / "uv.lock").read_text(encoding="utf-8")).get("requires-python")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _exported_versions(lock: Path) -> dict[str, str]:
    """Each distribution of an exported lock, by its canonical name, with its pinned version."""
    if not lock.is_file():
        return {}
    return {
        _canonical(found["name"]): found["version"]
        for found in _EXPORTED_PIN.finditer(lock.read_text(encoding="utf-8"))
    }


def _python_drift(suite: Suite, root: Path, environment: dict[str, object]) -> list[str]:
    """A manifest's ``requires-python`` against its lock project's and its ``uv.lock``'s."""
    declared = environment.get("requires-python")
    problems: list[str] = []
    if declared != project_requires_python(suite, root):
        problems.append(f"{suite.manifest}.toml: its requires-python isn't its lock project's")
    if declared != _locked_requires_python(suite, root):
        problems.append(
            f"{suite.manifest}.toml: its requires-python isn't the one locks/{suite.name}/uv.lock has"
        )
    return problems


def _pin_drift(suite: Suite, root: Path, environment: dict[str, object], lock: Path) -> list[str]:
    """A manifest's dependencies against its lock project's, and each of its ``==`` pins against its lock, whose
    placeholder pins ``benchhand-kernel`` at the package's version."""
    declared = environment.get("dependencies")
    if declared != manifest_dependencies(suite, root):
        return [f"{suite.manifest}.toml: its dependencies aren't its lock project's"]
    locked = _exported_versions(lock)
    problems: list[str] = []
    for requirement in declared if isinstance(declared, list) else []:
        name, _, pinned = str(requirement).partition("==")
        version = pinned.partition(";")[0].strip()  # a pin with an environment marker, such as lib3mf's
        if version and locked.get(_canonical(name)) != version:
            problems.append(f"{suite.manifest}.toml: {lock.name} doesn't pin {requirement}")
    return problems


def _manifest_drift(suite: Suite, root: Path, lock: Path) -> list[str]:
    manifest = suite.manifest_path(root)
    if manifest is None:
        return []
    environment = _environment(manifest)
    problems: list[str] = []
    pinned = environment.get("lock")
    pinned = pinned if isinstance(pinned, dict) else {}
    if lock.is_file() and pinned.get("sha256") != hashlib.sha256(lock.read_bytes()).hexdigest():
        problems.append(f"{suite.manifest}.toml: its lock sha256 isn't the sha256 of {lock.name}")
    relative = lock.relative_to(manifest.parent).as_posix()
    if pinned.get("path") != relative:
        problems.append(f"{suite.manifest}.toml: its lock path isn't {relative}")
    problems += _python_drift(suite, root, environment)
    problems += _pin_drift(suite, root, environment, lock)
    return problems


def drift(root: Path = KERNEL_ROOT, *, locked: bool = True) -> list[str]:
    """Every difference between the committed locks and manifests and what ``write_locks`` would write."""
    problems: list[str] = []
    for suite in SUITES.values():
        if locked:
            try:
                _run(["lock", "--check", "--project", str(suite.project(root))], LOCK_TIMEOUT_S)
            except LockError:
                problems.append(
                    f"locks/{suite.name}/uv.lock doesn't match its pyproject.toml: run task kernel-lock"
                )
        problems += _file_drift(suite.test_lock(root), export(suite, root, test=True))
        lock = suite.lock(root)
        if lock is not None:
            problems += _file_drift(lock, export(suite, root, test=False))
            problems += _manifest_drift(suite, root, lock)
    return problems

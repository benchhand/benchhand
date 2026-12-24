# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A suite's environment, built through spec 010's environment builder (spec 016, FR-006; research R1).

The lock text the builder gets is the suite's committed lock, or its test lock, with one direct pin in front for
each workspace package its ``uv.lock`` takes from a folder: ``<name> @ file:///<wheel> --hash=sha256:<digest>``, in
place of the lock's placeholder pins of benchhand's own distributions (``locks.SHIPPED_PINS``). Each
wheel is built from the checkout with ``uv build`` and stored once by its sha256 under the cache root, so the
environment key covers the provider's own code by wheel hash, and a rebuild of the same sources finds the same
environment. A manifest's lock is read once and checked against its sha256 before anything is built.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.freecad.lock import UNPUBLISHED_SHA256
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.store import cache_root
from benchhand_core.providers.manifests import load_manifest

from kernel_env.locks import (
    KERNEL_ROOT,
    SHIPPED_PINS,
    LockError,
    Suite,
    export,
    folder_packages,
    project_requires_python,
)

WHEELS_FOLDER = "workspace-wheels"
"""The folder under the cache root that holds each built workspace wheel, under its sha256."""
WHEEL_BUILD_TIMEOUT_S = 300
_PLACEHOLDER_PIN = re.compile(
    rf"^(?:{'|'.join(map(re.escape, SHIPPED_PINS))})==[^\s;\\]+ --hash=sha256:{UNPUBLISHED_SHA256}\n",
    re.MULTILINE,
)


@dataclass(frozen=True)
class Wheel:
    """A workspace package's wheel, stored under its sha256."""

    name: str
    path: Path
    sha256: str

    def pin(self) -> str:
        return f"{self.name} @ {self.path.as_uri()} --hash=sha256:{self.sha256}\n"


def store_wheel(built: Path, store: Path) -> Wheel:
    data = built.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    folder = store / digest
    final = folder / built.name
    if not final.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        partial = folder / f".{built.name}.{os.urandom(4).hex()}"
        partial.write_bytes(data)
        partial.replace(final)  # one rename: another writer of this digest writes the same bytes
    name = built.name.split("-", 1)[0].replace("_", "-")
    return Wheel(name, final, digest)


def build_wheels(folders: dict[str, Path], store: Path) -> list[Wheel]:
    """A wheel of each workspace package in ``folders``, built with ``uv build`` and stored by its sha256."""
    uv = shutil.which("uv")
    if uv is None:
        raise LockError("uv isn't on PATH")
    wheels: list[Wheel] = []
    with tempfile.TemporaryDirectory(prefix="benchhand-kernel-wheels-") as scratch:
        for name, folder in sorted(folders.items()):
            out = Path(scratch, name)
            done = subprocess.run(  # noqa: S603 - a fixed argv
                [uv, "build", "--wheel", "--quiet", "--out-dir", str(out), str(folder)],
                capture_output=True,
                text=True,
                timeout=WHEEL_BUILD_TIMEOUT_S,
                check=False,
            )
            built = sorted(out.glob("*.whl"))
            if done.returncode != 0 or len(built) != 1:
                raise LockError(f"the wheel of {name} didn't build: {done.stderr.strip()[-2000:]}")
            wheels.append(store_wheel(built[0], store))
    return wheels


def lock_bytes(suite: Suite, root: Path, *, test: bool) -> bytes:
    """The suite's lock or test lock as committed. A manifest's lock must hash to the manifest's sha256. The
    standalone suite has no provider, so no committed lock: its bare lock, for the environment that holds build123d
    and benchhand-sdk and no test tool (FR-050), is its ``uv.lock``'s export without the test group, which the lock
    check compares the test lock with too."""
    if not test and suite.manifest is None:
        return export(suite, root, test=False).encode()
    path = suite.test_lock(root) if test else suite.lock(root)
    if path is None:
        raise LockError(f"the {suite.name} suite has no lock")
    data = path.read_bytes()
    manifest_path = suite.manifest_path(root)
    if not test and manifest_path is not None:
        lock = getattr(load_manifest(manifest_path).environment, "lock", None)
        if lock is None or hashlib.sha256(data).hexdigest() != lock.sha256:
            raise LockError(
                f"{path.name} doesn't hash to the sha256 of {manifest_path.name}: run task kernel-lock"
            )
    return data


def without_placeholders(lock: str) -> str:
    """``lock`` without its placeholder pins of ``SHIPPED_PINS``, whose checkout wheels take their place."""
    return _PLACEHOLDER_PIN.sub("", lock)


def suite_requires_python(suite: Suite, root: Path) -> str:
    """The suite's Python constraint: its lock project's, which must be its manifest's too."""
    constraint = project_requires_python(suite, root)
    manifest_path = suite.manifest_path(root)
    if manifest_path is not None:
        declared = getattr(load_manifest(manifest_path).environment, "requires_python", None)
        if declared != constraint:
            raise LockError(
                f"{manifest_path.name} requires Python {declared}, but locks/{suite.name} is locked for "
                f"{constraint}: run task kernel-lock -- --check"
            )
    return constraint


def build_environment(suite: Suite, *, test: bool, root: Path = KERNEL_ROOT) -> Path:
    """The folder of the suite's environment, built from its lock (or its test lock) and the workspace wheels. The
    standalone suite's lock is its bare one: build123d, its dependencies and benchhand-sdk, and nothing else."""
    python = suite_requires_python(suite, root)
    lock = lock_bytes(suite, root, test=test).decode("utf-8")
    cache = cache_root(os.environ)
    wheels = build_wheels(folder_packages(suite.project(root)), cache / WHEELS_FOLDER)
    text = "".join(wheel.pin() for wheel in wheels) + without_placeholders(lock)
    uv = shutil.which("uv")
    if uv is None:
        raise LockError("uv isn't on PATH")
    provider = f"{suite.manifest or 'kernel-' + suite.name}{'-test' if test else ''}"
    request = BuildRequest(provider, python, (), text)
    return EnvironmentBuilder(uv=uv, cache=cache).build(request).path

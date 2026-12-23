# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's hand-off of the built ``freecad`` environment to the provider (design-v8.7 §22, M4.17b; O26).

The real ``ProviderHost`` starts the shipped manifest's provider, with its own lock swapped for an empty one and
the stand-in ``freecadcmd`` found as a supported FreeCAD 1.1.4. The host builds the environment from the lock's
bytes through spec 010's builder and spec 015's steps, and the shipped command reads it from
``BENCHHAND_FREECAD_ENVIRONMENT``. ``cad-app/document-export`` then answers about the part's STEP, which it only reaches
with an environment; with none it answers that no environment was handed over (``document_export.NO_ENVIRONMENT``).
``test_document_export_freecad.py`` runs the shipped command under the real FreeCAD.

The ``wheel`` test starts the shipped manifest with its own lock, as a source checkout's host does: the lock pins
benchhand's own distributions at the unpublished placeholder, so the host builds them from the workspace and pins them
by their sha256 (``benchhand_core.freecad.workspace``). The stand-in runs under a CPython 3.11 of its own, FreeCAD
1.1.4's Python, so the lock's ``cp311`` wheels install.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from benchhand_cad_app_freecad.hooks.document_export import NO_ENVIRONMENT
from benchhand_core.freecad.environment import SITE_FOLDER
from benchhand_core.freecad.workspace import WHEELS_FOLDER
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.store import MARKER_FILE, environments_folder
from freecad_stand_in import (
    WAIT,
    FoundFreeCAD,
    World,
    host_over,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
    reason_of,
)
from test_document_export import METHOD, SHIPPED, scene

LOCK = b"# no packages: the environment's site/ stays empty\n"
LOCKED_SECTION = re.compile(r'\[environment\.lock\]\npath = ".*"\nsha256 = ".*"\n')
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv")


def manifest_with_lock(folder: Path, lock: bytes) -> Path:
    """The shipped manifest, whose lock is ``lock`` (a file named ``empty.lock`` beside it) in place of the shipped
    one, which needs the network."""
    folder.mkdir()
    (folder / "empty.lock").write_bytes(lock)
    section = f'[environment.lock]\npath = "empty.lock"\nsha256 = "{hashlib.sha256(LOCK).hexdigest()}"\n'
    manifest = folder / "benchhand-provider.toml"
    manifest.write_text(LOCKED_SECTION.sub(section, SHIPPED.read_text(), count=1))
    return manifest


def world_over(root: Path, lock: bytes = LOCK, *, version: str | None = "1.1.4") -> tuple[World, Path]:
    """The host over the locked manifest, and its environment cache."""
    stand_in = make_stand_in(root / "freecad")
    cache = root / "cache"
    assert UV is not None
    world = host_over(
        root / "world",
        stand_in,
        manifest=manifest_with_lock(root / "manifest", lock),
        name="freecad",
        freecad=FoundFreeCAD(stand_in.freecadcmd, version=version),
        builder=EnvironmentBuilder(UV, cache),
    )
    return world, cache


def export(world: World, step: Path):  # noqa: ANN201 - the host's outcome type isn't public
    return world.lease("freecad").call(METHOD, world.params(world.out_dir(), **scene(step))).result(WAIT * 4)


def test_the_host_builds_the_locked_environment_and_the_hook_gets_it(tmp_path: Path) -> None:
    world, cache = world_over(tmp_path)
    try:
        outcome = export(world, tmp_path / "missing.step")
    finally:
        world.host.close()

    assert outcome.coverage == "unknown"
    assert reason_of(outcome) == "the STEP of CUB-0001 isn't a readable file, so no document was written"
    assert NO_ENVIRONMENT not in reason_of(outcome)
    assert len(list(environments_folder(cache).rglob(MARKER_FILE))) == 1


def test_a_lock_that_differs_from_its_sha256_builds_nothing_and_starts_no_provider(tmp_path: Path) -> None:
    world, cache = world_over(tmp_path, lock=LOCK + b"# changed\n")
    try:
        outcome = export(world, tmp_path / "missing.step")
    finally:
        world.host.close()

    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "provider-environment-failed"
    assert "doesn't hash to its sha256" in (outcome.reason or "")
    assert (
        not environments_folder(cache).exists() or list(environments_folder(cache).rglob(MARKER_FILE)) == []
    )


def test_a_freecad_whose_version_isnt_read_builds_nothing_and_starts_no_provider(tmp_path: Path) -> None:
    world, cache = world_over(tmp_path, version=None)
    try:
        outcome = export(world, tmp_path / "missing.step")
    finally:
        world.host.close()

    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "provider-environment-failed"
    assert "couldn't be read" in (outcome.reason or "")
    assert (
        not environments_folder(cache).exists() or list(environments_folder(cache).rglob(MARKER_FILE)) == []
    )


def python_3_11(root: Path) -> str:
    """A CPython 3.11 that uv installs, whatever ran this test: FreeCAD 1.1.4's Python."""
    assert UV is not None
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}
    subprocess.run([UV, "python", "install", "3.11"], cwd=root, env=env, check=True, capture_output=True)
    found = subprocess.run(
        [UV, "python", "find", "3.11"], cwd=root, env=env, check=True, capture_output=True, text=True
    )
    return found.stdout.strip()


@pytest.mark.wheel
def test_the_shipped_lock_builds_through_the_host_with_the_workspace_wheels(tmp_path: Path) -> None:
    """The shipped manifest and lock, unchanged: the host builds the workspace's wheels in place of the lock's
    placeholder pins, installs the lock into ``site/``, and the provider imports from it and answers the hook."""
    assert UV is not None
    stand_in = make_stand_in(tmp_path / "freecad", python=python_3_11(tmp_path))
    cache = tmp_path / "cache"
    world = host_over(
        tmp_path / "world",
        stand_in,
        manifest=SHIPPED,
        name="freecad",
        freecad=FoundFreeCAD(stand_in.freecadcmd),
        builder=EnvironmentBuilder(UV, cache),
    )
    try:
        outcome = export(world, tmp_path / "missing.step")
    finally:
        world.host.close()

    assert outcome.failure is None, outcome.reason
    assert reason_of(outcome) == "the STEP of CUB-0001 isn't a readable file, so no document was written"
    (marker,) = environments_folder(cache).rglob(MARKER_FILE)
    installed = {path.name.split("-")[0] for path in (marker.parent / SITE_FOLDER).glob("*.dist-info")}
    assert {"benchhand_contracts", "benchhand_freecad", "benchhand_provider", "pydantic"} <= installed
    kept = {path.name.split("-")[0] for path in (cache / WHEELS_FOLDER).rglob("*.whl")}
    assert kept == {"benchhand_contracts", "benchhand_freecad", "benchhand_provider"}

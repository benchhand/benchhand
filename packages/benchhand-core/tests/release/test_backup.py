# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A backup made by design-v8.7 §1's rule and restored into a clean folder (M5.6, bead bhn-dvcjf.6) [C-35].

§1's rule: copy the repo, its git dir included, while benchhand is closed. That copy holds ``<C>``, which sits in the
git dir, so a released large output under ``<C>/large/`` comes with it, and so do ``.benchhand/recovered/`` and
``exports/``, which sit in the project folder and aren't in git.

The release cases save a copy of ``tests/fixtures/lamp-fdm`` with the large-file threshold lowered, build it on the
in-process kernel, attach, approve and compose it with the real release tools (``release/test_release_compose.py``),
so its viewer is a large output that the release ships. A restore of the saved version over an unsaved edit of
``spec.md`` then displaces the edit into ``.benchhand/recovered/``. The repo is copied with no benchhand process
running, and the copy is copied again into a clean folder at another path. There the workspace's own ``benchhand
verify --json`` runs as a process of its own, with an empty home, and its envelope is read.

The interruption case kills a restore at its named step ``installed(spec.md)``, so the backup holds a pending write
plan, which §1 says isn't disposable; the restored copy finishes it either way and keeps the edit.

With the installed-wheel journey (tests/test_acceptance_journey.py) it is rc.11's acceptance, ``pytest -m rc11``."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_core.kernel import attach as attaching
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.recovered import Recovered, list_slots
from benchhand_core.project.restore import restore_version
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from project.save_support import World, saved, world

from release.test_release_compose import approved, built, composed, entries
from release.test_release_tag import _kill_at

pytestmark = [pytest.mark.rc11]

BENCHHAND = Path(sys.executable).with_name("benchhand")
"""The workspace's ``benchhand`` console script, beside this interpreter: the command the rule's restore is held to."""
LARGE = 4096
EDIT = b"\nAn unsaved line of the user's, which the restore displaces.\n"
SPEC = "spec.md"
CLI_TIMEOUT_S = 120


@pytest.fixture(autouse=True)
def no_signing_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads the configuration of an empty home, so no signing key of the machine's user is found."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


@dataclass(frozen=True)
class Released:
    """The lamp's repo after its release and the restore over the edit: its project folder's path inside the repo,
    the version, the release's zip, and the sha256 of each file of ``<C>/large/``."""

    project: World
    version: str
    zip: str
    large: dict[str, str]


def _store(folder: Path) -> Store:
    store = find_store(folder)
    assert isinstance(store, Store), store
    return store


def _large_files(folder: Path) -> dict[str, str]:
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    large = project_store_dir(_store(folder), opened.project_id) / attaching.LARGE_DIR
    if not large.is_dir():
        return {}
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(large.iterdir())}


def _edit_and_restore(project: World, version: str) -> None:
    """An unsaved edit of ``spec.md``, then a restore of ``version`` over it, which displaces the edit."""
    spec = project.folder / SPEC
    spec.write_bytes(spec.read_bytes() + EDIT)
    done = restore_version(project.open(), version, new_ulid())
    assert isinstance(done, Replayed) and done.finished, done


@pytest.fixture(scope="module")
def released(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Released]:
    """One release of the lamp, with its viewer a large output, and the restore over the edit, for the module: each
    case backs up and restores a copy of it."""
    tmp_path = tmp_path_factory.mktemp("released")
    with (
        pytest.MonkeyPatch.context() as patch
    ):  # an empty home: git finds no signing key of the machine's user
        home = tmp_path / "home"
        home.mkdir()
        patch.setenv("HOME", str(home))
        patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        patch.setattr(attaching, "LARGE_BYTES", LARGE)
        project, version = built(tmp_path / "work")
        approved(project, version)
        found = composed(project, version)
        _edit_and_restore(project, version)
        yield Released(project, version, found.zip, _large_files(project.folder))


def backed_up_and_restored(project: World, scratch: Path) -> Path:
    """§1's rule: the repo copied, its git dir included, with no benchhand process running; then that backup copied
    into a clean folder at another path. The restored project folder."""
    backup = scratch / "backup" / project.root.name
    shutil.copytree(project.root, backup, symlinks=True)
    clean = scratch / "a clean folder"
    clean.mkdir()
    restored = clean / project.root.name
    shutil.copytree(backup, restored, symlinks=True)
    return restored / project.folder.relative_to(project.root)


def benchhand_verify(folder: Path, home: Path) -> tuple[int, dict[str, Any]]:
    """``benchhand verify --json`` run in ``folder`` as a process of its own: its exit status and its envelope."""
    assert BENCHHAND.is_file(), f"{BENCHHAND} is missing: the workspace installs the benchhand console script"
    home.mkdir(parents=True, exist_ok=True)
    environ = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "BENCHHAND_STATE_DIR": str(home / "state"),
    }
    done = subprocess.run(  # noqa: S603 - the workspace's console script, with fixed arguments
        [str(BENCHHAND), "verify", "--json"],
        cwd=folder,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
        timeout=CLI_TIMEOUT_S,
    )
    return done.returncode, json.loads(done.stdout)


def _verdicts(envelope: dict[str, Any]) -> dict[str, str]:
    return {row["check"]: row["verdict"] for row in envelope["payload"]["checks"]}


def _slots(folder: Path) -> list[tuple[str, str]]:
    """Each slot of ``.benchhand/recovered/`` as ``recovered list`` gives it: its path and the sha256 it holds."""
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    found = list_slots(World(folder, folder, folder).site(opened))
    assert isinstance(found, Recovered), found
    return [(report.path, report.start) for report in found.slots.slots]


def test_a_backup_holding_a_released_large_output_and_a_recovered_file_restored_into_a_clean_folder_passes_verify(
    released: Released, tmp_path: Path
) -> None:
    """The bead's acceptance [C-35]: the restored copy holds each ``<C>/large/`` file with its bytes, the release's
    large viewer among them, and the recovered edit, and ``benchhand verify`` passes every check of the released
    version there, its issued zip present."""
    folder = backed_up_and_restored(released.project, tmp_path / "scratch")

    code, envelope = benchhand_verify(folder, tmp_path / "verifier")

    manifest = ReleaseManifest.model_validate_json(
        entries((folder / released.zip).read_bytes())["manifest.json"]
    )
    viewer = next(entry for entry in manifest.entries if entry.path == "viewer.html")
    assert viewer.size >= LARGE and viewer.sha256 in released.large
    assert _large_files(folder) == released.large
    edited = hashlib.sha256((released.project.folder / SPEC).read_bytes() + EDIT).hexdigest()
    assert (SPEC, edited) in _slots(folder)
    assert (code, envelope["status"], envelope["payload"]["version"]) == (0, "ok", released.version)
    assert _verdicts(envelope) == {
        "manifest": "pass",
        "machines": "pass",
        "build": "pass",
        "reuse": "pass",
        "release_tag": "pass",
        "zip": "pass",
        "entries": "pass",
    }
    assert envelope["payload"]["zip"]["present"] is True
    assert envelope["payload"]["untagged"] == []


def test_a_backup_that_left_out_the_large_files_fails_verify_and_never_passes(
    released: Released, tmp_path: Path
) -> None:
    """§1 says ``<C>/large/`` needs its own copy when the backup isn't the whole git dir: a restore without it holds
    a build that isn't whole, so ``benchhand verify`` fails the build and exits 1."""
    folder = backed_up_and_restored(released.project, tmp_path / "scratch")
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    shutil.rmtree(project_store_dir(_store(folder), opened.project_id) / attaching.LARGE_DIR)

    code, envelope = benchhand_verify(folder, tmp_path / "verifier")

    assert (code, envelope["verdict"]) == (1, "fail")
    assert _verdicts(envelope)["build"] == "fail"
    assert "pass" not in {_verdicts(envelope)[check] for check in ("build", "entries")}


@pytest.mark.parametrize(("direction", "kept"), [(RESUME, "slot"), (ABORT, "folder")])
def test_a_backup_taken_after_a_restore_killed_at_a_named_step_finishes_there_and_keeps_the_edit(
    tmp_path: Path, direction: str, kept: str
) -> None:
    """§1: a pending write plan isn't disposable. A restore over the edit is killed at ``installed(spec.md)``, the
    repo is backed up and restored into a clean folder, and the replay there finishes in either direction. On resume
    the saved bytes are in place and the edit is in a recovered slot; on abort the edit is back in place. The edit is
    never lost."""
    (tmp_path / "work").mkdir()
    project = world(tmp_path / "work")
    version = saved(project.save("the bracket")).version
    spec = project.folder / SPEC
    original = spec.read_bytes()
    spec.write_bytes(original + EDIT)
    _kill_at(project, f"installed({SPEC})", lambda: restore_version(project.open(), version, new_ulid()))
    folder = backed_up_and_restored(project, tmp_path / "scratch")
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    assert "write.interrupted" in [finding.code for finding in opened.findings]

    done = replay(World(folder, folder, folder).site(opened), direction)

    assert isinstance(done, Replayed) and done.finished, done
    edited = hashlib.sha256(original + EDIT).hexdigest()
    if kept == "slot":
        assert (folder / SPEC).read_bytes() == original
        assert (SPEC, edited) in _slots(folder)
    else:
        assert (folder / SPEC).read_bytes() == original + EDIT
    assert not isinstance(open_project(folder), Finding)

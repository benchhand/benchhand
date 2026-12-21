# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Seals in a process of its own: ``python seal_in_process.py '<json>'``, for the seal race and publication tests.

With ``kill_at`` in the JSON (and ``root``), the process seals once and kills itself with ``SIGKILL`` at that
boundary of research R6's publish table, so the next seal meets what a crash there leaves:

- ``during_assembly``: step 7 wrote the version's text files in its assembly folder, before its binaries and its
  ``manifest.json``;
- ``during_intent``: step 8 synced the intent's temporary file and hasn't linked it into place;
- ``before_intent``: step 7 is done, the assembly stands, step 8 hasn't written the intent;
- ``after_intent``: the intent stands, the version isn't published (step 9 not begun);
- ``after_publish``: the version is published, its claim not written (step 10 not begun);
- ``during_carried:<k>``: the claim stands and the first ``k`` carried checks are published (step 11);
- ``after_carried``: every carried check stands, the managed files aren't restored (step 12 not begun);
- ``after_managed``: the managed files are restored, the cleanup hasn't begun (step 13);
- ``during_cleanup``: the cleanup removed the sealed build's intent, and nothing after that;
- ``after_removing``: the cleanup renamed the sealed build's folder to ``.removing-<job-id>/`` and synced staging,
  and removed nothing of it;
- ``during_removing``: the cleanup removed ``build.json`` from ``.removing-<job-id>/``, and nothing else of it.

``fail_versions_sync`` true makes the sync of ``sealed/versions/`` after the publishing rename fail with ``EIO``. A
seal that answers before its kill point writes the answer to stdout and exits 3.

Without ``kill_at`` it seals round after round, for the race tests. The JSON holds ``root`` (the project),
``folder``, ``name``, ``rounds`` and ``role``. In round ``n`` the process creates ``<folder>/ready-<name>-<n>``,
waits for ``<folder>/go-<name>-<n>``, seals, and writes what the seal answered to
``<folder>/result-<name>-<n>.json``: ``{"version", "manifest_sha256", "carried", "not_carried", "findings",
"elapsed"}`` for a published version, ``{"refused", "elapsed"}`` with the finding codes for a refusal; ``elapsed`` is
the seconds the seal took. The contender waits for the project lock ``lock_wait_seconds`` (default 0.5) in the JSON.

The ``holder`` pauses its seal, still under the project lock, at ``pause_at``: ``publish`` (the default), after its
intent and before the version's publish (step 9), or ``claim``, after the publish and before the claim (step 10). It
creates ``<folder>/holding-<n>`` and waits for ``<folder>/release-<n>``. The ``contender`` seals while the holder
waits there. The ``contender`` creates ``<folder>/contending-<n>`` when its seal first finds the project lock held and
waits for it, so a test can release the holder only once the contender is waiting. A marker that doesn't come within ``WAIT_SECONDS`` ends the process."""

from __future__ import annotations

import errno
import json
import os
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import atomic, bundles, carry, cleanup, lock, seal
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import SealOutcome, SealRefused

WAIT_SECONDS = 60.0
CONTENDER_LOCK_WAIT_SECONDS = 0.5
UNKILLED_EXIT = 3


def _answer(outcome: SealOutcome | SealRefused) -> dict[str, Any]:
    if isinstance(outcome, SealRefused):
        return {"refused": [finding.code for finding in outcome.findings]}
    return {
        "version": outcome.version,
        "manifest_sha256": outcome.manifest_sha256,
        "carried": [entry.subject for entry in outcome.carried],
        "not_carried": [[entry.subject, entry.reason.value] for entry in outcome.not_carried],
        "findings": [finding.code for finding in outcome.findings],
    }


def _wait_for(marker: Path) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not marker.exists():
        if time.monotonic() > deadline:
            sys.exit(f"no {marker.name} within {WAIT_SECONDS} s")
        time.sleep(0.005)


def _kill() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def _killed_before(real: Callable[..., Any]) -> Callable[..., Any]:
    def killed(*args: Any, **kwargs: Any) -> Any:
        _kill()
        return real(*args, **kwargs)

    return killed


def _killed_after_publishes(real: Callable[..., Any], count: int) -> Callable[..., Any]:
    published = 0

    def publish(*args: Any, **kwargs: Any) -> Any:
        nonlocal published
        folder = real(*args, **kwargs)
        published += 1
        if published == count:
            _kill()
        return folder

    return publish


def _killed_after_intent_removed(
    layout: ProjectLayout, real: Callable[[Path], None]
) -> Callable[[Path], None]:
    def sync(folder: Path) -> None:
        real(folder)
        if Path(folder).parent == layout.staging and not (Path(folder) / "seal.json").exists():
            _kill()

    return sync


def _killed_after_removing_rename(
    layout: ProjectLayout, real: Callable[[Path], None]
) -> Callable[[Path], None]:
    def sync(folder: Path) -> None:
        real(folder)
        if Path(folder) == layout.staging and any(
            name.startswith(".removing-") for name in os.listdir(folder)
        ):
            _kill()

    return sync


def _killed_during_removal(real: Callable[..., None]) -> Callable[..., None]:
    def rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).name.startswith(".removing-") and Path(path).is_dir():
            (Path(path) / "build.json").unlink()
            _kill()
        real(path, *args, **kwargs)

    return rmtree


def _killed_at_intent_link(real: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
    def link(source: Any, target: Any) -> None:
        if Path(target).name == "seal.json":
            _kill()
        real(source, target)

    return link


def _failing_versions_sync(layout: ProjectLayout, real: Callable[[Path], None]) -> Callable[[Path], None]:
    def sync(folder: Path) -> None:
        if Path(folder) == layout.sealed(BundleKind.versions):
            raise OSError(errno.EIO, "I/O error")
        real(folder)

    return sync


def _arm(layout: ProjectLayout, kill_at: str) -> None:
    """Patch the seal's step at `kill_at` so that the process kills itself there."""
    point, _, count = kill_at.partition(":")
    if point == "during_assembly":
        bundles._link_binaries = _killed_before(bundles._link_binaries)
    elif point == "during_intent":
        atomic.os.link = _killed_at_intent_link(
            atomic.os.link
        )  # the process ends here, so os.link is its own
    elif point == "before_intent":
        seal._write_intent = _killed_before(seal._write_intent)
    elif point == "after_intent":
        seal.publish_bundle = _killed_before(seal.publish_bundle)
    elif point == "after_publish":
        seal.write_label_claim = _killed_before(seal.write_label_claim)
    elif point == "during_carried":
        carry.publish_bundle = _killed_after_publishes(carry.publish_bundle, int(count))
    elif point == "after_carried":
        seal.restore_managed_files = _killed_before(seal.restore_managed_files)
    elif point == "after_managed":
        seal.clean_staging = _killed_before(seal.clean_staging)
    elif not _arm_cleanup(layout, point):
        sys.exit(f"no kill point {kill_at!r}")


def _arm_cleanup(layout: ProjectLayout, point: str) -> bool:
    """Patch the cleanup at `point` of step 13 so that the process kills itself there; False for another point."""
    if point == "during_cleanup":
        cleanup.sync_folder = _killed_after_intent_removed(layout, cleanup.sync_folder)
    elif point == "after_removing":
        cleanup.sync_folder = _killed_after_removing_rename(layout, cleanup.sync_folder)
    elif point == "during_removing":
        cleanup.shutil.rmtree = _killed_during_removal(
            cleanup.shutil.rmtree
        )  # the process ends here, so shutil.rmtree is its own
    else:
        return False
    return True


def _killed_seal(config: dict[str, Any]) -> None:
    layout = ProjectLayout(Path(config["root"]))
    if config.get("fail_versions_sync"):
        bundles.sync_folder = _failing_versions_sync(layout, bundles.sync_folder)
    _arm(layout, config["kill_at"])
    print(json.dumps(_answer(seal.seal(layout))))
    sys.exit(UNKILLED_EXIT)


class _Contending:
    """Stands in for the `time` of `lock.py`, whose `_take` sleeps only after a failed nonblocking `flock`: the first
    sleep of a round is the contender meeting the held lock, and marks it."""

    monotonic = staticmethod(time.monotonic)

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.number = 0

    def sleep(self, seconds: float) -> None:
        (self.folder / f"contending-{self.number}").touch()
        time.sleep(seconds)


class _Held:
    """The holder's step at its pause point: marks that the seal holds the lock there, waits for the release, then
    runs the step."""

    def __init__(self, folder: Path, real: Callable[..., Any]) -> None:
        self.folder = folder
        self.number = 0
        self._real = real

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        (self.folder / f"holding-{self.number}").touch()
        _wait_for(self.folder / f"release-{self.number}")
        return self._real(*args, **kwargs)


def _rounds(config: dict[str, Any]) -> None:
    layout = ProjectLayout(Path(config["root"]))
    folder = Path(config["folder"])
    name = config["name"]
    step = "write_label_claim" if config.get("pause_at") == "claim" else "publish_bundle"
    held = _Held(folder, getattr(seal, step))
    contending = _Contending(folder)
    if config["role"] == "holder":
        setattr(seal, step, held)
    else:
        # `lock.py:_take` polls the real nonblocking flock until LOCK_WAIT_SECONDS has passed. By default the
        # contender waits 0.5 s instead of 10 s, so that it answers `storage.busy` while the holder still holds the
        # lock; a test that wants it to outwait the holder sets `lock_wait_seconds` higher.
        lock.LOCK_WAIT_SECONDS = config.get("lock_wait_seconds", CONTENDER_LOCK_WAIT_SECONDS)
        lock.time = contending
    for number in range(1, config["rounds"] + 1):
        held.number = contending.number = number
        (folder / f"ready-{name}-{number}").touch()
        _wait_for(folder / f"go-{name}-{number}")
        started = time.monotonic()
        outcome = seal.seal(layout)
        answer = _answer(outcome) | {"elapsed": time.monotonic() - started}
        written = folder / f"result-{name}-{number}.json.partial"
        written.write_text(json.dumps(answer))
        written.rename(folder / f"result-{name}-{number}.json")


settings = json.loads(sys.argv[1])
if "kill_at" in settings:
    _killed_seal(settings)
else:
    _rounds(settings)

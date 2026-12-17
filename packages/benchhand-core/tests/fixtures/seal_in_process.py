# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Seals in a process of its own, round after round: ``python seal_in_process.py '<json>'``, for the seal race
tests. The JSON holds ``root`` (the project), ``folder``, ``name``, ``rounds`` and ``role``. In round ``n`` the
process creates ``<folder>/ready-<name>-<n>``, waits for ``<folder>/go-<name>-<n>``, seals, and writes what the seal
answered to ``<folder>/result-<name>-<n>.json``: ``{"version", "manifest_sha256", "carried", "not_carried",
"findings", "elapsed"}`` for a published version, ``{"refused", "elapsed"}`` with the finding codes for a refusal;
``elapsed`` is the seconds the seal took.

The ``holder`` pauses its seal at the version's publish (step 9), still under the project lock: it creates
``<folder>/holding-<n>`` and waits for ``<folder>/release-<n>`` before the rename. The ``contender`` seals while
the holder waits there. A marker that doesn't come within ``WAIT_SECONDS`` ends the process."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from benchhand_core.storage import lock, seal
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import SealOutcome, SealRefused

WAIT_SECONDS = 60.0
CONTENDER_LOCK_WAIT_SECONDS = 0.5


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


class _HeldPublish:
    """`publish_bundle` for the holder: marks that the seal holds the lock at its publish, waits for the release,
    then publishes."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.number = 0
        self._publish = seal.publish_bundle

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        (self.folder / f"holding-{self.number}").touch()
        _wait_for(self.folder / f"release-{self.number}")
        return self._publish(*args, **kwargs)


config = json.loads(sys.argv[1])
layout = ProjectLayout(Path(config["root"]))
folder = Path(config["folder"])
name = config["name"]
held = _HeldPublish(folder)
if config["role"] == "holder":
    seal.publish_bundle = held
else:
    # `lock.py:_take` polls the real nonblocking flock until LOCK_WAIT_SECONDS has passed; the contender waits 0.5 s
    # instead of 10 s, so that it answers `storage.busy` while the holder still holds the lock.
    lock.LOCK_WAIT_SECONDS = CONTENDER_LOCK_WAIT_SECONDS
for number in range(1, config["rounds"] + 1):
    held.number = number
    (folder / f"ready-{name}-{number}").touch()
    _wait_for(folder / f"go-{name}-{number}")
    started = time.monotonic()
    outcome = seal.seal(layout)
    answer = _answer(outcome) | {"elapsed": time.monotonic() - started}
    written = folder / f"result-{name}-{number}.json.partial"
    written.write_text(json.dumps(answer))
    written.rename(folder / f"result-{name}-{number}.json")

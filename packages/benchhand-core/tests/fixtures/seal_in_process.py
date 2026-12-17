# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Seals in a process of its own, round after round: ``python seal_in_process.py '<json>'``, for the seal race
tests. The JSON holds ``root`` (the project), ``folder``, ``name`` and ``rounds``. In round ``n`` the process
creates ``<folder>/ready-<name>-<n>``, waits for ``<folder>/go-<n>``, seals, and writes what the seal answered to
``<folder>/result-<name>-<n>.json``: ``{"version", "manifest_sha256", "carried", "not_carried", "findings"}`` for a
published version, ``{"refused"}`` with the finding codes for a refusal. A ``go`` file that doesn't come within
``WAIT_SECONDS`` ends the process."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from benchhand_core.storage import seal
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import SealOutcome, SealRefused

WAIT_SECONDS = 60.0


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


def _wait_for(go: Path) -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while not go.exists():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.005)
    return True


config = json.loads(sys.argv[1])
layout = ProjectLayout(Path(config["root"]))
folder = Path(config["folder"])
name = config["name"]
for number in range(1, config["rounds"] + 1):
    (folder / f"ready-{name}-{number}").touch()
    if not _wait_for(folder / f"go-{number}"):
        sys.exit(f"no go-{number} within {WAIT_SECONDS} s")
    answer = json.dumps(_answer(seal.seal(layout)))
    written = folder / f"result-{name}-{number}.json.partial"
    written.write_text(answer)
    written.rename(folder / f"result-{name}-{number}.json")

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider against the conformance kit, and its manifest and lock.

A ``solver/density`` input names its ``field`` by an absolute path beneath the request's ``outDir``: the kit fills
in ``${outDir}`` for each call, so its inputs are the cantilever's. ``call`` and ``outside`` stop after three
iterations; ``slow`` runs up to 200, many seconds, so the live ``cancel``, ``timeout`` and ``shutdown-in-flight``
cases reach it in flight. Every density result is ``unknown``, so any input is outside the hook's coverage.
"""

from __future__ import annotations

import hashlib

from benchhand_provider.conformance import load_manifest, run_conformance
from conftest import COMMAND, MANIFEST, cantilever_input
from lock import LOCK, exported_lock

FIELD = "${outDir}/topopt/density.vtu"
INPUTS = {
    "cli/run": {
        "call": {"command": "probe", "args": []},
        "expect": {"coverage": "pass"},
        "outside": {"command": "probe", "args": ["--words"]},
    },
    "solver/density": {
        "call": cantilever_input(maxIterations=3, field=FIELD),
        "outside": cantilever_input(maxIterations=3, field=FIELD),
        "slow": cantilever_input(volumeFraction=0.3, filterRadiusMm=6.0, maxIterations=200, field=FIELD),
    },
}

APPLICABLE_CASES = [
    "call",
    "coverage",
    "cancel",
    "cancel-examples",
    "timeout",
    "shutdown-in-flight",
    "hook-examples",
    "schema-refusals",
    "request-examples",
    "initialize-examples",
    "request-ids",
    "framing-recoverable",
    "framing-fatal",
    "message-limits",
    "before-initialize",
    "version-range",
    "initialize",
    "features",
    "unknown-method",
    "concurrent",
    "crash",
    "exit-in-flight",
    "shutdown",
]


def test_the_provider_passes_every_case_of_the_kit() -> None:
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), inputs=INPUTS, only=APPLICABLE_CASES)
    statuses = {case.name: (case.status, case.detail) for case in report.results if case.status != "pass"}
    assert statuses == {"concurrent": ("not-applicable", "maxInFlight is 1")}
    assert report.exit_code == 0


def test_the_manifest_declares_solver_density_with_a_uv_environment_and_a_lock() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [{"kind": "solver", "id": "density"}, {"kind": "cli", "id": "run"}]
    assert [entry["name"] for entry in manifest["cli"]] == ["probe"]
    assert manifest["environment"]["kind"] == "uv"
    assert manifest["environment"]["lock"]["path"] == "requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()

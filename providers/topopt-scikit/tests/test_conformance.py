# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider against the conformance kit, and its manifest and lock.

A ``solver/density`` input names its ``field`` by an absolute path beneath the request's ``outDir``, which the kit
makes fresh for each call, so no static kit input can be valid. The cases that send one are left out until the kit
can name ``outDir`` in its inputs: ``call``, ``coverage``, ``cancel``, ``cancel-examples``, ``timeout`` and
``shutdown-in-flight``, and ``hook-examples``, whose generic ``input`` the provider rightly refuses.
``test_density.py`` and ``test_refusals.py`` make those calls themselves, through the same kit session.
"""

from __future__ import annotations

import hashlib

from benchhand_provider.conformance import load_manifest, run_conformance
from conftest import COMMAND, MANIFEST
from lock import LOCK, exported_lock

APPLICABLE_CASES = [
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


def test_the_provider_passes_every_case_of_the_kit_that_needs_no_density_input() -> None:
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), only=APPLICABLE_CASES)
    statuses = {case.name: case.status for case in report.results}
    assert statuses == {name: "pass" for name in APPLICABLE_CASES} | {"concurrent": "not-applicable"}
    assert report.exit_code == 0


def test_the_manifest_declares_solver_density_with_a_uv_environment_and_a_lock() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [{"kind": "solver", "id": "density"}]
    assert manifest["environment"]["kind"] == "uv"
    assert manifest["environment"]["lock"]["path"] == "locks/requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()


def test_the_lock_pins_scikit_topt_0_3_15_exactly() -> None:
    assert "\nscikit-topt==0.3.15 \\\n" in LOCK.read_text(encoding="utf-8")

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider against the conformance kit, and its manifest and lock.

The kit's inputs are static JSON, but a ``cad-app/unfold`` input names its ``dxf`` by an absolute path beneath
the request's ``outDir``, which the kit makes fresh for each call. So no kit input can be valid, and the cases
that send one are left out until the kit can name ``outDir`` in its inputs:

- ``call``, ``coverage``, ``cancel``, ``cancel-examples``, ``timeout`` and ``shutdown-in-flight`` need a valid call
  input, an ``outside`` input or a ``slow`` one;
- ``hook-examples`` sends the protocol's generic hook params, whose ``input`` isn't a ``CadAppUnfoldInput``, and
  the provider rightly refuses it.

``test_unfold.py`` makes those calls itself, with real parts, through the same kit session.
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


def test_the_provider_passes_every_case_of_the_kit_that_needs_no_unfold_input() -> None:
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), only=APPLICABLE_CASES)
    statuses = {case.name: case.status for case in report.results}
    assert statuses == {name: "pass" for name in APPLICABLE_CASES} | {"concurrent": "not-applicable"}
    assert report.exit_code == 0


def test_the_manifest_validates_and_declares_cad_app_unfold_with_a_uv_environment_and_a_lock() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [{"kind": "cad-app", "id": "unfold"}]
    assert manifest["environment"]["kind"] == "uv"
    assert manifest["environment"]["lock"]["path"] == "locks/requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()


def test_the_lock_pins_flatmat_0_2_1_exactly() -> None:
    assert "\nflatmat==0.2.1 \\\n" in LOCK.read_text(encoding="utf-8")

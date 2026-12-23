# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's manifest and lock. Every case of the conformance kit runs in ``test_kit_cases.py``."""

from __future__ import annotations

import hashlib

from benchhand_provider.conformance import load_manifest
from conftest import MANIFEST
from lock import LOCK, exported_lock


def test_the_manifest_validates_and_declares_cad_app_unfold_with_a_uv_environment_and_a_lock() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [{"kind": "cad-app", "id": "unfold"}]
    assert manifest["environment"]["kind"] == "uv"
    assert manifest["environment"]["lock"]["path"] == "requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()


def test_the_lock_pins_flatmat_0_2_1_exactly() -> None:
    assert "\nflatmat==0.2.1 \\\n" in LOCK.read_text(encoding="utf-8")

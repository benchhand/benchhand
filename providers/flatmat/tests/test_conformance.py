# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's manifest and lock. Every case of the conformance kit runs in ``test_kit_cases.py``."""

from __future__ import annotations

import hashlib

from benchhand_provider.conformance import load_manifest
from conftest import MANIFEST
from lock import LOCK, exported_lock


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    lock = load_manifest(MANIFEST)["environment"]["lock"]
    assert lock["sha256"] == hashlib.sha256((MANIFEST.parent / lock["path"]).read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()

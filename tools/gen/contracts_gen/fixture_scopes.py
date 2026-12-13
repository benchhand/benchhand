# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The test-only scopes of ``tests/fixtures/cel/test-scopes.yaml`` (spec 002, research R15).

Both engines' tests run cases on scopes the shipped scope file doesn't have: an omitted field, a nullable scalar,
a whole part record. ``write_fixture_scopes`` generates them under the shipped scope file's profile, with the
generator's own steps, into a folder a test owns. Nothing it writes is packaged or committed. The host's tests
call it through a fixture, the compile tool's through ``python -m contracts_gen fixture-scopes <folder>``.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .cel_profile import write_declarations, write_profiles
from .cel_proto import write_descriptor_sets
from .cel_scopes import load_scope_file
from .sources import REPO_ROOT, SCHEMAS_OUT, load_contracts

SCOPE_FILE = REPO_ROOT / "contracts" / "cel" / "scopes.yaml"
TEST_SCOPE_FILE = REPO_ROOT / "tests" / "fixtures" / "cel" / "test-scopes.yaml"


def write_fixture_scopes(root: Path) -> Path:
    """Write the fixture scopes' descriptor sets, profiles and declarations into ``root / "cel"``, and return
    that folder. ``root`` holds the merged scope file too."""
    document = {
        "profile": yaml.safe_load(SCOPE_FILE.read_text(encoding="utf-8"))["profile"],
        "scopes": yaml.safe_load(TEST_SCOPE_FILE.read_text(encoding="utf-8"))["scopes"],
    }
    root.mkdir(parents=True, exist_ok=True)
    scope_path = root / "scopes.yaml"
    scope_path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    scope_file = load_scope_file(scope_path, load_contracts(REPO_ROOT / SCHEMAS_OUT))
    folder = root / "cel"
    write_descriptor_sets(scope_file.scopes, folder)
    write_profiles(scope_file.scopes, scope_file.profile, folder)
    write_declarations(scope_file.declarations, folder)
    return folder

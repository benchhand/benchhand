# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Copies of the packaged profiles that a test may alter, the generated test-only scopes, and a guard that no
environment gets built."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, host
from benchhand_core.cel.host import PACKAGED_PROFILES
from contracts_gen.cel_profile import write_declarations, write_profiles
from contracts_gen.cel_proto import BUF_COMMAND, write_descriptor_sets
from contracts_gen.cel_scopes import load_scope_file
from contracts_gen.sources import SCHEMAS_OUT, load_contracts

REPO_ROOT = Path(__file__).resolve().parents[4]
GATE = "flow.gate"
SCOPE_FILE = REPO_ROOT / "contracts" / "cel" / "scopes.yaml"
TEST_SCOPE_FILE = REPO_ROOT / "tests" / "fixtures" / "cel" / "test-scopes.yaml"
TEST_PART = "test.part"
TEST_VERIFICATION = "test.verification"
PRESENCE_DIR = REPO_ROOT / "tests" / "fixtures" / "cel" / "presence"


@pytest.fixture
def profiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the packaged profile folder, which every ``CelHost`` built after this fixture reads, through the
    host's private ``_profiles_root``. A host built before it, such as a module-scoped one, keeps the package's."""
    folder = tmp_path / "cel"
    shutil.copytree(Path(str(PACKAGED_PROFILES)), folder)
    monkeypatch.setattr(host, "_profiles_root", folder)
    return folder


@pytest.fixture(scope="session")
def generated_profiles(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder holding the scopes of ``tests/fixtures/cel/test-scopes.yaml``, generated once per session by
    contracts_gen under the shipped scope file's profile. Skipped locally without buf; in CI a missing buf fails,
    so the cases on these scopes can't drop out unseen."""
    if shutil.which(BUF_COMMAND) is None:
        if os.environ.get("CI"):
            pytest.fail(
                "buf not installed: the generated test scopes need it, and CI installs it (mise.toml)"
            )
        pytest.skip("buf not installed: run `mise install` to generate the test scopes")
    root = tmp_path_factory.mktemp("test-scopes")
    document = {
        "profile": yaml.safe_load(SCOPE_FILE.read_text(encoding="utf-8"))["profile"],
        "scopes": yaml.safe_load(TEST_SCOPE_FILE.read_text(encoding="utf-8"))["scopes"],
    }
    scope_path = root / "scopes.yaml"
    scope_path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    scope_file = load_scope_file(scope_path, load_contracts(REPO_ROOT / SCHEMAS_OUT))
    folder = root / "cel"
    write_descriptor_sets(scope_file.scopes, folder)
    write_profiles(scope_file.scopes, scope_file.profile, folder)
    write_declarations(scope_file.declarations, folder)
    return folder


def generated_host(folder: Path, scopes: Mapping[ScopeSlot, str]) -> CelHost:
    """A host over ``scopes`` that reads the profile folder ``folder``, through the host's private seam."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(host, "_profiles_root", folder)
        return CelHost(scopes)


@pytest.fixture
def generated_copy(
    generated_profiles: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """A copy of ``generated_profiles`` that a test may alter, which every ``CelHost`` built after this fixture
    reads."""
    folder = tmp_path / "generated"
    shutil.copytree(generated_profiles, folder)
    monkeypatch.setattr(host, "_profiles_root", folder)
    yield folder


def rewrite_manifest(folder: Path, scope: str, change: dict[str, Any]) -> None:
    """Replace top-level members of ``scope``'s manifest in ``folder``."""
    path = folder / f"{scope}.profile.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**manifest, **change}, indent=2), encoding="utf-8")


@pytest.fixture
def no_environment(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Fail the test if the host builds a cel-expr-python environment; the list records each attempt."""
    attempts: list[object] = []

    def refuse(*args: object, **kwargs: object) -> None:
        attempts.append((args, kwargs))
        raise AssertionError("an environment was built")

    monkeypatch.setattr(host.cel, "NewEnv", refuse)
    return attempts

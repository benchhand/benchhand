# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CelHost.identity: the engine, its version, the profile digest and the compile tool's checker of a loaded scope,
from its verified manifest (spec 002, FR-012, FR-022)."""

from __future__ import annotations

import importlib.metadata
import json
import re
import tomllib
from pathlib import Path

import pytest
from benchhand_contracts.models.cel.bundle_schema import BundleChecker
from benchhand_contracts.models.cel.profile_schema import CheckerEngine
from benchhand_core.cel import CelHost, ScopeIdentity, ScopeRefused
from benchhand_core.cel.findings import DESCRIPTOR_SET_MISMATCH, PROFILE_INVALID
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.profile import PROFILE_SUFFIX
from repo_support import CHECKOUT

from .conftest import GATE, rewrite_manifest

REPO_ROOT = CHECKOUT
CORE_PYPROJECT = REPO_ROOT / "packages" / "benchhand-core" / "pyproject.toml"
HOST = "cel-expr-python"
TOOL = "benchhand-celcheck"
SHIPPED_SCOPES = sorted(
    entry.name.removesuffix(PROFILE_SUFFIX)
    for entry in PACKAGED_PROFILES.iterdir()
    if entry.name.endswith(PROFILE_SUFFIX)
)


def _pinned_engine_version() -> str:
    """The version benchhand-core's dependencies pin cel-expr-python at."""
    dependencies = tomllib.loads(CORE_PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    pins = [match[1] for entry in dependencies if (match := re.fullmatch(r"cel-expr-python==(\S+)", entry))]
    assert len(pins) == 1, dependencies
    return pins[0]


def _manifest_checkers(folder: Path) -> list[dict[str, str]]:
    manifest = json.loads((folder / f"{GATE}{PROFILE_SUFFIX}").read_text(encoding="utf-8"))
    return manifest["checkers_of_record"]


def _without(folder: Path, engine: str) -> list[dict[str, str]]:
    return [checker for checker in _manifest_checkers(folder) if checker["engine"] != engine]


def _refusal(profiles: Path, checkers: list[dict[str, str]]) -> ScopeRefused:
    rewrite_manifest(profiles, GATE, {"checkers_of_record": checkers})
    with pytest.raises(ScopeRefused) as refused:
        CelHost({}).identity(GATE)
    return refused.value


def test_profiles_ship_more_than_one_scope() -> None:
    assert len(SHIPPED_SCOPES) > 1, SHIPPED_SCOPES


@pytest.mark.parametrize("scope", SHIPPED_SCOPES)
def test_identity_of_each_shipped_scope_names_the_pinned_engine_tool_and_profile_digest(scope: str) -> None:
    host = CelHost({})
    identity = host.identity(scope)
    assert identity == ScopeIdentity(
        scope=scope,
        engine=CheckerEngine.cel_expr_python,
        version=_pinned_engine_version(),
        profile_digest=host.load(scope).profile_digest,
        _checker=identity.checker,
    )
    assert identity.version == importlib.metadata.version(HOST)
    assert re.fullmatch(r"[0-9a-f]{64}", identity.profile_digest)
    assert isinstance(identity.checker, BundleChecker)
    [tool] = [
        checker for checker in host.load(scope).manifest.checkers_of_record if checker.engine.value == TOOL
    ]
    assert tool.cel_go is not None
    assert identity.checker == BundleChecker(engine=TOOL, version=tool.version, cel_go=tool.cel_go)


def test_identity_reads_every_pin_from_the_manifest_not_the_installed_engine_or_tool(profiles: Path) -> None:
    rewritten = {HOST: {"version": "9.9.9"}, TOOL: {"version": "8.8.8", "cel_go": "v7.7.7"}}
    checkers = [{**checker, **rewritten[checker["engine"]]} for checker in _manifest_checkers(profiles)]
    shipped = CelHost({}).identity(GATE)
    rewrite_manifest(profiles, GATE, {"checkers_of_record": checkers})
    identity = CelHost({}).identity(GATE)
    assert identity.version == "9.9.9"
    assert identity.checker == BundleChecker(engine=TOOL, version="8.8.8", cel_go="v7.7.7")
    assert identity.profile_digest != shipped.profile_digest


def test_the_identitys_checker_is_a_copy(profiles: Path) -> None:
    identity = CelHost({}).identity(GATE)
    identity.checker.version = "0.0.0"
    assert identity.checker.version != "0.0.0"


def test_identity_of_a_scope_whose_profile_fails_verification_is_refused(profiles: Path) -> None:
    descriptor_set = profiles / f"{GATE}.binpb"
    descriptor_set.write_bytes(descriptor_set.read_bytes() + b"\x00")
    with pytest.raises(ScopeRefused) as refused:
        CelHost({}).identity(GATE)
    assert [finding.code for finding in refused.value.findings] == [DESCRIPTOR_SET_MISMATCH]


@pytest.mark.parametrize(
    ("engine", "pins"),
    [
        pytest.param(HOST, [], id="no-engine-checker"),
        pytest.param(
            HOST,
            [{"engine": HOST, "version": "0.1.4"}, {"engine": HOST, "version": "0.1.5"}],
            id="two-engine-versions",
        ),
        pytest.param(
            HOST,
            [{"engine": HOST, "version": "0.1.4"}, {"engine": HOST, "version": "0.1.4"}],
            id="the-engine-checker-twice",
        ),
        pytest.param(TOOL, [], id="no-tool-checker"),
        pytest.param(
            TOOL,
            [
                {"engine": TOOL, "version": "0.1.0", "cel_go": "v0.33.4"},
                {"engine": TOOL, "version": "0.1.1", "cel_go": "v0.33.4"},
            ],
            id="two-tool-versions",
        ),
        pytest.param(
            TOOL,
            [
                {"engine": TOOL, "version": "0.1.0", "cel_go": "v0.33.4"},
                {"engine": TOOL, "version": "0.1.0", "cel_go": "v0.33.5"},
            ],
            id="two-cel-go-versions",
        ),
    ],
)
def test_identity_refuses_a_manifest_without_exactly_one_checker_of_each(
    profiles: Path, engine: str, pins: list[dict[str, str]]
) -> None:
    [finding] = _refusal(profiles, _without(profiles, engine) + pins).findings
    assert finding.code == PROFILE_INVALID
    assert finding.host_path == f"benchhand_contracts/cel/{GATE}{PROFILE_SUFFIX}"
    assert engine in finding.message
    for pin in pins:
        assert pin["version"] not in finding.message
        assert pin.get("cel_go", "\x00") not in finding.message


def test_a_tool_checker_without_its_cel_go_version_is_refused(profiles: Path) -> None:
    pins = [{"engine": TOOL, "version": "0.1.0"}]
    [finding] = _refusal(profiles, _without(profiles, TOOL) + pins).findings
    assert finding.code == PROFILE_INVALID
    assert "0.1.0" not in finding.message

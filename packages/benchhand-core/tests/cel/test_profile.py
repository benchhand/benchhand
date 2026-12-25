# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's load of a scope's packaged profile (spec 002, FR-023, FR-038; US1 scenario 4, the JCS vector)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, ScopeRefused
from benchhand_core.cel.findings import (
    DESCRIPTOR_SET_MISMATCH,
    EXTENSION_UNSUPPORTED,
    LIMIT_EXCEEDED,
    OPTION_UNSUPPORTED,
    PROFILE_INVALID,
    UNKNOWN_TYPE,
)
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.profile import (
    EXTENSION_INVENTORY,
    MAX_ARTIFACT_BYTES,
    ProfileRefused,
    manifest_digest,
    profile_canonical_json,
    profile_digest,
    read_scope_declaration,
    read_scope_profile,
)
from depth_scan_support import count_scan_steps
from repo_support import CHECKOUT

from .conftest import GATE, rewrite_manifest

REPO_ROOT = CHECKOUT
JCS_VECTOR = REPO_ROOT / "tests" / "fixtures" / "cel" / "jcs-vector"
SCOPES = {ScopeSlot.gate_requirement: GATE}


def _refusal(scope: str = GATE, max_artifact_bytes: int = MAX_ARTIFACT_BYTES) -> ScopeRefused:
    with pytest.raises(ScopeRefused) as refused:
        CelHost(SCOPES, max_artifact_bytes=max_artifact_bytes).load(scope)
    return refused.value


def _codes(refused: ScopeRefused) -> list[str]:
    return [finding.code for finding in refused.findings]


def test_host_reproduces_the_jcs_vector_digest_from_the_manifest_bytes() -> None:
    digest = (JCS_VECTOR / "sha256.txt").read_text(encoding="ascii").strip()
    assert manifest_digest("jcs_vector", (JCS_VECTOR / "manifest.json").read_bytes()) == digest


@pytest.mark.parametrize(
    "scope",
    [
        "flow.gate",
        "flow.edge",
        "flow.void_scope",
        "flow.stage_check",
        "flow.condition",
        "rule_list.checks_by_iteration",
        "rule_list.dispatch",
        "rule_list.fidelity",
        "rule_list.rigor",
    ],
)
def test_each_packaged_scope_loads_with_the_digest_of_its_manifest(scope: str) -> None:
    loaded = CelHost({}).load(scope)
    manifest = json.loads(PACKAGED_PROFILES.joinpath(f"{scope}.profile.json").read_bytes())
    assert loaded.name == scope
    assert loaded.profile_digest == profile_digest(manifest, scope)
    assert loaded.manifest.name == scope


def test_loaded_manifest_is_a_copy() -> None:
    loaded = CelHost({}).load(GATE)
    names = [variable.name for variable in loaded.manifest.variables]
    assert names[0] == "gate"
    loaded.manifest.variables.clear()
    assert [variable.name for variable in loaded.manifest.variables] == names


def test_altered_descriptor_set_bytes_are_refused_before_an_environment_is_built(
    profiles: Path, no_environment: list[object]
) -> None:
    descriptor_set = profiles / f"{GATE}.binpb"
    data = bytearray(descriptor_set.read_bytes())
    data[-1] ^= 0x01
    descriptor_set.write_bytes(bytes(data))

    refused = _refusal()

    assert _codes(refused) == [DESCRIPTOR_SET_MISMATCH]
    assert refused.findings[0].host_path == f"benchhand_contracts/cel/{GATE}.binpb"
    assert refused.findings[0].message == (
        "the descriptor set's SHA-256 differs from the one its manifest records, so its types can't be trusted"
    )
    assert "Reinstall benchhand" in (refused.findings[0].action or "")
    assert no_environment == []


@pytest.mark.parametrize(
    "extensions",
    [
        [{"name": "math", "version": 3}],
        [{"name": "sets", "version": 1}],
        [{"name": "bindings", "version": 0}],
    ],
    ids=["math-3", "sets-1", "bindings"],
)
def test_extension_version_outside_the_inventory_is_refused_before_an_environment_is_built(
    profiles: Path, no_environment: list[object], extensions: list[dict[str, object]]
) -> None:
    rewrite_manifest(profiles, GATE, {"extensions": extensions})
    refused = _refusal()
    assert _codes(refused) == [EXTENSION_UNSUPPORTED]
    assert (
        f"extension {extensions[0]['name']} at version {extensions[0]['version']}"
        in refused.findings[0].message
    )
    assert no_environment == []


def test_the_inventory_holds_the_first_profiles_extensions_at_their_research_r5_versions() -> None:
    for name, version in [("math", 2), ("optional", 1), ("lists", 2), ("sets", 0)]:
        assert version in EXTENSION_INVENTORY[name]


def test_every_extension_and_option_the_engine_cant_set_is_reported_together(
    profiles: Path, no_environment: list[object]
) -> None:
    options = {
        "cross_type_numeric_comparisons": True,
        "homogeneous_aggregate_literals": False,
        "other": False,
    }
    rewrite_manifest(profiles, GATE, {"extensions": [{"name": "math", "version": 9}], "options": options})
    refused = _refusal()
    assert _codes(refused) == [EXTENSION_UNSUPPORTED, OPTION_UNSUPPORTED, OPTION_UNSUPPORTED]
    assert "checker option cross_type_numeric_comparisons" in refused.findings[1].message
    assert "checker option other" in refused.findings[2].message
    assert no_environment == []


def test_manifest_past_its_size_bound_is_refused(profiles: Path) -> None:
    # The VOID scope's descriptor set is smaller than its manifest, so the manifest alone decides the bound.
    scope = "flow.void_scope"
    size = (profiles / f"{scope}.profile.json").stat().st_size
    assert (profiles / f"{scope}.binpb").stat().st_size < size
    refused = _refusal(scope, max_artifact_bytes=size - 1)
    assert _codes(refused) == [LIMIT_EXCEEDED]
    assert "MAX_ARTIFACT_BYTES" in refused.findings[0].message
    assert refused.findings[0].host_path == f"benchhand_contracts/cel/{scope}.profile.json"
    CelHost(SCOPES, max_artifact_bytes=size).load(scope)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"{not json", "isn't JSON"),
        (None, "isn't in the installed distribution"),
    ],
    ids=["not-json", "missing"],
)
def test_manifest_that_cant_be_read_is_refused(profiles: Path, content: bytes | None, reason: str) -> None:
    manifest = profiles / f"{GATE}.profile.json"
    if content is None:
        manifest.unlink()
    else:
        manifest.write_bytes(content)
    refused = _refusal()
    assert _codes(refused) == [PROFILE_INVALID]
    assert reason in refused.findings[0].message


def test_manifest_that_breaks_its_contract_is_refused_with_the_pointer(profiles: Path) -> None:
    rewrite_manifest(profiles, GATE, {"manifest_version": 2})
    refused = _refusal()
    assert _codes(refused) == [PROFILE_INVALID]
    assert "Cel.Profile at /manifest_version" in refused.findings[0].message


def test_manifest_of_another_scope_is_refused(profiles: Path) -> None:
    rewrite_manifest(profiles, GATE, {"name": "flow.other"})
    assert _codes(_refusal()) == [PROFILE_INVALID]


def test_manifest_that_repeats_a_key_is_refused(profiles: Path) -> None:
    # json.loads would keep the last member, so the digest would be that of the manifest without the first.
    manifest = profiles / f"{GATE}.profile.json"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        text.replace('"container": ""', '"container": "x", "container": ""'), encoding="utf-8"
    )
    refused = _refusal()
    assert _codes(refused) == [PROFILE_INVALID]
    assert "repeats a key" in refused.findings[0].message


def _nested(levels: int) -> str:
    return "[" * levels + "]" * levels


@pytest.mark.parametrize("levels", [64, 200_000], ids=["65-levels", "past-the-decoders-recursion-limit"])
def test_manifest_nested_past_its_depth_bound_is_refused_before_it_is_decoded(
    profiles: Path, levels: int
) -> None:
    # The manifest object is level 1, so 64 nested arrays in it make 65 levels.
    manifest = profiles / f"{GATE}.profile.json"
    manifest.write_text('{"container": ' + _nested(levels) + "}", encoding="utf-8")
    refused = _refusal()
    assert _codes(refused) == [LIMIT_EXCEEDED]
    assert "MAX_JSON_DEPTH" in refused.findings[0].message


def test_the_depth_scan_skips_brackets_inside_strings(profiles: Path) -> None:
    rewrite_manifest(profiles, GATE, {"container": '\\"' + "[" * 100 + "{" * 100})
    refused = _refusal()
    assert _codes(refused) == [PROFILE_INVALID]
    assert "Cel.Profile at /container" in refused.findings[0].message


def _write_manifest(folder: Path, text: str) -> None:
    (folder / f"{GATE}.profile.json").write_text(text, encoding="utf-8")


def test_the_depth_bound_admits_its_bound(profiles: Path) -> None:
    # 63 nested arrays in the manifest object make 64 levels: past the scan, refused by the contract instead.
    _write_manifest(profiles, '{"container": ' + _nested(63) + "}")
    assert _codes(_refusal()) == [PROFILE_INVALID]


def test_an_escaped_backslash_ends_its_escape_so_the_brackets_after_the_string_count(profiles: Path) -> None:
    _write_manifest(profiles, '{"container": "\\\\", "b": ' + _nested(64) + "}")
    assert _codes(_refusal()) == [LIMIT_EXCEEDED]


ADVERSARIAL_BOUND = 1024 * 1024


def _exactly_the_bound(prefix: str, run: str) -> str:
    """``prefix`` then ``run`` repeated, cut to exactly ``ADVERSARIAL_BOUND`` bytes."""
    return (prefix + run * (ADVERSARIAL_BOUND // len(run) + 1))[:ADVERSARIAL_BOUND]


# Each case with the steps its depth scan takes: one for each of the 1,048,574 characters the scan acts on, and
# 382 where the brackets pass the depth bound and the scan stops.
ADVERSARIAL = {
    "quote-backslash runs": (_exactly_the_bound('{"a":', '"\\'), 1_048_574),
    "escaped quotes in an unterminated string": (_exactly_the_bound('{"a":"', '\\"'), 1_048_574),
    "a run of backslashes": (_exactly_the_bound('{"a":"', "\\"), 1_048_574),
    "a run of quotes": (_exactly_the_bound('{"a":', '"'), 1_048_574),
    "brackets between unterminated strings": (_exactly_the_bound('{"a":', '["\\'), 382),
}


@pytest.mark.parametrize(
    ("text", "steps"),
    [pytest.param(text, steps, id=name) for name, (text, steps) in ADVERSARIAL.items()],
)
def test_the_depth_scan_of_a_bound_sized_malformed_manifest_takes_one_step_for_each_character_it_acts_on(
    profiles: Path, text: str, steps: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The cases of middleware/tests/test_parse.py, whose scanner this read shares: a scan that matched each
    # string with a backtracking pattern grew with the square of the size on them. The work is counted, not timed.
    _write_manifest(profiles, text)
    scan = count_scan_steps(monkeypatch)

    refused = _refusal(max_artifact_bytes=ADVERSARIAL_BOUND)

    assert scan.taken == steps
    assert _codes(refused) in ([PROFILE_INVALID], [LIMIT_EXCEEDED])


def test_variable_whose_message_isnt_in_the_descriptor_set_is_refused(profiles: Path) -> None:
    rewrite_manifest(profiles, GATE, {"variables": [{"name": "gate", "type": "benchhand.contracts.Missing"}]})
    refused = _refusal()
    assert _codes(refused) == [UNKNOWN_TYPE]
    assert "benchhand.contracts.Missing, the type of variable gate" in refused.findings[0].message


def test_refusal_names_the_packaged_file_in_host_path_never_a_path_on_the_host(profiles: Path) -> None:
    rewrite_manifest(profiles, GATE, {"extensions": [{"name": "math", "version": 9}]})
    finding = _refusal().findings[0]
    assert str(profiles) not in finding.model_dump_json()
    assert finding.path is None
    assert finding.subject == GATE
    assert finding.host_path == f"benchhand_contracts/cel/{GATE}.profile.json"
    assert finding.message.startswith("extension math at version 9 isn't in cel-expr-python's inventory")


def test_a_name_that_isnt_a_scope_name_never_reaches_the_file_system(profiles: Path) -> None:
    with pytest.raises(ValueError, match="not a scope name"):
        CelHost(SCOPES).load(f"../cel/{GATE}")


class _UnreadableRoot:
    """A packaged-data root that fails the test when anything opens a file through it."""

    def joinpath(self, *descendants: str) -> object:
        raise AssertionError(f"a file was opened: {descendants}")


@pytest.mark.parametrize("bound", [-2, 0, True, 1.5, "8"])
@pytest.mark.parametrize("read", [read_scope_profile, read_scope_declaration])
def test_an_artifact_bound_that_isnt_a_positive_int_is_refused_before_any_file_is_opened(
    read: object, bound: object
) -> None:
    with pytest.raises(ValueError, match="max_artifact_bytes"):
        read(_UnreadableRoot(), GATE, max_artifact_bytes=bound)  # type: ignore[operator]


@pytest.mark.parametrize("bound", [-2, 0, True, 1.5])
@pytest.mark.parametrize("encode", [profile_canonical_json, profile_digest])
def test_a_json_depth_bound_that_isnt_a_positive_int_is_refused(encode: object, bound: object) -> None:
    with pytest.raises(ValueError, match="max_json_depth"):
        encode({"a": 1}, "manifest.json", max_json_depth=bound)  # type: ignore[operator]


@pytest.mark.parametrize(
    ("manifest", "pointer"),
    [
        ({"a": {"café": 1}}, "/a/café"),
        ({"a": {"k\ud800": 1}}, "/a"),
        ({"a": [{"é": 1.5}]}, "/a/0/é"),
    ],
    ids=["non-ascii-key", "lone-surrogate-key", "non-ascii-key-below-an-array"],
)
def test_a_refusal_points_at_the_key_as_the_manifest_spells_it_or_at_its_object(
    manifest: dict[str, object], pointer: str
) -> None:
    with pytest.raises(ProfileRefused) as refused:
        profile_digest(manifest, "manifest.json")  # type: ignore[arg-type]
    assert refused.value.finding.pointer == pointer

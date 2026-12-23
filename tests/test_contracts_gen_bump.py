# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version-bump gate in contracts_gen.bump, on real schema pairs in temporary git repositories."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from contracts_gen.breaking import GitError
from contracts_gen.bump import BumpGateError, check_bumps, default_base, has_history
from contracts_gen.sources import SCHEMAS_OUT

WIDGET = "record/widget.schema.json"
WIDGET_ID = "https://example.invalid/widget.schema.json"
OBJECT: dict[str, Any] = {
    "type": "object",
    "description": "A widget.",
    "properties": {"name": {"type": "string", "maxLength": 40}},
    "required": ["name"],
}
ADDITIVE: dict[str, Any] = {**OBJECT, "properties": {**OBJECT["properties"], "color": {"type": "string"}}}
BREAKING: dict[str, Any] = {**OBJECT, "required": ["name", "color"]}
DESCRIBED: dict[str, Any] = {**OBJECT, "description": "A widget, described better."}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _write(repo: Path, schema: dict[str, Any], version: str, history: str = "") -> None:
    path = repo / SCHEMAS_OUT / WIDGET
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"$id": WIDGET_ID, "x-version": version, **schema}))
    doc = repo / "docs" / "contract" / "versioning.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(doc.read_text() + history if doc.exists() else "# Versioning\n" + history)


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", message)


def _history(version: str) -> str:
    return f"\n`record/widget.schema.json` {version} changed the widget.\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` holds the widget at 1.0.0, released as ``rc/v0.3.0-rc.2``; HEAD is a branch off it."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, OBJECT, "1.0.0", _history("1.0.0"))
    _commit(tmp_path, "release")
    _git(tmp_path, "tag", "rc/v0.3.0-rc.2")
    _git(tmp_path, "switch", "-q", "-c", "feature")
    return tmp_path


def _problems(repo: Path, schema: dict[str, Any], version: str, history: str = "") -> list[str]:
    _write(repo, schema, version, history)
    return check_bumps(repo, "main")


def test_a_change_with_an_unchanged_released_version_names_the_contract_and_the_bump(repo: Path) -> None:
    [problem] = _problems(repo, ADDITIVE, "1.0.0")
    assert WIDGET in problem
    assert "x-version is still 1.0.0" in problem
    assert "at least a minor bump, to 1.1.0" in problem


def test_a_breaking_change_with_an_unchanged_version_needs_a_major_bump(repo: Path) -> None:
    [problem] = _problems(repo, BREAKING, "1.0.0")
    assert "at least a major bump, to 2.0.0" in problem


def test_a_description_change_with_an_unchanged_version_needs_a_patch_bump(repo: Path) -> None:
    [problem] = _problems(repo, DESCRIBED, "1.0.0")
    assert "at least a patch bump, to 1.0.1" in problem


def test_no_change_needs_no_bump(repo: Path) -> None:
    assert _problems(repo, OBJECT, "1.0.0") == []


@pytest.mark.parametrize(
    ("schema", "version", "needed"),
    [
        (ADDITIVE, "1.0.1", "minor bump, to 1.1.0"),
        (BREAKING, "1.1.0", "major bump, to 2.0.0"),
        (DESCRIBED, "1.0.0", "patch"),
    ],
    ids=["additive-with-a-patch", "breaking-with-a-minor", "description-unchanged"],
)
def test_a_bump_below_what_the_change_needs_fails(
    repo: Path, schema: dict[str, Any], version: str, needed: str
) -> None:
    [problem] = _problems(repo, schema, version, _history(version))
    assert WIDGET in problem
    assert needed in problem


@pytest.mark.parametrize(
    ("schema", "version"),
    [(DESCRIBED, "1.0.1"), (ADDITIVE, "1.1.0"), (ADDITIVE, "2.0.0"), (BREAKING, "2.0.0")],
)
def test_a_bump_that_meets_the_change_passes(repo: Path, schema: dict[str, Any], version: str) -> None:
    assert _problems(repo, schema, version, _history(version)) == []


def test_a_bump_without_a_history_sentence_fails(repo: Path) -> None:
    [problem] = _problems(repo, ADDITIVE, "1.1.0")
    assert WIDGET in problem
    assert "no history sentence" in problem
    assert "`record/widget` and `1.1.0`" in problem


def test_a_history_sentence_for_another_version_does_not_count(repo: Path) -> None:
    [problem] = _problems(repo, ADDITIVE, "1.1.0", _history("1.2.0"))
    assert "no history sentence" in problem


def test_a_new_contract_needs_only_a_history_sentence(repo: Path) -> None:
    _write(repo, OBJECT, "1.0.0")
    other = repo / SCHEMAS_OUT / "record" / "gadget.schema.json"
    other.write_text(json.dumps({"$id": "https://example.invalid/gadget.schema.json", "x-version": "0.1.0"}))
    [problem] = check_bumps(repo, "main")
    assert "record/gadget.schema.json: x-version 0.1.0 has no history sentence" in problem

    (repo / "docs/contract/versioning.md").write_text("`record/gadget` (version `0.1.0`) is provisional.")
    assert check_bumps(repo, "main") == []


def test_a_note_of_its_own_under_versions_is_the_history_sentence(repo: Path) -> None:
    # bhn-3y56y: a change adds its history as a file of its own, so two changes to one contract share no line
    [problem] = _problems(repo, ADDITIVE, "1.1.0")
    assert "docs/contract/versions/record/widget/<slug>.md" in problem
    note = repo / "docs/contract/versions/record/widget/color.md"
    note.parent.mkdir(parents=True)
    note.write_text("# `record/widget` 1.1.0: color\n\n`record/widget` 1.1.0 adds the optional `color`.\n")
    assert check_bumps(repo, "main") == []
    note.write_text("# `record/gadget` 1.1.0: color\n\n`record/gadget` 1.1.0 adds the optional `color`.\n")
    assert len(check_bumps(repo, "main")) == 1


@pytest.fixture
def zero_repo(tmp_path: Path) -> Path:
    """The widget at 0.4.0, released at ``v0.4.0``."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, OBJECT, "0.4.0", _history("0.4.0"))
    _commit(tmp_path, "release")
    _git(tmp_path, "tag", "v0.4.0")
    _git(tmp_path, "switch", "-q", "-c", "feature")
    return tmp_path


def test_at_0x_a_breaking_change_needs_a_minor_bump_not_a_major_one(zero_repo: Path) -> None:
    assert _problems(zero_repo, BREAKING, "0.5.0", _history("0.5.0")) == []


def test_at_0x_a_breaking_change_with_a_patch_bump_fails(zero_repo: Path) -> None:
    [problem] = _problems(zero_repo, BREAKING, "0.4.1", _history("0.4.1"))
    assert "needs at least a minor bump, to 0.5.0" in problem


def test_at_0x_a_breaking_change_with_an_unchanged_version_needs_a_minor_bump(zero_repo: Path) -> None:
    [problem] = _problems(zero_repo, BREAKING, "0.4.0")
    assert "at least a minor bump, to 0.5.0" in problem


def test_at_0x_a_description_change_needs_only_a_patch_bump(zero_repo: Path) -> None:
    assert _problems(zero_repo, DESCRIBED, "0.4.1", _history("0.4.1")) == []


def test_at_0x_an_additive_change_with_a_patch_bump_fails(zero_repo: Path) -> None:
    [problem] = _problems(zero_repo, ADDITIVE, "0.4.1", _history("0.4.1"))
    assert "needs at least a minor bump" in problem


def _release(tmp_path: Path, schema: dict[str, Any], version: str, tag: str = "rc/v0.3.0-rc.2") -> Path:
    """``main`` holds the widget as ``schema`` at ``version``, tagged ``tag``; HEAD is a branch off it."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, schema, version, _history(version))
    _commit(tmp_path, "release")
    _git(tmp_path, "tag", tag)
    _git(tmp_path, "switch", "-q", "-c", "feature")
    return tmp_path


def _drop_widget(repo: Path, keep: str = "record/gadget.schema.json") -> None:
    """Remove the widget and leave one other contract, which carries a history sentence."""
    (repo / SCHEMAS_OUT / WIDGET).unlink()
    other = repo / SCHEMAS_OUT / keep
    other.write_text(json.dumps({"$id": "https://example.invalid/other.schema.json", "x-version": "0.1.0"}))
    with (repo / "docs/contract/versioning.md").open("a") as doc:
        doc.write(f"\n`{keep.removesuffix('.schema.json')}` 0.1.0 is provisional.\n")


def test_deleting_a_contract_that_an_rc_tag_released_fails_and_names_it(repo: Path) -> None:
    _drop_widget(repo)
    [problem] = check_bumps(repo, "main")
    assert problem.startswith(f"{WIDGET}: removed since main")
    assert "x-version 1.0.0 is in a release tag" in problem


def test_renaming_a_released_contract_fails_as_a_removal(repo: Path) -> None:
    _drop_widget(repo, keep="record/gizmo.schema.json")
    [problem] = check_bumps(repo, "main")
    assert problem.startswith(f"{WIDGET}: removed since main")


def test_deleting_a_contract_whose_version_is_unreleased_passes(repo: Path) -> None:
    """``main`` moves the widget to 1.1.0 after the tag, so a branch may delete it."""
    _git(repo, "switch", "-q", "main")
    _write(repo, ADDITIVE, "1.1.0", _history("1.1.0"))
    _commit(repo, "unreleased 1.1.0")
    _git(repo, "switch", "-q", "-c", "delete")
    _drop_widget(repo)
    assert check_bumps(repo, "main") == []


def test_deleting_the_last_contract_is_reported_not_raised_as_a_source_error(repo: Path) -> None:
    (repo / SCHEMAS_OUT / WIDGET).unlink()
    with pytest.raises(
        BumpGateError, match=r"can't read the contracts to compare with main: no \*\.schema\.json"
    ):
        check_bumps(repo, "main")


def test_a_json_type_change_that_python_calls_equal_is_a_change(tmp_path: Path) -> None:
    """``1 == True`` in Python, but ``const: 1`` to ``const: true`` is breaking."""
    flag: dict[str, Any] = {"const": 1}
    repo = _release(tmp_path, flag, "1.0.0")
    [problem] = _problems(repo, {"const": True}, "1.0.0")
    assert "x-version is still 1.0.0" in problem
    assert "at least a major bump, to 2.0.0" in problem


REORDERED: dict[str, Any] = {
    **ADDITIVE,
    "required": ["name", "color"],
}
REQUIRED_SWAPPED: dict[str, Any] = {**REORDERED, "required": ["color", "name"]}
ALIAS_BASE: dict[str, Any] = {
    "type": "object",
    "properties": {"name": {"$ref": "#/$defs/b"}},
    "$defs": {"a": {"type": "string"}, "b": {"type": "string"}},
}
ALIASED: dict[str, Any] = {**ALIAS_BASE, "$defs": {**ALIAS_BASE["$defs"], "b": {"$ref": "#/$defs/a"}}}


@pytest.mark.parametrize(
    ("base_version", "patched"), [("1.0.0", "1.0.1"), ("0.4.0", "0.4.1")], ids=["1.x", "0.x"]
)
@pytest.mark.parametrize(
    ("base", "changed"),
    [(REORDERED, REQUIRED_SWAPPED), (ALIAS_BASE, ALIASED)],
    ids=["required-order", "alias"],
)
def test_a_change_the_classifier_proves_equivalent_needs_only_a_patch_bump(
    tmp_path: Path, base: dict[str, Any], changed: dict[str, Any], base_version: str, patched: str
) -> None:
    repo = _release(tmp_path, base, base_version)
    [problem] = _problems(repo, changed, base_version)
    assert f"at least a patch bump, to {patched}" in problem
    assert _problems(repo, changed, patched, _history(patched)) == []


def _write_gadget(repo: Path, schema: dict[str, Any], version: str) -> None:
    path = repo / SCHEMAS_OUT / "record" / "gadget.schema.json"
    path.write_text(
        json.dumps({"$id": "https://example.invalid/gadget.schema.json", "x-version": version, **schema})
    )
    doc = repo / "docs" / "contract" / "versioning.md"
    doc.write_text(doc.read_text() + f"\n`record/gadget.schema.json` {version} changed the gadget.\n")


def test_an_alias_to_a_target_in_another_contract_that_also_changed_needs_a_minor_bump(
    tmp_path: Path,
) -> None:
    """The widget's name becomes an alias of the gadget, which drops ``minLength``: it accepts more than it did."""
    gadget: dict[str, Any] = {"$defs": {"name": {"type": "string", "minLength": 1}}}
    repo = _release(tmp_path, {"type": "object", "properties": {"name": {"type": "string"}}}, "1.0.0")
    _git(repo, "switch", "-q", "main")
    _write_gadget(repo, gadget, "1.0.0")
    _commit(repo, "gadget")
    _git(repo, "tag", "rc/v0.3.0-rc.3")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "main")
    _write_gadget(repo, {"$defs": {"name": {"type": "string"}}}, "1.1.0")
    [problem] = _problems(
        repo, {"type": "object", "properties": {"name": {"$ref": "gadget.schema.json#/$defs/name"}}}, "1.0.0"
    )
    assert "at least a minor bump, to 1.1.0" in problem


def test_an_alias_whose_target_refers_to_a_schema_that_changed_needs_a_minor_bump(tmp_path: Path) -> None:
    """``properties.const`` becomes an alias of an identical gadget object, but the gadget's string that
    the object refers to drops ``minLength``: the property accepts more than it did."""
    shape: dict[str, Any] = {"type": "object", "properties": {"label": {"$ref": "#/$defs/label"}}}
    inline = {"type": "object", "properties": {"label": {"$ref": "gadget.schema.json#/$defs/label"}}}
    repo = _release(tmp_path, {"type": "object", "properties": {"const": inline}}, "1.0.0")
    _git(repo, "switch", "-q", "main")
    _write_gadget(repo, {"$defs": {"thing": shape, "label": {"type": "string", "minLength": 1}}}, "1.0.0")
    _commit(repo, "gadget")
    _git(repo, "tag", "rc/v0.3.0-rc.3")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "main")
    _write_gadget(repo, {"$defs": {"thing": shape, "label": {"type": "string"}}}, "1.1.0")
    [problem] = _problems(
        repo,
        {"type": "object", "properties": {"const": {"$ref": "gadget.schema.json#/$defs/thing"}}},
        "1.0.0",
    )
    assert "at least a minor bump, to 1.1.0" in problem


def test_a_property_named_like_a_data_keyword_is_walked_as_a_schema(tmp_path: Path) -> None:
    """A ``required`` reorder under ``properties.const`` is equivalent, not instance data."""
    base: dict[str, Any] = {
        "type": "object",
        "properties": {"const": {"type": "object", "required": ["a", "b"]}},
    }
    changed: dict[str, Any] = {
        **base,
        "properties": {"const": {"type": "object", "required": ["b", "a"]}},
    }
    repo = _release(tmp_path, base, "1.0.0")
    [problem] = _problems(repo, changed, "1.0.0")
    assert "at least a patch bump, to 1.0.1" in problem


def test_a_required_list_with_another_member_still_needs_a_minor_bump(tmp_path: Path) -> None:
    repo = _release(tmp_path, ADDITIVE, "1.0.0")
    [problem] = _problems(repo, {**ADDITIVE, "required": []}, "1.0.1", _history("1.0.1"))
    assert "needs at least a minor bump" in problem


def test_any_v_tag_counts_as_a_release(tmp_path: Path) -> None:
    repo = _release(tmp_path, OBJECT, "1.0.0", tag="vfinal")
    [problem] = _problems(repo, DESCRIBED, "1.0.0")
    assert "which a release tag contains" in problem


def test_a_version_that_goes_down_fails(repo: Path) -> None:
    [problem] = _problems(repo, DESCRIBED, "0.9.0", _history("0.9.0"))
    assert "x-version went down, 1.0.0 -> 0.9.0" in problem


def test_an_edit_in_place_at_a_version_no_release_tag_contains_passes(repo: Path) -> None:
    """``main`` moves the widget to 1.1.0 after the tag, so 1.1.0 is unreleased and a branch may edit it."""
    _git(repo, "switch", "-q", "main")
    _write(repo, ADDITIVE, "1.1.0", _history("1.1.0"))
    _commit(repo, "unreleased 1.1.0")
    _git(repo, "switch", "-q", "-c", "edit")
    assert _problems(repo, {**ADDITIVE, "description": "Edited."}, "1.1.0") == []


def test_an_edit_in_place_at_the_version_of_the_release_tag_fails(repo: Path) -> None:
    """The same edit at 1.0.0, which ``rc/v0.3.0-rc.2`` holds, needs a bump."""
    [problem] = _problems(repo, {**OBJECT, "description": "Edited."}, "1.0.0")
    assert "which a release tag contains" in problem


def test_an_edit_at_an_unchanged_version_needs_a_visible_release_tag(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, OBJECT, "1.0.0", _history("1.0.0"))
    _commit(tmp_path, "no tag")
    _git(tmp_path, "switch", "-q", "-c", "feature")
    _write(tmp_path, DESCRIBED, "1.0.0")
    with pytest.raises(BumpGateError, match=r"git fetch --tags"):
        check_bumps(tmp_path, "main")


def test_a_branch_behind_its_base_is_not_blamed_for_what_the_base_gained(repo: Path) -> None:
    _git(repo, "switch", "-q", "main")
    _write(repo, ADDITIVE, "1.1.0", _history("1.1.0"))
    _commit(repo, "main moves on")
    _git(repo, "switch", "-q", "feature")
    assert check_bumps(repo, "main") == []


def test_the_base_is_the_pull_request_base_in_ci_and_origin_main_otherwise(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = tmp_path_factory.mktemp("clone")
    _git(clone, "clone", "-q", str(repo), ".")
    _git(repo, "branch", "release-1")
    _git(clone, "fetch", "-q", "origin")

    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    assert default_base(clone) == "origin/main"
    monkeypatch.setenv("GITHUB_BASE_REF", "release-1")
    assert default_base(clone) == "origin/release-1"
    monkeypatch.setenv("GITHUB_BASE_REF", "gone")
    with pytest.raises(BumpGateError, match="git fetch origin"):
        default_base(clone)


def test_a_base_that_is_not_a_revision_is_a_git_error(repo: Path) -> None:
    with pytest.raises(GitError):
        check_bumps(repo, "origin/nowhere")


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        ("`record/widget.schema.json` 1.1.0 added a field.", True),
        ("`record/widget` (version `1.1.0`) is provisional.", True),
        ("Version 1.1.0 of `record/widget`.\n\nOther.", True),
        ("`record/widget` 1.1.1 added a field.", False),
        ("`record/widget` 11.1.0 added a field.", False),
        ("`record/widget` 1.1.0.1 added a field.", False),
        ("`common/record/widget` 1.1.0 added a field.", False),
        ("`record/widget-extra` 1.1.0 added a field.", False),
        ("`record/widget` 1.0.0.\n\nVersion 1.1.0 of another contract.", False),
    ],
)
def test_a_history_sentence_names_the_contract_and_the_version_in_one_paragraph(
    doc: str, expected: bool
) -> None:
    assert has_history(doc, WIDGET, "1.1.0") is expected

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version-bump gate in contracts_gen.bump, on real schema pairs in temporary git repositories."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from contracts_gen.__main__ import main as contracts_gen
from contracts_gen.breaking import GitError
from contracts_gen.bump import BumpGateError, check_bumps, default_base, has_history
from contracts_gen.emit import DECLARATIONS, TSP, TypeSpecError, read_source, write_published_schemas
from contracts_gen.history import HistoryEntry
from contracts_gen.normalise import NormaliseError
from contracts_gen.sources import CONTRACTS_DIR, DOCS_OUT, REPO_ROOT, SCHEMAS_OUT, load_contracts
from contracts_gen.versions import REMOVED_DIR, write_versions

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


HISTORY = "history.json"
"""The test's record of each contract's x-history versions, which the CLI reads from the TypeSpec source."""


def _add_history(repo: Path, rel_path: str, version: str) -> None:
    path = repo / HISTORY
    history = json.loads(path.read_text()) if path.exists() else {}
    history.setdefault(rel_path, []).insert(0, version)
    path.write_text(json.dumps(history))


def _check(repo: Path, base: str = "main") -> list[str]:
    path = repo / HISTORY
    return check_bumps(repo, base, json.loads(path.read_text()) if path.exists() else {})


def _write(repo: Path, schema: dict[str, Any], version: str, history: str = "") -> None:
    path = repo / SCHEMAS_OUT / WIDGET
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"$id": WIDGET_ID, "x-version": version, **schema}))
    if history:
        _add_history(repo, WIDGET, history)


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", message)


def _history(version: str) -> str:
    """An x-history entry of the widget for ``version``."""
    return version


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
    return _check(repo)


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


def test_a_bump_without_an_x_history_entry_fails(repo: Path) -> None:
    [problem] = _problems(repo, ADDITIVE, "1.1.0")
    assert problem == (
        f'{WIDGET}: x-version 1.1.0 has no x-history entry; add #{{ version: "1.1.0", note: ... }} first in the '
        "x-history of the namespace in contracts/record/widget.tsp"
    )


def test_an_x_history_entry_for_another_version_does_not_count(repo: Path) -> None:
    [problem] = _problems(repo, ADDITIVE, "1.1.0", _history("1.2.0"))
    assert "x-version 1.1.0 has no x-history entry" in problem


def test_a_new_contract_needs_only_a_history_sentence(repo: Path) -> None:
    _write(repo, OBJECT, "1.0.0")
    other = repo / SCHEMAS_OUT / "record" / "gadget.schema.json"
    other.write_text(json.dumps({"$id": "https://example.invalid/gadget.schema.json", "x-version": "0.1.0"}))
    [problem] = _check(repo)
    assert "record/gadget.schema.json: x-version 0.1.0 has no x-history entry" in problem

    _add_history(repo, "record/gadget.schema.json", "0.1.0")
    assert _check(repo) == []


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
    """Remove the widget and leave one other contract, which carries an x-history entry."""
    (repo / SCHEMAS_OUT / WIDGET).unlink()
    other = repo / SCHEMAS_OUT / keep
    other.write_text(json.dumps({"$id": "https://example.invalid/other.schema.json", "x-version": "0.1.0"}))
    _add_history(repo, keep, "0.1.0")


def test_deleting_a_contract_that_a_stable_tag_released_fails_and_names_it(tmp_path: Path) -> None:
    repo = _release(tmp_path, OBJECT, "1.0.0", tag="v0.3.0")
    _drop_widget(repo)
    [problem] = _check(repo)
    assert problem.startswith(f"{WIDGET}: removed since main")
    assert "x-version 1.0.0 is in a release tag, and a stable release tag is reachable" in problem


def test_a_stable_tag_after_release_candidates_brings_the_refusal_back(tmp_path: Path) -> None:
    """Lead decision D23: once any stable tag is reachable, a contract that any release tag held can't go, also
    when the stable tag's own tree never held it (only the candidate did)."""
    _git(tmp_path, "init", "-q", "-b", "main")
    gadget = tmp_path / SCHEMAS_OUT / "record" / "gadget.schema.json"
    gadget.parent.mkdir(parents=True)
    gadget.write_text(json.dumps({"$id": "https://example.invalid/g.json", "x-version": "0.1.0"}))
    _add_history(tmp_path, "record/gadget.schema.json", "0.1.0")
    _commit(tmp_path, "stable, without the widget")
    _git(tmp_path, "tag", "v0.3.0")
    _write(tmp_path, OBJECT, "1.0.0", _history("1.0.0"))
    _commit(tmp_path, "the widget")
    _git(tmp_path, "tag", "rc/v0.4.0-rc.1")
    _git(tmp_path, "switch", "-q", "-c", "feature")
    _drop_widget(tmp_path, keep="record/other.schema.json")
    _archive_widget(tmp_path, tag="rc/v0.4.0-rc.1")
    [problem] = _check(tmp_path)
    assert "a released contract can't be removed or renamed" in problem


def test_a_tag_that_is_not_a_release_tag_is_no_evidence_either_way(repo: Path) -> None:
    """``rc/v0.3.0`` is neither a candidate nor a stable tag (release_gate.tags): it is not the last holder of the
    widget, though it sorts after ``rc/v0.3.0-rc.10`` by name, and it is no stable tag."""
    _git(repo, "switch", "-q", "main")
    _commit_empty_then_tag(repo, "rc/v0.3.0-rc.10")
    _git(repo, "tag", "rc/v0.3.0")
    _git(repo, "tag", "v0.3.0-rc.11")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "--ff-only", "main")
    _drop_widget(repo)
    _archive_widget(repo, tag="rc/v0.3.0")
    [problem] = _check(repo)
    assert "release tag rc/v0.3.0-rc.10 held it" in problem
    assert "the last tag that held it, `rc/v0.3.0-rc.10`" in problem
    _archive_widget(repo, tag="rc/v0.3.0-rc.10")
    assert _check(repo) == []
    _git(repo, "tag", "v0.3.0")
    [problem] = _check(repo)
    assert "a released contract can't be removed or renamed" in problem


def test_names_that_are_no_release_tag_leave_the_gate_without_release_tags(tmp_path: Path) -> None:
    repo = _release(tmp_path, OBJECT, "1.0.0", tag="rc/v0.3.0")
    _git(repo, "tag", "v0.3.0-rc.1")
    _drop_widget(repo)
    with pytest.raises(BumpGateError, match="no release tag"):
        _check(repo)


def test_renaming_a_stably_released_contract_fails_as_a_removal(tmp_path: Path) -> None:
    repo = _release(tmp_path, OBJECT, "1.0.0", tag="v0.3.0")
    _drop_widget(repo, keep="record/gizmo.schema.json")
    [problem] = _check(repo)
    assert problem.startswith(f"{WIDGET}: removed since main")


def _archive_widget(
    repo: Path,
    entry: str = "",
    tag: str = "rc/v0.3.0-rc.2",
    wrap: str = "{}",
) -> Path:
    """The widget's archived page. ``wrap`` surrounds the ``## Removed`` section, where ``{}`` stands for it."""
    entry = entry or f"Removed by bead `bhn-dvcjf.7`. The last tag that held it is `{tag}`."
    archive = repo / REMOVED_DIR / "record" / "widget.md"
    archive.parent.mkdir(parents=True, exist_ok=True)
    section = wrap.format(f"## Removed\n\n{entry}\n")
    archive.write_text(f"# `record/widget` version history\n\n{section}\n## 1.0.0\n\nNotes.\n")
    return archive


HIDDEN_FROM_A_READER = {
    "backtick-fence": "```markdown\n{}```",
    "tilde-fence": "~~~\n{}~~~",
    "html-comment": "<!--\n{}-->",
}


@pytest.mark.parametrize("wrap", HIDDEN_FROM_A_READER.values(), ids=HIDDEN_FROM_A_READER.keys())
def test_a_removal_entry_a_reader_does_not_see_gives_no_credit(repo: Path, wrap: str) -> None:
    _drop_widget(repo)
    _archive_widget(repo, wrap=wrap)
    [problem] = _check(repo)
    assert "needs a `## Removed` entry" in problem
    _archive_widget(repo)
    assert _check(repo) == []


def test_a_version_heading_a_reader_does_not_see_does_not_keep_the_history(repo: Path) -> None:
    _git(repo, "switch", "-q", "main")
    page = repo / DOCS_OUT / "versions" / "record" / "widget.md"
    page.parent.mkdir(parents=True)
    page.write_text("# `record/widget` version history\n\n## 1.0.0\n\nNotes.\n")
    _commit(repo, "the generated page")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "--ff-only", "main")
    _drop_widget(repo)
    archive = _archive_widget(repo)
    archive.write_text(archive.read_text().replace("## 1.0.0\n", "```\n## 1.0.0\n```\n"))
    [problem] = _check(repo)
    assert problem.endswith("(it lacks the heading of 1.0.0)")


def test_while_only_release_candidates_are_reachable_a_released_contract_may_be_removed(repo: Path) -> None:
    """Lead decision D23: before the first stable tag a released contract may go, with its page archived and a
    removal entry that names the bead and the last tag that held it."""
    _git(repo, "switch", "-q", "main")
    _commit_empty_then_tag(repo, "rc/v0.3.0-rc.10")
    _git(repo, "tag", "rc/v0.3.0-rc.9")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "--ff-only", "main")
    _drop_widget(repo)
    assert _check(repo) == [
        f"{WIDGET}: removed, and release tag rc/v0.3.0-rc.10 held it; {REMOVED_DIR}/record/widget.md needs a "
        "`## Removed` entry that names the bead (bhn-...) and the last tag that held it, `rc/v0.3.0-rc.10`"
    ]
    archive = _archive_widget(repo)
    [problem] = _check(repo)
    assert "`rc/v0.3.0-rc.10`" in problem, "rc.2 is not the last tag that held it"
    _archive_widget(repo, "Removed. The last tag that held it is `rc/v0.3.0-rc.10`.")
    [problem] = _check(repo)
    assert "names the bead" in problem
    _archive_widget(repo, "Removed by bead `bhn-dvcjf.7`. The last tag that held it is `rc/v0.3.0-rc.10`.")
    assert _check(repo) == []
    assert archive.is_file()


def _commit_empty_then_tag(repo: Path, tag: str) -> None:
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"candidate {tag}")
    _git(repo, "tag", tag)


def _regenerate_history(repo: Path) -> str:
    """Write the history pages and the index as ``task contracts`` does, replacing the generated docs; the index."""
    shutil.rmtree(repo / DOCS_OUT, ignore_errors=True)
    versions = json.loads((repo / HISTORY).read_text())
    history = {
        rel_path: tuple(HistoryEntry(version, f"The notes of {version}.") for version in listed)
        for rel_path, listed in versions.items()
    }
    write_versions(load_contracts(repo / SCHEMAS_OUT), history, repo / DOCS_OUT, repo / REMOVED_DIR)
    return (repo / DOCS_OUT / "versions.md").read_text()


def test_deleting_a_contract_whose_version_is_unreleased_needs_its_history_page_archived(repo: Path) -> None:
    """``main`` moves the widget to 1.1.0 after the tag, so a branch may delete it, but not its history."""
    # bhn-nmbtp, review of a1c5bb79: the regeneration drops the generated page of a deleted contract
    _git(repo, "switch", "-q", "main")
    _write(repo, ADDITIVE, "1.1.0", _history("1.1.0"))
    _regenerate_history(repo)
    _commit(repo, "unreleased 1.1.0")
    page = (repo / DOCS_OUT / "versions" / "record" / "widget.md").read_text()
    _git(repo, "switch", "-q", "-c", "delete")
    _drop_widget(repo)
    history = json.loads((repo / HISTORY).read_text())
    del history[WIDGET]
    (repo / HISTORY).write_text(json.dumps(history))
    _regenerate_history(repo)
    assert not (repo / DOCS_OUT / "versions" / "record" / "widget.md").exists()
    archive = repo / REMOVED_DIR / "record" / "widget.md"
    assert _check(repo) == [
        f"{WIDGET}: removed since main, which drops its history page; keep the page's notes in "
        f"{REMOVED_DIR}/record/widget.md, one `## <version>` heading each (it doesn't exist)"
    ]

    archive.parent.mkdir(parents=True)
    archive.write_text(page.split("## 1.0.0")[0])
    [problem] = _check(repo)
    assert problem.endswith("(it lacks the heading of 1.0.0)")

    archive.write_text(page)
    [problem] = _check(repo)
    assert "needs a `## Removed` entry" in problem, "rc/v0.3.0-rc.2 held the widget at 1.0.0"
    archive.write_text(
        page + "\n## Removed\n\nRemoved by bead `bhn-nmbtp`; the last tag that held it is `rc/v0.3.0-rc.2`.\n"
    )
    assert _check(repo) == []
    index = _regenerate_history(repo)
    assert (
        "| `record/widget` | not published | [record/widget](../versions/record/widget.md) |"
        in index.splitlines()
    )


def test_deleting_the_last_contract_is_reported_not_raised_as_a_source_error(repo: Path) -> None:
    (repo / SCHEMAS_OUT / WIDGET).unlink()
    with pytest.raises(
        BumpGateError, match=r"can't read the contracts to compare with main: no \*\.schema\.json"
    ):
        _check(repo)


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
    _add_history(repo, "record/gadget.schema.json", version)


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


def test_a_stable_tag_counts_as_a_release(tmp_path: Path) -> None:
    repo = _release(tmp_path, OBJECT, "1.0.0", tag="v0.3.0")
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
        _check(tmp_path)


def test_a_branch_behind_its_base_is_not_blamed_for_what_the_base_gained(repo: Path) -> None:
    _git(repo, "switch", "-q", "main")
    _write(repo, ADDITIVE, "1.1.0", _history("1.1.0"))
    _commit(repo, "main moves on")
    _git(repo, "switch", "-q", "feature")
    assert _check(repo) == []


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
        _check(repo, "origin/nowhere")


def test_an_x_history_entry_counts_for_its_contract_and_version_only() -> None:
    history = {WIDGET: ["1.1.0", "1.0.0"], "record/gadget.schema.json": ["2.0.0"]}
    assert has_history(history, WIDGET, "1.1.0") is True
    assert has_history(history, WIDGET, "1.0.0") is True
    assert has_history(history, WIDGET, "2.0.0") is False
    assert has_history(history, "record/other.schema.json", "1.1.0") is False


needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / CONTRACTS_DIR / TSP).is_file(),
    reason="needs node and `pnpm install` in contracts/",
)
OWNER_TSP = """import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/demo/widget/")
@extension("x-history", #[{history}])
namespace Owner;

/** A widget. */
@id("https://benchhand.dev/contracts/demo/widget.schema.json")
@extension("x-version", "{version}")
model Widget {{
  name: string;{extra}
}}
"""
SIBLING_TSP = """import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/demo/widget/")
{history}namespace Sibling;

/** A helper of the widget, declared in a second namespace with its @baseUri. */
scalar SiblingHelper extends string;
"""
FIRST = '#{ version: "1.0.0", note: "The first version." }'
COLOUR = '#{ version: "1.1.0", note: "Adds `colour`." }'


def _typespec(repo: Path, owner: list[str], sibling: list[str] | None, version: str = "1.1.0") -> Path:
    """A contracts tree with the widget's root in namespace Owner and, unless ``sibling`` is None, a helper in
    namespace Sibling with the same @baseUri; each namespace carries the x-history entries it is given."""
    contracts = repo / CONTRACTS_DIR
    if not contracts.exists():
        (contracts / "scripts").mkdir(parents=True)
        shutil.copy(REPO_ROOT / CONTRACTS_DIR / "tspconfig.yaml", contracts)
        shutil.copy(REPO_ROOT / CONTRACTS_DIR / DECLARATIONS, contracts / DECLARATIONS)
        shutil.copy(REPO_ROOT / CONTRACTS_DIR / "id-prefix.tsp", contracts)
        (contracts / "node_modules").symlink_to(REPO_ROOT / CONTRACTS_DIR / "node_modules")
        (repo / ".gitignore").write_text("contracts/node_modules\n")
    extra = "\n  colour?: string;" if version != "1.0.0" else ""
    (contracts / "demo").mkdir(exist_ok=True)
    (contracts / "demo" / "widget.tsp").write_text(
        OWNER_TSP.format(history=", ".join(owner), version=version, extra=extra)
    )
    imports = 'import "./demo/widget.tsp";\n'
    if sibling is not None:
        history = f'@extension("x-history", #[{", ".join(sibling)}])\n' if sibling else ""
        (contracts / "demo" / "sibling.tsp").write_text(SIBLING_TSP.format(history=history))
        imports += 'import "./demo/sibling.tsp";\n'
    (contracts / "main.tsp").write_text(imports)
    return contracts


@needs_node
def test_a_sibling_namespace_cannot_supply_the_history_of_a_bump_to_the_gate_or_the_generator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-justified: the version gate's x-history credit, read from the TypeSpec compiler; a false pass would let a
    bump land without its history, which no later run catches."""
    # bhn-nmbtp, review of a1c5bb79: the history binds to the namespace that declares the published root
    repo = tmp_path
    _git(repo, "init", "-q", "-b", "main")
    contracts = _typespec(repo, [FIRST], None, version="1.0.0")
    write_published_schemas(contracts, repo / SCHEMAS_OUT)
    _commit(repo, "release")
    _git(repo, "tag", "v1.0.0")
    _git(repo, "switch", "-q", "-c", "feature")
    monkeypatch.setattr("contracts_gen.__main__.REPO_ROOT", repo)

    _typespec(repo, [FIRST], [COLOUR])
    with pytest.raises(
        NormaliseError, match="namespace Sibling carries x-history for demo/widget.schema.json"
    ):
        write_published_schemas(contracts, repo / SCHEMAS_OUT)
    assert contracts_gen(["bump", "--base", "main"]) == 1

    _typespec(repo, [COLOUR, FIRST], [])
    write_published_schemas(contracts, repo / SCHEMAS_OUT)
    published = json.loads((repo / SCHEMAS_OUT / "demo" / "widget.schema.json").read_text())
    assert (published["x-version"], list(published["$defs"])) == ("1.1.0", ["SiblingHelper"])
    assert contracts_gen(["bump", "--base", "main"]) == 0


@needs_node
def test_a_second_statement_of_the_roots_namespace_cannot_replace_its_history(tmp_path: Path) -> None:
    # A reopened `namespace Owner;` takes decorators too; the compiler keeps both, and the source refuses the pair.
    contracts = _typespec(tmp_path, [COLOUR, FIRST], None)
    part = '@extension("x-history", #[#{ version: "1.1.0", note: "Another note." }])\nnamespace Owner;\n'
    (contracts / "demo" / "part.tsp").write_text(
        'import "@typespec/json-schema";\n\nusing TypeSpec.JsonSchema;\n\n' + part
    )
    (contracts / "main.tsp").write_text('import "./demo/widget.tsp";\nimport "./demo/part.tsp";\n')
    with pytest.raises(TypeSpecError, match="namespace Owner: @extension x-history more than once"):
        read_source(contracts)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal against git's own rules: the managed files after the choice changes, a record's gitignore and gitattributes, case variants and a git project that seals (spec 003, FR-023, FR-059, FR-060; ADR-0026)."""

from __future__ import annotations

import errno
import json
import os
import shutil
from pathlib import Path

import pytest
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.storage import bundles, seal
from benchhand_core.storage.ignores import render_gitattributes, render_gitignore
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import verify_bundle

from .support import (
    RESULT,
    STL,
    STL_SHA,
    _build,
    _git,
    _git_project,
    _product,
    _refused,
    _result_bytes,
    _sealed,
    _tree,
    _versions,
)


def _choose(layout: ProjectLayout, choice: SealedBinaries) -> None:
    """Record a new storage choice in the product record, leaving the managed files as they were."""
    (layout.design / "product.yaml").write_bytes(
        _product({"main_line": "trunk", "sealed_binaries": choice.value})
    )


def test_a_seal_after_the_choice_changes_from_ignored_to_lfs_judges_the_new_managed_files(
    layout: ProjectLayout,
) -> None:
    """spec.md, the storage choice: the next seal applies a changed choice. The old `.gitignore` hides the STL."""
    _git_project(layout, SealedBinaries.ignored)
    _choose(layout, SealedBinaries.lfs)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.managed_files_restored == (".benchhand/.gitignore", ".benchhand/.gitattributes")
    assert (layout.machine / ".gitignore").read_bytes() == render_gitignore(SealedBinaries.lfs)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1", SealedBinaries.lfs) == ()


def test_a_seal_after_the_choice_changes_from_lfs_to_git_judges_the_new_managed_files(
    layout: ProjectLayout,
) -> None:
    """The old `.gitattributes` puts the STL through `filter=lfs`, which plain git doesn't."""
    _git_project(layout, SealedBinaries.lfs)
    _choose(layout, SealedBinaries.git)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.managed_files_restored == (".benchhand/.gitattributes",)  # both choices track the binaries
    assert (layout.machine / ".gitattributes").read_bytes() == render_gitattributes(SealedBinaries.git)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1", SealedBinaries.git) == ()


def test_a_user_rule_in_info_attributes_still_refuses_after_the_choice_changes(layout: ProjectLayout) -> None:
    _git_project(layout, SealedBinaries.ignored)
    _choose(layout, SealedBinaries.lfs)
    (layout.root / ".git/info/attributes").write_text("*.stl text\n")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.converted",
            "Git would convert files the version would track at checkout: "
            ".benchhand/sealed/versions/v1/build/parts/LMP-0001.stl (text=set). Nothing was written.",
        )
    ]
    assert _tree(layout.machine) == before


def test_a_user_rule_in_info_exclude_still_refuses_after_the_choice_changes(layout: ProjectLayout) -> None:
    _git_project(layout, SealedBinaries.lfs)
    _choose(layout, SealedBinaries.git)
    (layout.root / ".git/info/exclude").write_text(".benchhand/\n")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert _tree(layout.machine) == before


def test_a_relative_core_excludes_file_is_read_from_the_real_work_tree(layout: ProjectLayout) -> None:
    """`core.excludesFile` relative to the work tree names the real one, not the scratch tree's."""
    _git_project(layout)
    (layout.root / ".git/local-ignore").write_text("/.benchhand/\n")
    _git(layout.root, "config", "core.excludesFile", ".git/local-ignore")
    _build(layout)
    before = _tree(layout.machine)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert _tree(layout.machine) == before


def test_a_user_gitattributes_below_benchhand_still_refuses_the_seal(layout: ProjectLayout) -> None:
    """A rule file the seal doesn't manage, deeper than the managed one, outranks it and is judged as it stands."""
    _git_project(layout)
    (layout.sealed_root / "versions").mkdir(parents=True)
    (layout.sealed_root / "versions/.gitattributes").write_text("*.json eol=crlf\n")
    _build(layout)

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.converted"]
    assert "manifest.json (eol=crlf)" in refused.findings[0].message


def test_a_checkout_conversion_from_info_attributes_refuses_the_seal_before_any_write(
    layout: ProjectLayout,
) -> None:
    _git_project(layout)
    (layout.root / ".git/info/attributes").write_text("*.yaml text eol=crlf\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.converted"]
    assert refused.findings[0].message == (
        "Git would convert files the version would track at checkout: "
        ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (text=set), "
        ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (eol=crlf), "
        ".benchhand/sealed/versions/v1/record/product.yaml (text=set), "
        ".benchhand/sealed/versions/v1/record/product.yaml (eol=crlf). Nothing was written."
    )
    assert _tree(layout.root / ".benchhand") == before
    assert _result_bytes(layout) == RESULT


def test_a_sealed_file_git_ignores_despite_the_managed_exceptions_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    _git_project(layout)
    (layout.root / ".git/info/exclude").write_text(".benchhand/\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [f.code for f in refused.findings] == ["ignores.shadowed"]
    assert refused.findings[0].message.startswith(
        "Git ignores files the version would track, despite the managed exceptions: "
        ".benchhand/sealed/versions/v1/manifest.json, .benchhand/sealed/versions/v1/build.json, "
    )
    assert _tree(layout.root / ".benchhand") == before


_LAYOUT_RECORD = ["parts/LMP-0001/part.yaml", "product.yaml", "sources/datasheet.pdf"]  # the fixture's record


def _sealed_record(layout: ProjectLayout) -> list[str]:
    """The record files the manifest of v1 lists, by their path below `record/`."""
    manifest = json.loads((layout.sealed_version("v1") / "manifest.json").read_bytes())
    return sorted(key.removeprefix("record/") for key in manifest["files"] if key.startswith("record/"))


def test_a_record_gitignore_leaves_the_files_it_excludes_out_of_the_seal_at_any_depth(
    layout: ProjectLayout,
) -> None:
    """FR-071 and option A (bhn-nsrm): a file that the record's own `.gitignore`, at any depth in `design/`, excludes
    isn't part of the record. The seal leaves it out of the snapshot and its inputs, and seals the rest, rule files
    included."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("*.pdf\n")
    (layout.design / "parts/LMP-0001/.gitignore").write_text("*.stl\n")
    (layout.design / "parts/LMP-0001/old.stl").write_bytes(STL)
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    kept = [".gitignore", "parts/LMP-0001/.gitignore", "parts/LMP-0001/part.yaml", "product.yaml"]
    assert _sealed_record(layout) == kept
    assert outcome.inputs == tuple(f"design/{path}" for path in kept)
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_rule_outside_the_record_that_hides_benchhand_still_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    """FR-071 still applies to a rule from outside the record: a project-level `/.benchhand/` hides every sealed copy
    and refuses the seal, naming the snapshot files, while the file the record's own rule excludes isn't named."""
    _git_project(layout)
    (layout.root / ".gitignore").write_text("/.benchhand/\n")
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    v1 = ".benchhand/sealed/versions/v1"
    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.shadowed",
            "Git ignores files the version would track, despite the managed exceptions: "
            f"{v1}/manifest.json, {v1}/build.json, {v1}/record/.gitignore, {v1}/record/parts/LMP-0001/part.yaml, "
            f"{v1}/record/product.yaml and 2 more. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def test_an_edit_of_a_record_ignored_file_after_the_build_is_no_record_change_but_a_record_edit_is(
    layout: ProjectLayout,
) -> None:
    """The build's inputs may list a record-ignored file; the seal leaves it out of every comparison. An edit, a
    removal or an addition below an ignored folder seals; an edit of a record file still refuses."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    (layout.design / "drawings/plate.dwg").write_bytes(b"AC1032\n")
    _build(layout)
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032 edited\n")
    (layout.design / "drawings/plate.dwg").unlink()
    (layout.design / "drawings/frame.dwg").write_bytes(b"AC1032\n")

    assert _sealed(seal.seal(layout)).version == "v1"

    _build(layout, "job-2", minute=1)
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032 edited again\n")
    (layout.design / "parts/LMP-0001/part.yaml").write_bytes(b"pn: LMP-0001\nmake_buy: buy\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "changed: parts/LMP-0001/part.yaml" in refused.findings[0].message
    assert "drawings" not in refused.findings[0].message


def test_a_record_gitattributes_that_converts_snapshot_files_refuses_the_seal(layout: ProjectLayout) -> None:
    """The record's own `.gitattributes` is placed where the snapshot puts it too."""
    _git_project(layout)
    (layout.design / "parts/.gitattributes").write_text("*.yaml eol=crlf\n")
    _build(layout)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.converted",
            "Git would convert files the version would track at checkout: "
            ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml (eol=crlf). Nothing was written.",
        )
    ]
    assert _versions(layout) == []


def test_a_record_gitignore_folder_rule_leaves_every_file_below_it_out_of_the_seal(
    layout: ProjectLayout,
) -> None:
    """The Phase 2 gate's case: `design/.gitignore` names `/drawings/`, so nothing below `design/drawings/` is
    sealed, hashed or checked, and the seal goes on."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings/sub").mkdir(parents=True)
    (layout.design / "drawings/sub/bracket.dwg").write_bytes(b"AC1032\n")
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [
        ".gitignore",
        "parts/LMP-0001/part.yaml",
        "product.yaml",
        "sources/datasheet.pdf",
    ]
    assert not (layout.sealed_version("v1") / "record/drawings").exists()
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_record_gitignore_gives_the_same_sealed_snapshot_in_and_outside_git(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """FR-017: outside git, git judges the record's own `.gitignore` alone, so a record whose `/drawings/` rule
    excludes a folder seals the same files, byte for byte, as the same record in git."""
    (layout.design / "product.yaml").write_bytes(_product({"main_line": "trunk"}))
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    (layout.design / "drawings/bracket.dwg").write_bytes(b"AC1032\n")
    in_git = ProjectLayout((tmp_path / "in-git").resolve())
    shutil.copytree(layout.root, in_git.root)
    _git_project(in_git)
    sealed: list[dict[str, str]] = []
    for each in (layout, in_git):
        _build(each)
        _sealed(seal.seal(each))
        manifest = json.loads((each.sealed_version("v1") / "manifest.json").read_bytes())
        sealed.append({key: sha for key, sha in manifest["files"].items() if key.startswith("record/")})

    assert sealed[0] == sealed[1]
    assert "record/drawings/bracket.dwg" not in sealed[0]


def test_a_negated_record_rule_keeps_its_file_in_the_seal(layout: ProjectLayout) -> None:
    """`!keep.step` reopens the file a `*.step` line excluded: it stays part of the record and is sealed."""
    _git_project(layout)
    (layout.design / "sources/.gitignore").write_text("*.step\n!keep.step\n")
    (layout.design / "sources/keep.step").write_text("ISO-10303-21;\n")
    (layout.design / "sources/drop.step").write_text("ISO-10303-21;\n")
    _build(layout)

    _sealed(seal.seal(layout))

    record = _sealed_record(layout)
    assert "sources/keep.step" in record
    assert "sources/drop.step" not in record
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


@pytest.mark.parametrize(
    ("rules", "sealed"),
    [
        ("*.pdf\n!datasheet.pdf\n", [".gitignore", *_LAYOUT_RECORD]),  # reopened
        ("!datasheet.pdf\n*.pdf\n", [".gitignore", *_LAYOUT_RECORD[:2]]),  # the later rule wins
    ],
)
def test_a_record_gitignore_s_negation_reopens_a_file_only_after_the_rule_it_undoes(
    layout: ProjectLayout, rules: str, sealed: list[str]
) -> None:
    """Git reads the record's rules in their order, the last match winning: a `!` line reopens only what an earlier
    line excluded, and only a reopened file is sealed."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text(rules)
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == sealed


def _case_insensitive(folder: Path) -> bool:
    """Whether the file system of `folder` finds a name whatever its case: a probe file, looked up in capitals."""
    probe = folder / "case-probe"
    probe.write_bytes(b"")
    try:
        return (folder / "CASE-PROBE").exists()
    finally:
        probe.unlink()


def _case_variant_gitignore(layout: ProjectLayout) -> None:
    """A record with a STEP source and, beside it, a `.GitIgnore` that ignores `*.step`."""
    _git_project(layout)
    (layout.design / "sources/bracket.step").write_text("ISO-10303-21;\n")
    (layout.design / "sources/.GitIgnore").write_text("*.step\n")
    _build(layout)


def test_a_case_variant_gitignore_on_a_case_insensitive_volume_leaves_its_files_out_of_the_seal(
    layout: ProjectLayout,
) -> None:
    """P1 (hbkqab r1): on a case-insensitive volume git finds `sources/.GitIgnore` as `sources/.gitignore`, so its
    rule is the record's own and the STEP it excludes isn't sealed; the rule file itself is."""
    if not _case_insensitive(layout.root):
        pytest.skip("the project's file system is case-sensitive")
    _case_variant_gitignore(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [
        "parts/LMP-0001/part.yaml",
        "product.yaml",
        "sources/.GitIgnore",
        "sources/datasheet.pdf",
    ]
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_case_variant_gitignore_on_a_case_sensitive_volume_is_no_rule_file_and_the_seal_goes_on(
    layout: ProjectLayout,
) -> None:
    """On a case-sensitive volume git never reads `sources/.GitIgnore` as rules: it is a record file like any
    other, so the seal neither refuses nor takes its `*.step` rule."""
    if _case_insensitive(layout.root):
        pytest.skip("the project's file system is case-insensitive")
    _case_variant_gitignore(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert (layout.sealed_root / "versions/v1/record/sources/.GitIgnore").read_text() == "*.step\n"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_record_gitignore_that_ignores_no_snapshot_file_seals(layout: ProjectLayout) -> None:
    _git_project(layout)
    (layout.design / "sources/.gitignore").write_text("*.FCBak\n")
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


@pytest.mark.parametrize("in_git", [True, False])
def test_a_build_input_file_replaced_by_a_record_ignored_folder_is_a_record_change(
    layout: ProjectLayout, in_git: bool
) -> None:
    """P1 (delta3): `/fixture/` ignores only a folder, so the file `design/fixture` is a build input. Replaced by a
    folder before the seal, with a rule file of its own, the input is still judged as the file it was: its removal
    is a record change, not a record-ignored path."""
    if in_git:
        _git_project(layout)
    (layout.design / ".gitignore").write_text("/fixture/\n")
    (layout.design / "fixture").write_bytes(b"jig\n")
    _build(layout)
    (layout.design / "fixture").unlink()
    (layout.design / "fixture").mkdir()
    (layout.design / "fixture/.gitignore").write_text("*.bak\n")
    (layout.design / "fixture/jig.step").write_text("ISO-10303-21;\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert "removed: fixture" in refused.findings[0].message
    assert "jig.step" not in refused.findings[0].message
    assert _versions(layout) == []


@pytest.mark.parametrize("in_git", [True, False])
def test_a_build_input_file_replaced_by_a_folder_spelled_in_another_case_is_a_case_collision(
    layout: ProjectLayout, in_git: bool
) -> None:
    """P1 (delta4): the input `design/fixture` replaced by a folder `design/Fixture` with a rule file of its own. A
    case-insensitive scratch repository would find that folder as `fixture` and drop the input under `/fixture/`,
    so the seal refuses before it judges any rule, whatever the file system."""
    if in_git:
        _git_project(layout)
    (layout.design / ".gitignore").write_text("/fixture/\n")
    (layout.design / "fixture").write_bytes(b"jig\n")
    _build(layout)
    (layout.design / "fixture").unlink()
    (layout.design / "Fixture").mkdir()
    (layout.design / "Fixture/.gitignore").write_text("*.bak\n")
    (layout.design / "Fixture/jig.step").write_text("ISO-10303-21;\n")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.case_collision",
            "Two record paths differ only in case, so their ignore rules can't be judged apart: "
            "design/fixture. Nothing was written.",
        )
    ]
    assert _versions(layout) == []


def test_a_record_gitignore_that_excludes_a_record_document_refuses_the_seal(layout: ProjectLayout) -> None:
    """P1 (delta3): a record rule that excludes `requirements.yaml`, a document the record reader opens, would seal
    a snapshot without it, so the seal refuses before it writes anything."""
    _git_project(layout)
    (layout.design / "requirements.yaml").write_text("requirements: []\n")
    (layout.design / ".gitignore").write_text("requirements.yaml\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.record_document_ignored",
            "The record's own ignore rules exclude record documents that the record reader opens: "
            "design/requirements.yaml. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def test_a_record_gitignore_that_excludes_a_mixed_case_record_document_refuses_the_seal(
    layout: ProjectLayout,
) -> None:
    """P1 (delta4): on a case-insensitive volume the record reader opens `design/Requirements.yaml` as
    `requirements.yaml`, so a rule that excludes it refuses the seal as the canonical spelling does."""
    _git_project(layout)
    (layout.design / "Requirements.yaml").write_text("requirements: []\n")
    (layout.design / ".gitignore").write_text("Requirements.yaml\n")
    _build(layout)
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.record_document_ignored",
            "The record's own ignore rules exclude record documents that the record reader opens: "
            "design/Requirements.yaml. Nothing was written.",
        )
    ]
    assert _tree(layout.root / ".benchhand") == before


def _add_input(layout: ProjectLayout, key: str) -> None:
    """Rewrite job-1's `build.json` with one more input, `key`, as a hand-edited or foreign `build.json` holds."""
    path = layout.staged_build_manifest("job-1")
    document = json.loads(path.read_bytes())
    document["inputs"][key] = STL_SHA
    path.write_bytes(json.dumps(document, sort_keys=True, separators=(",", ":")).encode())


def test_a_build_json_whose_input_key_is_absolute_refuses_the_seal_and_writes_nothing_outside(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """P1 (delta3): an absolute input key is no record path. The seal refuses it with `storage.path_refused` before
    anything is judged, so the folder it names, another checkout's with a `.gitignore`, is never written."""
    other = tmp_path / "other-checkout"
    other.mkdir()
    (other / ".gitignore").write_text("*.log\n")
    os.utime(other / ".gitignore", ns=(0, 0))
    _build(layout)
    _add_input(layout, f"{other}/part.yaml")
    before = _tree(layout.root / ".benchhand")

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.path) for f in refused.findings] == [
        ("storage.path_refused", ".benchhand/staging/job-1/build.json")
    ]
    assert f"{other}/part.yaml" in refused.findings[0].message
    assert (other / ".gitignore").stat().st_mtime_ns == 0
    assert _tree(layout.root / ".benchhand") == before


def test_a_record_gitattributes_that_a_record_rule_excludes_is_never_placed_and_the_seal_goes_on(
    layout: ProjectLayout,
) -> None:
    """P2 (delta3): `parts/LMP-0001/.gitattributes`, beside a kept part, is record-ignored, so the version won't hold
    it, and its conversion can't refuse the seal; the rule file the record keeps is placed as before."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("parts/LMP-0001/.gitattributes\n")
    (layout.design / "parts/LMP-0001/.gitattributes").write_text("*.yaml eol=crlf\n")
    _build(layout)

    _sealed(seal.seal(layout))

    assert _sealed_record(layout) == [".gitignore", *_LAYOUT_RECORD]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_an_unreadable_record_ignored_file_doesn_t_block_the_seal(layout: ProjectLayout) -> None:
    """P2 (delta3): step 7 leaves the record-ignored files out before it hashes, so one that can't be read is
    never opened."""
    _git_project(layout)
    (layout.design / ".gitignore").write_text("/drawings/\n")
    (layout.design / "drawings").mkdir()
    locked_file = layout.design / "drawings/bracket.dwg"
    locked_file.write_bytes(b"AC1032\n")
    _build(layout)
    locked_file.chmod(0)
    try:
        outcome = _sealed(seal.seal(layout))
    finally:
        locked_file.chmod(0o644)

    assert outcome.version == "v1"
    assert "drawings/bracket.dwg" not in _sealed_record(layout)


def test_a_git_project_with_the_managed_files_seals_and_its_version_verifies(layout: ProjectLayout) -> None:
    """The tracking check passes on the managed rules alone, with a top-level rule that ignores `*.json`."""
    _git_project(layout)
    (layout.root / ".gitignore").write_text("*.json\n*.stl\n")
    _build(layout)

    outcome = _sealed(seal.seal(layout))

    assert outcome.version == "v1"
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_failure_after_the_commit_point_answers_seal_incomplete_and_the_version_stands(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)

    def no_claim(_layout: ProjectLayout, _label: str, _manifest: bytes) -> Path:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(seal, "write_label_claim", no_claim)

    refused = _refused(seal.seal(layout))

    assert [(f.code, f.subject) for f in refused.findings] == [("version.seal_incomplete", "v1")]
    assert refused.findings[0].message == (
        "The version v1 is published and stands, but these steps are left: claim, carried_checks, managed_files."
    )
    assert _versions(layout) == ["v1"]
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_failed_sync_after_the_publish_is_a_warning_and_the_seal_succeeds(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(layout)
    synced = bundles.sync_folder

    def unsynced_versions(folder: Path) -> None:
        if folder == layout.sealed_root / "versions":
            raise OSError(errno.EIO, "Input/output error")
        synced(folder)

    monkeypatch.setattr(bundles, "sync_folder", unsynced_versions)

    outcome = _sealed(seal.seal(layout))

    assert [(f.code, f.severity.value) for f in outcome.findings][0] == (
        "storage.durability_unconfirmed",
        "warning",
    )
    assert verify_bundle(layout, ".benchhand/sealed/versions/v1") == ()


def test_a_seal_adds_no_file_to_design_and_no_lock_or_pid_file_to_the_project(layout: ProjectLayout) -> None:
    """FR-049: the project lock is `.benchhand/lock`, and nothing else marks a seal on disk."""
    _build(layout)
    design = _tree(layout.design)

    _sealed(seal.seal(layout))

    assert _tree(layout.design) == design
    assert (
        sorted(
            path.relative_to(layout.root).as_posix()
            for path in layout.root.rglob("*")
            if path.suffix in {".lock", ".pid"}
        )
        == []
    )

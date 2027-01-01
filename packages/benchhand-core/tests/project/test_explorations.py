# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Explorations in the record (proposal "Exploration history on the Design page", 2026-12-24, §1; bead
bhn-bn3w.9.27, M6.10a): the two contracts as their loaders judge them, ``explorations/**`` captured, the
``exploration`` and ``round`` entities, the patch bump, every save check with a failing and a passing fixture,
and a concept with a missing score that has no total."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.project.exploration_round_schema import RoundFile
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    ManifestBumpLevel,
)
from benchhand_core.machines.library import read_library
from benchhand_core.project import capture, named_save
from benchhand_core.project.capture import ProjectFiles, project_files
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.checks.run import run_save_checks
from benchhand_core.project.decisions import decision_digest
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.entities import Entities, derive_entities, project_view
from benchhand_core.project.explorations import (
    concept_total,
    load_exploration,
    on_disk,
)
from benchhand_core.project.manifest import (
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    version_manifest,
)
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.suggest import Baseline, Suggestion, suggest
from benchhand_core.project.version_diff import WORKING, VersionsDiff, diff_versions, read_working
from git_support import git, plain_git

from .checks.support import edit, findings, orderable_lamp, save_checks
from .save_support import World, saved, saving_failed_checks, stopped, world

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it


FOLDER = "explorations/EX-001-harness-anchor"
EXPLORATION = f"{FOLDER}/exploration.toml"
ROUND_1 = f"{FOLDER}/round-01.toml"
ROUND_2 = f"{FOLDER}/round-02.toml"
SKETCH = f"{FOLDER}/sketches/shaft-root.png"
DECISION = "decisions/DR-001-anchor-at-the-shaft-root.md"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(8)

EXPLORATION_TEXT = (
    'id = "EX-001"\ntitle = "Harness anchor"\nquestion = "How the harness anchors to the mount"\n'
)
ROUND_1_TEXT = """round = 1
title = "First sketches"
date = "2026-12-20"
stage = "concept"

[[criteria]]
id = "stiffness"
label = "Stiffness"
weight = 3
requirement = "REQ-001"

[[criteria]]
id = "cost"
label = "Cost"
weight = 1

[[concepts]]
id = "shaft-root"
label = "Shaft-root anchor"
sketch = "sketches/shaft-root.png"
scores = { stiffness = 4, cost = 2 }
status = "carried"

[[concepts]]
id = "collar"
label = "Bought clamp collar"
scores = { stiffness = 2, cost = 5 }
status = "dropped"
reason = "Slips under the cable's pull"

[[concepts]]
id = "swivel"
label = "Swivel"
status = "merged"
into = "shaft-root-b"
reason = "Same pivot as the shaft root"
"""
ROUND_2_TEXT = """round = 2
title = "Variants"
date = "2026-12-21"
decision = "DR-001"

[[concepts]]
id = "shaft-root"
label = "Shaft-root anchor"
status = "chosen"
reason = "Stiffest for its cost"

[[concepts]]
id = "shaft-root-b"
label = "Shaft-root swivel"
from = ["shaft-root", "swivel"]
status = "dropped"
reason = "Two parts more"
"""
DECISION_FRONT = {
    "id": "DR-001",
    "title": "Anchor at the shaft root",
    "status": "accepted",
    "date": "2026-12-21",
}
DECISION_BODY = "The harness anchors at the shaft root.\n"


def _decision_text() -> str:
    digest = decision_digest(DECISION_FRONT, DECISION_BODY)
    return (
        '+++\nid = "DR-001"\ntitle = "Anchor at the shaft root"\nstatus = "accepted"\ndate = "2026-12-21"\n\n'
        '[approval]\nby = "Sjors"\nchannel = "chat"\nquote = "Yes, the shaft root"\nat = "2026-12-21T10:00:00Z"\n'
        f'status = "accepted"\ndecision_sha256 = "{digest}"\n+++\n{DECISION_BODY}'
    )


def _write(root: Path, relative: str, data: str | bytes) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        target.write_text(data, encoding="utf-8")
    else:
        target.write_bytes(data)


def explored(tmp_path: Path) -> Path:
    """The lamp with no save-check finding, an accepted DR-001 and the two rounds of EX-001: the passing fixture."""
    root = orderable_lamp(tmp_path)
    _write(root, DECISION, _decision_text())
    _write(root, EXPLORATION, EXPLORATION_TEXT)
    _write(root, ROUND_1, ROUND_1_TEXT)
    _write(root, ROUND_2, ROUND_2_TEXT)
    _write(root, SKETCH, PNG)
    return root


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }


# The contract, generated to Python and judged by the loader


def test_the_round_contract_loads_a_valid_round_to_its_generated_model(tmp_path: Path) -> None:
    root = explored(tmp_path)

    loaded = load_exploration(
        root, "EX-001-harness-anchor", ["exploration.toml", "round-01.toml", "round-02.toml"], on_disk(root)
    )

    model = loaded.rounds[0][1].model
    assert isinstance(model, RoundFile)
    assert [(each.id, each.status.value, each.into) for each in model.concepts] == [
        ("shaft-root", "carried", None),
        ("collar", "dropped", None),
        ("swivel", "merged", "shaft-root-b"),
    ]
    assert (loaded.key, loaded.scale, loaded.file.findings) == ("EX-001", 5, ())


@pytest.mark.parametrize(
    ("old", "new", "pointer"),
    [
        ('reason = "Slips under the cable\'s pull"\n', "", "/concepts/1"),
        ('status = "carried"\n', 'status = "chosen"\ninto = "collar"\n', "/concepts/0"),
        ("{ stiffness = 4, cost = 2 }", "{ stiffness = 11, cost = 2 }", "/concepts/0/scores/stiffness"),
        ('stage = "concept"\n', 'stage = "concept"\nphase = 1\n', ""),
    ],
    ids=["dropped-without-reason", "into-on-chosen", "score-past-ten", "unknown-key"],
)
def test_a_round_that_breaks_its_contract_fails_schema(
    tmp_path: Path, old: str, new: str, pointer: str
) -> None:
    root = explored(tmp_path)
    edit(root, ROUND_1, old, new)

    results = save_checks(root)

    schema = (results["schema"].report or {})["findings"]
    assert [(each["code"], each["path"], each["pointer"]) for each in schema] == [
        ("record.schema", ROUND_1, pointer)
    ]
    assert findings(results["references"]) == [("unknown", "references.input_invalid", ROUND_1)]


# Capture


def test_explorations_are_captured_with_their_sketches(tmp_path: Path) -> None:
    folder = tmp_path / "small"
    _write(folder, "spec.md", "# A bracket\n")
    _write(folder, EXPLORATION, EXPLORATION_TEXT)
    _write(folder, ROUND_1, ROUND_1_TEXT)
    _write(folder, SKETCH, PNG)
    _write(folder, f"{FOLDER}/notes.md", "Ideas\n")
    _write(folder, ".gitignore", "round-*.toml\n")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened

    drafted = take_draft(opened)

    assert isinstance(drafted, Drafted), drafted
    assert drafted.draft is not None
    tree = pygit2.Repository(str(folder))[drafted.draft].peel(pygit2.Commit).tree
    held = sorted(str(entry.name) for entry in (tree / FOLDER).peel(pygit2.Tree))
    sketches = sorted(str(entry.name) for entry in (tree / f"{FOLDER}/sketches").peel(pygit2.Tree))
    assert (held, sketches) == (
        ["exploration.toml", "notes.md", "round-01.toml", "sketches"],
        ["shaft-root.png"],
    )


def test_a_read_of_the_project_files_keeps_the_digest_of_each_sketch_and_never_its_bytes(
    tmp_path: Path,
) -> None:
    folder = explored(tmp_path)
    git(folder, "init", "-q", "-b", "main")

    read = project_files(pygit2.Repository(str(folder)), folder, ".")

    assert isinstance(read, ProjectFiles), read
    assert (SKETCH in read.files, read.sketches) == (False, {SKETCH: hashlib.sha256(PNG).hexdigest()})


def test_an_ignored_sketches_folder_is_entered_for_the_sketch_a_round_names_and_no_other_ignored_folder_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rule that ignores the whole ``sketches/`` folder of an exploration doesn't hide the sketch its round names,
    but the walk gives no such leave to another folder the same rule ignores."""
    folder = explored(tmp_path)
    _write(folder, f"{FOLDER}/scratch/note.md", "scratch\n")
    _write(folder, ".gitignore", "sketches/\nscratch/\n")
    git(folder, "init", "-q", "-b", "main")
    listed = _listed(monkeypatch)

    read = project_files(pygit2.Repository(str(folder)), folder, ".")

    assert isinstance(read, ProjectFiles), read
    assert read.sketches == {SKETCH: hashlib.sha256(PNG).hexdigest()}
    entered = {
        Path(each).relative_to(folder.resolve()).as_posix()
        for each in listed
        if folder.resolve() in Path(each).parents
    }
    assert f"{FOLDER}/sketches" in entered
    assert f"{FOLDER}/scratch" not in entered


# Entities


def test_an_exploration_and_its_rounds_are_entities_keyed_by_the_folder(tmp_path: Path) -> None:
    entities = derive_entities(_files(explored(tmp_path)))

    assert isinstance(entities, Entities), entities
    rounds = entities.of_kind("round")
    assert entities.of_kind("exploration") == {
        "EX-001": {
            "schema": "benchhand.exploration/1",
            "key": "EX-001",
            "id": "EX-001",
            "title": "Harness anchor",
            "question": "How the harness anchors to the mount",
        }
    }
    assert sorted(rounds) == ["EX-001/01", "EX-001/02"]
    assert rounds["EX-001/01"]["sketches"] == {"sketches/shaft-root.png": hashlib.sha256(PNG).hexdigest()}
    assert rounds["EX-001/02"]["sketches"] == {}
    assert [concept["id"] for concept in rounds["EX-001/01"]["concepts"]] == [
        "shaft-root",
        "collar",
        "swivel",
    ]


# The bump


def _baseline(capture: dict[str, bytes]) -> tuple[Baseline, dict[str, str]]:
    derived = derive_version(capture)
    assert isinstance(derived, DerivedVersion), derived
    facts = SaveFacts(
        project_id="01JH0000000000000000000000",
        project=".",
        version="0.2.0",
        line="main",
        message="Saved",
        author=ManifestAuthor.agent,
        created_at="2026-12-23T10:00:00Z",
        machines={},
        previous=PreviousVersion(LineEdge(version="0.1.0", version_commit="0" * 40), {}),
        bump=ManifestBump(suggested=ManifestBumpLevel.patch, chosen=ManifestBumpLevel.patch, reasons=[]),
    )
    return Baseline.of(version_manifest(derived, facts), derived.documents), {}


def _suggested(before: dict[str, bytes], after: dict[str, bytes]) -> tuple[str, list[dict[str, Any]]]:
    baseline, machines = _baseline(before)
    derived = derive_version(after)
    assert isinstance(derived, DerivedVersion), derived
    found = suggest(derived, machines, baseline)
    assert isinstance(found, Suggestion), found
    return found.suggested, [reason.model_dump(mode="json", exclude_none=True) for reason in found.reasons]


def _exploration_change(change: str) -> Callable[[dict[str, bytes]], None]:
    def apply(files: dict[str, bytes]) -> None:
        if change == "fate":
            files[ROUND_2] = files[ROUND_2].replace(b'status = "dropped"', b'status = "open"')
        elif change == "comment":
            files[ROUND_2] = b"# Only a note\n" + files[ROUND_2]
        elif change == "sketch":
            files[SKETCH] = PNG + b"\x01"
        else:
            files[f"{FOLDER}/round-03.toml"] = ROUND_2_TEXT.replace("round = 2", "round = 3").encode()

    return apply


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("fate", [{"code": "exploration.changed", "bump": "patch", "subject": "EX-001/02"}]),
        ("comment", [{"code": "exploration.changed", "bump": "patch", "subject": "EX-001/02"}]),
        (
            "sketch",
            [
                {"code": "exploration.changed", "bump": "patch", "subject": "EX-001/01"},
                {"code": "exploration.changed", "bump": "patch", "subject": SKETCH},
            ],
        ),
        ("round-added", [{"code": "exploration.changed", "bump": "patch", "subject": "EX-001/03"}]),
    ],
)
def test_a_change_under_explorations_is_a_patch(
    tmp_path: Path, change: str, expected: list[dict[str, Any]]
) -> None:
    before = _files(explored(tmp_path))
    after = dict(before)
    _exploration_change(change)(after)

    assert _suggested(before, after) == ("0.2.1", expected)


# The save checks: one passing fixture, and a failing one for each check


def test_the_passing_fixture_has_no_finding_in_any_save_check(tmp_path: Path) -> None:
    results = save_checks(explored(tmp_path))

    assert {check: result.status.value for check, result in results.items()} == {
        "schema": "pass",
        "references": "pass",
        "assembly_lint": "pass",
    }


Edit = Callable[[Path], None]


def _replace(relative: str, old: str, new: str) -> Edit:
    return lambda root: edit(root, relative, old, new)


def _rename(old: str, new: str) -> Edit:
    def apply(root: Path) -> None:
        (root / old).rename(root / new)

    return apply


def _renumbered(root: Path) -> None:
    """Round 2 as round 3, so no file holds round 2."""
    edit(root, ROUND_2, "round = 2", "round = 3")
    (root / ROUND_2).rename(root / FOLDER / "round-03.toml")


def _sketch(data: bytes | None) -> Edit:
    def apply(root: Path) -> None:
        (root / SKETCH).unlink()
        if data is not None:
            (root / SKETCH).write_bytes(data)

    return apply


def _linked_sketch(root: Path) -> None:
    (root / "assets" / "shaft-root.png").write_bytes(PNG)
    (root / SKETCH).unlink()
    os.symlink(root / "assets" / "shaft-root.png", root / SKETCH)


def _proposed_decision(root: Path) -> None:
    _write(
        root,
        DECISION,
        '+++\nid = "DR-001"\ntitle = "Anchor"\nstatus = "proposed"\ndate = "2026-12-21"\n+++\n',
    )


def _beside(name: str) -> Edit:
    """Round 2's text in one more file of the folder, ``name``, beside the valid rounds."""
    return lambda root: _write(root, f"{FOLDER}/{name}", ROUND_2_TEXT)


_CRITERION = '[[criteria]]\nid = "cost"\nlabel = "Cost"\nweight = 1\n'
_COST_TWICE = _CRITERION + '\n[[criteria]]\nid = "cost"\nlabel = "Price"\nweight = 2\n'

Finding = tuple[str, str, str]
OTHER: dict[str, list[Finding]] = {
    "round-number-differs": [("unknown", "references.input_invalid", ROUND_2)],
    "round-number-integral-float": [("unknown", "references.input_invalid", ROUND_2)],
    "round-file-misnamed": [("unknown", "references.input_invalid", f"{FOLDER}/round-2.toml")],
    "round-file-unnumbered": [("unknown", "references.input_invalid", f"{FOLDER}/round-.toml")],
    "round-number-skipped": [
        ("warn", "exploration.carry_missing", "EX-001/01"),
        ("fail", "exploration.merge_target", "EX-001/01"),
    ],
    "criterion-twice": [("unknown", "references.input_invalid", ROUND_1)],
    "concept-twice": [("unknown", "references.input_invalid", ROUND_2)],
}
"""What the other check finds beside a case's finding, by case: a misnamed round, one whose ``round`` isn't its
name's, or one that holds an id twice, leaves its exploration unjudged, and with round 2 missing, round 1's carry and merge have no next round."""

CASES: list[tuple[str, Edit, str, Finding]] = [
    (
        "round-number-differs",
        _replace(ROUND_2, "round = 2", "round = 3"),
        "schema",
        ("fail", "exploration.round_number", "EX-001/02"),
    ),
    (
        "round-number-integral-float",
        _replace(ROUND_2, "round = 2", "round = 3.0"),
        "schema",
        ("fail", "exploration.round_number", "EX-001/02"),
    ),
    (
        "round-number-skipped",
        _renumbered,
        "schema",
        ("fail", "exploration.round_number", "EX-001/03"),
    ),
    (
        "round-file-unnumbered",
        _beside("round-.toml"),
        "schema",
        ("fail", "exploration.round_number", "EX-001/round-"),
    ),
    (
        "criterion-twice",
        _replace(ROUND_1, _CRITERION, _COST_TWICE),
        "schema",
        ("fail", "exploration.duplicate_id", "EX-001/01"),
    ),
    (
        "concept-twice",
        _replace(ROUND_2, 'id = "shaft-root-b"', 'id = "shaft-root"'),
        "schema",
        ("fail", "exploration.duplicate_id", "EX-001/02"),
    ),
    (
        "round-file-misnamed",
        _rename(ROUND_2, f"{FOLDER}/round-2.toml"),
        "schema",
        ("fail", "exploration.round_number", "EX-001/round-2"),
    ),
    (
        "score-above-scale",
        _replace(ROUND_1, "{ stiffness = 4, cost = 2 }", "{ stiffness = 6, cost = 2 }"),
        "schema",
        ("fail", "exploration.score_range", "EX-001/01"),
    ),
    (
        "folder-name",
        _replace(EXPLORATION, 'id = "EX-001"', 'id = "EX-002"'),
        "schema",
        ("fail", "exploration.folder_name", "EX-002"),
    ),
    (
        "date-order",
        _replace(ROUND_2, 'date = "2026-12-21"', 'date = "2026-12-19"'),
        "references",
        ("fail", "exploration.date_order", "EX-001/02"),
    ),
    (
        "decision-missing",
        _replace(ROUND_2, 'decision = "DR-001"', 'decision = "DR-009"'),
        "references",
        ("fail", "exploration.decision_missing", "EX-001/02"),
    ),
    (
        "requirement-missing",
        _replace(ROUND_1, 'requirement = "REQ-001"', 'requirement = "REQ-099"'),
        "references",
        ("fail", "exploration.requirement_missing", "EX-001/01"),
    ),
    (
        "score-criterion",
        _replace(ROUND_1, "{ stiffness = 2, cost = 5 }", "{ stiffness = 2, cost = 5, weight = 3 }"),
        "references",
        ("fail", "exploration.score_criterion", "EX-001/01"),
    ),
    (
        "merge-target",
        _replace(ROUND_1, 'into = "shaft-root-b"', 'into = "nowhere"'),
        "references",
        ("fail", "exploration.merge_target", "EX-001/01"),
    ),
    (
        "carry-missing",
        _replace(ROUND_1, 'scores = { stiffness = 2, cost = 5 }\nstatus = "dropped"', 'status = "carried"'),
        "references",
        ("warn", "exploration.carry_missing", "EX-001/01"),
    ),
    (
        "from-missing",
        _replace(ROUND_2, 'from = ["shaft-root", "swivel"]', 'from = ["shaft-root", "ghost"]'),
        "references",
        ("fail", "exploration.from_missing", "EX-001/02"),
    ),
    (
        "round-open",
        _replace(ROUND_1, 'scores = { stiffness = 2, cost = 5 }\nstatus = "dropped"', 'status = "open"'),
        "references",
        ("warn", "exploration.round_open", "EX-001/01"),
    ),
    (
        "chosen-without-decision",
        _replace(ROUND_2, 'decision = "DR-001"\n', ""),
        "references",
        ("fail", "exploration.chosen_without_decision", "EX-001/02"),
    ),
    (
        "choice-unapproved",
        _proposed_decision,
        "references",
        ("warn", "exploration.choice_unapproved", "EX-001/02"),
    ),
    ("sketch-missing", _sketch(None), "references", ("fail", "exploration.sketch_missing", "EX-001/01")),
    ("sketch-outside", _linked_sketch, "references", ("fail", "exploration.sketch_outside", "EX-001/01")),
    (
        "sketch-type",
        _sketch(b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
        "references",
        ("fail", "exploration.sketch_type", "EX-001/01"),
    ),
    (
        "sketch-too-large",
        _sketch(PNG + bytes(2 * 1024 * 1024)),
        "references",
        ("fail", "exploration.sketch_too_large", "EX-001/01"),
    ),
]


@pytest.mark.parametrize(("case", "change", "check", "expected"), CASES, ids=[case[0] for case in CASES])
def test_each_exploration_check_finds_its_failing_fixture(
    tmp_path: Path, case: str, change: Edit, check: str, expected: Finding
) -> None:
    root = explored(tmp_path)
    change(root)

    results = save_checks(root)

    assert findings(results[check]) == [expected]
    other = "references" if check == "schema" else "schema"
    assert findings(results[other]) == OTHER.get(case, [])


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        (_replace(ROUND_2, "round = 2", "round = 3.0"), "/round"),
        (_replace(ROUND_1, _CRITERION, _COST_TWICE), "/criteria/2/id"),
        (_replace(ROUND_2, 'id = "shaft-root-b"', 'id = "shaft-root"'), "/concepts/1/id"),
    ],
    ids=["round-as-its-contract-reads-it", "criterion-twice", "concept-twice"],
)
def test_a_schema_finding_of_a_round_points_at_what_it_judges(
    tmp_path: Path, change: Edit, pointer: str
) -> None:
    root = explored(tmp_path)
    change(root)

    schema = (save_checks(root)["schema"].report or {})["findings"]

    assert [each["pointer"] for each in schema] == [pointer]


def test_a_sketch_the_capture_holds_as_a_link_is_outside_in_the_save_s_view(tmp_path: Path) -> None:
    files = _files(explored(tmp_path))

    with project_view(files, frozenset({SKETCH})) as root:
        assert isinstance(root, Path), root
        results = {each.check: each for each in run_save_checks(load_project(root, on_disk(root)))}

    assert findings(results["references"]) == [("fail", "exploration.sketch_outside", "EX-001/01")]


# Totals


def test_a_concept_with_every_score_has_its_weighted_total() -> None:
    total = concept_total({"stiffness": 4, "cost": 2}, [("stiffness", 3), ("cost", 1)], 5)

    assert (total.percent, total.scored, total.of) == (70.0, 2, 2)


def test_a_concept_with_a_missing_score_has_no_total() -> None:
    total = concept_total({"stiffness": 5}, [("stiffness", 3), ("cost", 1)], 5)

    assert (total.percent, total.scored, total.of) == (None, 1, 2)


def test_criteria_that_hold_an_id_twice_give_no_total() -> None:
    total = concept_total({"cost": 5}, [("cost", 3), ("cost", 2)], 5)

    assert (total.percent, total.scored, total.of) == (None, 1, 2)


# Named saves: what a version holds of an exploration, and what its checks read


def _bracket(tmp_path: Path) -> World:
    """The bracket project, committed and opened, with EX-001's two rounds beside it, uncommitted: round 1 names no
    requirement, as the bracket has none, and round 2 no decision."""
    bracket = world(tmp_path)
    _write(bracket.folder, EXPLORATION, EXPLORATION_TEXT)
    _write(bracket.folder, ROUND_1, ROUND_1_TEXT.replace('requirement = "REQ-001"\n', ""))
    _write(
        bracket.folder,
        ROUND_2,
        ROUND_2_TEXT.replace('decision = "DR-001"\n', "").replace("chosen", "dropped"),
    )
    _write(bracket.folder, SKETCH, PNG)
    return bracket


def _tree(bracket: World, commit: pygit2.Oid) -> pygit2.Tree:
    return pygit2.Repository(str(bracket.root))[commit].peel(pygit2.Commit).tree


def _held(tree: pygit2.Tree, path: str) -> bytes | None:
    try:
        return tree[path].peel(pygit2.Blob).data
    except KeyError:
        return None


def _check_findings(found: named_save.Saved, check: str) -> list[tuple[str, str, str | None]]:
    return findings(next(each for each in found.checks if each.check == check))


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("held", [False, True])
def test_a_folder_at_a_sketch_a_round_names_is_refused_never_saved_as_absent(
    tmp_path: Path, held: bool, ignored: bool
) -> None:
    bracket = _bracket(tmp_path)
    if ignored:
        ignore = bracket.folder / ".gitignore"
        ignore.write_text((ignore.read_text() if ignore.exists() else "") + "*.png\n")
    if held:
        saved(bracket.save())
    tags_before = bracket.git("tag", "--list")
    sketch = bracket.folder / SKETCH
    sketch.unlink()
    sketch.mkdir()

    outcome = stopped(bracket.save())

    assert (outcome.finding.code, outcome.finding.path) == ("record.path_refused", SKETCH)
    assert bracket.git("tag", "--list") == tags_before


def test_an_ignored_sketch_a_round_names_is_drafted_and_saved_and_an_unrelated_one_is_not(
    tmp_path: Path,
) -> None:
    bracket = _bracket(tmp_path)
    _write(bracket.folder, "assets/unrelated.png", PNG + b"\x02")
    ignore = bracket.folder / ".gitignore"
    ignore.write_text((ignore.read_text() if ignore.exists() else "") + "*.png\n")

    drafted = take_draft(bracket.open())
    version = saved(bracket.save())

    assert isinstance(drafted, Drafted), drafted
    assert drafted.draft is not None
    for tree in (_tree(bracket, drafted.draft), _tree(bracket, version.version_commit)):
        assert (_held(tree, SKETCH), _held(tree, "assets/unrelated.png")) == (PNG, None)
    assert [each for each in _check_findings(version, "references") if "sketch" in each[1]] == []


def _listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every folder ``os.scandir`` or ``os.listdir`` lists from now on, resolved."""
    seen: list[str] = []

    def spied(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(target: Any = ".", *args: Any, **kwargs: Any) -> Any:
            where = f"/proc/self/fd/{target}" if isinstance(target, int) else os.fspath(target)
            seen.append(os.path.realpath(where))
            return real(target, *args, **kwargs)

        return call

    monkeypatch.setattr(os, "scandir", spied(os.scandir))
    monkeypatch.setattr(os, "listdir", spied(os.listdir))
    return seen


def _link_folder(project: Path, outside: Path) -> str:
    (project / "explorations").mkdir()
    os.symlink(outside / FOLDER, project / FOLDER)
    return FOLDER


def _link_root(project: Path, outside: Path) -> str:
    os.symlink(outside / "explorations", project / "explorations")
    return "explorations"


def _link_ignored_folder(project: Path, outside: Path) -> str:
    ignore = project / ".gitignore"
    ignore.write_text((ignore.read_text() if ignore.exists() else "") + f"{FOLDER}\n")
    return _link_folder(project, outside)


@pytest.mark.parametrize(
    "link", [_link_folder, _link_root, _link_ignored_folder], ids=["folder", "root", "ignored-folder"]
)
def test_a_linked_exploration_folder_fails_the_first_save_s_checks_and_is_never_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link: Callable[[Path, Path], str]
) -> None:
    """Review r2 (P0 4): a link at ``explorations`` itself, or one a rule ignores, is judged as a linked folder is,
    never left out so the checks pass over what it holds."""
    outside = explored(tmp_path / "outside")
    bracket = world(tmp_path)
    path = link(bracket.folder, outside)
    listed = _listed(monkeypatch)

    with saving_failed_checks():  # as an older benchhand saved it, over its failed checks
        version = saved(bracket.save())

    assert _check_findings(version, "schema") == [("fail", "exploration.folder_linked", path)]
    assert _check_findings(version, "references") == [("unknown", "references.input_invalid", path)]
    assert not {str((outside / FOLDER).resolve()), str((outside / "explorations").resolve())} & set(listed)


def test_a_round_file_with_no_number_is_saved_and_judged_as_the_live_check_judges_it(tmp_path: Path) -> None:
    """Review r2 (P0 5): ``round-.toml`` beside the valid rounds keeps a key that names a document, so the save
    retains it and its ``schema`` finding is the live check's, never a refused save."""
    bracket = _bracket(tmp_path)
    unnumbered = f"{FOLDER}/round-.toml"
    _write(bracket.folder, unnumbered, ROUND_2_TEXT)

    with saving_failed_checks():  # as an older benchhand saved it, over its failed checks
        version = saved(bracket.save())

    assert _held(_tree(bracket, version.version_commit), unnumbered) == ROUND_2_TEXT.encode()
    assert ("fail", "exploration.round_number", "EX-001/round-") in _check_findings(version, "schema")
    assert findings(save_checks(bracket.folder)["schema"]) == _check_findings(version, "schema")


def test_a_round_whose_number_differs_from_its_name_is_never_credited_by_references(tmp_path: Path) -> None:
    """Review r2 (P0 5): round 02 that says ``round = 3.0`` fails schema at ``/round``, and round 01's carry and
    merge, whose targets only that file holds, are never judged against it as round 02."""
    bracket = _bracket(tmp_path)
    edit(bracket.folder, ROUND_2, "round = 2", "round = 3.0")

    with saving_failed_checks():  # as an older benchhand saved it, over its failed checks
        version = saved(bracket.save())

    schema = next(each for each in version.checks if each.check == "schema")
    references = next(each for each in version.checks if each.check == "references")
    assert [each["pointer"] for each in (schema.report or {})["findings"]] == ["/round"]
    assert schema.status.value == "fail"
    assert references.status.value != "pass"
    assert ("unknown", "references.input_invalid", ROUND_2) in findings(references)


_BUDGET = 512 * 1024
"""The test's budget of bytes held at once: the project files and a few sketches, never all of them."""


def _many_rounds(root: Path, rounds: int, sketches: int) -> None:
    """EX-001 with ``rounds`` rounds of ``sketches`` dropped concepts each, every one with its own 8 KiB sketch."""
    _write(root, EXPLORATION, EXPLORATION_TEXT)
    for number in range(1, rounds + 1):
        text = f'round = {number}\ntitle = "Round {number}"\ndate = "2026-12-{number:02d}"\n'
        for index in range(sketches):
            name = f"r{number:02d}-c{index:02d}"
            text += (
                f'\n[[concepts]]\nid = "{name}"\nlabel = "{name}"\nsketch = "sketches/{name}.png"\n'
                'status = "dropped"\nreason = "Too many"\n'
            )
            _write(root, f"{FOLDER}/sketches/{name}.png", PNG + name.encode() + bytes(8 * 1024))
        _write(root, f"{FOLDER}/round-{number:02d}.toml", text)


def test_many_sketches_are_saved_and_compared_without_holding_them_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s, in the PR tier: it guards that a save and a working diff hold one sketch at a time, never every one
    of an exploration, a loss of memory bound that a PR must catch before merge (133 sketches, as review r1 asks)."""
    bracket = world(tmp_path)
    _many_rounds(bracket.folder, 11, 12)
    _write(bracket.folder, f"{FOLDER}/sketches/large.png", PNG + bytes(2 * 1024 * 1024))
    round_11 = f"{FOLDER}/round-11.toml"
    edit(bracket.folder, round_11, 'sketch = "sketches/r11-c00.png"', 'sketch = "sketches/large.png"')
    monkeypatch.setattr(capture, "PROJECT_FILES_CAP", _BUDGET)
    viewed: list[int] = []
    real_view = named_save.project_view

    def view(files: Any, links: frozenset[str] = frozenset()) -> Any:
        viewed.append(sum(len(data) for data in files.values()))
        return real_view(files, links)

    monkeypatch.setattr(named_save, "project_view", view)

    with saving_failed_checks():  # as an older benchhand saved it, over its failed checks
        version = saved(bracket.save())
    working = read_working(bracket.site(), read_library(bracket.library))
    diffed = diff_versions(
        pygit2.Repository(str(bracket.root)),
        bracket.open().project_id,
        ".",
        (version.version, WORKING),
        working,
    )

    assert _check_findings(version, "references") == [("fail", "exploration.sketch_too_large", "EX-001/11")]
    assert viewed and max(viewed) < _BUDGET
    assert isinstance(diffed, VersionsDiff), diffed

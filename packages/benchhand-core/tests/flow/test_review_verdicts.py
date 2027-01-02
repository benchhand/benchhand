# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A reviewer's verdict names the version it reviewed and that version's commit, and the critique's review
conditions read it only on the newest version's commit (bead bhn-khv8h), through the shipped registry, wiring and
chain of ``benchhand mcp`` on a copy of ``lamp-fdm``.

``record.write_decision`` records ``review``, the version, its commit and the reviewer, in the decision's front
matter, and only for a version this project saved whose tag names that commit; the flow reads each verdict with it,
and a condition compares it with ``version.name`` and ``version.commit``. After a newer save a verdict on the older
version is stale, and so is a verdict on another commit saved under the newest version's name: neither meets a review
condition, so no review of other bytes credits the newest version."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from project.decision_support import Inputs, Project, codes, server

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

GUIDE = "flow.guide"
ADVANCE = "flow.advance"
UNSAVED = "decision.review_unsaved"
MECHANICAL = (
    "no mechanical review verdict names the newest version and its commit; a verdict on another is stale"
)
MANUFACTURING = (
    "no manufacturing review verdict names the newest version and its commit; a verdict on another is stale"
)
DECISION = "https://benchhand.dev/contracts/project/decision.schema.json"
COMMIT = "2" * 40


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


def _critique(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    """A copy of lamp-fdm at the critique stage, opened through ``project.open``."""
    inputs, chain = run
    folder = lamp(repository(tmp_path / "repo") / "lamp")
    with (folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "critique"\n')
    inputs.session.current = type(inputs.session.current)()
    project = Project(chain, inputs.session, folder)
    opened = project.call("project.open", {"folder": str(folder), "init": True, "adopt_repository": True})
    assert opened["status"] == "ok", opened
    return project


def _save(project: Project, message: str) -> tuple[str, str]:
    """The version a save made and its commit."""
    saved = project.call("version.save", {"message": message, "op_id": new_ulid()})
    assert saved["status"] == "ok", saved
    return str(saved["payload"]["version"]), str(saved["payload"]["version_commit"])


def _write(project: Project, reviewer: str, saved: tuple[str, str]) -> dict[str, Any]:
    version, commit = saved
    return project.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "title": f"The {reviewer} review of {version}",
            "body": "VERDICT: PASS. The whole design, as the reviewer returned it.",
            "review": {"version": version, "version_commit": commit, "reviewer": reviewer},
        },
    )


def _verdict(project: Project, reviewer: str, saved: tuple[str, str]) -> dict[str, Any]:
    written = _write(project, reviewer, saved)
    assert written["status"] == "ok", written
    return written


def _reviews(project: Project) -> list[tuple[str, str]]:
    guided = project.call(GUIDE, {})
    assert guided["status"] == "ok", guided
    return [(each["message"], each["result"]) for each in guided["payload"]["conditions"]]


def _advance_warnings(project: Project) -> list[str]:
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "reconcile"})
    assert advanced["status"] == "ok", advanced
    return [
        finding["message"]
        for finding in advanced.get("findings", [])
        if finding["code"] == "flow.condition_unmet" and finding["severity"] == "warning"
    ]


def _decisions(project: Project) -> list[Path]:
    return sorted((project.folder / "decisions").glob("*.md"))


def test_a_verdict_of_each_reviewer_on_the_newest_version_meets_the_critique_s_review_conditions(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    saved = _save(project, "first")
    written = _verdict(project, "mechanical", saved)
    _verdict(project, "manufacturing", saved)

    assert project.front(written["payload"]["path"])["review"] == {
        "version": saved[0],
        "version_commit": saved[1],
        "reviewer": "mechanical",
    }
    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "pass")]


def test_after_a_newer_save_the_verdicts_on_the_older_version_are_stale_and_meet_no_review_condition(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """PR-justified: project/decision's review and the critique's review conditions; a stale verdict that credits
    a newer version is false credit an agent meets on its first iteration, and nightly is too late for it."""
    project = _critique(run, tmp_path)
    older = _save(project, "first")
    _verdict(project, "mechanical", older)
    _verdict(project, "manufacturing", older)
    with (project.folder / "requirements.toml").open("a", encoding="utf-8") as requirements:
        requirements.write("\n# iterated after the review\n")
    newer = _save(project, "iterated")
    assert newer[0] != older[0]

    assert _reviews(project) == [(MECHANICAL, "fail"), (MANUFACTURING, "fail")]
    _verdict(project, "mechanical", newer)
    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "fail")]


def test_one_reviewer_s_verdict_never_stands_in_for_the_other_s(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    _verdict(project, "mechanical", _save(project, "first"))

    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "fail")]


def test_before_any_save_a_review_condition_is_unknown_never_met(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)

    guided = project.call(GUIDE, {})

    assert [(each["result"], "reason" in each) for each in guided["payload"]["conditions"]] == [
        ("unknown", True),
        ("unknown", True),
    ]


def test_verdicts_on_another_commit_tagged_with_the_newest_version_s_name_meet_no_review_condition(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """The reviewer's regression of PR #1920 (P1): A is saved and reviewed, then its tag is replaced by a valid tag
    of the same project and version on a distinct commit B, as two clones' colliding tags are reconciled, and the
    verdict files stay. Both conditions fail, and ``flow.advance`` warns of both. PR-justified: the
    same contract's commit binding, whose break is false credit."""
    project = _critique(run, tmp_path)
    saved = _save(project, "first")
    _verdict(project, "mechanical", saved)
    _verdict(project, "manufacturing", saved)
    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "pass")]

    other = _retagged(tmp_path / "repo", saved)

    assert other != saved[1]
    assert _reviews(project) == [(MECHANICAL, "fail"), (MANUFACTURING, "fail")]
    assert _advance_warnings(project) == [MECHANICAL, MANUFACTURING]


def test_verdicts_of_a_version_not_saved_yet_are_refused_and_a_later_save_of_that_name_credits_none(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """The reviewer's second regression of PR #1920 (P1): verdicts written for the next version before its save are
    refused, writing nothing; verdict files an editor writes for it, naming the one commit known then, and a save
    of only those decision changes under that name, meet no review condition. PR-justified: the
    same contract's commit binding, whose break is false credit."""
    project = _critique(run, tmp_path)
    first = _save(project, "first")
    before = _decisions(project)
    ahead = ("0.2.0", first[1])

    refused = [_write(project, reviewer, ahead) for reviewer in ("mechanical", "manufacturing")]

    assert [(each["status"], codes(each)) for each in refused] == [("refused", [UNSAVED])] * 2, refused
    assert [each["findings"][0]["pointer"] for each in refused] == ["/review"] * 2
    assert _decisions(project) == before
    for number, reviewer in ((90, "mechanical"), (91, "manufacturing")):
        _hand_written(project, number, reviewer, ahead)
    assert (
        project.call("version.save", {"message": "verdicts", "version": "0.2.0", "op_id": new_ulid()})[
            "status"
        ]
        == "ok"
    )
    assert _reviews(project) == [(MECHANICAL, "fail"), (MANUFACTURING, "fail")]


def test_a_verdict_naming_another_commit_than_its_version_s_tag_is_refused(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    version, _commit = _save(project, "first")
    before = _decisions(project)

    refused = _write(project, "mechanical", (version, COMMIT))

    assert (refused["status"], codes(refused)) == ("refused", [UNSAVED]), refused
    assert _decisions(project) == before


def test_an_update_that_names_no_review_keeps_the_verdict_s_review(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    saved = _save(project, "first")
    payload = _verdict(project, "mechanical", saved)["payload"]

    updated = project.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "decision_id": payload["decision"],
            "sha256": payload["sha256"],
            "title": "The mechanical review, retitled",
        },
    )

    assert updated["status"] == "ok", updated
    assert project.front(updated["payload"]["path"])["review"] == {
        "version": saved[0],
        "version_commit": saved[1],
        "reviewer": "mechanical",
    }


def test_a_review_of_another_shape_is_refused_at_its_field_and_writes_no_decision(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """One end-to-end refusal of a review's shape; the other shapes are the schema cases below."""
    project = _critique(run, tmp_path)
    before = _decisions(project)

    refused = project.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "title": "A review",
            "review": {"version": "0.1.0", "version_commit": COMMIT, "reviewer": "thermal"},
        },
    )

    assert [(each["code"], each["argument"]["pointer"]) for each in refused["findings"]] == [
        ("chain.validation.argument_invalid", "/review/reviewer")
    ], refused
    assert _decisions(project) == before


_FRONT = {"id": "DR-006", "title": "A review", "status": "proposed", "date": "2027-01-02"}
_REVIEW = {"version": "0.4.0", "version_commit": COMMIT, "reviewer": "mechanical"}


@pytest.mark.parametrize(
    ("review", "pointer"),
    [
        ({**_REVIEW, "version": "0.4.0-b.1"}, "/review/version"),
        ({**_REVIEW, "version": "v0.4.0"}, "/review/version"),
        ({**_REVIEW, "reviewer": "thermal"}, "/review/reviewer"),
        ({**_REVIEW, "version_commit": "2" * 39}, "/review/version_commit"),
        ({**_REVIEW, "version_commit": "A" * 40}, "/review/version_commit"),
        ({key: value for key, value in _REVIEW.items() if key != "reviewer"}, "/review"),
        ({key: value for key, value in _REVIEW.items() if key != "version_commit"}, "/review"),
        ({**_REVIEW, "extra": "x"}, "/review"),
        (None, "/review"),
    ],
    ids=[
        "pre-release",
        "tag-name",
        "unknown-reviewer",
        "short-commit",
        "upper-commit",
        "no-reviewer",
        "no-commit",
        "extra-key",
        "null",
    ],
)
def test_the_decision_contract_refuses_a_review_of_another_shape(review: object, pointer: str) -> None:
    found = {violation.pointer for violation in violations(DECISION, {**_FRONT, "review": review})}

    assert violations(DECISION, {**_FRONT, "review": _REVIEW}) == []
    assert pointer in found, found


def _retagged(root: Path, saved: tuple[str, str]) -> str:
    """The tag of ``saved`` made again, with its name and message, on a distinct commit of the same tree, as a tag
    of another clone's save of the same project and version would be: the new commit."""
    repo = pygit2.Repository(str(root))
    name = next(
        ref.removeprefix("refs/tags/")
        for ref in repo.references
        if ref.startswith("refs/tags/") and str(repo.references[ref].peel(pygit2.Commit).id) == saved[1]
    )
    tag = repo.references[f"refs/tags/{name}"].peel(pygit2.Tag)
    commit = repo[saved[1]].peel(pygit2.Commit)
    signature = pygit2.Signature("another clone", "clone@example.com")
    other = repo.create_commit(
        None, signature, signature, "another clone's save", commit.tree_id, commit.parent_ids
    )
    repo.references.delete(f"refs/tags/{name}")
    repo.create_tag(name, other, pygit2.enums.ObjectType.COMMIT, signature, tag.message)
    return str(other)


def _hand_written(project: Project, number: int, reviewer: str, saved: tuple[str, str]) -> None:
    """A verdict an editor writes straight into decisions/, as no tool would take it."""
    version, commit = saved
    front = (
        f'id = "DR-{number:03d}"\ntitle = "The {reviewer} review of {version}"\nstatus = "proposed"\n'
        f'date = "2027-01-02"\n\n[review]\nversion = "{version}"\nversion_commit = "{commit}"\n'
        f'reviewer = "{reviewer}"\n'
    )
    path = project.folder / "decisions" / f"DR-{number:03d}-{reviewer}-review.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"+++\n{front}+++\n\nVERDICT: PASS.\n", encoding="utf-8")

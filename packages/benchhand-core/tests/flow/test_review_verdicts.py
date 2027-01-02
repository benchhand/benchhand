# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A reviewer's verdict names the version it reviewed, and the critique's review conditions read it only on the
newest version (bead bhn-khv8h), through the shipped registry, wiring and chain of ``benchhand mcp`` on a copy of
``lamp-fdm``.

``record.write_decision`` records ``review``, the version and the reviewer, in the decision's front matter; the flow
reads each verdict with it, and a condition compares it with ``version.name``. After a newer save a verdict on the
older version is stale: it meets no review condition, so no review of an older version credits the new one."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from project.decision_support import Inputs, Project, codes, server

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

GUIDE = "flow.guide"
MECHANICAL = "no mechanical review verdict names the newest version; a verdict on an older version is stale"
MANUFACTURING = (
    "no manufacturing review verdict names the newest version; a verdict on an older version is stale"
)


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


def _save(project: Project, message: str) -> str:
    saved = project.call("version.save", {"message": message, "op_id": new_ulid()})
    assert saved["status"] == "ok", saved
    return str(saved["payload"]["version"])


def _verdict(project: Project, reviewer: str, version: str) -> dict[str, Any]:
    written = project.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "title": f"The {reviewer} review of {version}",
            "body": "VERDICT: PASS. The whole design, as the reviewer returned it.",
            "review": {"version": version, "reviewer": reviewer},
        },
    )
    assert written["status"] == "ok", written
    return written


def _reviews(project: Project) -> list[tuple[str, str]]:
    guided = project.call(GUIDE, {})
    assert guided["status"] == "ok", guided
    return [(each["message"], each["result"]) for each in guided["payload"]["conditions"]]


def test_a_verdict_of_each_reviewer_on_the_newest_version_meets_the_critique_s_review_conditions(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    version = _save(project, "first")
    written = _verdict(project, "mechanical", version)
    _verdict(project, "manufacturing", version)

    assert project.front(written["payload"]["path"])["review"] == {
        "version": version,
        "reviewer": "mechanical",
    }
    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "pass")]


def test_after_a_newer_save_the_verdicts_on_the_older_version_are_stale_and_meet_no_review_condition(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    older = _save(project, "first")
    _verdict(project, "mechanical", older)
    _verdict(project, "manufacturing", older)
    with (project.folder / "requirements.toml").open("a", encoding="utf-8") as requirements:
        requirements.write("\n# iterated after the review\n")
    newer = _save(project, "iterated")
    assert newer != older

    assert _reviews(project) == [(MECHANICAL, "fail"), (MANUFACTURING, "fail")]
    _verdict(project, "mechanical", newer)
    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "fail")]


def test_one_reviewer_s_verdict_never_stands_in_for_the_other_s(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    version = _save(project, "first")
    _verdict(project, "mechanical", version)

    assert _reviews(project) == [(MECHANICAL, "pass"), (MANUFACTURING, "fail")]


def test_before_any_save_a_review_condition_is_unknown_never_met(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    _verdict(project, "mechanical", "0.1.0")

    guided = project.call(GUIDE, {})

    assert [(each["result"], "reason" in each) for each in guided["payload"]["conditions"]] == [
        ("unknown", True),
        ("unknown", True),
    ]


def test_an_update_that_names_no_review_keeps_the_verdict_s_review(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _critique(run, tmp_path)
    version = _save(project, "first")
    written = _verdict(project, "mechanical", version)
    payload = written["payload"]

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
        "version": version,
        "reviewer": "mechanical",
    }


@pytest.mark.parametrize(
    "review",
    [
        {"version": "0.1.0-b.1", "reviewer": "mechanical"},
        {"version": "0.1.0", "reviewer": "thermal"},
        {"version": "0.1.0"},
    ],
)
def test_a_review_of_another_shape_is_refused_and_writes_no_decision(
    run: tuple[Inputs, Any], tmp_path: Path, review: dict[str, str]
) -> None:
    project = _critique(run, tmp_path)
    before = sorted((project.folder / "decisions").glob("*.md"))

    refused = project.call(
        "record.write_decision", {"op_id": new_ulid(), "title": "A review", "review": review}
    )

    assert refused["status"] != "ok" and codes(refused), refused
    assert sorted((project.folder / "decisions").glob("*.md")) == before

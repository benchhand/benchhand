# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand prime`` through the chain (bead bhn-ve3j8): the agent map with the project's stage, one topic, the
list of topics and an unknown topic, each read from ``--json``, which is the one envelope of ``flow.guide`` the
command calls, so the CLI and an MCP client read one source. The text of the map and the stage's guide, a stage of
the project's own flow, and a stage guide that fails to load are read from the text."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand_core.flow.loader import shipped_source
from benchhand_core.guide import service
from benchhand_core.guide.topics import CROSS_TOPICS
from benchhand_core.project.open import Opened, open_project

USAGE = 2


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, capsys.readouterr().out


def _json(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any]]:
    code, out = _run([*args, "--json"], capsys)
    return code, json.loads(out)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    assert isinstance(open_project(folder, init=True), Opened)
    return folder


def _stages() -> list[str]:
    return [each["id"] for each in tomllib.loads(shipped_source().decode("utf-8"))["stages"]]


def test_prime_gives_the_map_the_topics_and_the_stage_the_project_is_at(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, answer = _json(["prime", "--project", str(project)], capsys)
    assert (code, answer["status"]) == (0, "ok")
    payload = answer["payload"]
    assert payload["overview"].startswith("# benchhand map")
    assert payload["stage"] == _stages()[0]
    stages = _stages()
    assert [each["topic"] for each in payload["topics"]] == stages + [
        each.topic for each in CROSS_TOPICS if each.topic not in stages
    ]


def test_prime_list_is_the_overview_s_topics(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, primed = _json(["prime", "--project", str(project)], capsys)
    code, listed = _json(["prime", "--list", "--project", str(project)], capsys)
    assert code == 0 and listed["payload"]["topics"] == primed["payload"]["topics"]


def test_prime_with_a_topic_gives_that_topic(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, answer = _json(["prime", "requirements", "--project", str(project)], capsys)
    assert (code, answer["status"]) == (0, "ok")
    assert answer["payload"]["topic"] == "requirements"
    assert answer["payload"]["text"].startswith("# Requirements")


def test_prime_parts_shows_a_model_that_imports_by_name_and_says_why_not_a_star(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bead bhn-xsy5u: an agent's editor can't resolve the kernel, which lives in benchhand's environment, so a
    star-imported model has every name flagged as undefined. The part designer's guide says to import by name, and its
    example does."""
    code, answer = _json(["prime", "parts", "--project", str(project)], capsys)
    assert (code, answer["status"]) == (0, "ok")
    text = answer["payload"]["text"]
    assert "never with `*`" in text
    assert "from build123d import Box, Part, Pos" in text
    assert "import *" not in text


def test_prime_s_map_names_a_build_s_own_job_folder_and_not_a_listing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bead bhn-y7jka: an agent took ``ls -d .benchhand/tmp/job-*/ | head -1``, the oldest job, for its rebuild and
    read stale drawings. The map names the folder by the job id ``model.build`` returned."""
    code, answer = _json(["prime", "--project", str(project)], capsys)
    assert (code, answer["status"]) == (0, "ok")
    overview = answer["payload"]["overview"]
    assert "`.benchhand/tmp/job-<job_id>/`" in overview
    assert "Never pick the folder from a listing" in overview


@pytest.mark.parametrize(
    ("topic", "says"),
    [
        ("design_freeze", 'never as a bound such as "at least"'),
        ("design_freeze", "Name each change made since the last review as unreviewed"),
        ("release", "A release marks nothing as not tested"),
    ],
)
def test_prime_s_freeze_and_release_guides_keep_owner_facing_claims_to_what_the_files_hold(
    project: Path, capsys: pytest.CaptureFixture[str], topic: str, says: str
) -> None:
    """Bead bhn-5o1ig: the owner's records stated a grip "at least 1.6 N m" that a review gave only under assumptions,
    called unreviewed document fixes reviewed, and promised a release zip "marked as not tested"."""
    code, answer = _json(["prime", topic, "--project", str(project)], capsys)
    assert (code, answer["status"]) == (0, "ok")
    assert says in answer["payload"]["text"]


def test_prime_outside_a_project_gives_the_map_and_no_stage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    monkeypatch.chdir(folder)
    code, answer = _json(["prime"], capsys)
    assert (code, answer["status"]) == (0, "ok")
    assert "stage" not in answer["payload"]


def test_prime_with_an_unknown_topic_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, answer = _json(["prime", "no-such-topic", "--project", str(project)], capsys)
    assert (code, answer["status"]) == (1, "refused")
    assert [each["code"] for each in answer["findings"]] == ["guide.topic_unknown"]


def test_prime_with_a_topic_and_list_is_a_usage_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(["prime", "fits", "--list", "--project", str(project)], capsys)
    assert (code, out) == (USAGE, "")


def test_prime_prints_the_map_then_the_stage_s_guide(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The text holds both calls' results: the map, the stage line and the stage's topic, whole."""
    stage = _stages()[0]
    _, guide = _json(["prime", stage, "--project", str(project)], capsys)
    code, out = _run(["prime", "--project", str(project)], capsys)
    assert code == 0
    assert out.startswith("# benchhand map")
    assert f"The project is at the `{stage}` stage." in out
    assert out.rstrip().endswith(guide["payload"]["text"].rstrip())


def test_prime_at_a_stage_of_the_project_s_own_flow_names_it_and_the_guide_that_stands_in(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stage the shipped flow doesn't hold is ``flow_stage``, never reported as the shipped stage whose guide is
    printed."""
    (project / "flow.toml").write_text(
        '[[stages]]\nid = "prototype"\ntitle = "Prototype"\nphase = "make"\nguides = {}\noutputs = []\n',
        encoding="utf-8",
    )
    with (project / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "prototype"\n')
    _, answer = _json(["prime", "--project", str(project)], capsys)
    payload = answer["payload"]
    assert (payload["flow_stage"], payload["stage"]) == ("prototype", _stages()[0])
    code, out = _run(["prime", "--project", str(project)], capsys)
    assert code == 0
    assert (
        f"The project is at `prototype`, a stage of its own flow. The `{_stages()[0]}` guide stands in" in out
    )


def test_prime_whose_stage_guide_fails_exits_with_that_call_s_code(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A map with no stage guide after it is never a silent success: the second call's refusal prints, and its
    exit code is the command's."""
    monkeypatch.setattr(service, "topic_text", lambda _reader, _topic: None)
    code, out = _run(["prime", "--project", str(project)], capsys)
    assert code == 1
    assert out.startswith("# benchhand map")
    assert "guide.topic_unknown" in out

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand prime`` through the chain (bead bhn-ve3j8): the agent map with the project's stage, one topic, the
list of topics and an unknown topic, each read from ``--json``, which is the one envelope of ``flow.guide`` the
command calls, so the CLI and an MCP client read one source."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand_core.flow.loader import shipped_source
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

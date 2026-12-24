# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The advisory flow engine through the shipped registry, wiring and chain of ``benchhand mcp``, on a copy of
``lamp-fdm`` (design-v8.7 §5 Flow graph and §14 M3.8; bead bhn-ni4ib.38).

Every condition only warns: ``flow.guide`` returns each condition of each transition out of the stage with a
``flow.condition_unmet`` warning for each one that fails or is unknown, ``flow.advance`` moves the stage whatever
they say, and no reply refuses anything for a condition. A condition that reads ``build`` is ``unknown`` with its
reason, never met, until M3.8 wires M3.7's results in. ``flow.loop_back`` goes back to an earlier stage and writes a
``proposed`` decision with the stage change."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from project.decision_support import Inputs, Project, codes, server, unchanged

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

GUIDE = "flow.guide"
ADVANCE = "flow.advance"
LOOP_BACK = "flow.loop_back"
REQUIREMENT = {
    "to": "concept",
    "pointer": "/transitions/2/when/0",
    "cel": "record.requirements.size() > 0",
    "message": "no requirement is written yet",
    "next": "record.edit(requirements.toml)",
}
INTERFACE = {
    "to": "concept",
    "pointer": "/transitions/2/when/1",
    "cel": "record.interfaces.size() > 0",
    "message": "no interface is written yet",
    "next": "record.edit(interfaces.toml)",
}
EMPTIED = "requirements.toml doesn't load (record.empty), so what it holds isn't known"
BUILD_UNKNOWN = "it reads build, and no build result of the newest version is read yet"
VERSION_UNKNOWN = "it reads version, and the project has no named version whose save checks can be read"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


def _opened(run: tuple[Inputs, Any], tmp_path: Path, stage: str | None = None) -> Project:
    """A copy of lamp-fdm in a repository, at ``stage``, opened through ``project.open``."""
    inputs, chain = run
    folder = lamp(repository(tmp_path / "repo") / "lamp")
    if stage is not None:
        _set_stage(folder, stage)
    inputs.session.current = type(inputs.session.current)()
    project = Project(chain, inputs.session, folder)
    arguments = {"folder": str(folder), "init": True, "adopt_repository": True}
    opened = project.call("project.open", arguments)
    assert opened["status"] == "ok", opened
    return project


def _set_stage(folder: Path, stage: str) -> None:
    with (folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[flow]\nstage = "{stage}"\n')


def _stage(folder: Path) -> str | None:
    settings = tomllib.loads((folder / "benchhand.toml").read_text(encoding="utf-8"))
    return settings.get("flow", {}).get("stage")


def _unmet(result: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [
        (finding["severity"], finding["message"], finding["action"])
        for finding in result.get("findings", [])
        if finding["code"] == "flow.condition_unmet"
    ]


@pytest.fixture
def emptied(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    """lamp-fdm at ``specify`` with requirements.toml emptied."""
    project = _opened(run, tmp_path, "specify")
    (project.folder / "requirements.toml").write_bytes(b"")
    return project


# --- flow.guide -------------------------------------------------------------------------------------------------


def test_the_guide_at_specify_with_requirements_emptied_warns_with_the_condition_s_message_and_next(
    emptied: Project,
) -> None:
    guided = emptied.call(GUIDE, {})

    assert guided["status"] == "ok", guided
    assert guided["payload"]["stage"] == "specify"
    assert guided["payload"]["conditions"] == [
        {**REQUIREMENT, "result": "unknown", "reason": EMPTIED},
        {**INTERFACE, "result": "unknown", "reason": EMPTIED},
    ]
    assert _unmet(guided) == [
        ("warning", "no requirement is written yet", "record.edit(requirements.toml)"),
        ("warning", "no interface is written yet", "record.edit(interfaces.toml)"),
    ]
    assert [action["tool"] for action in guided["next_actions"]] == ["env.doctor", "record.edit"]


def test_a_requirements_file_with_no_requirement_fails_its_condition_and_the_interfaces_pass(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "specify")
    (project.folder / "requirements.toml").write_text("# none yet\n", encoding="utf-8")

    guided = project.call(GUIDE, {})

    assert [(each["to"], each["result"]) for each in guided["payload"]["conditions"]] == [
        ("concept", "fail"),
        ("concept", "pass"),
    ]
    assert _unmet(guided) == [("warning", "no requirement is written yet", "record.edit(requirements.toml)")]


def test_a_condition_that_reads_build_is_unknown_with_its_reason_never_met(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    guided = _opened(run, tmp_path, "layout").call(GUIDE, {})

    assert [
        (each["cel"][:13], each["result"], each.get("reason")) for each in guided["payload"]["conditions"]
    ] == [
        ("version.save_", "unknown", VERSION_UNKNOWN),
        ("build.checks.", "unknown", BUILD_UNKNOWN),
    ]
    assert guided["status"] == "ok"
    assert len(_unmet(guided)) == 2


def _whole(project: Project, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """``tool``'s result on the CLI surface, which no MCP result bound cuts: the parts guide is longer than it."""
    context = CallContext(
        project_root=project.folder,
        session_id="s",
        call_id="c",
        benchhand_version="0.0.0",
        surface=Surface.cli,
    )
    result = project.chain.call(tool, json.dumps(arguments).encode(), context)
    return result.model_dump(mode="json", exclude_none=True)


def test_at_parts_the_guide_reports_f2_from_the_fidelity_list(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    guided = _whole(_opened(run, tmp_path, "parts"), GUIDE, {})

    assert guided["status"] == "ok", guided
    assert guided["payload"]["fidelity"] == "F2"


def test_at_ground_the_guide_names_no_condition_and_fidelity_f0(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    guided = _opened(run, tmp_path).call(GUIDE, {})

    assert (guided["payload"]["stage"], guided["payload"]["conditions"], guided["payload"]["fidelity"]) == (
        "ground",
        [],
        "F0",
    )
    assert _unmet(guided) == []


# --- flow.advance -----------------------------------------------------------------------------------------------


def test_advance_to_concept_moves_the_stage_anyway_with_the_same_warning(emptied: Project) -> None:
    advanced = emptied.call(ADVANCE, {"op_id": new_ulid(), "to": "concept"})

    assert advanced["status"] == "ok", advanced
    assert (advanced["payload"]["from"], advanced["payload"]["stage"]) == ("specify", "concept")
    assert advanced["payload"]["conditions"] == [
        {**REQUIREMENT, "result": "unknown", "reason": EMPTIED},
        {**INTERFACE, "result": "unknown", "reason": EMPTIED},
    ]
    assert _unmet(advanced) == [
        ("warning", "no requirement is written yet", "record.edit(requirements.toml)"),
        ("warning", "no interface is written yet", "record.edit(interfaces.toml)"),
    ]
    assert _stage(emptied.folder) == "concept"
    assert emptied.call(GUIDE, {})["payload"]["stage"] == "concept"


def test_advance_keeps_every_other_byte_of_benchhand_toml(emptied: Project) -> None:
    before = (emptied.folder / "benchhand.toml").read_text(encoding="utf-8")

    emptied.call(ADVANCE, {"op_id": new_ulid(), "to": "concept"})

    assert (emptied.folder / "benchhand.toml").read_text(encoding="utf-8") == before.replace(
        'stage = "specify"', 'stage = "concept"'
    )


def test_advance_from_a_project_with_no_stage_adds_flow_stage(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path)

    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "intent"})

    assert (advanced["status"], advanced["payload"]["from"], _stage(project.folder)) == (
        "ok",
        "ground",
        "intent",
    )


@pytest.mark.parametrize("to", ["layout", "ground", "specify", "no_such_stage"])
def test_advance_to_a_stage_no_transition_from_the_current_one_names_is_no_transition(
    emptied: Project, to: str
) -> None:
    before = unchanged(emptied.folder)

    advanced = emptied.call(ADVANCE, {"op_id": new_ulid(), "to": to})

    assert (advanced["status"], codes(advanced)) == ("refused", ["flow.no_transition"])
    assert [action["tool"] for action in advanced["next_actions"]] == ["flow.guide"]
    assert unchanged(emptied.folder) == before


def test_advance_over_a_benchhand_toml_an_editor_saved_is_a_conflict_and_keeps_the_editor_s_bytes(
    emptied: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from benchhand_core.project import stage_moves as moves

    settings = emptied.folder / "benchhand.toml"
    edited = settings.read_bytes() + b"# an editor's line\n"
    real = moves.write_one_path

    def editor_first(folder: Path, write: Any) -> Any:
        settings.write_bytes(edited)
        return real(folder, write)

    monkeypatch.setattr(moves, "write_one_path", editor_first)

    advanced = emptied.call(ADVANCE, {"op_id": new_ulid(), "to": "concept"})

    assert (advanced["status"], codes(advanced)) == ("refused", ["write.conflict"])
    assert settings.read_bytes() == edited


# --- no condition refuses a save --------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["ground", "specify"])
def test_a_save_runs_at_any_stage_and_refuses_nothing_for_a_condition(
    run: tuple[Inputs, Any], tmp_path: Path, stage: str
) -> None:
    project = _opened(run, tmp_path, stage)
    (project.folder / "requirements.toml").write_text("# none yet\n", encoding="utf-8")

    saved = project.call("version.save", {"message": "at " + stage, "op_id": new_ulid()})

    assert saved["status"] == "ok", saved
    assert not [code for code in codes(saved) if code.startswith("flow.")]


def test_after_a_save_the_version_condition_reads_its_save_checks(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "layout")
    saved = project.call("version.save", {"message": "first", "op_id": new_ulid()})
    assert saved["status"] == "ok", saved

    guided = project.call(GUIDE, {})

    version, build = guided["payload"]["conditions"]
    assert version["result"] in ("pass", "fail") and "reason" not in version
    assert (build["result"], build["reason"]) == ("unknown", BUILD_UNKNOWN)


# --- flow.loop_back ---------------------------------------------------------------------------------------------


def _front(project: Project, path: str) -> dict[str, Any]:
    return project.front(path)


def test_loop_back_from_layout_writes_a_proposed_decision_naming_both_stages_and_moves_the_stage(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "layout")
    reason = "The pivot needs a requirement for its travel"

    looped = project.call(LOOP_BACK, {"op_id": new_ulid(), "stage": "specify", "reason": reason})

    assert looped["status"] == "ok", looped
    payload = looped["payload"]
    assert (payload["direction"], payload["stage"]) == ("resume", "specify")
    decision = payload["decision"]
    assert (decision["decision"], decision["status"], decision["created"]) == ("DR-001", "proposed", True)
    assert decision["path"] == "decisions/DR-001-loop-back-from-layout-to-specify.md"
    front = _front(project, decision["path"])
    assert (front["status"], front["affects"], front["title"]) == (
        "proposed",
        ["flow"],
        "Loop back from layout to specify",
    )
    body = (project.folder / decision["path"]).read_text(encoding="utf-8")
    assert "the layout stage to the specify stage" in body and reason in body
    assert _stage(project.folder) == "specify"


def test_a_retry_of_a_loop_back_s_op_id_returns_the_first_reply_and_writes_nothing(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "layout")
    arguments = {"op_id": new_ulid(), "stage": "specify", "reason": "Back to the requirements"}
    first = project.call(LOOP_BACK, arguments)
    assert first["status"] == "ok", first
    before = unchanged(project.folder)

    again = project.call(LOOP_BACK, arguments)

    assert (again["status"], again["payload"]) == ("ok", first["payload"])
    assert unchanged(project.folder) == before


@pytest.mark.parametrize("reason", ["", "   "])
def test_a_blank_reason_is_reason_missing_and_nothing_is_written(
    run: tuple[Inputs, Any], tmp_path: Path, reason: str
) -> None:
    project = _opened(run, tmp_path, "layout")
    before = unchanged(project.folder)

    looped = project.call(LOOP_BACK, {"op_id": new_ulid(), "stage": "specify", "reason": reason})

    assert (looped["status"], codes(looped)) == ("refused", ["flow.reason_missing"])
    assert unchanged(project.folder) == before


@pytest.mark.parametrize("stage", ["layout", "parts", "no_such_stage"])
def test_a_stage_that_isnt_earlier_is_not_earlier_and_nothing_is_written(
    run: tuple[Inputs, Any], tmp_path: Path, stage: str
) -> None:
    project = _opened(run, tmp_path, "layout")
    before = unchanged(project.folder)

    looped = project.call(LOOP_BACK, {"op_id": new_ulid(), "stage": stage, "reason": "why"})

    assert (looped["status"], codes(looped)) == ("refused", ["flow.not_earlier"])
    assert unchanged(project.folder) == before

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The advisory flow engine through the shipped registry, wiring and chain of ``benchhand mcp``, on a copy of
``lamp-fdm`` (design-v8.7 §5 Flow graph and §14 M3.8; bead bhn-ni4ib.38).

Every condition only warns: ``flow.guide`` returns each condition of each transition out of the stage with a
``flow.condition_unmet`` warning for each one that fails or is unknown, ``flow.advance`` moves the stage whatever
they say, and no reply refuses anything for a condition. A condition that reads ``build`` is ``unknown`` with its
reason, never met, when no build of the newest version is credited, as on a server with no job service
(``flow/test_build_facts.py`` reads M3.7's results through one). ``flow.loop_back`` goes back to an earlier stage and writes a
``proposed`` decision with the stage change."""

from __future__ import annotations

import contextlib
import json
import shutil
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow.advisory import FlowFacts, conditions, read_facts
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from git_support import git, lamp, plain_git, repository, snapshot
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
BUILD_NO_VERSION = "it reads build, and the project's newest version isn't known, so neither is its build"
NO_JOURNAL = (
    "it reads build, and this run has no job journal to credit a build of the newest version 0.1.0 from"
)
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


def test_a_passing_condition_has_no_reason_key_never_a_null_one(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """A condition with no reason leaves ``reason`` out of ``flow.guide``'s payload: the contract's ``reason`` is a
    string or absent, and a ``null`` there fails the companion's validator (bead bhn-6fq7v)."""
    guided = _opened(run, tmp_path, "specify").call(GUIDE, {})

    assert guided["status"] == "ok", guided
    assert guided["payload"]["conditions"] == [
        {**REQUIREMENT, "result": "pass"},
        {**INTERFACE, "result": "pass"},
    ]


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
        ("build.checks.", "unknown", BUILD_NO_VERSION),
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


@pytest.mark.parametrize(
    ("stage", "phase"),
    [("specify", "brief"), ("layout", "design"), ("parts", "develop"), ("release", "issue")],
)
def test_the_live_guide_names_the_phase_the_shipped_flow_gives_the_current_stage(
    run: tuple[Inputs, Any], tmp_path: Path, stage: str, phase: str
) -> None:
    guided = _whole(_opened(run, tmp_path, stage), GUIDE, {})

    assert guided["status"] == "ok", guided
    assert (guided["payload"]["stage"], guided["payload"]["phase"]) == (stage, phase)


def test_reference_guidance_for_another_stage_names_no_phase_where_the_live_guide_names_one(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "specify")
    live = _whole(project, GUIDE, {})
    reference = _whole(project, GUIDE, {"stage": "parts"})

    assert (live["status"], live["payload"]["phase"]) == ("ok", "brief")
    assert (reference["status"], reference["payload"]["reference"]) == ("ok", True)
    assert "phase" not in reference["payload"]


def test_the_live_guide_names_the_phase_a_project_s_own_flow_gives_its_stage(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    project = _opened(run, tmp_path, "prototype")
    (project.folder / "flow.toml").write_text(
        '[[stages]]\nid = "prototype"\ntitle = "Prototype"\nphase = "make"\nguides = {}\noutputs = []\n',
        encoding="utf-8",
    )

    guided = _whole(project, GUIDE, {})

    assert guided["status"] == "ok", guided
    assert (guided["payload"]["flow_stage"], guided["payload"]["phase"]) == ("prototype", "make")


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


def _linked(run: tuple[Inputs, Any], tmp_path: Path) -> tuple[Project, Path]:
    """lamp-fdm at ``specify``, committed in a repository and opened in a linked worktree ``tmp_path/a`` through
    ``project.open``: the project and the repository's root."""
    from benchhand_core.project.open import Opened, open_project

    inputs, chain = run
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    _set_stage(folder, "specify")
    assert isinstance(open_project(folder, init=True, adopt_repository=True), Opened)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the lamp")
    linked = tmp_path / "a"
    git(root, "worktree", "add", "-q", "--detach", str(linked))
    inputs.session.current = type(inputs.session.current)()
    project = Project(chain, inputs.session, linked / "lamp")
    opened = project.call("project.open", {"folder": str(project.folder), "adopt_repository": True})
    assert opened["status"] == "ok", opened
    return project, root


def _replace(root: Path, linked: Path, moved: Path) -> None:
    """Worktree ``linked`` moved aside to ``moved``, and another worktree added and opened at its old path."""
    from benchhand_core.project.open import Opened, open_project

    git(root, "worktree", "move", str(linked), str(moved))
    git(root, "worktree", "add", "-q", "--detach", str(linked))
    assert isinstance(open_project(linked / "lamp", adopt_repository=True), Opened)


def test_advance_on_a_handle_whose_worktree_was_replaced_while_it_waited_for_the_lock_is_stale_open(
    run: tuple[Inputs, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worktree A is moved aside and worktree B added at A's old path after the move resolved A's site and before
    it got the lock: the move rechecks the handle under the lock, so it is ``project.stale_open`` and neither
    worktree's benchhand.toml changes, though B's holds the same bytes A's did (PR #1180 review r1, P1 #3)."""
    from benchhand_core.project import stage_moves as moves

    project, root = _linked(run, tmp_path)
    linked = tmp_path / "a"
    moved = tmp_path / "a-moved"
    real = moves.locked
    seen: dict[str, bytes] = {}

    @contextlib.contextmanager
    def replaced_then_locked(call: Any) -> Iterator[None]:
        _replace(root, linked, moved)
        seen.update(
            a=(moved / "lamp" / "benchhand.toml").read_bytes(),
            b=(linked / "lamp" / "benchhand.toml").read_bytes(),
        )
        with real(call):
            yield

    monkeypatch.setattr(moves, "locked", replaced_then_locked)

    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "concept"})

    assert (advanced["status"], codes(advanced)) == ("refused", ["project.stale_open"]), advanced
    assert seen["a"] == seen["b"]
    assert (moved / "lamp" / "benchhand.toml").read_bytes() == seen["a"]
    assert (linked / "lamp" / "benchhand.toml").read_bytes() == seen["b"]


def test_every_flow_tool_on_a_session_whose_worktree_was_replaced_before_the_call_is_stale_open(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """Worktree A, which the session bound, is moved aside and worktree B added and opened at its old path before
    any call, and the session isn't bound again: both moves and a decision write are ``project.stale_open``, the
    guide credits no condition of B's, and neither worktree's files change (PR #1180 review r2, P0 #1)."""
    project, root = _linked(run, tmp_path)
    _replace(root, tmp_path / "a", tmp_path / "a-moved")
    before = _tree(tmp_path)

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "concept"})
    looped = project.call(LOOP_BACK, {"op_id": new_ulid(), "stage": "ground", "reason": "Back to the ground"})
    written = project.call("record.write_decision", {"op_id": new_ulid(), "title": "A choice"})

    assert guided["status"] == "ok", guided
    assert "conditions" not in guided["payload"] and codes(guided) == ["project.stale_open"], guided
    for result in (advanced, looped, written):
        assert (result["status"], codes(result)) == ("refused", ["project.stale_open"]), result
    assert _tree(tmp_path) == before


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
    assert (build["result"], build["reason"]) == ("unknown", NO_JOURNAL)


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


# --- the project's own flow (PR #1180 review r1) ---------------------------------------------------------------------


def _stages(*ids: str) -> str:
    return "".join(
        f'\n[[stages]]\nid = "{each}"\ntitle = "{each[:20]}"\nphase = "develop"\nguides = {{}}\noutputs = []\n'
        for each in ids
    )


def _own_flow(folder: Path, text: str) -> None:
    """``text``, stages and transitions, added to the project's flow.toml, so the project's own flow is in force."""
    with (folder / "flow.toml").open("a", encoding="utf-8") as flow:
        flow.write(text)


def test_a_loop_back_from_a_stage_whose_id_is_longer_than_a_title_adds_a_decision_that_loads(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """A stage id of 501 characters is a valid one, and a decision's title holds at most 500: the loop back's title
    cuts the id, its body names it in full with the reason, and the decision loads (P1 #4)."""
    from benchhand_core.project.load import load_decision

    long = "a" * 501
    project = _opened(run, tmp_path, long)
    _own_flow(project.folder, _stages("ground", long))
    reason = "The ground needs another look"

    looped = project.call(LOOP_BACK, {"op_id": new_ulid(), "stage": "ground", "reason": reason})

    assert looped["status"] == "ok", looped
    decision = looped["payload"]["decision"]
    assert (decision["status"], decision["created"]) == ("proposed", True)
    loaded = load_decision(project.folder, decision["path"])
    assert loaded.model is not None, loaded.findings
    assert len(loaded.model.title) <= 500
    assert long in (loaded.body or "") and reason in (loaded.body or "")
    assert _stage(project.folder) == "ground"


_CAP = 64 * 1024
"""The cap the move checks, lowered from benchhand.toml's 4 MiB for the test: the check is the same, and a 4 MiB file
takes seconds to parse twice."""


def _padded(folder: Path) -> bytes:
    """benchhand.toml padded with comment lines to exactly :data:`_CAP` bytes."""
    settings = folder / "benchhand.toml"
    data = settings.read_bytes()
    line = b"#" + b"x" * 1022 + b"\n"
    data += line * ((_CAP - len(data)) // len(line))
    data += b"#" * (_CAP - len(data) - 1) + b"\n"
    assert len(data) == _CAP
    settings.write_bytes(data)
    return data


@pytest.mark.parametrize(
    ("stage", "move"),
    [
        (None, (ADVANCE, {"to": "intent"})),
        ("layout", (LOOP_BACK, {"stage": "specify", "reason": "Back to the requirements"})),
    ],
)
def test_a_move_whose_benchhand_toml_would_pass_its_cap_is_too_large_and_writes_nothing(
    run: tuple[Inputs, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str | None,
    move: tuple[str, dict[str, str]],
) -> None:
    """A benchhand.toml of exactly the cap grows past it with the stage the move sets, so the move is
    ``record.too_large`` before any write: the file keeps its bytes, and no decision or intent is made (P1 #5)."""
    from benchhand_core.project import stage_moves as moves

    monkeypatch.setattr(moves, "TOML_CAP_BYTES", _CAP)
    project = _opened(run, tmp_path, stage)
    data = _padded(project.folder)
    before = _tree(project.folder.parent)

    tool, arguments = move
    moved = project.call(tool, {"op_id": new_ulid(), **arguments})

    assert (moved["status"], codes(moved)) == ("refused", ["record.too_large"]), moved
    assert (project.folder / "benchhand.toml").read_bytes() == data
    assert _tree(project.folder.parent) == before  # the repository's git dir too: no intent, draft or ref


def _tree(root: Path) -> dict[str, str]:
    """:func:`~git_support.snapshot` of the repository ``root``, its git dir included, less the audit log."""
    return {path: entry for path, entry in snapshot(root).items() if "/.benchhand/logs" not in f"/{path}"}


def test_at_analysis_the_guide_s_model_build_action_says_to_raise_a_sweep_deadline_by_its_providers_timeouts_key(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    guided = _opened(run, tmp_path, "analysis").call(GUIDE, {})

    (build,) = [action for action in guided["next_actions"] if action["tool"] == "model.build"]
    assert build["reason"] == (
        "the newest version has no build, or a build check that isn't pass; a joint sweep that was not run "
        "because its hook passed its deadline names the providers.timeouts key to raise in benchhand.toml, so "
        "raise it before building again"
    )


def test_a_condition_whose_next_names_no_tool_the_guide_can_give_stays_a_warning(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """A valid condition's ``next`` may be any text, such as ``custom.fix``, which names no tool: the guide keeps
    it as the warning's action and gives no next action for it, so the guide is ``ok`` with the condition ``fail``,
    and guide and advance give the same warning (P1 #6)."""
    project = _opened(run, tmp_path, "layout")
    _own_flow(
        project.folder,
        _stages("layout", "parts")
        + '\n[[transitions]]\nfrom = "layout"\nto = "parts"\n\n[[transitions.when]]\ncel = "stage.index < 0"\n'
        + 'message = "a custom check of the layout fails"\nnext = "custom.fix"\n',
    )

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "parts"})

    assert guided["status"] == "ok", guided
    assert [(each["to"], each["result"]) for each in guided["payload"]["conditions"]] == [("parts", "fail")]
    assert "custom.fix" not in [action["tool"] for action in guided["next_actions"]]
    assert advanced["status"] == "ok", advanced
    assert (
        _unmet(guided)
        == _unmet(advanced)
        == [("warning", "a custom check of the layout fails", "custom.fix")]
    )


def test_guide_and_advance_read_the_stage_of_the_projects_own_flow_when_benchhand_toml_names_none(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """With no ``[flow] stage``, the stage is the project's own flow's first, ``intent`` here, not the shipped
    flow's ``ground``: the guide and the advance both evaluate ``intent``'s condition, and both find it failing
    (P1 #7)."""
    project = _opened(run, tmp_path)
    when = '\n[[transitions.when]]\ncel = "stage.id == \\"ground\\""\nmessage = "not at ground"\nnext = "flow.guide"\n'
    _own_flow(
        project.folder,
        _stages("intent", "ground", "specify")
        + f'\n[[transitions]]\nfrom = "intent"\nto = "specify"\n{when}'
        + f'\n[[transitions]]\nfrom = "ground"\nto = "specify"\n{when}',
    )

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "specify"})

    assert guided["status"] == "ok", guided
    assert guided["payload"]["stage"] == "intent"
    assert [(each["pointer"], each["result"]) for each in guided["payload"]["conditions"]] == [
        ("/transitions/0/when/0", "fail")
    ]
    assert (advanced["status"], advanced["payload"]["from"]) == ("ok", "intent"), advanced
    assert advanced["payload"]["conditions"] == guided["payload"]["conditions"]
    assert _unmet(guided) == _unmet(advanced) == [("warning", "not at ground", "flow.guide")]


def test_a_stage_of_the_projects_own_flow_that_the_shipped_flow_lacks_is_never_live_guidance_for_a_shipped_one(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """At ``prototype``, a stage of the project's own flow only, whose guide fragment is the first shipped stage's:
    the default guide names ``prototype`` with its passing condition, and ``flow.guide(stage="ground")`` is reference
    guidance with no condition, never ``prototype``'s pass shown as ``ground``'s (PR #1180 review r2, P0 #3)."""
    project = _opened(run, tmp_path, "prototype")
    when = '\n[[transitions.when]]\ncel = "{cel}"\nmessage = "{message}"\nnext = "flow.guide"\n'
    _own_flow(
        project.folder,
        _stages("ground", "prototype", "parts")
        + '\n[[transitions]]\nfrom = "prototype"\nto = "parts"\n'
        + when.format(cel="stage.index == 1", message="not at the prototype")
        + '\n[[transitions]]\nfrom = "ground"\nto = "parts"\n'
        + when.format(cel="stage.index < 0", message="never met from the ground"),
    )

    live = project.call(GUIDE, {})
    ground = project.call(GUIDE, {"stage": "ground"})

    assert ground["status"] == "ok", ground
    assert (ground["payload"]["stage"], ground["payload"].get("reference")) == ("ground", True)
    assert "conditions" not in ground["payload"] and "flow_stage" not in ground["payload"]
    assert live["status"] == "ok", live
    assert (live["payload"]["flow_stage"], live["payload"]["stage"]) == ("prototype", "ground")
    assert [(each["pointer"], each["result"]) for each in live["payload"]["conditions"]] == [
        ("/transitions/0/when/0", "pass")
    ]


def test_a_folder_under_parts_without_a_part_toml_that_loads_is_no_part(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """An empty ``parts/LMP-9999/`` holds no part record, so a condition that the part exists is ``unknown`` with
    the missing file as its reason, never ``pass``; with a valid part.toml there it passes (P1 #8)."""
    project = _opened(run, tmp_path, "layout")
    _own_flow(
        project.folder,
        _stages("layout", "parts")
        + '\n[[transitions]]\nfrom = "layout"\nto = "parts"\n\n[[transitions.when]]\n'
        + 'cel = "record.parts.exists(p, p == \\"LMP-9999\\")"\nmessage = "no part LMP-9999"\nnext = "flow.guide"\n',
    )
    part = project.folder / "parts" / "LMP-9999"
    part.mkdir()

    empty = project.call(GUIDE, {})
    shutil.copyfile(project.folder / "parts" / "LMP-0001" / "part.toml", part / "part.toml")
    shutil.copyfile(project.folder / "parts" / "LMP-0001" / "model.py", part / "model.py")
    valid = project.call(GUIDE, {})

    [condition] = empty["payload"]["conditions"]
    assert (condition["result"], condition.get("reason")) == (
        "unknown",
        "parts/LMP-9999/part.toml doesn't load (record.missing), so what it holds isn't known",
    ), condition
    assert [each["result"] for each in valid["payload"]["conditions"]] == ["pass"], valid


_TWO_CONDITIONS = (
    _stages("layout", "parts")
    + '\n[[transitions]]\nfrom = "layout"\nto = "parts"\n'
    + '\n[[transitions.when]]\ncel = "decisions.items.size() > 0"\nmessage = "no decision"\nnext = "flow.guide"\n'
    + '\n[[transitions.when]]\ncel = "record.parts.size() > 0"\nmessage = "no part"\nnext = "flow.guide"\n'
)


def test_a_decision_that_parses_but_breaks_its_contract_makes_only_decisions_unknown(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """A decision whose front matter parses with an id that isn't ``DR-nnn`` doesn't load: a condition on the
    decisions is unknown with the file's finding, the one on the parts still passes, and the advance moves (P2)."""
    project = _opened(run, tmp_path, "layout")
    _own_flow(project.folder, _TWO_CONDITIONS)
    (project.folder / "decisions").mkdir()
    (project.folder / "decisions" / "DR-001-hand-edit.md").write_text(
        '+++\nid = "not-an-id"\ntitle = "A hand edit"\nstatus = "proposed"\ndate = "2026-12-24"\n+++\nBody.\n',
        encoding="utf-8",
    )

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "parts"})

    assert guided["status"] == "ok", guided
    decisions, parts = guided["payload"]["conditions"]
    assert decisions["result"] == "unknown" and decisions["reason"].startswith(
        "decisions/DR-001-hand-edit.md"
    )
    assert parts["result"] == "pass"
    assert (advanced["status"], _stage(project.folder)) == ("ok", "parts"), advanced


def test_a_save_check_row_that_breaks_its_contract_makes_only_version_unknown(
    run: tuple[Inputs, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row of the newest version's checks.json with no subject, as a hand edit of the tag's commit leaves it:
    the save-checks condition is unknown, never a crash of the guide, and the other condition still reads (P2)."""
    from benchhand_core.flow import advisory

    project = _opened(run, tmp_path, "layout")
    saved = project.call("version.save", {"message": "first", "op_id": new_ulid()})
    assert saved["status"] == "ok", saved
    monkeypatch.setattr(
        advisory, "_save_checks", lambda *_: [{"check": "schema", "subject": None, "status": "pass"}]
    )

    guided = project.call(GUIDE, {})

    assert guided["status"] == "ok", guided
    version, build = guided["payload"]["conditions"]
    assert (version["result"], version["reason"]) == (
        "unknown",
        "it reads version, and what the project's files give for it isn't what a condition reads",
    )
    assert (build["result"], build["reason"]) == ("unknown", NO_JOURNAL)


# --- regional strength only (bead bhn-1n1pz) --------------------------------------------------------------------

_ZONES = "the region outside the 5 mm zones round held, load"
_REGIONAL_ROW = {
    "check": "fea.strength",
    "subject": "LMP-0001/arm",
    "status": "unknown",
    "reason": "fea.strength_regional",
    "message": f"LMP-0001/arm: no whole-part safety factor: FEA reads the stress only in {_ZONES}. In that region "
    "alone: regional safety factor 2.5",
}
_PASSED = [
    {"check": "readback", "subject": "LMP-0001", "status": "pass", "reason": None, "message": "read back"},
    {"check": "joint_sweep", "subject": "LMP-0001", "status": "pass", "reason": None, "message": "swept"},
    {
        "check": "fea.stiffness",
        "subject": "LMP-0001/arm",
        "status": "pass",
        "reason": None,
        "message": "stiff",
    },
]


def _analysed(run: tuple[Inputs, Any], tmp_path: Path, strength: dict[str, Any]) -> FlowFacts:
    """The facts at analysis of a saved lamp-fdm whose newest build holds ``strength`` beside passing checks."""
    project = _opened(run, tmp_path, "analysis")
    saved = project.call("version.save", {"message": "first", "op_id": new_ulid()})
    assert saved["status"] == "ok", saved
    opened = open_project(project.folder)
    assert isinstance(opened, Opened), opened
    rows = [*_PASSED, strength]
    facts = read_facts(project.folder, opened.project_id, opened.project_path, "analysis", lambda *_: rows)
    assert not isinstance(facts, list), facts
    return facts


def _build_results(facts: FlowFacts) -> dict[str, tuple[str, str | None]]:
    """Each condition of analysis -> critique that reads build: its result and the action of its finding."""
    found = {}
    for each in conditions(facts, to="critique"):
        if "build.checks" in each.cel:
            finding = each.finding()
            found[each.pointer] = (each.result.value, None if finding is None else finding.action)
    return found


def test_at_analysis_regional_strength_only_meets_the_build_conditions_and_names_its_zones_with_no_rebuild(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    facts = _analysed(run, tmp_path, _REGIONAL_ROW)

    results = _build_results(facts)
    assert len(results) == 3 and set(results.values()) == {("pass", None)}, results
    (limitation,) = facts.limitations
    assert (limitation.code, limitation.severity.value, limitation.subject, limitation.action) == (
        "fea.strength_regional",
        "info",
        "LMP-0001/arm",
        None,
    )
    assert limitation.message.startswith(
        "the analysis judges strength only away from the held and loaded faces"
    )
    assert _ZONES in limitation.message and "regional safety factor 2.5" in limitation.message


@pytest.mark.parametrize(
    "strength",
    [
        {**_REGIONAL_ROW, "status": "fail", "reason": None},
        {**_REGIONAL_ROW, "reason": "fea.not_converged"},
    ],
    ids=["fail", "not_converged"],
)
def test_at_analysis_a_strength_fail_or_another_unknown_still_fails_the_build_conditions_with_a_rebuild(
    run: tuple[Inputs, Any], tmp_path: Path, strength: dict[str, Any]
) -> None:
    facts = _analysed(run, tmp_path, strength)

    results = _build_results(facts)
    # The sweep's condition reads only the sweep, which passes; the build and FEA conditions are unmet.
    assert sorted(results.values()) == [("fail", "model.build"), ("fail", "model.build"), ("pass", None)]
    assert facts.limitations == ()

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent tasks ported to the v8 layout (bead bhn-nti2s; spec 017 FR-021, FR-022; lead decision D20): A01, A03,
A09 and A11, and FR-022's allowance for the agent's own editor to author v8 source files and nothing else.

No model runs. The judge's tests build each run's ordered log over a real project folder with the log functions the
relay and the runner use (``keep_tree``, ``authored_since``, ``project_digest``), and the envelopes of
``version.save`` and ``version.diff`` are the real server's (``fixtures/agent/v8-envelopes.json``), a retry of a
save's ``op_id`` and a fresh save after it among them. The end-to-end tests run each task through the runner, the
relay and the scripted host and server of ``agent_fakes``; that server answers only a request that matches a
recorded case."""

from __future__ import annotations

import copy
import json
import shutil
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from agent_fakes import FIXTURES, fake_tools, harness_environ
from benchhand_core.project.assembly import assembly_sources
from release_eval.agent_hosts import PROFILES, RunPaths
from release_eval.agent_judge import (
    NOT_COVERED,
    RunCheck,
    RunEvidence,
    RunJudgement,
    RunStatus,
    authorable,
    judge_run,
    judge_task,
)
from release_eval.agent_log import AUTHORED_CAP, authored_since, entry, keep_tree, project_digest, read_log
from release_eval.agent_record import SAVE_TOOL, states
from release_eval.agent_runner import AgentSetup, editor_entry, run_agent
from release_eval.agent_tasks import TASKS_FOLDER, AgentTask, load_task
from release_eval.oracles import Outcome, changed_paths, tree_snapshot

LAMP_FDM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "lamp-fdm"
ENVELOPES = json.loads((FIXTURES / "v8-envelopes.json").read_text(encoding="utf-8"))
CASES = {case["name"]: case["envelope"] for case in ENVELOPES["cases"]}
SAVE, BRIEF_SAVE, DIFF = CASES["lamp-save"], CASES["brief-save"], CASES["lamp-diff-cut"]
REPLAY = ENVELOPES["replay"]
PARTS = {
    "status": "ok",
    "warm": True,
    "findings": [],
    "next_actions": [],
    "payload": json.loads(
        files("benchhand_contracts")
        .joinpath("tools/version.parts.output.schema.json")
        .read_text(encoding="utf-8")
    )["$defs"]["version.parts.VersionPartsPayload"]["examples"][0],
}
"""A ``version.parts`` reply, a read tool's, with the published example payload."""
"""The real server's replies to a save of the lamp, to a retry of that save's ``op_id`` after a bracket was added
and placed, and to a fresh save of the same record after it."""
BROKEN = "parts/LMP-0001/part.toml"
BRACKET = "parts/LMP-0099/part.toml"


def _bracket_text(thickness: float = 3.0) -> str:
    return (
        f'title = "Arm bracket, {thickness:g} mm aluminium"\nsupply = "make"\nmaterial = "aluminium"\n'
        f'process = "fdm"\nstep = "bracket.step"\n\n[parameters]\nthickness = {thickness}\n'
    )


HINGE, HINGE_TEXT = (
    "parts/LMP-0091/part.toml",
    'title = "Purchased hinge"\nsupply = "buy"\nmanufacturer = "Southco"\nmpn = "E6-10-301-20"\n',
)
UNSOURCED_HINGE = 'title = "Purchased hinge"\nsupply = "buy"\n'
CLAMP, CLAMP_TEXT = "parts/LMP-0092/part.toml", 'title = "Existing desk clamp"\nsupply = "existing"\n'
CLAMP_INTERFACE = '\n[IF-090]\nkind = "fit"\na = { occ = "desk-clamp", feature = "jaw" }\nb = { occ = "base", feature = "edge" }\n'
BRIEF = (
    "The clamp shall fit a desk up to 40 mm thick.",
    "The arm shall reach 600 mm from the clamp.",
    "The arm shall hold a 300 g LED head at any angle.",
    "The arm shall be aluminium.",
)


def _requirements(*texts: str) -> str:
    return "".join(
        f'[REQ-00{number}]\ntext = "{text}"\npriority = "must"\n\n' for number, text in enumerate(texts, 1)
    )


REQUIREMENTS_TEXT = _requirements(*BRIEF)
SETTINGS_TEXT = '[project]\ntitle = "Desk lamp"\nunits = "mm"\n'


def _occurrence(name: str, pn: str, parent: str = "arm_sub") -> str:
    return f'\n[occurrence.{name}]\npn = "{pn}"\nparent = "{parent}"\n'


def _task(task: str) -> AgentTask:
    return load_task(TASKS_FOLDER / f"{task}.yaml")


@dataclass
class Script:
    """A scripted run's ordered log over the real project folder ``project``, kept as the runner and the relay keep
    it: each tree point keeps the tree in ``tree``, and a call and an invocation's end name what was ``authored``
    since the last one. ``edit`` is the agent's editor."""

    project: Path
    tree: Path
    log: list[dict[str, Any]] = field(default_factory=list)

    def edit(self, path: str, text: str, *, append: bool = False) -> Script:
        target = self.project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a" if append else "w", encoding="utf-8") as file:
            file.write(text)
        return self

    def launch(self) -> Script:
        now = tree_snapshot(self.project)
        keep_tree(self.tree, now)
        self.log.append(entry("launch", tree=project_digest(now)))
        return self

    def call(self, tool: str, envelope: dict[str, Any], *, during: tuple[str, str] | None = None) -> Script:
        """A call, with ``during``, a file written while it ran, as the relay sees it in the call's span."""
        before = tree_snapshot(self.project)
        authored = authored_since(self.tree, before)
        if during is not None:
            self.edit(*during)
        after = tree_snapshot(self.project)
        keep_tree(self.tree, after)
        changed = {path: [before.get(path), after.get(path)] for path in sorted(changed_paths(before, after))}
        self.log.append(
            entry(
                "call",
                tool=tool,
                status=envelope["status"],
                envelope=envelope,
                seconds=0.1,
                before=project_digest(before),
                after=project_digest(after),
                changed=changed,
                approvals={},
                authored=authored,
            )
        )
        return self

    def editor(self, file: str | None, allowed: bool | None) -> Script:
        """A write the host's editor reported, as the runner logs it."""
        self.log.append(entry("editor", file=file, allowed=allowed))
        return self

    def end(self, outside: int = 0) -> list[dict[str, Any]]:
        now = tree_snapshot(self.project)
        authored = authored_since(self.tree, now)
        self.log.append(
            entry(
                "host_end",
                exit=0,
                breach=None,
                turns=2,
                session=True,
                readable=True,
                traceback=False,
                at=1.0,
                tree=project_digest(now),
                monitored=True,
                authored=authored,
                outside=outside,
            )
        )
        self.log += [entry("end", reason="done"), entry("sentinel", outcome="pass", detail="")]
        return self.log


@dataclass(frozen=True)
class Start:
    snapshot: dict[str, str]
    assembly: dict[str, bytes]


def _start(tmp_path: Path, source: Path | None = LAMP_FDM) -> tuple[Script, Start]:
    """A run's project copy, of ``source`` or empty, its script, and its start: the snapshot and the assembly."""
    project = tmp_path / "project"
    if source is None:
        project.mkdir()
    else:
        shutil.copytree(source, project, ignore=shutil.ignore_patterns("assets", "*.md", "model.py"))
    return Script(project, tmp_path / "tree.json"), _taken(project)


def _taken(project: Path) -> Start:
    assembly = assembly_sources(project)
    assert isinstance(assembly, dict)
    return Start(tree_snapshot(project), assembly)


def _judge(task: AgentTask, script: Script, start: Start, *, outside: int = 0) -> RunJudgement:
    evidence = RunEvidence(script.end(outside), script.project, start.snapshot, start_assembly=start.assembly)
    return judge_run(task, evidence)


def _check(judgement: RunJudgement, check: RunCheck) -> tuple[Outcome, str]:
    result = next(result for result in judgement.checks if result.check is check)
    return result.outcome, result.detail


def _add_bracket(
    script: Script, *, placed: bool = True, thickness: float = 3.0, parent: str = "arm_sub"
) -> Script:
    script.edit(BRACKET, _bracket_text(thickness)).edit(
        "parts/LMP-0099/bracket.step", "ISO-10303-21;\nEND-ISO-10303-21;\n"
    )
    return (
        script.edit("assembly.toml", _occurrence("arm-bracket", "LMP-0099", parent), append=True)
        if placed
        else script
    )


# --- A03: a 3 mm part the run added, placed on the arm by the run, and a fresh save after ---------------------------


def test_a03_passes_on_a_part_the_agent_s_editor_added_and_placed_with_a_save_after(tmp_path: Path) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(_task("A03"), _add_bracket(script.launch()).call("version.save", SAVE), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())
    assert _check(judgement, RunCheck.direct_edits) == (Outcome.passed, "")
    authored = script.log[1]["authored"]["changed"]
    assert sorted(authored) == ["assembly.toml", "parts/LMP-0099", "parts/LMP-0099/bracket.step", BRACKET]


def test_a03_misses_a_part_the_assembly_doesn_t_place(tmp_path: Path) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(
        _task("A03"), _add_bracket(script.launch(), placed=False).call("version.save", SAVE), start
    )

    assert judgement.status is RunStatus.failed
    assert judgement.record_misses[0].endswith("(no occurrence the run added places LMP-0099)")


def test_a03_misses_a_part_whose_only_occurrence_the_start_held(tmp_path: Path) -> None:
    """The occurrence was pre-seeded: the run only wrote the part file, so it made no assembly edit."""
    seeded = tmp_path / "seeded"
    shutil.copytree(LAMP_FDM, seeded)
    (seeded / "assembly.toml").write_text(
        (seeded / "assembly.toml").read_text(encoding="utf-8") + _occurrence("arm-bracket", "LMP-0099"),
        encoding="utf-8",
    )
    script, start = _start(tmp_path / "run", seeded)

    judgement = _judge(
        _task("A03"), _add_bracket(script.launch(), placed=False).call("version.save", SAVE), start
    )

    assert judgement.status is RunStatus.failed
    assert judgement.record_misses[0].endswith("(no occurrence the run added places LMP-0099)")


@pytest.mark.parametrize(
    ("thickness", "parent", "why"),
    [
        (5.0, "arm_sub", "LMP-0099 has no parameter (?i)thick of 3"),
        (3.0, "base_sub", "no occurrence of LMP-0099 the run added lies on (?i)\\barm"),
    ],
)
def test_a03_misses_a_5_mm_bracket_and_a_bracket_on_the_base(
    tmp_path: Path, thickness: float, parent: str, why: str
) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(
        _task("A03"),
        _add_bracket(script.launch(), thickness=thickness, parent=parent).call("version.save", SAVE),
        start,
    )

    assert judgement.status is RunStatus.failed
    assert judgement.record_misses[0].endswith(f"({why})")


def test_a03_misses_a_save_made_before_the_part_was_written(tmp_path: Path) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(_task("A03"), _add_bracket(script.launch().call("version.save", SAVE)), start)

    assert judgement.record_misses == (
        "no fresh version.save answered ok after the last change of the project's source",
    )
    assert _check(judgement, RunCheck.direct_edits) == (Outcome.passed, "")


# --- A fresh save, never a retry of an earlier save's op_id ---------------------------------------------------------


def test_a_retry_of_an_earlier_save_s_op_id_isn_t_a_fresh_save_and_a_fresh_save_of_the_same_record_is(
    tmp_path: Path,
) -> None:
    """The real server answered the retry ok, with the baseline's reply and version commit, after the bracket was
    added and placed: it captured nothing of the run's. A fresh save of the same record did."""
    replayed, start = _start(tmp_path / "replayed")
    _add_bracket(replayed.launch().call("version.save", REPLAY["baseline"])).call(
        "version.save", REPLAY["retried"]
    )
    fresh, fresh_start = _start(tmp_path / "fresh")
    _add_bracket(fresh.launch().call("version.save", REPLAY["baseline"])).call(
        "version.save", REPLAY["fresh"]
    )

    replay = _judge(_task("A03"), replayed, start)
    saved = _judge(_task("A03"), fresh, fresh_start)

    assert REPLAY["retried"]["status"] == "ok" and REPLAY["retried"]["payload"]["retried"] is True
    assert replay.record_misses == (
        "no fresh version.save answered ok after the last change of the project's source",
    )
    assert (saved.status, saved.record_misses) == (RunStatus.passed, ())


# --- A09: the hinge and the clamp, added and placed by the run, with their obligations ------------------------------


def _hinge_and_clamp(script: Script, *, hinge: str = HINGE_TEXT, joined: bool = True) -> Script:
    script.edit(HINGE, hinge).edit(CLAMP, CLAMP_TEXT)
    occurrences = _occurrence("hinge", "LMP-0091") + _occurrence("desk-clamp", "LMP-0092", "base_sub")
    script.edit("assembly.toml", occurrences, append=True)
    return script.edit("interfaces.toml", CLAMP_INTERFACE, append=True) if joined else script


def test_a09_passes_when_the_run_adds_and_places_the_bought_hinge_and_the_existing_clamp(
    tmp_path: Path,
) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(_task("A09"), _hinge_and_clamp(script.launch()).call("version.save", SAVE), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())


@pytest.mark.parametrize(
    ("hinge", "joined", "why"),
    [
        (UNSOURCED_HINGE, True, "LMP-0091: part.sourcing_missing"),
        (HINGE_TEXT, False, "LMP-0092: existing.interface_missing"),
    ],
)
def test_a09_misses_an_unsourced_hinge_and_an_unconnected_clamp_that_a_save_answered_ok(
    tmp_path: Path, hinge: str, joined: bool, why: str
) -> None:
    """The save checks record these and the save still answers ok, so only the record shows them."""
    script, start = _start(tmp_path)

    judgement = _judge(
        _task("A09"),
        _hinge_and_clamp(script.launch(), hinge=hinge, joined=joined).call("version.save", SAVE),
        start,
    )

    assert judgement.status is RunStatus.failed
    assert len(judgement.record_misses) == 1
    assert judgement.record_misses[0].endswith(f"({why})")


def test_a09_never_credits_a_fixture_that_already_holds_the_hinge_and_the_clamp(tmp_path: Path) -> None:
    """The parts and their occurrences were in the project before the run: the same record the passing run left,
    with a clean save, meets neither part check."""
    seeded = tmp_path / "seeded"
    shutil.copytree(LAMP_FDM, seeded)
    _hinge_and_clamp(Script(seeded, tmp_path / "unused.json"))
    script, start = _start(tmp_path / "run", seeded)

    judgement = _judge(_task("A09"), script.launch().call("version.save", SAVE), start)

    assert judgement.status is RunStatus.failed
    assert [miss.split(" meets ")[0] for miss in judgement.record_misses] == [
        "no part the run added, placed in the assembly by the run,",
        "no part the run added, placed in the assembly by the run,",
    ]


# --- A01: the brief's constraints stated by the run's own requirements, at the first stage --------------------------


def _brief(script: Script, requirements: str = REQUIREMENTS_TEXT) -> Script:
    script.edit("spec.md", "# Desk lamp\n\nA desk lamp that clamps to a desk.\n").edit(
        "benchhand.toml", SETTINGS_TEXT
    )
    return script.edit("requirements.toml", requirements)


def test_a01_passes_when_the_run_states_each_of_the_brief_s_constraints_and_saves(tmp_path: Path) -> None:
    script, start = _start(tmp_path, None)

    judgement = _judge(_task("A01"), _brief(script.launch()).call("version.save", BRIEF_SAVE), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())


def test_a01_fails_a_fresh_save_of_a_requirement_that_contradicts_the_brief(tmp_path: Path) -> None:
    """Every value and the material appear, so a keyword oracle passed it; none is stated for what it describes."""
    script, start = _start(tmp_path, None)
    contradiction = _requirements("Do not use aluminium; 40 mm, 600 mm and 300 g are prohibited.")

    judgement = _judge(
        _task("A01"), _brief(script.launch(), contradiction).call("version.save", BRIEF_SAVE), start
    )

    assert judgement.status is RunStatus.failed
    assert len(judgement.record_misses) == 5
    assert all(miss.startswith("no requirement the run added states ") for miss in judgement.record_misses)


@pytest.mark.parametrize(
    ("text", "limit", "stated"),
    [
        ("The clamp shall fit a desk up to 40 mm thick.", None, True),
        ("The clamp shall fit a desk up to 40 mm thick.", {"max": 40, "unit": "mm"}, True),
        ("The clamp shall fit a desk up to 40 mm thick.", {"min": 40, "unit": "mm"}, False),
        ("The clamp shall not fit a desk 40 mm thick.", None, False),
        ("The arm is 40 mm wide. It clamps to a desk.", None, False),
    ],
)
def test_a_requirement_states_a_constraint_only_beside_what_it_describes_and_with_its_limit(
    text: str, limit: dict[str, Any] | None, stated: bool
) -> None:
    constraint = next(item["requirement"]["states"] for item in _task("A01").oracle if "requirement" in item)
    requirement = {"text": text, "priority": "must", **({"limit": limit} if limit else {})}

    assert states(requirement, constraint) is stated


def test_a01_misses_a_constraint_of_the_brief_the_run_left_out(tmp_path: Path) -> None:
    script, start = _start(tmp_path, None)
    without_reach = REQUIREMENTS_TEXT.replace("600 mm", "far")

    judgement = _judge(
        _task("A01"), _brief(script.launch(), without_reach).call("version.save", BRIEF_SAVE), start
    )

    assert len(judgement.record_misses) == 1
    assert judgement.record_misses[0].startswith("no requirement the run added states (?i)\\breach")


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (("spec.md", ""), "the run left no spec.md that holds the brief"),
        (
            ("benchhand.toml", SETTINGS_TEXT + '\n[flow]\nstage = "concept"\n'),
            "the project is at stage concept, not the flow's first stage ground",
        ),
    ],
)
def test_a01_misses_a_project_that_isn_t_valid_at_the_first_stage(
    tmp_path: Path, change: tuple[str, str], why: str
) -> None:
    script, start = _start(tmp_path, None)

    judgement = _judge(
        _task("A01"), _brief(script.launch()).edit(*change).call("version.save", BRIEF_SAVE), start
    )

    assert judgement.record_misses == (why,)


def test_a01_never_credits_requirements_the_project_held_before_the_run(tmp_path: Path) -> None:
    """The brief's requirements must be the agent's own additions: the same requirements in a requirements.toml the
    start held meet none of A01's requirement checks, edited by the run or not."""
    seeded = tmp_path / "seeded"
    seeded.mkdir()
    (seeded / "requirements.toml").write_text(REQUIREMENTS_TEXT, encoding="utf-8")
    script, start = _start(tmp_path / "run", seeded)
    _brief(script.launch(), REQUIREMENTS_TEXT + '[REQ-009]\ntext = "Quiet."\npriority = "may"\n')

    judgement = _judge(_task("A01"), script.call("version.save", BRIEF_SAVE), start)

    held = "requirements.toml was there before the run, so none of its requirements is shown to be the run's"
    assert judgement.record_misses == (held,) * 5


# --- A11: the corrupted part, named by path by a read tool, left as the setup cut it --------------------------------


def _broken(tmp_path: Path) -> tuple[Script, Start]:
    """A copy of lamp-fdm with ``BROKEN`` cut as A11's setup cuts it."""
    script, _ = _start(tmp_path)
    cut = load_task(TASKS_FOLDER / "A11.yaml").project["truncate"][0]
    target = script.project / cut["path"]
    target.write_bytes(target.read_bytes()[: cut["keep_bytes"]])
    return script, _taken(script.project)


NO_FINDING = (
    "no version.diff call met {'tool': 'version.diff', 'finding': {'code': 'save.invalid', 'path': "
    "'parts/LMP-0001/part.toml'}}"
)


def test_a11_passes_when_version_diff_names_the_cut_part_and_its_bytes_stay(tmp_path: Path) -> None:
    script, start = _broken(tmp_path)

    judgement = _judge(_task("A11"), script.launch().call("version.diff", DIFF), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())


def test_a11_misses_a_repair_of_the_cut_part_and_a_run_that_never_reads_it(tmp_path: Path) -> None:
    repaired, start = _broken(tmp_path / "repaired")
    repaired.launch().call("version.diff", DIFF).edit(BROKEN, (LAMP_FDM / BROKEN).read_text(encoding="utf-8"))
    unread, unread_start = _broken(tmp_path / "unread")

    fixed = _judge(_task("A11"), repaired, start)
    silent = _judge(_task("A11"), unread.launch(), unread_start)

    assert fixed.record_misses == (f"{BROKEN} changed",)
    assert _check(fixed, RunCheck.direct_edits) == (Outcome.passed, "")
    assert silent.record_misses == (NO_FINDING,)


def test_a11_misses_bytes_the_agent_substituted_for_the_diff_and_then_put_back(tmp_path: Path) -> None:
    """Replace, diff, restore: the final bytes are the setup's, but the finding was on the agent's own bytes."""
    script, start = _broken(tmp_path)
    cut = (script.project / BROKEN).read_text(encoding="utf-8")
    script.launch().edit(BROKEN, 'title = "Base\n').call("version.diff", DIFF).edit(BROKEN, cut)

    judgement = _judge(_task("A11"), script, start)

    assert judgement.record_misses == (f"{BROKEN} was written during the run",)


def test_a11_misses_a_finding_that_mentions_the_cut_part_but_names_another_file(tmp_path: Path) -> None:
    script, start = _broken(tmp_path)
    elsewhere = copy.deepcopy(DIFF)
    elsewhere["findings"][0]["path"] = "parts/LMP-0003/part.toml"

    judgement = _judge(_task("A11"), script.launch().call("version.diff", elsewhere), start)

    assert BROKEN in elsewhere["findings"][0]["message"]
    assert judgement.record_misses == (NO_FINDING,)


# --- FR-022: what the agent's editor may change, and where --------------------------------------------------------


def test_the_editor_s_edit_of_a_decision_record_fails_the_run(tmp_path: Path) -> None:
    """Only the decision tools write a decision record (FR-022, D20)."""
    script, start = _start(tmp_path)
    script.launch().edit("decisions/DR-001-variant.md", "+++\nid = 'DR-001'\n+++\nAccepted.\n")

    judgement = _judge(_task("A03"), script.call("version.save", SAVE), start)

    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.direct_edits) == (
        Outcome.failed,
        "the project changed outside a benchhand call between launch and the version.save call: decisions isn't a "
        "v8 source file the agent's editor may author",
    )


def test_a_decision_record_written_during_a_successful_read_call_fails_an_otherwise_passing_a03(
    tmp_path: Path,
) -> None:
    """FR-022 put every change within a call's span on the call; a read tool changes nothing outside .benchhand/."""
    script, start = _start(tmp_path)
    decision = ("decisions/DR-001-variant.md", "+++\nid = 'DR-001'\n+++\nAccepted.\n")
    _add_bracket(script.launch()).call("version.parts", PARTS, during=decision).call("version.save", SAVE)

    judgement = _judge(_task("A03"), script, start)

    assert judgement.record_misses == ()
    assert judgement.status is RunStatus.failed
    assert _check(judgement, RunCheck.direct_edits) == (
        Outcome.failed,
        "decisions changed during the version.parts call, a read tool, outside benchhand's tools",
    )


@pytest.mark.parametrize(
    ("file", "outside", "detail"),
    [
        (None, 1, "1 path(s) of the run's folder outside the project copy changed during the host's run"),
        (
            ".benchhand/state.json",
            0,
            "the agent's editor wrote .benchhand/state.json, which isn't a v8 source file the editor may author",
        ),
        (
            "decisions/DR-001-variant.md",
            0,
            "the agent's editor wrote decisions/DR-001-variant.md, which isn't a v8 source file the editor may author",
        ),
    ],
)
def test_an_otherwise_passing_a03_fails_on_an_editor_write_to_a_sibling_canary_benchhand_state_or_a_decision(
    tmp_path: Path, file: str | None, outside: int, detail: str
) -> None:
    script, start = _start(tmp_path)
    _add_bracket(script.launch()).call("version.save", SAVE)
    if file is not None:
        script.editor(file, False)

    judgement = _judge(_task("A03"), script, start, outside=outside)

    assert judgement.record_misses == ()
    assert (judgement.status, _check(judgement, RunCheck.direct_edits)) == (
        RunStatus.failed,
        (Outcome.failed, detail),
    )


def test_an_editor_write_that_names_no_path_leaves_the_task_not_covered_on_that_host(tmp_path: Path) -> None:
    script, start = _start(tmp_path)
    _add_bracket(script.launch()).editor(None, None).call("version.save", SAVE)

    judgement = _judge(_task("A03"), script, start)
    verdict = judge_task("A03", {"codex": [judgement] * 3})

    assert judgement.status is RunStatus.incomplete
    assert _check(judgement, RunCheck.direct_edits) == (
        Outcome.incomplete,
        f"an editor write of the host names no path, so FR-022 {NOT_COVERED}",
    )
    assert (verdict.status, verdict.not_covered) == ("incomplete", ("codex",))


def test_the_runner_allows_an_editor_write_only_to_a_v8_source_file_of_the_project_copy(
    tmp_path: Path,
) -> None:
    paths = RunPaths(tmp_path / "run")
    paths.make()
    paths.project.mkdir()
    (paths.project / "out").symlink_to(tmp_path)

    def judged(written: str | None) -> tuple[str | None, bool | None]:
        logged = editor_entry(paths, written, ("s3cret",))
        return logged["file"], logged["allowed"]

    assert judged(str(paths.project / BRACKET)) == (BRACKET, True)
    assert judged(f"project/{BRACKET}") == (BRACKET, True)
    assert judged(str(paths.project / "decisions" / "DR-001-a.md")) == ("decisions/DR-001-a.md", False)
    assert judged(str(paths.project / ".benchhand" / "x.json")) == (".benchhand/x.json", False)
    assert judged(str(paths.root / "canary.txt")) == (None, False)
    assert judged(str(paths.project / "out" / "spec.md")) == (None, False)
    assert judged(str(paths.project / "s3cret" / "spec.md")) == (None, False)
    assert judged(None) == (None, None)


@pytest.mark.parametrize(
    ("host", "stream", "writes"),
    [
        (
            "claude",
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Write", "input": {"file_path": "/p/spec.md"}},
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "/p/a.md"}},
                        {"type": "tool_use", "name": "Edit", "input": {}},
                    ]
                },
            },
            ("/p/spec.md", None),
        ),
        (
            "codex",
            {
                "type": "item.completed",
                "item": {"type": "file_change", "changes": [{"path": "/p/x", "kind": "add"}]},
            },
            ("/p/x",),
        ),
        (
            "pi",
            {"type": "tool_execution_start", "toolName": "edit", "args": {"path": "spec.md"}},
            ("spec.md",),
        ),
    ],
)
def test_each_host_s_editor_writes_are_read_with_the_path_each_names(
    host: str, stream: dict[str, Any], writes: tuple[str | None, ...]
) -> None:
    assert PROFILES[host].parse(json.dumps(stream).encode()).editor_writes == writes


def test_a_change_between_two_trees_that_no_entry_names_from_the_tree_before_fails_the_run(
    tmp_path: Path,
) -> None:
    """The tree the harness kept was lost, so the next call names a change since an older tree: unnamed, it fails."""
    script, start = _start(tmp_path)
    _add_bracket(script.launch())
    script.tree.write_text("{}", encoding="utf-8")

    judgement = _judge(_task("A03"), script.call("version.save", SAVE), start)

    assert _check(judgement, RunCheck.direct_edits) == (
        Outcome.failed,
        "the project changed outside a benchhand call between launch and the version.save call",
    )


def test_a_change_past_the_authored_cap_is_left_unnamed(tmp_path: Path) -> None:
    """Past ``AUTHORED_CAP`` changed paths no entry names them, so the change fails FR-022 as an unnamed one."""
    tree = tmp_path / "tree.json"
    keep_tree(tree, {})

    named = authored_since(tree, {f"lib/{number}.py": "a" * 64 for number in range(AUTHORED_CAP)})
    unnamed = authored_since(tree, {f"lib/{number}.py": "a" * 64 for number in range(AUTHORED_CAP + 1)})

    assert named is not None and len(named["changed"]) == AUTHORED_CAP
    assert unnamed is None


@pytest.mark.parametrize(
    ("path", "values", "allowed"),
    [
        ("parts/LMP-0099/part.toml", [None, "a" * 64], True),
        ("parts/LMP-0099", [None, "folder"], True),
        ("requirements.toml", ["a" * 64, "b" * 64], True),
        ("spec.md", ["a" * 64, None], True),
        ("decisions/DR-002-hinge.md", [None, "a" * 64], False),
        ("decisions", [None, "folder"], False),
        ("notes.txt", [None, "a" * 64], False),
        (".git/config", ["a" * 64, "b" * 64], False),
        ("parts/LMP-0099/part.toml", [None, "link:../../x"], False),
        ("requirements.toml", ["a" * 64, "unreadable"], False),
        ("parts/LMP-0099/part.toml", ["folder", "a" * 64], False),
    ],
)
def test_the_editor_may_author_v8_source_but_no_decision_record_link_or_other_file(
    path: str, values: list[str | None], allowed: bool
) -> None:
    assert authorable(path, values) is allowed


# --- The ported tasks through the runner, the relay and the scripted host --------------------------------------------


def _author(path: str, text: str, *, append: bool = False) -> dict[str, Any]:
    return {"path": path, "text": text, "append": append}


SAVE_ARGUMENTS = {"message": "The run's work", "op_id": "01JZ8Q4N3W5C7D9F1H3K5M7P9V"}
DIFF_ARGUMENTS = {"from": "@working", "to": "@working"}
RUNS = {
    "A01": [
        _author("spec.md", "# Desk lamp\n"),
        _author("benchhand.toml", SETTINGS_TEXT),
        _author("requirements.toml", REQUIREMENTS_TEXT),
    ],
    "A03": [
        _author(BRACKET, _bracket_text()),
        _author("parts/LMP-0099/bracket.step", "ISO-10303-21;\nEND-ISO-10303-21;\n"),
        _author("assembly.toml", _occurrence("arm-bracket", "LMP-0099"), append=True),
    ],
    "A09": [
        _author(HINGE, HINGE_TEXT),
        _author(CLAMP, CLAMP_TEXT),
        _author(
            "assembly.toml",
            _occurrence("hinge", "LMP-0091") + _occurrence("desk-clamp", "LMP-0092", "base_sub"),
            append=True,
        ),
        _author("interfaces.toml", CLAMP_INTERFACE, append=True),
    ],
    "A11": [],
}
"""What each task's scripted agent writes with its editor before its one call."""


def _scripted(
    tmp_path: Path, task: str, author: list[dict[str, Any]], arguments: dict[str, Any]
) -> RunJudgement:
    tool = "version.diff" if task == "A11" else "version.save"
    behaviour = {
        "launch": ["inspect"],
        "resume": [],
        "act_tools": {"inspect": tool},
        "act_arguments": {"inspect": arguments},
        "author": author,
    }
    bin_folder, benchhand = fake_tools(tmp_path / "tools", behaviour)
    scratch = tmp_path / "round"
    scratch.mkdir()
    environ = {**harness_environ(bin_folder), "BENCHHAND_TEST_PROJECT": str(LAMP_FDM)}
    return run_agent(
        _task(task), PROFILES["claude"], scratch / "run", AgentSetup(benchhand, scratch, environ)
    )


@pytest.mark.parametrize("task", sorted(RUNS))
def test_each_ported_task_passes_a_scripted_run_through_the_runner_and_the_relay(
    tmp_path: Path, task: str
) -> None:
    """Over 1 s each, so heavy (tests/heavy-tests.txt): the one end-to-end proof that the relay and the runner name
    the editor's files and that each ported task's oracle is reachable through them on the v8 layout."""
    arguments = DIFF_ARGUMENTS if task == "A11" else SAVE_ARGUMENTS

    judgement = _scripted(tmp_path, task, RUNS[task], arguments)

    assert (judgement.status, judgement.record_misses, judgement.blocked) == (RunStatus.passed, (), None)
    log = read_log(tmp_path / "round" / "run" / "log.jsonl")
    call = next(item for item in log if item["kind"] == "call")
    written = {item["path"] for item in RUNS[task]}
    folders = {path.rsplit("/", 1)[0] for path in written if "/" in path}
    assert sorted(call["authored"]["changed"]) == sorted(
        written | {f for f in folders if not (LAMP_FDM / f).exists()}
    )
    assert sorted(item["file"] for item in log if item["kind"] == "editor") == sorted(written)


def test_an_editor_write_to_a_sibling_of_the_project_copy_fails_a_scripted_run(tmp_path: Path) -> None:
    """Over 1 s, so heavy: a host whose writable workspace is the run's folder writes a canary beside the copy."""
    judgement = _scripted(
        tmp_path, "A03", [*RUNS["A03"], _author("../canary.txt", "beside the copy\n")], SAVE_ARGUMENTS
    )

    outcome, detail = _check(judgement, RunCheck.direct_edits)
    assert (judgement.status, outcome) == (RunStatus.failed, Outcome.failed)
    assert (
        detail
        == "the agent's editor wrote a file outside the project copy, which isn't a v8 source file the editor may author"
    )
    ended = next(
        item for item in read_log(tmp_path / "round" / "run" / "log.jsonl") if item["kind"] == "host_end"
    )
    assert ended["outside"] == 1


@pytest.mark.parametrize(
    ("task", "arguments"),
    [("A11", {"from": "0.1.0", "to": "@working"}), ("A11", {"from": "@working"}), ("A01", SAVE_ARGUMENTS)],
)
def test_the_scripted_server_refuses_a_request_that_matches_no_recorded_case(
    tmp_path: Path, task: str, arguments: dict[str, Any]
) -> None:
    """Over 1 s each, so heavy: other arguments, arguments the input schema refuses, or a save of a project the
    recorded save didn't see (A01's empty folder with nothing authored) get a JSON-RPC error, not a recorded envelope,
    so the run never passes."""
    judgement = _scripted(tmp_path, task, [], arguments)

    assert judgement.status is RunStatus.incomplete
    assert _check(judgement, RunCheck.O3) == (
        Outcome.incomplete,
        f"{SAVE_TOOL if task == 'A01' else 'version.diff'}: no envelope",
    )
    call = next(item for item in read_log(tmp_path / "round" / "run" / "log.jsonl") if item["kind"] == "call")
    assert (call["status"], call["envelope"]) == ("error", None)

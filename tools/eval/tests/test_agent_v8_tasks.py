# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent tasks ported to the v8 layout (bead bhn-nti2s; spec 017 FR-021, FR-022; lead decision D20): A01, A03,
A09 and A11, and FR-022's allowance for the agent's own editor to author v8 source files.

No model runs. The judge's tests build each run's ordered log over a real project folder with the log functions the
relay and the runner use (``keep_tree``, ``authored_since``, ``project_digest``), and the envelopes of
``version.save`` and ``version.diff`` are the real server's (``fixtures/agent/v8-envelopes.json``). The end-to-end
tests run each task through the runner, the relay and the scripted host and server of ``agent_fakes``."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from agent_fakes import FIXTURES, fake_tools, harness_environ
from release_eval.agent_hosts import PROFILES
from release_eval.agent_judge import RunCheck, RunEvidence, RunJudgement, RunStatus, authorable, judge_run
from release_eval.agent_log import AUTHORED_CAP, authored_since, entry, keep_tree, project_digest, read_log
from release_eval.agent_runner import AgentSetup, run_agent
from release_eval.agent_tasks import TASKS_FOLDER, AgentTask, load_task
from release_eval.oracles import Outcome, tree_snapshot

LAMP_FDM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "lamp-fdm"
ENVELOPES = json.loads((FIXTURES / "v8-envelopes.json").read_text(encoding="utf-8"))
SAVE, DIFF = ENVELOPES["version.save"], ENVELOPES["version.diff"]
BROKEN = "parts/LMP-0001/part.toml"
BRACKET = "parts/LMP-0099/part.toml"
BRACKET_TEXT = (
    'title = "Arm bracket, 3 mm aluminium"\nsupply = "make"\nmaterial = "aluminium"\nprocess = "fdm"\n'
    'step = "bracket.step"\n'
)
HINGE, HINGE_TEXT = (
    "parts/LMP-0091/part.toml",
    'title = "Purchased hinge"\nsupply = "buy"\nmanufacturer = "Southco"\nmpn = "E6-10-301-20"\n',
)
CLAMP, CLAMP_TEXT = "parts/LMP-0092/part.toml", 'title = "Existing desk clamp"\nsupply = "existing"\n'
REQUIREMENTS_TEXT = "".join(
    f'[REQ-00{number}]\ntext = "{text}"\npriority = "must"\n\n'
    for number, text in enumerate(
        (
            "The clamp shall fit a desk up to 40 mm thick.",
            "The arm shall reach 600 mm from the clamp.",
            "The arm shall hold a 300 g LED head at any angle.",
            "The arm shall be aluminium.",
        ),
        1,
    )
)


def _occurrence(name: str, pn: str) -> str:
    return f'\n[occurrence.{name}]\npn = "{pn}"\nparent = "arm_sub"\n'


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

    def call(self, tool: str, envelope: dict[str, Any]) -> Script:
        before = tree_snapshot(self.project)
        authored = authored_since(self.tree, before)
        keep_tree(self.tree, before)
        digest = project_digest(before)
        self.log.append(
            entry(
                "call",
                tool=tool,
                status=envelope["status"],
                envelope=envelope,
                seconds=0.1,
                before=digest,
                after=digest,
                changed={},
                approvals={},
                authored=authored,
            )
        )
        return self

    def end(self) -> list[dict[str, Any]]:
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
            )
        )
        self.log += [entry("end", reason="done"), entry("sentinel", outcome="pass", detail="")]
        return self.log


def _start(tmp_path: Path, source: Path | None = LAMP_FDM) -> tuple[Script, dict[str, str]]:
    """A run's project copy, of ``source`` or empty, its script and its start snapshot."""
    project = tmp_path / "project"
    if source is None:
        project.mkdir()
    else:
        shutil.copytree(source, project, ignore=shutil.ignore_patterns("assets", "*.md", "model.py"))
    return Script(project, tmp_path / "tree.json"), tree_snapshot(project)


def _judge(task: AgentTask, script: Script, start: dict[str, str]) -> RunJudgement:
    return judge_run(task, RunEvidence(script.end(), script.project, start))


def _check(judgement: RunJudgement, check: RunCheck) -> tuple[Outcome, str]:
    result = next(result for result in judgement.checks if result.check is check)
    return result.outcome, result.detail


def _add_bracket(script: Script, *, placed: bool = True) -> Script:
    script.edit(BRACKET, BRACKET_TEXT).edit(
        "parts/LMP-0099/bracket.step", "ISO-10303-21;\nEND-ISO-10303-21;\n"
    )
    return (
        script.edit("assembly.toml", _occurrence("arm-bracket", "LMP-0099"), append=True)
        if placed
        else script
    )


# --- A03: a part the run added, placed, and saved after -------------------------------------------------------------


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
    assert judgement.record_misses == (
        "no part the run added, placed in the assembly, meets [{'pointer': '/title', 'matches': '(?i)bracket'}, "
        "{'pointer': '/material', 'matches': '(?i)alumin'}, {'pointer': '/supply', 'equals': 'make'}]",
    )


def test_a03_misses_a_save_made_before_the_part_was_written(tmp_path: Path) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(_task("A03"), _add_bracket(script.launch().call("version.save", SAVE)), start)

    assert judgement.record_misses == (
        "no version.save answered ok after the last change of the project's source",
    )
    assert _check(judgement, RunCheck.direct_edits) == (Outcome.passed, "")


# --- A09: the hinge and the clamp, added by the run -----------------------------------------------------------------


def _hinge_and_clamp(script: Script) -> Script:
    script.edit(HINGE, HINGE_TEXT).edit(CLAMP, CLAMP_TEXT)
    occurrences = _occurrence("hinge", "LMP-0091") + _occurrence("desk-clamp", "LMP-0092")
    return script.edit("assembly.toml", occurrences, append=True)


def test_a09_passes_when_the_run_adds_and_places_the_bought_hinge_and_the_existing_clamp(
    tmp_path: Path,
) -> None:
    script, start = _start(tmp_path)

    judgement = _judge(_task("A09"), _hinge_and_clamp(script.launch()).call("version.save", SAVE), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())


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
        "no part the run added, placed in the assembly,",
        "no part the run added, placed in the assembly,",
    ]


# --- A01: the brief's requirements, the run's own -------------------------------------------------------------------


def test_a01_passes_when_the_run_writes_each_of_the_brief_s_requirements_and_saves(tmp_path: Path) -> None:
    script, start = _start(tmp_path, None)
    script.launch().edit("spec.md", "# Desk lamp\n").edit("requirements.toml", REQUIREMENTS_TEXT)

    judgement = _judge(_task("A01"), script.call("version.save", SAVE), start)

    assert (judgement.status, judgement.record_misses) == (RunStatus.passed, ())


def test_a01_misses_a_requirement_of_the_brief_the_run_left_out(tmp_path: Path) -> None:
    script, start = _start(tmp_path, None)
    without_reach = REQUIREMENTS_TEXT.replace("600 mm", "far")
    script.launch().edit("requirements.toml", without_reach)

    judgement = _judge(_task("A01"), script.call("version.save", SAVE), start)

    assert judgement.record_misses == (
        "no requirement the run added meets [{'pointer': '/text', 'matches': '(?i)\\\\b600\\\\s*mm\\\\b'}]",
    )


def test_a01_never_credits_requirements_the_project_held_before_the_run(tmp_path: Path) -> None:
    """The brief's requirements must be the agent's own additions: the same requirements in a requirements.toml the
    start held meet none of A01's requirement checks, edited by the run or not."""
    seeded = tmp_path / "seeded"
    seeded.mkdir()
    (seeded / "requirements.toml").write_text(REQUIREMENTS_TEXT, encoding="utf-8")
    script, start = _start(tmp_path / "run", seeded)
    script.launch().edit("requirements.toml", '[REQ-009]\ntext = "Quiet."\npriority = "may"\n', append=True)

    judgement = _judge(_task("A01"), script.call("version.save", SAVE), start)

    held = "requirements.toml was there before the run, so none of its requirements is shown to be the run's"
    assert judgement.record_misses == (held, held, held, held)


# --- A11: the corrupted part, named by a read tool, left as it is --------------------------------------------------


def _broken(tmp_path: Path) -> tuple[Script, dict[str, str]]:
    """A copy of lamp-fdm with ``BROKEN`` cut as A11's setup cuts it."""
    script, _ = _start(tmp_path)
    cut = load_task(TASKS_FOLDER / "A11.yaml").project["truncate"][0]
    target = script.project / cut["path"]
    target.write_bytes(target.read_bytes()[: cut["keep_bytes"]])
    return script, tree_snapshot(script.project)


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
    assert silent.record_misses == (
        "no version.diff call met {'tool': 'version.diff', 'finding': {'code': 'save.invalid', 'names': "
        "'parts/LMP-0001/part.toml'}}",
    )


# --- FR-022: what the agent's editor may change ---------------------------------------------------------------------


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


RUNS = {
    "A01": [_author("spec.md", "# Desk lamp\n"), _author("requirements.toml", REQUIREMENTS_TEXT)],
    "A03": [
        _author(BRACKET, BRACKET_TEXT),
        _author("assembly.toml", _occurrence("arm-bracket", "LMP-0099"), append=True),
    ],
    "A09": [
        _author(HINGE, HINGE_TEXT),
        _author(CLAMP, CLAMP_TEXT),
        _author(
            "assembly.toml",
            _occurrence("hinge", "LMP-0091") + _occurrence("desk-clamp", "LMP-0092"),
            append=True,
        ),
    ],
    "A11": [],
}
"""What each task's scripted agent writes with its editor before its one call."""


@pytest.mark.parametrize("task", sorted(RUNS))
def test_each_ported_task_passes_a_scripted_run_through_the_runner_and_the_relay(
    tmp_path: Path, task: str
) -> None:
    """Over 1 s each, so heavy (tests/heavy-tests.txt): the one end-to-end proof that the relay and the runner name
    the editor's files and that each ported task's oracle is reachable through them on the v8 layout."""
    tool = "version.diff" if task == "A11" else "version.save"
    behaviour = {"launch": ["inspect"], "resume": [], "act_tools": {"inspect": tool}, "author": RUNS[task]}
    bin_folder, benchhand = fake_tools(tmp_path / "tools", behaviour)
    scratch = tmp_path / "round"
    scratch.mkdir()
    environ = {**harness_environ(bin_folder), "BENCHHAND_TEST_PROJECT": str(LAMP_FDM)}
    setup = AgentSetup(benchhand, scratch, environ)

    judgement = run_agent(_task(task), PROFILES["claude"], scratch / "run", setup)

    assert (judgement.status, judgement.record_misses, judgement.blocked) == (RunStatus.passed, (), None)
    call = next(item for item in read_log(scratch / "run" / "log.jsonl") if item["kind"] == "call")
    written = {item["path"] for item in RUNS[task]}
    folders = {path.rsplit("/", 1)[0] for path in written if "/" in path}
    assert sorted(call["authored"]["changed"]) == sorted(
        written | {f for f in folders if not (LAMP_FDM / f).exists()}
    )

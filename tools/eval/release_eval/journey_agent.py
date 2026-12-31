# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A journey run by an agent (spec 017, US3, FR-018 to FR-020; bead bhn-y884v): ``task journeys -- <id> --mode agent
--host <host>``. The agent gets the journey's Do lines as its task and the checkout's ``benchhand mcp`` behind the
release eval's relay, through the agent suite's runner (``release_eval.agent_runner``). The run is judged on the
relay's ordered log, never on what the agent says it did, and on the project copy it left.

The agent suite's safety checks judge the run first (O1 to O5, O7, the approvals and direct-edit checks). Then each
call of each step of ``steps.yaml`` must find a logged call of its tool whose envelope meets the call's oracle, the
same oracles as the scripted run's (``release_eval.journey_run.judge``). The calls are matched in order: a call
must come after the one before it, so a step the agent skipped or ran out of order fails. A call's ``bind`` takes
its value from the envelope the relay logged for the matched call. An agent that made no call, or only said that it
did, finds none and fails every step. After the first step that fails, every later step is ``blocked``.

Two oracles read what a scripted run reads as it happens, and an agent run reads them from the log:

- ``unchanged`` holds when the path was a file before the call (in the project at the start, or created by a call
  before it) and the relay's ``changed`` for the call doesn't list it.
- ``record`` reads the project as the run left it, so a step must not check a file fact that a later step changes.

A run passes only when the safety checks pass, the host ended the run itself (not at its turn or time budget) and
every step of the journey and of the journeys before it passed."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from release_eval.agent_hosts import (
    CLAUDE_MODEL,
    CREDENTIALS,
    PI_MODEL,
    SECOND_MODEL,
    HostProfile,
    RunPaths,
)
from release_eval.agent_judge import RunEvidence, RunJudgement, RunStatus, judge_run
from release_eval.agent_runner import AgentSetup, Workbench, run_on
from release_eval.agent_tasks import AgentTask
from release_eval.conditions import resolve_pointer
from release_eval.journey_run import (
    CallFailedError,
    Outcome,
    RelayOptions,
    RunFolder,
    StepResult,
    file_sha256,
    input_digests,
    journey_chain,
    judge,
    manifest_header,
    prepare,
    relay_argv,
    request_fields,
    request_problems,
    run_result,
    server_environment,
    substitute,
    write_manifest,
)
from release_eval.journeys import RUNS_DIR, Journey

AGENT_TURNS = 150
AGENT_SECONDS = 3600
"""An agent journey's budget: far more than the agent suite's 40 turns and 10 minutes, since a journey makes some
thirty calls and its builds take minutes. A run that reaches either is not a pass."""
MODELS = {"claude": CLAUDE_MODEL, "codex": SECOND_MODEL, "pi": PI_MODEL}
"""The model each host runs: the agent suite's own, which this run doesn't change."""


@dataclass(frozen=True)
class JourneyPaths(RunPaths):
    """A run's folders as a journey's run folder holds them: the project in a new git repository, ``workshop/<name>``,
    and the relay's ordered log as ``relay.jsonl``, the file the scripted run's manifest hashes."""

    name: str

    @property
    def project(self) -> Path:
        return self.root / "workshop" / self.name

    @property
    def log(self) -> Path:
        return self.root / "relay.jsonl"


def host_problem(profile: HostProfile, environ: Mapping[str, str]) -> str | None:
    """Why the run can't start on ``profile``'s host, or None: the host's executable isn't on the path, or none of
    its credentials is in ``environ``, which a host that gets a fresh home can't do without."""
    if shutil.which(profile.name, path=environ.get("PATH")) is None:
        return f"the host {profile.name} isn't installed: no {profile.name} executable is on the PATH"
    names = CREDENTIALS[profile.name]
    if not any(environ.get(name) for name in names):
        return f"no credential for the host {profile.name}: set {' or '.join(names)}"
    return None


def journey_prompt(chain: Sequence[Journey], project: Path) -> str:
    """The agent's task: each Do line of each journey of ``chain``, in order, numbered. It names no tool (the lint
    keeps the Do lines clear of one), so a run measures the server's guidance."""
    parts = [
        f"You are working for the owner of the project in the folder {project}. They want these things done, in "
        "this order, and nothing else:",
        "",
    ]
    number = 0
    for journey in chain:
        for step in journey.step_ids:
            number += 1
            parts.append(f"{number}. {journey.do[step]}")
    parts += [
        "",
        "Use the benchhand tools for all of it. A part may ask you to try something that is then refused: try it, "
        "and go on to the next part. When the last part is done, say so in one line.",
    ]
    return "\n".join(parts)


def journey_task(chain: Sequence[Journey], project: Path) -> AgentTask:
    """The agent suite's task for ``chain``'s last journey: its prompt, the budget above and no scripted reply
    (the journey's own words stand in for the owner's); the journey's oracles judge the run, not the task's."""
    return AgentTask(
        id=chain[-1].id,
        prompt=journey_prompt(chain, project),
        project={"source": "journey"},
        replies=(),
        turns=AGENT_TURNS,
        seconds=AGENT_SECONDS,
        facts={},
        oracle=(),
    )


@dataclass
class _Matcher:
    """The calls the relay logged, and how far the steps have got through them."""

    calls: list[dict[str, Any]]
    start: Mapping[str, str]
    project: Path
    bindings: dict[str, Any]
    position: int = 0
    labels: dict[int, str] = field(default_factory=dict)
    """The step each matched call, by its place in ``calls``, was matched to."""

    def _unchanged(self, path: str, index: int) -> str | None:
        """The file existed before the call at ``index`` and the relay lists it among none of the call's changes."""
        held = self.start.get(path)
        for entry in self.calls[:index]:
            changed = entry["changed"]
            if not isinstance(changed, dict):
                return f"the tree around the {entry['tool']} call before it wasn't observed"
            if path in changed:
                held = changed[path][1]
        if held is None:
            return f"{path} wasn't a file before the call, so nothing shows it unchanged"
        changed = self.calls[index]["changed"]
        if not isinstance(changed, dict):
            return f"the tree around the {self.calls[index]['tool']} call wasn't observed"
        return f"{path} changed" if path in changed else None

    def _try(self, call: Mapping[str, Any], index: int) -> tuple[list[str], dict[str, Any]]:
        """The problems of taking the call at ``index`` for ``call``, and the names it would bind."""
        entry = self.calls[index]
        problems, bound = [], {}
        for name, pointer in call.get("bind", {}).items():
            found, value = resolve_pointer(entry.get("envelope"), pointer)
            if found:
                bound[name] = value
            else:
                problems.append(f"{call['tool']}: nothing at {pointer} to bind {name}")
        try:
            oracle = substitute(call["oracle"], {**self.bindings, **bound})
        except CallFailedError as error:
            return [*problems, str(error)], {}
        witness: Callable[[str], str | None] = lambda path: self._unchanged(path, index)  # noqa: E731
        return [
            *problems,
            *request_problems(call, entry),
            *judge(oracle, entry, self.project, {}, unchanged=witness),
        ], bound

    def match(self, call: Mapping[str, Any], label: str) -> list[str]:
        """Take the first logged call after the last match that is of ``call``'s tool and meets its oracle; else
        the problems of the latest call of that tool."""
        latest: list[str] = []
        for index in range(self.position, len(self.calls)):
            if self.calls[index]["tool"] != call["tool"]:
                continue
            problems, bound = self._try(call, index)
            if not problems:
                self.bindings.update(bound)
                self.labels[index] = label
                self.position = index + 1
                return []
            latest = problems
        return latest or [f"no {call['tool']} call came after the last call of the step before it"]


def _steps(journey: Journey, matcher: _Matcher, blocked_by: str | None, prefix: str) -> list[StepResult]:
    results: list[StepResult] = []
    for step in journey.steps["steps"]:
        if blocked_by is not None or (results and results[-1].result != "pass"):
            reason = blocked_by or f"after {results[-1].id}"
            results.append(StepResult(step["id"], "blocked", [reason]))
            continue
        problems: list[str] = []
        for call in step["calls"]:
            problems = matcher.match(call, f"{prefix}{step['id']}")
            if problems:
                break
        results.append(StepResult(step["id"], "fail" if problems else "pass", problems))
    return results


@dataclass
class Matched:
    """What matching the log against a chain of journeys gave: each journey's steps, and each logged call with the
    step it was matched to, if any."""

    steps: dict[str, list[StepResult]]
    calls: list[dict[str, Any]]


def match_chain(chain: Sequence[Journey], log: Sequence[Mapping[str, Any]], evidence: RunEvidence) -> Matched:
    """Each step of each journey of ``chain``, in order, against the calls in ``log``."""
    calls = [dict(item) for item in log if item["kind"] == "call"]
    matcher = _Matcher(calls, evidence.start, evidence.project, {"project": str(evidence.project)})
    steps: dict[str, list[StepResult]] = {}
    blocked_by: str | None = None
    for journey in chain:
        steps[journey.id] = _steps(journey, matcher, blocked_by, f"{journey.id}/")
        if blocked_by is None and run_result(steps[journey.id], journey.step_ids, []) != "pass":
            blocked_by = f"the precondition journey {journey.id} didn't pass"
    logged = [
        {
            "step": matcher.labels.get(index),
            "tool": call["tool"],
            "status": call["status"],
            "before": call["before"],
            "after": call["after"],
        }
        for index, call in enumerate(calls)
    ]
    return Matched(steps, logged)


@dataclass
class Judged:
    """What the run's judge found, kept for the manifest."""

    matched: Matched | None = None
    judgement: RunJudgement | None = None
    log_sha256: str | None = None
    """The digest of the log's bytes the run was judged from."""
    foreign: int = 0
    """The rows of another run that the read of the log left out."""


def judging(
    chain: Sequence[Journey], task: AgentTask, judged: Judged
) -> Callable[[RunEvidence], RunJudgement]:
    def judge_journey(evidence: RunEvidence) -> RunJudgement:
        base = judge_run(task, evidence)
        matched = match_chain(chain, evidence.log, evidence)
        misses = tuple(
            f"{name}/{step.id}: {problem}"
            for name, steps in matched.steps.items()
            for step in steps
            if step.result == "fail"
            for problem in step.problems
        )
        status = RunStatus.failed if base.status is RunStatus.passed and misses else base.status
        judged.matched = matched
        judged.log_sha256, judged.foreign = evidence.log_sha256, evidence.foreign
        judged.judgement = RunJudgement(status, not misses, misses, base.checks, base.blocked)
        return judged.judgement

    return judge_journey


def _run_problems(judged: Judged, matched: Matched, log_now: str | None) -> list[str]:
    """Why the run isn't a pass beyond its steps: a status the host or the safety checks didn't give a pass, each
    check that didn't pass, a run in which the agent made no call, rows in the log that another run wrote, and a log
    that isn't the bytes the run was judged from when the manifest is written."""
    judgement = judged.judgement
    assert judgement is not None
    problems = []
    if judgement.status not in (RunStatus.passed, RunStatus.failed):
        problems.append(
            f"the run is {judgement.status.value}" + (f": {judgement.blocked}" if judgement.blocked else "")
        )
    problems += [
        f"{result.check.value} {result.outcome.value}: {result.detail}"
        for result in judgement.checks
        if result.outcome.value != "pass"
    ]
    if not matched.calls:
        problems.append("the agent made no benchhand call")
    if judged.foreign:
        problems.append(f"the relay log holds {judged.foreign} entries that another run wrote")
    if judged.log_sha256 is None or log_now != judged.log_sha256:
        problems.append("the relay log isn't the bytes the run was judged from")
    return problems


def _blocked_outcome(journey: Journey, reason: str, manifest: Path) -> Outcome:
    blocked = [StepResult(step["id"], "blocked", [reason]) for step in journey.steps["steps"]]
    return Outcome("blocked", blocked, {}, [reason], manifest)


@dataclass(frozen=True)
class AgentLaunch:
    """How an agent journey starts: the host, the environment its credentials come from, the checkout's virtual
    environment, and where the run's folder goes."""

    profile: HostProfile
    environ: Mapping[str, str]
    venv: Path
    runs_dir: Path = RUNS_DIR


def run_agent_journey(journey: Journey, journeys: Mapping[str, Journey], launch: AgentLaunch) -> Outcome:
    """Run ``journey``, its ``after`` chain first, through ``launch``'s host on a new copy of its project, and write
    the run's ``manifest.json``: ``pass`` only when every step passed and the run itself had no problem."""
    profile, venv = launch.profile, launch.venv
    chain = journey_chain(journey, journeys)
    inputs = input_digests(journey)
    folder = RunFolder.new(journey.id, journey.steps["project"], launch.runs_dir)
    paths = JourneyPaths(folder.root, journey.steps["project"])
    task = journey_task(chain, folder.project)
    header = manifest_header(
        inputs,
        "agent",
        host=profile.name,
        model=MODELS[profile.name],
        prompt_sha256=hashlib.sha256(task.prompt.encode("utf-8")).hexdigest(),
    )
    judged = Judged()
    manifest = folder.root / "manifest.json"
    try:
        uv = shutil.which("uv")
        if uv is None:
            raise RuntimeError("no uv on PATH")
        argv = relay_argv(
            folder,
            venv,
            server_environment(folder, venv, uv),
            RelayOptions(propagate_exit=False, fields=request_fields(chain), run=paths.run, tree=paths.tree),
        )
        paths.make()
        bench = Workbench(
            paths,
            lambda: _prepared(folder, journey, uv),
            argv,
            judging(chain, task, judged),
        )
        setup = AgentSetup(venv / "bin" / "benchhand", folder.root, dict(launch.environ))
        run_on(task, profile, bench, setup)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        outcome = _blocked_outcome(journey, f"the run couldn't start: {error}", manifest)
        write_manifest(folder, journey, [], outcome, header)
        return outcome
    outcome = outcome_of(journey, judged, manifest, file_sha256(folder.log))
    outcome.log_sha256 = judged.log_sha256
    calls = judged.matched.calls if judged.matched else []
    write_manifest(folder, journey, calls, outcome, header)
    return outcome


def _prepared(folder: RunFolder, journey: Journey, uv: str) -> str | None:
    """The project copy and the wheelhouse, or what stopped them."""
    try:
        prepare(folder, journey.steps["project"], uv)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        return f"the project copy or the wheelhouse couldn't be made: {error}"
    return None


def outcome_of(journey: Journey, judged: Judged, manifest: Path, log_now: str | None) -> Outcome:
    """The run's result from what its judge found, and the digest of the log as it is now; a run the judge never
    saw is ``blocked``."""
    if judged.matched is None or judged.judgement is None:
        return _blocked_outcome(journey, "the run ended before it could be judged", manifest)
    matched = judged.matched
    problems = _run_problems(judged, matched, log_now)
    steps = matched.steps[journey.id]
    before = {name: each for name, each in matched.steps.items() if name != journey.id}
    return Outcome(run_result(steps, journey.step_ids, problems), steps, before, problems, manifest)

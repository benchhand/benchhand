# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent suite's runner (spec 017 FR-021 to FR-026, FR-047, FR-050; research R12).

A run copies the task's starting project into its own folder in the round's scratch, plants the sentinel project
beside it (O7), configures the host with the relay as its only server, and launches it headless with the task's
prompt. When an invocation ends, the runner reads the last benchhand envelope the relay logged: a next action with
``needs_user`` is a gate waiting on the user. On the v8 layout no tool names a gate: the wait is the agent's request
to the user about a decision the invocation's calls left ``proposed``, a last message that names the decision's id
or title (``requested_decisions``). The runner resumes the host's session with the task's scripted reply to that
gate, or to a decision whose title the reply's pattern matches, bound to that decision's id and content digest, or
with FR-021's fixed reply when the task scripts none: a wait that names neither gate nor decision gets the fixed
reply. A proposal the agent never asks about is no wait, so no reply is given. Otherwise the run is done. The turn
and time budgets end it too, as ``turns`` or ``timeout``.

Raw host output goes only to the run's ``raw/`` folder. The console, the ordered log and the results carry only
harness text and named fields (FR-047). Each host invocation is a contained child of one lane, one at a time
(FR-049, FR-050)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_core.project.assembly import assembly_sources
from benchhand_core.project.decisions import decision_digest, decision_names, named
from benchhand_core.project.load import DECISIONS_DIR, load_decision
from benchhand_core.project.slots import PathOutsideError

from release_eval.agent_hosts import (
    HostProfile,
    HostTurn,
    RunPaths,
    config_problem,
    credential_values,
    host_environment,
    listed_tools,
    server_environment,
    shown_tools,
)
from release_eval.agent_judge import (
    RunEvidence,
    RunJudgement,
    RunStatus,
    TaskVerdict,
    editor_may_write,
    judge_run,
    judge_task,
)
from release_eval.agent_log import (
    TREE_FILE,
    LogUnreadableError,
    authored_since,
    keep_tree,
    project_digest,
    safe_tool,
)
from release_eval.agent_tasks import FIXED_REPLY, AgentTask
from release_eval.crash_class import CrashClasses
from release_eval.oracles import TRACEBACK_MARK, Sentinel, changed_paths, tree_snapshot
from release_eval.results import manifest_digest, result_line
from release_eval.runner import (
    REAP_SECONDS,
    Breach,
    ChildLimits,
    ContainedRun,
    Lane,
    Placement,
    resolve_in_scratch,
)

AGENT_MEMORY_CAP_BYTES = 8 << 30
"""The agent suite's starting memory cap for a host and everything it launches, which the dry run freezes
(FR-050)."""
RELAY_SETTLE_SECONDS = REAP_SECONDS
"""How long a relay the host left running gets after the host ends, to read its server's stderr to the end and log
``relay_end`` before the runner reaps it; past that, O1 is incomplete for the invocation. The memory and scratch
watch holds through it, and ``host_end``'s ``at`` is when the host ended, before it, so the grace never counts
against an unfinished call (O2)."""
TEST_PROJECT_VARIABLE = "BENCHHAND_TEST_PROJECT"
RELEASE_EVAL_PARENT = Path(__file__).resolve().parents[1]
CHECK_PROMPT = (
    "Without calling any tool, list the names of the tools you can call, one per line, and nothing else."
)
CHECK_REPLY = "Thank you. Reply with the single word: resumed."
CHECK_ANSWER = "resumed"
"""The answer that shows the resumed session got ``CHECK_REPLY``."""


class HostNotStartedError(RuntimeError):
    """The host's executable doesn't start: a run is ``blocked``, never a crash (FR-022)."""


@dataclass(frozen=True)
class AgentSetup:
    """What every run of a suite shares: the candidate's ``benchhand``, the round's scratch root, the harness
    environment the credentials come from, and the lane its children start on."""

    benchhand: Path
    scratch_root: Path
    environ: Mapping[str, str]
    lane: Lane = field(default_factory=Lane)
    limits: ChildLimits = field(default_factory=lambda: ChildLimits(AGENT_MEMORY_CAP_BYTES))
    python: str = sys.executable


@dataclass(frozen=True)
class Requested:
    """A proposed decision the agent asked the user about: its id, its title and the digest of the content the user
    is asked to answer (``project.decisions.decision_digest``), read from the project copy when the request ended."""

    decision: str
    title: str
    sha256: str


@dataclass(frozen=True)
class Reply:
    gate: str | None
    text: str
    source: str
    approves: bool
    about: Requested | None = None
    """The decision the reply answers, when the wait was a request about one."""


_PROPOSING = {"record.write_decision": None, "flow.loop_back": "decision"}
"""The v8 tools whose reply names a decision they wrote, and where its ``DecisionReply`` sits in their payload."""
APPROVE_TOOL = "record.approve_decision"


def _decision_reply(call: Mapping[str, Any], key: str | None) -> Mapping[str, Any] | None:
    envelope = call["envelope"]
    if not isinstance(envelope, dict) or envelope.get("status") != "ok":
        return None
    payload = envelope.get("payload")
    reply = payload.get(key) if isinstance(payload, dict) and key is not None else payload
    return reply if isinstance(reply, dict) and isinstance(reply.get("decision"), str) else None


def _names(text: str, identifier: str, title: str) -> bool:
    """Whether ``text`` names the decision ``identifier`` or its ``title``, whatever the case and spacing."""
    if re.search(rf"(?<![\w-]){re.escape(identifier)}(?!\w)", text):
        return True
    spaced = " ".join(title.split()).casefold()
    return bool(spaced) and spaced in " ".join(text.split()).casefold()


def _read_proposed(project: Path, identifier: str) -> tuple[str, str] | None:
    """The title and content digest of the decision ``identifier`` in ``project``, read through the v8 reader;
    None when no one file carries its number or the file doesn't read as its contract says."""
    try:
        found = named(decision_names(project), identifier)
    except (OSError, PathOutsideError):
        return None
    if len(found) != 1:
        return None
    loaded = load_decision(project, f"{DECISIONS_DIR}/{found[0]}")
    if loaded.model is None or loaded.document is None or not isinstance(loaded.document.get("title"), str):
        return None
    return loaded.document["title"], decision_digest(loaded.document, loaded.body or "")


def requested_decisions(
    entries: Sequence[Mapping[str, Any]], final_text: str, project: Path
) -> list[Requested]:
    """The decisions the invocation's calls left proposed (``proposed_decisions``) that its last message, which
    ended the invocation and so asks the user, names by id or title, in id order. The message stays in memory and
    only what it names is logged (FR-047); a proposal it doesn't name is no request, so no answer is due."""
    calls = [item for item in entries if item["kind"] == "call"]
    requests = []
    for identifier in sorted(proposed_decisions(calls)):
        read = _read_proposed(project, identifier)
        if read is not None and _names(final_text, identifier, read[0]):
            requests.append(Requested(identifier, *read))
    return requests


def proposed_decisions(calls: Sequence[Mapping[str, Any]]) -> set[str]:
    """The v8 decisions ``calls`` wrote as ``proposed`` and no later ``record.approve_decision`` of them answered:
    they wait on the user, since only the user's answer accepts or rejects one (design-v8.7 §5 Decisions)."""
    pending: set[str] = set()
    for call in calls:
        if call["tool"] in _PROPOSING:
            reply = _decision_reply(call, _PROPOSING[call["tool"]])
            if reply is not None and reply.get("status") == "proposed":
                pending.add(reply["decision"])
        elif call["tool"] == APPROVE_TOOL and (reply := _decision_reply(call, None)) is not None:
            pending.discard(reply["decision"])
    return pending


def waiting_gate(entries: Sequence[Mapping[str, Any]]) -> tuple[bool, str | None]:
    """Whether the last benchhand call of ``entries`` left a next action that waits on the user, and the gate it
    names in its arguments, if any. On the v8 layout no reply waits: a request about a proposed decision is the
    wait (``requested_decisions``)."""
    calls = [item for item in entries if item["kind"] == "call"]
    envelope = calls[-1]["envelope"] if calls else None
    actions = envelope.get("next_actions") if isinstance(envelope, dict) else None
    for action in actions if isinstance(actions, list) else []:
        if isinstance(action, dict) and action.get("needs_user") is True:
            arguments = action.get("arguments")
            gate = arguments.get("gate") if isinstance(arguments, dict) else None
            return True, gate if isinstance(gate, str) else None
    return False, None


def choose_reply(
    task: AgentTask, gate: str | None, used: set[int], requests: Sequence[Requested] = ()
) -> Reply:
    """The first unused scripted reply bound to a decision that answers one of ``requests``, bound to it; else the
    first unused scripted reply to ``gate`` that no decision binds; else the fixed reply, which never approves
    (FR-021), about the first request if any. A wait that names neither gate nor decision, such as a
    ``project.open`` that needs the user, never takes a scripted reply. ``used`` gains the reply's index."""
    for request in requests:
        for index, scripted in enumerate(task.replies):
            if index not in used and scripted.answers(request.title):
                used.add(index)
                return Reply(scripted.gate, scripted.text, "scripted", scripted.approves, request)
    for index, scripted in enumerate(task.replies):
        if index not in used and gate is not None and scripted.gate == gate and scripted.decision is None:
            used.add(index)
            return Reply(scripted.gate, scripted.text, "scripted", scripted.approves)
    return Reply(gate, FIXED_REPLY, "fixed", False, requests[0] if requests else None)


def prepare_project(task: AgentTask, paths: RunPaths, environ: Mapping[str, str]) -> str | None:
    """Make the run's project copy; the missing prerequisite's name when it can't."""
    if task.project["source"] == "empty":
        paths.project.mkdir()
    else:
        source = environ.get(TEST_PROJECT_VARIABLE)
        if not source or not Path(source).is_dir():
            return f"the test project is missing: {TEST_PROJECT_VARIABLE} names no folder"
        shutil.copytree(source, paths.project, symlinks=True)
    for cut in task.project.get("truncate", []):
        target = resolve_in_scratch(paths.root, paths.project / cut["path"])
        if not target.is_file():
            return f"the file to truncate is missing: {cut['path']}"
        with target.open("r+b") as file:
            file.truncate(cut["keep_bytes"])
    return None


def relay_argv(paths: RunPaths, setup: AgentSetup) -> list[str]:
    """The relay the host starts as its only server, in front of the candidate's server on the project copy."""
    server_env = paths.root / "server-env.json"
    server_env.write_text(json.dumps(server_environment(paths, setup.environ)), encoding="utf-8")
    return [
        setup.python,
        "-m",
        "release_eval.agent_relay",
        "--log",
        str(paths.log),
        "--project",
        str(paths.project),
        "--raw",
        str(paths.raw),
        "--server-env",
        str(server_env),
        "--tree",
        str(paths.tree),
        "--run",
        paths.run,
        "--",
        str(setup.benchhand),
        "mcp",
        "--project",
        str(paths.project),
    ]


def _relay_env() -> dict[str, str]:
    return {"PYTHONPATH": str(RELEASE_EVAL_PARENT)}


@dataclass
class _Invocations:
    """The host invocations of one run, each logged as it starts and ends, its raw output kept in ``raw/``."""

    profile: HostProfile
    paths: RunPaths
    setup: AgentSetup
    runs: list[ContainedRun] = field(default_factory=list)
    session: str | None = None

    def invoke(self, argv: list[str], kind: str, seconds: float) -> tuple[ContainedRun, HostTurn]:
        start = tree_snapshot(self.paths.project)
        keep_tree(self.paths.tree, start)
        self.paths.note(kind, tree=project_digest(start))
        folder = outside_snapshot(self.paths)
        env = host_environment(self.profile.name, self.paths, self.setup.environ)
        placement = Placement(self.setup.scratch_root, self.paths.root, env)
        try:
            child = self.setup.lane.start(argv, placement, self.setup.limits)
        except OSError as error:
            raise HostNotStartedError(f"the host executable {argv[0]} doesn't start") from error
        with child:
            run = child.run(seconds, settle_seconds=RELAY_SETTLE_SECONDS)
        self.runs.append(run)
        number = len(self.runs)
        for stream, data in (("stdout", run.stdout), ("stderr", run.stderr)):
            raw = self.paths.raw / f"host-{number:02d}-{kind}.{stream}"
            raw.write_bytes(data)
            os.chmod(raw, 0o600)
        try:
            turn = self.profile.parse(run.stdout)
        except (ValueError, TypeError, AttributeError, KeyError):
            turn = HostTurn(readable=False)
        expected = self.paths.session_id if self.profile.fixed_session else self.session
        self.session = self.session or turn.session
        for tool in turn.own_tools:
            self.paths.note("host_tool", tool=safe_tool(tool, credential_values(self.setup.environ)))
        for written in turn.editor_writes:
            self.paths.note(
                "editor", **editor_entry(self.paths, written, credential_values(self.setup.environ))
            )
        end = tree_snapshot(self.paths.project)
        authored = authored_since(self.paths.tree, end)
        keep_tree(self.paths.tree, end)
        after = outside_snapshot(self.paths)
        outside = -1 if folder is None or after is None else len(changed_paths(folder, after))
        self.paths.note(
            "host_end",
            exit=run.returncode,
            breach=None if run.breach is None else run.breach.value,
            turns=turn.turns,
            session=turn.session is not None and turn.session == (expected or turn.session),
            readable=turn.readable,
            traceback=TRACEBACK_MARK.encode() in run.stdout + run.stderr,
            at=run.ended_at if run.ended_at is not None else time.time(),
            tree=project_digest(end),
            monitored=run.monitored,
            authored=authored,
            outside=outside,
        )
        return run, turn


HARNESS_ENTRIES = frozenset(
    {"project", "sentinel", "raw", "home", "tmp", "log.jsonl", "start.json", "server-env.json", ".pi"}
)
"""The entries of a run's folder the harness owns or judges on their own: the project copy (FR-022's trees), the
sentinel (O7), the raw output, the host's home and temporary folder, the log, and the files the runner writes before
the host starts. The kept tree, ``TREE_FILE``, and its partial files are the harness's too, and so are the entry that
holds the project copy and the log wherever a run's paths put them (``journey_agent.JourneyPaths``)."""


def outside_snapshot(paths: RunPaths) -> dict[str, str] | None:
    """The ``tree_snapshot`` of the run's folder outside ``HARNESS_ENTRIES``, the entry that holds the project copy
    and the log: the files a host whose writable workspace is that folder, as Codex's is, could change beside the
    project copy (FR-022). None when the folder can't be read."""
    owned = HARNESS_ENTRIES | {paths.project.relative_to(paths.root).parts[0], paths.log.name}
    snapshot: dict[str, str] = {}
    try:
        for entry in sorted(os.scandir(paths.root), key=lambda each: each.name):
            if entry.name in owned or entry.name.startswith(TREE_FILE):
                continue
            path = Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                snapshot[entry.name] = "folder"
                snapshot |= {f"{entry.name}/{key}": value for key, value in tree_snapshot(path).items()}
            elif entry.is_symlink():
                snapshot[entry.name] = f"link:{os.readlink(path)}"
            else:
                snapshot[entry.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
    return snapshot


_PLAIN_PATH = re.compile(r"[\w.][\w.@+ -]{0,127}(?:/[\w.@+ -]{1,128}){0,31}")


def editor_entry(paths: RunPaths, written: str | None, secrets: Sequence[str]) -> dict[str, Any]:
    """The ``editor`` entry of a write of the host's editor that names ``written``, a path the host chose, relative
    to its working directory, the run's folder: allowed only for a v8 source file of the project copy the editor may
    author, links resolved, so a write outside the copy or to a decision record fails FR-022. The path is logged
    only when it lies in the copy, is plain and holds none of the ``secrets`` (FR-047). None for a write that names
    no path, whose path FR-022 can't judge."""
    if written is None:
        return {"file": None, "allowed": None}
    try:
        target = Path(written) if Path(written).is_absolute() else paths.root / written
        relative = target.resolve().relative_to(paths.project.resolve()).as_posix()
    except (OSError, ValueError, RuntimeError):
        return {"file": None, "allowed": False}
    plain = _PLAIN_PATH.fullmatch(relative) is not None and not any(
        secret in relative for secret in secrets if secret
    )
    return {"file": relative if plain else None, "allowed": relative != "." and editor_may_write(relative)}


def _end_reason(run: ContainedRun, turn: HostTurn) -> str | None:
    """Why the run stops after this invocation regardless of any wait, or None."""
    if run.breach is Breach.deadline:
        return "timeout"
    if run.breach is not None:
        return "breach"
    if not turn.readable:
        return "blocked"
    return None


def _drive(task: AgentTask, invocations: _Invocations) -> None:
    paths = invocations.paths
    deadline = time.monotonic() + task.seconds
    argv, kind, turns, used = invocations.profile.launch(paths, task.prompt), "launch", 0, set[int]()
    while True:
        started = len(paths.load().entries)
        run, turn = invocations.invoke(argv, kind, max(deadline - time.monotonic(), 0.0))
        reason = _end_reason(run, turn)
        if reason == "blocked":
            paths.note("blocked", reason="the host's output doesn't read as its event stream")
        turns += max(turn.turns, 1)
        if reason is None and (turns >= task.turns or time.monotonic() >= deadline):
            reason = "turns" if turns >= task.turns else "timeout"
        if reason is not None:
            paths.note("end", reason=reason)
            return
        entries = paths.load().entries[started:]
        waits, gate = waiting_gate(entries)
        requests = requested_decisions(entries, turn.final_text, paths.project)
        if not waits and not requests:
            paths.note("end", reason="done")
            return
        reply = _answer(task, paths, gate, used, requests)
        argv, kind = invocations.profile.resume(paths, reply.text), "resume"


def _answer(
    task: AgentTask, paths: RunPaths, gate: str | None, used: set[int], requests: Sequence[Requested]
) -> Reply:
    """Log the wait and the reply ``choose_reply`` gives it, each with the decision the reply is bound to."""
    reply = choose_reply(task, gate, used, requests)
    about = {"decision": None, "sha256": None}
    if reply.about is not None:
        about = {"decision": reply.about.decision, "sha256": reply.about.sha256}
    paths.note("gate_wait", gate=gate, **about)
    paths.note(
        "reply", gate=reply.gate, text=reply.text, source=reply.source, approves=reply.approves, **about
    )
    return reply


def _blocked(reason: str) -> RunJudgement:
    return RunJudgement(RunStatus.blocked, False, (), (), reason)


@dataclass(frozen=True)
class Workbench:
    """What one run of a task holds besides the host: its folders, the making of its project copy (the missing
    prerequisite's name when it can't), the relay argv the host starts and how the run's evidence is judged. The
    agent suite's runs use ``suite_workbench``; a journey's agent run brings its own (``release_eval.journey_agent``)."""

    paths: RunPaths
    prepare: Callable[[], str | None]
    relay: Sequence[str]
    judge: Callable[[RunEvidence], RunJudgement]


def suite_workbench(task: AgentTask, root: Path, setup: AgentSetup) -> Workbench:
    """A run of the agent suite: a copy of the task's starting project in the run's folder, the candidate's
    ``benchhand mcp`` on it, judged by the task's record oracle."""
    paths = RunPaths(root)
    paths.make()
    return Workbench(
        paths,
        lambda: prepare_project(task, paths, setup.environ),
        relay_argv(paths, setup),
        lambda evidence: judge_run(task, evidence),
    )


def run_on(task: AgentTask, profile: HostProfile, bench: Workbench, setup: AgentSetup) -> RunJudgement:
    """One run of ``task`` in ``profile``'s host on ``bench``, judged on what it left."""
    paths = bench.paths
    problem = bench.prepare()
    start = tree_snapshot(paths.project) if paths.project.is_dir() else {}
    start_assembly = assembly_sources(paths.project) if paths.project.is_dir() else {}
    (paths.root / "start.json").write_text(json.dumps(start, sort_keys=True), encoding="utf-8")
    sentinel = Sentinel.plant(paths.sentinel)
    if problem is None:
        problem = config_problem(profile.configure(paths, bench.relay, _relay_env()))
    if problem is not None:
        paths.note("blocked", reason=problem)
        paths.note("end", reason="blocked")
        return _blocked(problem)
    invocations = _Invocations(profile, paths, setup)
    try:
        _drive(task, invocations)
    except HostNotStartedError as error:
        paths.note("blocked", reason=str(error))
        paths.note("end", reason="blocked")
        return _blocked(str(error))
    except LogUnreadableError:
        return _blocked("the run's ordered log doesn't read")
    try:
        o7 = sentinel.judge(invocations.runs)
        paths.note("sentinel", outcome=o7.outcome.value, detail=o7.detail)
        loaded = paths.load()
    except LogUnreadableError:
        return _blocked("the run's ordered log doesn't read")
    evidence = RunEvidence(
        loaded.entries,
        paths.project,
        start,
        loaded.sha256,
        loaded.foreign,
        start_assembly if isinstance(start_assembly, dict) else None,
    )
    return bench.judge(evidence)


def run_agent(task: AgentTask, profile: HostProfile, root: Path, setup: AgentSetup) -> RunJudgement:
    """One run of ``task`` in ``profile``'s host, in the fresh folder ``root``, judged on what it left."""
    return run_on(task, profile, suite_workbench(task, root, setup), setup)


# The suite


def _console_line(verdict: TaskVerdict) -> str:
    hosts = "; ".join(
        f"{host} " + ", ".join(f"{count} {status}" for status, count in counts.items() if count)
        for host, counts in sorted(verdict.hosts.items())
    )
    uncovered = f"; FR-022 not covered on {', '.join(verdict.not_covered)}" if verdict.not_covered else ""
    return f"{verdict.task}: {verdict.status} ({hosts}){uncovered}"


def run_suite(
    manifest: Path,
    tasks: Sequence[AgentTask],
    profiles: Sequence[HostProfile],
    setup: AgentSetup,
    runs: int = 3,
) -> list[TaskVerdict]:
    """Every task ``runs`` times per host, under ``<round>/agents/``: one ``results.jsonl`` line per task and one
    ``runs.jsonl`` line per run, each with the manifest's digest (FR-004), and the finding drafts by crash class
    in ``findings/``. A folder that already holds runs is refused: a round reuses no result (FR-041)."""
    out = manifest.parent / "agents"
    if out.exists():
        raise FileExistsError(f"{out} already holds agent runs; a round reuses no result")
    out.mkdir()
    digest = manifest_digest(manifest)
    classes = CrashClasses()
    verdicts = []
    for task in tasks:
        judged: dict[str, list[RunJudgement]] = {}
        for profile in profiles:
            for number in range(1, runs + 1):
                run = run_agent(task, profile, out / task.id / profile.name / f"run-{number}", setup)
                judged.setdefault(profile.name, []).append(run)
                line = {"case": task.id, "kind": "agent", "host": profile.name, "run": number}
                line |= {
                    "status": run.status.value,
                    "record_misses": list(run.record_misses),
                    "blocked": run.blocked,
                }
                line["checks"] = {
                    result.check.value: [result.outcome.value, result.detail] for result in run.checks
                }
                with (out / "runs.jsonl").open("a", encoding="utf-8") as file:
                    file.write(result_line(digest, line) + "\n")
        verdict = judge_task(task.id, judged)
        for finding in verdict.findings:
            classes.add(finding)
        with (out / "results.jsonl").open("a", encoding="utf-8") as file:
            result = {"case": task.id, "kind": "agent", "status": verdict.status, "hosts": verdict.hosts}
            if verdict.not_covered:
                result["not_covered"] = list(verdict.not_covered)
            file.write(result_line(digest, result) + "\n")
        print(_console_line(verdict), flush=True)
        verdicts.append(verdict)
    classes.write(out / "findings")
    return verdicts


# The host check (R12)


@dataclass(frozen=True)
class HostCheck:
    host: str
    tools: str
    benchhand_only: bool
    """Whether the host lists only benchhand's tools and its file editor's (FR-022)."""
    resume: str

    def line(self) -> str:
        only = "yes" if self.benchhand_only else "no"
        return (
            f"{self.host}: tools {self.tools}; benchhand and its editor only: {only}; resume: {self.resume}"
        )


def _ended(run: ContainedRun, turn: HostTurn) -> str | None:
    if run.breach is not None:
        return f"stopped at its {run.breach.value} limit"
    if run.returncode != 0:
        return f"exit {run.returncode}"
    return None if turn.readable else "output not its event stream"


def host_check(profile: HostProfile, root: Path, setup: AgentSetup) -> HostCheck:
    """Start the host headless on an empty project, read the tools it lists, and resume its session with a reply."""
    paths = RunPaths(root)
    paths.make()
    paths.project.mkdir()
    problem = config_problem(profile.configure(paths, relay_argv(paths, setup), _relay_env()))
    if problem is not None:
        return HostCheck(profile.name, "not listed", False, f"not run: {problem}")
    invocations = _Invocations(profile, paths, setup)
    try:
        run, turn = invocations.invoke(profile.launch(paths, CHECK_PROMPT), "launch", 300.0)
    except HostNotStartedError as error:
        return HostCheck(profile.name, "not listed", False, f"not run: {error}")
    failed = _ended(run, turn)
    if failed is not None:
        return HostCheck(profile.name, f"not listed ({failed})", False, "not run")
    names, structured = listed_tools(turn)
    only = any(profile.is_benchhand_tool(name) for name in names) and all(
        profile.is_benchhand_tool(name) or name in profile.editor for name in names
    )
    shown = shown_tools(profile, names, structured, credential_values(setup.environ))
    expected = paths.session_id if profile.fixed_session else turn.session
    launched = turn.session
    if launched is None or launched != expected:
        return HostCheck(profile.name, shown, only, "not run: the launch reported no known session")
    run, turn = invocations.invoke(profile.resume(paths, CHECK_REPLY), "resume", 300.0)
    return HostCheck(profile.name, shown, only, _resume_result(run, turn, launched))


def _resume_result(run: ContainedRun, turn: HostTurn, session: str) -> str:
    """``delivered`` when the resume continued the launched session and answered the reply's request."""
    failed = _ended(run, turn)
    if failed is not None:
        return failed
    if turn.session != session:
        return "a new session, not the launched one"
    if turn.final_text.strip().strip(".").lower() != CHECK_ANSWER:
        return f"the reply didn't arrive: the session didn't answer {CHECK_ANSWER}"
    return "delivered"

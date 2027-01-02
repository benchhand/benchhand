# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``debug call`` and a scripted MCP client give one result (spec 009, SC-007, FR-046 to FR-048; critique C5; bead
bhn-ne1a).

The server is spec 014's ``benchhand mcp``. Each tool the server lists is called on both surfaces with the same
arguments from the same project state. The MCP side is ``serve()`` on two pipes, driven by the scripted client of
``test_server_stdio``, started as ``benchhand mcp --project DIR`` starts it. The debug side is
``main(["debug", "call", ...])`` with the same ``--project``, the production path. The tools are those of
``test_server_tools.CASES``, each with its valid call: every Phase 3 tool both surfaces offer, and ``analysis.topopt``,
the server's job tool, and ``sdk.describe``, which are Phase 4.

A case starts from a project its setup makes, through a server that then ends. The project and the user's folders are
then copied, so the two surfaces each run on a folder of their own with the same files, and neither sees the other's
write. What the surfaces give is compared as the whole envelope: its status, verdict, findings, payload, next actions
and provenance. Left out are the project's own paths, the job id, the port of a loopback URL and :data:`PER_CALL`. For a
job tool the MCP side is the starting call followed by the retrieval of the final result (``jobs.result``); the debug
side is the final result its wait prints. A result over spec 008's bound is cut on the MCP surface only, so a case that cut one fails here instead
of comparing a part with a whole."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.edge import Host, build_edge
from benchhand_core.middleware import CallState, Surface, ToolBody
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project import decision_write
from benchhand_core.tools import wiring
from test_server_stdio import Client, host, v8_view
from test_server_tools import (  # noqa: F401 - the module fixtures `opened_project` and `saved_project`
    CASES,
    Call,
    Session,
    _listening,
    _session,
    opened_project,
    saved_project,
)
from wait_support import wait_until

# The child of a fork (write.replay) runs only code the test process has already imported.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")

WAIT_S = 30.0
RUNNING = ("queued", "running")
GUIDANCE = "guidance"
PER_CALL = frozenset(
    {"build_commit", "elapsed_ms", "offset_s", "ref", "seconds", "tag_object", "version_commit"}
)
"""The payload fields that name the call and not its outcome: how long ``env.doctor`` ran, the ids of the commit
and tag object ``version.save`` made, which hash the time of the commit, and the commit and ref of the failed build
``model.build`` attaches, which hold that time and a ULID, and the start and length of each of a build's timed
stages (``stages``, bead bhn-u5t3d)."""
MARK = "<per call>"
PROJECT = "<project>"
JOB = "<job>"
PORT = re.compile(r"(?<=127\.0\.0\.1:)[0-9]+")
"""The port of a loopback URL: ``serve.start`` binds a free one on each call."""
OVER_BUDGET = 200
"""The bound on a call's arguments, in bytes, of the over-budget case: ``chain.max_arguments_bytes`` lowered from its
1 MiB so the case needs no megabyte of text."""


CLOCK = "2026-12-25T00:00:00Z"


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second ``record.approve_decision`` writes into the decision (``approval.at``) is a fixed one, so the digest
    of the file it gives is the same for the two calls, which run in this process a second or more apart."""
    monkeypatch.setattr(decision_write, "utc_now", lambda: CLOCK)


def _calls() -> dict[str, Call]:
    """The call of each tool the server lists. ``result.retrieve`` has no valid call on the debug surface: the handle it
    takes is one of a server session's own store, and a debug run has no store, since it never cuts a result. Its refused
    call (a handle no store holds) is what both surfaces answer alike."""
    calls = {tool: CASES[tool].valid for tool in v8_view()}
    calls["result.retrieve"] = CASES["result.retrieve"].refused
    return calls


CALLS = _calls()


@dataclass(frozen=True)
class Result:
    """What one surface gave: the status of its starting call, and the envelope of the final result."""

    started: str
    final: dict[str, Any]


@dataclass(frozen=True)
class Lane:
    """The two folders of a case, and what a surface needs to run in them."""

    tmp_path: Path
    mcp_folder: Path
    debug_root: Path
    debug_folder: Path
    limits: Mapping[str, int]

    def _names(self) -> dict[str, str]:
        """Both folders by one name: a job the setup made keeps the path of the folder it ran in, on either surface."""
        return {str(self.mcp_folder): PROJECT, str(self.debug_folder): PROJECT}

    def over_mcp(self, tool: str, arguments: dict[str, Any]) -> Result:
        """``tool`` called through the server of ``benchhand mcp --project``, then, for a job, its final result."""
        edge = build_edge(self.mcp_folder, host(self.mcp_folder, self.tmp_path), self.limits, server=True)
        client = Client(edge)
        if tool == "record.approve_decision":  # a server approves only a digest its record.read returned
            decision = next((self.mcp_folder / "decisions").glob(f"{arguments['id']}-*.md"))
            read = client.call("record.read", {"path": decision.relative_to(self.mcp_folder).as_posix()})
            assert read["status"] == "ok", read
        started = client.call(tool, arguments)
        final = started if started["status"] != "pending" else _retrieved(client, started)
        assert client.end_input() == 0
        jobs = [started["job"]["jobId"]] if started.get("job") else []
        return Result(started["status"], _normal(final, self._names(), jobs))

    def over_debug(
        self,
        tool: str,
        arguments: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> Result:
        """``tool`` called through ``debug call --project``: the final envelope is stdout, a job's start is stderr."""
        made = host(self.debug_folder, self.debug_root)
        monkeypatch.setattr(Host, "current", classmethod(lambda _cls: made))
        limits = [word for name, value in self.limits.items() for word in ("--limit", f"{name}={value}")]
        capsys.readouterr()
        argv = [
            "debug",
            "call",
            tool,
            json.dumps(arguments),
            "--json",
            "--project",
            str(self.debug_folder),
            *limits,
        ]
        with pytest.raises(SystemExit):
            main(argv)
        printed = capsys.readouterr()
        final = json.loads(printed.out)
        started = json.loads(printed.err.splitlines()[0]) if printed.err.startswith("{") else final
        jobs = [started["job"]["jobId"]] if started.get("job") else []
        return Result(started["status"], _normal(final, self._names(), jobs))


def _retrieved(client: Client, started: dict[str, Any]) -> dict[str, Any]:
    """The final result of the job ``started`` names, once it has ended: the envelope ``jobs.result`` keeps."""
    job_id = started["job"]["jobId"]
    wait_until(
        lambda: client.call("jobs.status", {"job_id": job_id})["payload"]["status"] not in RUNNING,
        WAIT_S,
        what="the job to end",
    )
    kept = client.call("jobs.result", {"job_id": job_id})
    assert kept["status"] == "ok", kept
    final: dict[str, Any] = kept["payload"]["result"]
    return final


def _normal(envelope: dict[str, Any], paths: Mapping[str, str], jobs: list[str]) -> dict[str, Any]:
    """``envelope`` with each of ``paths`` and ``jobs`` replaced by a name, and each :data:`PER_CALL` field by a mark."""
    assert "truncated" not in envelope, "a result cut over the bound can't be compared with the whole"
    text = json.dumps({key: value for key, value in envelope.items() if key != GUIDANCE})
    for path, name in paths.items():
        text = text.replace(path, name)
    for job in jobs:
        text = text.replace(job, JOB)
    text = PORT.sub("<port>", text)
    normal: dict[str, Any] = _marked(json.loads(text))
    return normal


def _marked(node: Any) -> Any:
    if isinstance(node, dict):
        return {key: MARK if key in PER_CALL else _marked(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_marked(each) for each in node]
    return node


@dataclass(frozen=True)
class Case:
    """A case's lane and the arguments its setup gave."""

    lane: Lane
    arguments: dict[str, Any]


@pytest.fixture
def prepare(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest
) -> Callable[[Call, Mapping[str, int]], Case]:
    """Run the setup of a call on a server that then ends, and copy what it left: the case, with the folder of each
    surface."""

    def make(call: Call, limits: Mapping[str, int]) -> Case:
        opened: Iterator[Session] = _session(tmp_path, call, request)
        session = next(opened)
        arguments = call.arguments(session)
        for _ended in opened:  # the server ends when the generator does
            pass
        debug_root = tmp_path_factory.mktemp("debug")
        shutil.copytree(tmp_path, debug_root, dirs_exist_ok=True)
        inside = session.folder.relative_to(tmp_path.resolve())
        lane = Lane(tmp_path, session.folder, debug_root, debug_root / inside, limits)
        return Case(lane, arguments)

    return make


@pytest.mark.parametrize("tool", [_listening(tool) for tool in v8_view()])
def test_each_tool_gives_the_same_result_over_debug_call_and_mcp(
    tool: str,
    prepare: Callable[[Call, Mapping[str, int]], Case],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    call = CALLS[tool]
    case = prepare(call, {})
    over_mcp = case.lane.over_mcp(tool, case.arguments)
    over_debug = case.lane.over_debug(tool, case.arguments, monkeypatch, capsys)

    assert over_mcp == over_debug
    # a pair that failed alike would agree too: the call must be the one its case names
    assert over_mcp.started == call.status
    if call.status != "pending":
        codes_given = tuple(dict.fromkeys(finding["code"] for finding in over_mcp.final["findings"]))
        assert tuple(code for code in codes_given if not code.startswith("doctor.")) == call.codes


def test_a_job_tool_compares_the_starting_call_and_the_retrieved_result_with_debugs_final_result(
    prepare: Callable[[Call, Mapping[str, int]], Case],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tool = "analysis.topopt"
    case = prepare(CALLS[tool], {})
    over_mcp = case.lane.over_mcp(tool, case.arguments)
    over_debug = case.lane.over_debug(tool, case.arguments, monkeypatch, capsys)

    # both started a job, and both gave its end: the solver the cases' server lacks fails it, with the job's own finding
    assert (over_mcp.started, over_debug.started) == ("pending", "pending")
    assert over_mcp.final["status"] == "error"
    assert [finding["code"] for finding in over_mcp.final["findings"]] == [
        "build.evidence_missing",
        "chain.job.not_succeeded",
    ]
    assert over_mcp == over_debug


def test_an_over_budget_argument_is_refused_with_the_same_finding_over_both_surfaces(
    prepare: Callable[[Call, Mapping[str, int]], Case],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    too_big = Call(
        lambda _session: {"path": "x" * (OVER_BUDGET + 1)}, "error", (codes.VALIDATION_ARGUMENTS_TOO_LARGE,)
    )
    case = prepare(too_big, {"chain.max_arguments_bytes": OVER_BUDGET})
    over_mcp = case.lane.over_mcp("record.read", case.arguments)
    over_debug = case.lane.over_debug("record.read", case.arguments, monkeypatch, capsys)

    assert over_mcp.final["status"] == "error"
    assert [finding["code"] for finding in over_mcp.final["findings"]] == [
        codes.VALIDATION_ARGUMENTS_TOO_LARGE
    ]
    assert over_mcp == over_debug


def test_shared_binding(
    prepare: Callable[[Call, Mapping[str, int]], Case],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``debug call`` runs the tool body the server runs, from the one binding of ``wiring.BODIES``: a body wrapped
    there is the one both surfaces reach, once each, on their own surface, and they give one result.

    The FR-049 read-only subcommands are not in this test. On a v8 project they are retired, and ``model.inspect`` is a
    placeholder: ``benchhand inspect`` over a v8 project gives ``chain.tool.failed``
    (a ``RuntimeError``, "is a placeholder and is never dispatched"), so no body of theirs is shared yet."""
    reached: list[Surface] = []
    real = wiring.BODIES["flow.guide"]

    def counted(inputs: RunInputs) -> ToolBody:
        body = real(inputs)

        def reaching(call: CallState) -> Any:
            reached.append(call.context.surface)
            return body(call)

        return reaching

    monkeypatch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, "flow.guide": counted}))
    case = prepare(CALLS["flow.guide"], {})
    over_mcp = case.lane.over_mcp("flow.guide", case.arguments)
    over_debug = case.lane.over_debug("flow.guide", case.arguments, monkeypatch, capsys)

    assert reached == [Surface.mcp, Surface.debug]
    assert (over_mcp.final["status"], over_mcp.final["payload"]["stage"]) == ("ok", "ground")
    assert over_mcp == over_debug

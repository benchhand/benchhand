# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each tool ``benchhand mcp`` lists, called twice over stdio (bead bhn-axlq1; spec 017, User Story 2).

Each tool has one valid call and one refused call, a case of ``CASES`` each. Both run on the scripted stdio client of
``test_server_stdio`` against the edge ``benchhand mcp`` builds, on a copy of ``tests/fixtures/lamp-fdm`` (or, for
``write.replay``, a project whose restore a kill interrupted), and assert the envelope's structured fields: its status,
the codes of its findings, and the payload fields the tool gives, never a message. The cases are parametrized from the
registry's tools: a tool the server lists that has no entry in ``CASES`` fails the collection of this module, by name.

A call starts from a copy of a project the module made once, not from its own: the lamp opened (``opened_project``),
or, for a call that needs a saved version, saved (``saved_project``). A save takes about 0.8 s. No case changes the
shared projects; the project of the interrupted restore is each call's own.

The jobs the job tools read are the ones ``analysis.topopt`` starts. Those run no provider: the server of these cases
has no solver, so the job ends failed at once, which is its kept result."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from benchhand.cli.edge import build_edge
from benchhand_core.project.ulid import new_ulid
from replay_support import PART, killed_at, planned_at
from test_server_stdio import LAMP_FDM, Client, host, v8_view
from wait_support import wait_until

# The child of a fork (write.replay) runs only code the test process has already imported.
pytestmark = [
    pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning"),
    pytest.mark.eval_smoke,
]

H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
TOPOPT = {"part": "LMP-0001", "size_mm": 5.0, "volume_fraction": 0.4, "filter_radius_mm": 7.5}
PART_FILE = "parts/LMP-0001/part.toml"
WAIT_S = 30.0
RUNNING = ("queued", "running")
UNKNOWN_JOB = "01JH0000000000000000000001"
ARGUMENT_INVALID = "chain.validation.argument_invalid"
BOGUS: dict[str, Any] = {"bogus": 1}
"""An argument no tool takes: the schema refuses it before the tool runs."""

LEFT_OUT = "save.documents_left_out"


@dataclass
class Session:
    """A server started in a project, opened, with the steps the cases build their state from."""

    client: Client
    folder: Path
    version: str | None = None
    """The version the project was saved at when the session started, for a call that starts ``saved``."""

    def ok(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The payload of a call that must have succeeded."""
        envelope = self.client.call(tool, arguments)
        assert envelope["status"] == "ok", envelope
        payload: dict[str, Any] = envelope["payload"]
        return payload

    def machine(self) -> dict[str, Any]:
        return self.ok("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D})

    def saved(self) -> str:
        """The version of the lamp with its printer, saved: the project of a call that starts ``saved`` holds it."""
        assert self.version is not None, "the call doesn't start from the saved project: give it `saved=True`"
        return self.version

    def listed(self) -> dict[str, Any]:
        """The ``version.list`` entry of the saved version: its tag object is what ``version.delete`` binds to."""
        found = [each for each in self.ok("version.list", {})["versions"] if each["version"] == self.saved()]
        assert len(found) == 1, found
        return found[0]

    def decision(self) -> dict[str, Any]:
        return self.ok(
            "record.write_decision",
            {"op_id": new_ulid(), "title": "Pick PETG", "body": "Why.\n", "status": "proposed"},
        )

    def handle(self) -> str:
        """The handle of the rest of a result the server cut: ``version.diff`` of a working tree with more invalid
        parts than its reply holds findings for. ``record.read`` and ``record.list`` give none, since each pages a
        large result itself (beads bhn-j971k, bhn-1xgs0)."""
        for number in range(300):
            part = self.folder / "parts" / f"LMP-{2000 + number:04d}"
            part.mkdir()
            (part / "part.toml").write_text('pn = "x"\n', encoding="utf-8")
        cut = self.client.call("version.diff", {"from": self.saved(), "to": "@working"})
        assert cut["status"] == "ok", cut
        return str(cut["truncated"]["handle"])

    def job(self) -> str:
        """The id of a ``analysis.topopt`` job that has ended."""
        arguments = {"version": self.saved(), "build_job": UNKNOWN_JOB, **TOPOPT}
        started = self.client.call("analysis.topopt", arguments)
        assert started["status"] == "pending", started
        job_id = str(started["job"]["jobId"])
        wait_until(
            lambda: self.ok("jobs.status", {"job_id": job_id})["status"] not in RUNNING,
            WAIT_S,
            what="the job to end",
        )
        return job_id


class Call(NamedTuple):
    """One call and what its envelope holds."""

    arguments: Callable[[Session], dict[str, Any]]
    status: str
    codes: tuple[str, ...] = ()
    """The distinct codes of its findings, in order."""
    payload: Mapping[str, Any] = {}
    """Payload fields and their values: the values the call gives literally."""
    present: tuple[str, ...] = ()
    """Payload fields that must be there, whose value changes from run to run."""
    interrupted: bool = False
    """Whether the project is one whose restore a kill interrupted."""
    saved: bool = False
    """Whether the project is the lamp with its printer, saved (a copy of the module's ``saved_project``)."""


class Case(NamedTuple):
    valid: Call
    refused: Call


def _fixed(arguments: dict[str, Any]) -> Callable[[Session], dict[str, Any]]:
    return lambda _session: arguments


def _invalid(arguments: dict[str, Any] | None = None) -> Call:
    """A call the schema refuses: the arguments are ``BOGUS`` unless given."""
    return Call(_fixed(BOGUS if arguments is None else arguments), "error", (ARGUMENT_INVALID,))


def _after(
    step: Callable[[Session], object], arguments: dict[str, Any]
) -> Callable[[Session], dict[str, Any]]:
    """Arguments given once ``step`` has made the state they need."""

    def build(session: Session) -> dict[str, Any]:
        step(session)
        return arguments

    return build


def _saved(extra: Callable[[str], dict[str, Any]]) -> Callable[[Session], dict[str, Any]]:
    """Arguments built from the version a save of the lamp made."""
    return lambda session: extra(session.saved())


def _topopt(version: Callable[[Session], str]) -> Callable[[Session], dict[str, Any]]:
    return lambda session: {"version": version(session), "build_job": UNKNOWN_JOB, **TOPOPT}


def _job(session: Session) -> dict[str, Any]:
    return {"job_id": session.job()}


UNKNOWN = Call(_fixed({"job_id": UNKNOWN_JOB}), "error", ("jobs.unknown_job",))

PLANE = {"origin": [0, 0, 6], "normal": [0, 0, 1]}
POINT_A = {"point": [0, 0, 0]}
POINT_B = {"point": [0, 0, 25]}


def _model(arguments: Callable[[str], dict[str, Any]]) -> Case:
    """A kernel tool over a version: on the saved lamp, which no session here builds, it finds no geometry
    (``kernel.geometry_missing``), and on a version nothing saved it gives ``build.version_unknown``. The arguments are
    built from the version."""
    return Case(
        Call(_saved(arguments), "error", ("kernel.geometry_missing",), saved=True),
        Call(_fixed(arguments("9.9.9")), "error", ("build.version_unknown",)),
    )


def _approve(session: Session, *, sha256: str | None = None) -> dict[str, Any]:
    written = session.decision()
    read = session.ok(
        "record.read", {"path": written["path"]}
    )  # the server approves a digest its read returned
    return {
        "op_id": new_ulid(),
        "id": written["decision"],
        "decision_sha256": sha256 or read["decision_sha256"],
        "status": "accepted",
        "by": "The owner",
        "channel": "chat",
        "quote": "Yes, PETG",
    }


def _release(_session: Session, version: str) -> dict[str, Any]:
    return {"version": version, "view_sha256": "0" * 64, "by": "The owner", "channel": "chat", "quote": "Yes"}


def _edit(session: Session, *, start: str | None = None) -> dict[str, Any]:
    read = session.ok("record.read", {"path": PART_FILE})
    return {"path": PART_FILE, "start": start or read["sha256"], "text": read["text"].replace("313", "320")}


def _advanced(session: Session) -> dict[str, Any]:
    session.ok("flow.advance", {"op_id": new_ulid(), "to": "intent"})
    return {"op_id": new_ulid(), "stage": "ground", "reason": "The brief changed"}


def _restore(session: Session) -> dict[str, Any]:
    version = session.saved()
    session.ok("record.edit", _edit(session))
    return {"version": version, "op_id": new_ulid()}


CASES: dict[str, Case] = {
    "analysis.topopt": Case(
        Call(_topopt(lambda session: session.saved()), "pending", saved=True),
        Call(_topopt(lambda _session: "0.1.0"), "error", ("build.version_unknown",)),
    ),
    "env.doctor": Case(Call(_fixed({}), "ok", present=("checks",)), _invalid()),
    "flow.advance": Case(
        Call(
            lambda _s: {"op_id": new_ulid(), "to": "intent"},
            "ok",
            payload={"from": "ground", "stage": "intent"},
        ),
        Call(lambda _s: {"op_id": new_ulid(), "to": "specify"}, "refused", ("flow.no_transition",)),
    ),
    "flow.guide": Case(Call(_fixed({}), "ok", payload={"stage": "ground"}), _invalid()),
    "flow.loop_back": Case(
        Call(_advanced, "ok", payload={"direction": "resume", "stage": "ground"}),
        Call(
            lambda _s: {"op_id": new_ulid(), "stage": "specify", "reason": "Too early"},
            "refused",
            ("flow.not_earlier",),
        ),
    ),
    "jobs.cancel": Case(Call(_job, "ok", present=("status",), saved=True), UNKNOWN),
    "jobs.result": Case(Call(_job, "ok", present=("result",), saved=True), UNKNOWN),
    "jobs.status": Case(Call(_job, "ok", payload={"status": "failed"}, saved=True), UNKNOWN),
    "machine.edit": Case(
        Call(
            _after(Session.machine, {"id": "h2d", "fields": {"hotend_max_c": 340}}),
            "ok",
            payload={"id": "h2d", "changed": ["hotend_max_c"]},
        ),
        Call(_fixed({"id": "nosuch", "fields": {"hotend_max_c": 340}}), "error", ("machine.not_found",)),
    ),
    "machine.list": Case(
        Call(_after(Session.machine, {}), "ok", payload={"project": []}, present=("library", "in_use")),
        _invalid(),
    ),
    "machine.new": Case(
        Call(
            _fixed({"process": "fdm", "id": "h2d", "fields": H2D}),
            "ok",
            payload={"id": "h2d", "process": "fdm", "written": True, "missing": []},
            codes=("machine.field_unset",),  # H2D names no materials (bead bhn-cx23l)
        ),
        Call(
            _after(Session.machine, {"process": "fdm", "id": "h2d", "fields": H2D}),
            "refused",
            ("machine.exists",),
        ),
    ),
    "machine.show": Case(
        Call(_after(Session.machine, {"id": "h2d"}), "ok", payload={"id": "h2d", "process": "fdm"}),
        Call(_fixed({"id": "nosuch"}), "refused", ("machine.not_found",)),
    ),
    # The server of these cases has no kernel environment, so the build job ends failed at once, like topopt's. It
    # builds one part: the open's own build of the saved version, of every part, may still run, and a build of the
    # same inputs would follow that job with build.coalesced (bead bhn-2folh).
    "model.build": Case(
        Call(_saved(lambda version: {"version": version, "parts": ["LMP-0001"]}), "pending", saved=True),
        _invalid(),
    ),
    "model.diff": _model(lambda version: {"a": version, "b": version}),
    "model.export": _model(lambda version: {"version": version, "formats": ["stl"]}),
    "model.inspect": _model(lambda version: {"version": version}),
    "model.interference": _model(lambda version: {"version": version}),
    "model.mass_props": _model(lambda version: {"version": version}),
    "model.measure": _model(lambda version: {"version": version, "from": POINT_A, "to": POINT_B}),
    "model.section": _model(lambda version: {"version": version, "plane": PLANE}),
    "project.open": Case(
        Call(_fixed({}), "ok", payload={"source": "working_directory", "read_only": False}),
        Call(lambda s: {"folder": str(s.folder.parent)}, "refused", ("project.session_bound",)),
    ),
    "record.approve_decision": Case(
        Call(_approve, "ok", payload={"decision": "DR-001", "status": "accepted"}),
        Call(lambda s: _approve(s, sha256="0" * 64), "refused", ("decision.unread",)),
    ),
    # No session here builds a version, so a saved version's release is refused as not built: tests/release
    # (benchhand-core) approves an attached build's release.
    "release.approve": Case(
        Call(lambda s: _release(s, s.saved()), "refused", ("release.not_built",), saved=True),
        _invalid({"version": "0.1.0", "view_sha256": "0" * 64, "by": " ", "channel": "chat", "quote": "Yes"}),
    ),
    # A saved version that nothing approved has no pending release: tests/release (benchhand-core) composes one.
    "release.compose": Case(
        Call(lambda s: {"version": s.saved()}, "refused", ("release.not_approved",), saved=True),
        _invalid({"version": ""}),
    ),
    "release.prepare": Case(
        Call(lambda s: {"version": s.saved()}, "refused", ("release.not_built",), saved=True),
        Call(_fixed({"version": "9.9.9"}), "refused", ("release.version_unknown",)),
    ),
    # A saved version that nothing approved has nothing pending: tests/release (benchhand-core) withdraws one.
    "release.withdraw": Case(
        Call(
            lambda s: {"version": s.saved(), "pending_commit": "4" * 40},
            "error",
            ("release.not_pending",),
            saved=True,
        ),
        _invalid({"version": "0.1.0", "pending_commit": "not a commit"}),
    ),
    "record.edit": Case(
        Call(_edit, "ok", present=("path",)),
        Call(lambda s: _edit(s, start="0" * 64), "refused", ("write.conflict",)),
    ),
    "record.list": Case(
        Call(_fixed({}), "ok", present=("files", "total", "complete", "inventory_complete")),
        _invalid({"path": PART_FILE}),
    ),
    "record.read": Case(
        Call(_fixed({"path": PART_FILE}), "ok", payload={"path": PART_FILE}, present=("text", "sha256")),
        Call(_fixed({"path": "parts/LMP-0001/nosuch.toml"}), "error", ("record.missing",)),
    ),
    "record.write_decision": Case(
        Call(
            lambda _s: {"op_id": new_ulid(), "title": "Pick PETG", "body": "Why.\n", "status": "proposed"},
            "ok",
            payload={"decision": "DR-001", "status": "proposed", "created": True},
        ),
        _invalid({"op_id": new_ulid(), "title": "Pick PETG", "status": "nosuch"}),
    ),
    "record.write_exploration": Case(
        Call(
            lambda _s: {
                "op_id": new_ulid(),
                "action": "create",
                "title": "Lamp ideas",
                "question": "Which shade?",
            },
            "ok",
            payload={"exploration": "EX-001", "created": True},
        ),
        _invalid({"op_id": new_ulid(), "action": "create"}),
    ),
    "result.retrieve": Case(
        # The saved lamp's diff against a working tree of 300 invalid parts holds more findings than a reply does, so the
        # retrieve gets the second part, whose findings are the parts' schema errors.
        Call(
            lambda s: {"handle": s.handle()},
            "ok",
            ("record.schema",),
            payload={"tool": "version.diff", "whole_status": "ok", "part": 2},
            saved=True,
        ),
        Call(_fixed({"handle": "0" * 32}), "refused", ("envelope.handle_unknown",)),
    ),
    "sdk.describe": Case(Call(_fixed({}), "ok", present=("sdk_version", "functions")), _invalid()),
    # The version the session's last save made is the one its worktree's head names: tests/project (benchhand-core)
    # deletes an older one.
    "version.delete": Case(
        Call(
            lambda s: {"version": s.saved(), "tag_object": s.listed()["tag_object"]},
            "error",
            ("delete.pending",),
            saved=True,
        ),
        _invalid({"version": "0.1.0"}),
    ),
    "version.diff": Case(
        Call(
            _saved(lambda version: {"from": version, "to": "@working"}),
            "ok",
            payload={"changes": []},
            saved=True,
        ),
        Call(
            _saved(lambda version: {"from": version, "to": "9.9.9"}),
            "error",
            ("version.unknown",),
            saved=True,
        ),
    ),
    # Each case runs on a fresh copy, so serve.status and serve.stop find none running: tests/api/test_serve_tools.py
    # starts, reads and stops one.
    "serve.start": Case(Call(_fixed({}), "ok", payload={"started": True}, present=("url",)), _invalid()),
    "serve.status": Case(Call(_fixed({}), "ok", payload={"running": False, "url": None}), _invalid()),
    "serve.stop": Case(Call(_fixed({}), "ok", payload={"stopped": False}), _invalid()),
    "version.list": Case(Call(_fixed({}), "ok", payload={"versions": [], "previous": None}), _invalid()),
    # The saved lamp, unbuilt and unreleased: its manifest and machine snapshots are the rows that apply.
    "version.verify": Case(
        Call(
            _saved(lambda version: {"version": version}),
            "ok",
            payload={
                "checks": [
                    {"check": "manifest", "verdict": "pass"},
                    {"check": "machines", "verdict": "pass"},
                ],
                "untagged": [],
                "findings": [],
            },
            present=("version", "version_commit"),
            saved=True,
        ),
        Call(_fixed({"version": "9.9.9"}), "error", ("verify.version_unknown",), saved=True),
    ),
    "version.restore": Case(
        Call(_restore, "ok", present=("version",), saved=True),
        Call(lambda _s: {"version": "9.9.9", "op_id": new_ulid()}, "error", ("restore.version_unknown",)),
    ),
    # The lamp fixture's README.md and MAPPING.md lie beside benchhand.toml, outside every capture glob, so each save
    # names them in save.documents_left_out (bead bhn-lnuka).
    "version.save": Case(
        Call(
            _after(Session.machine, {"message": "The lamp", "op_id": new_ulid()}),
            "ok",
            # PR #1818 r1: the lamp's save check that doesn't pass is named, before the left-out documents
            ("save.check_not_passed", LEFT_OUT),
            payload={"version": "0.1.0", "tag": "v0.1.0"},
        ),
        Call(
            lambda _s: {"message": "Again", "op_id": new_ulid()},
            "error",
            ("save.no_change", LEFT_OUT),
            payload={"published": False},
            saved=True,
        ),
    ),
    "write.replay": Case(
        Call(
            _fixed({"direction": "resume"}),
            "ok",
            payload={"direction": "resume", "finished": True},
            interrupted=True,
        ),
        Call(_fixed({"direction": "resume"}), "error", ("write.not_interrupted",)),
    ),
}
"""The tools ``benchhand mcp`` lists, each with its valid call and its refused call."""


def _lacking_cases() -> list[str]:
    """The tools the registry lists that ``CASES`` has no entry for."""
    return [tool for tool in v8_view() if tool not in CASES]


if _lacking_cases():
    pytest.fail(
        f"the tools {_lacking_cases()} have no entry in CASES (test_server_tools.py): give each its valid call "
        "and its refused call",
        pytrace=False,
    )


def _start(folder: Path, tmp_path: Path) -> Session:
    """A server started in the project at ``folder``, and its session."""
    return Session(Client(build_edge(None, host(folder, tmp_path), server=True)), folder)


@pytest.fixture(scope="module")
def opened_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The lamp, opened with ``init`` once for the module: the folder of the test's own host (the project in
    ``lamp-fdm``), which no case changes (each copies it)."""
    root = tmp_path_factory.mktemp("opened")
    folder = root / "lamp-fdm"
    shutil.copytree(LAMP_FDM, folder)
    session = _start(folder.resolve(), root)
    session.ok("project.open", {"init": True})
    assert session.client.end_input() == 0
    return root


@pytest.fixture(scope="module")
def saved_project(opened_project: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    """The lamp with its printer, saved once for the module: the folder of the test's own host (the project in
    ``lamp-fdm``, the printer in the user's library under it), which no case changes (each copies it), and the
    version."""
    root = tmp_path_factory.mktemp("saved")
    shutil.copytree(opened_project, root, dirs_exist_ok=True)
    session = _start((root / "lamp-fdm").resolve(), root)
    session.ok("project.open", {})
    session.machine()
    version = str(session.ok("version.save", {"message": "The lamp", "op_id": new_ulid()})["version"])
    assert session.client.end_input() == 0
    return root, version


def _session(tmp_path: Path, call: Call, request: pytest.FixtureRequest) -> Iterator[Session]:
    """A server started in the project ``call`` starts from and its session, the server ended when it is done."""
    version = None
    if call.interrupted:
        folder = tmp_path / "project"
        folder.mkdir()
        planned = planned_at(folder.resolve())
        killed_at(planned, f"displaced({PART})")
        folder = planned.folder
    elif call.saved:
        source, version = request.getfixturevalue("saved_project")
        shutil.copytree(source, tmp_path, dirs_exist_ok=True)
        folder = (tmp_path / "lamp-fdm").resolve()
    else:
        shutil.copytree(request.getfixturevalue("opened_project"), tmp_path, dirs_exist_ok=True)
        folder = (tmp_path / "lamp-fdm").resolve()
    session = _start(folder, tmp_path)
    session.version = version
    session.ok("project.open", {})
    yield session
    assert session.client.end_input() == 0


@pytest.fixture
def served(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Callable[[Call], Session]]:
    sessions: list[Iterator[Session]] = []

    def start(call: Call) -> Session:
        opened = _session(tmp_path, call, request)
        sessions.append(opened)
        return next(opened)

    yield start
    for opened in sessions:
        for _ in opened:
            pass


def _run(tool: str, call: Call, served: Callable[[Call], Session]) -> None:
    session = served(call)
    envelope = session.client.call(tool, call.arguments(session))
    assert envelope["status"] == call.status, envelope
    codes = tuple(dict.fromkeys(finding["code"] for finding in envelope["findings"]))
    if tool == "env.doctor":  # one finding per check, which depends on the host's tools: only the checks' own
        codes = tuple(code for code in codes if not code.startswith("doctor."))
    assert codes == call.codes
    payload = envelope.get("payload") or {}
    assert {name: payload.get(name) for name in call.payload} == dict(call.payload), payload
    assert [name for name in call.present if name not in payload] == [], payload


LISTENS = frozenset({"serve.start"})
"""The tools whose valid call binds a loopback socket, which the default run blocks: serve.start starts a serve."""


def _listening(tool: str) -> Any:
    return pytest.param(tool, marks=pytest.mark.enable_socket) if tool in LISTENS else tool


@pytest.mark.parametrize("tool", [_listening(tool) for tool in v8_view()])
def test_a_valid_call_to_each_tool_gives_the_result_its_contract_names(
    tool: str, served: Callable[[Call], Session]
) -> None:
    _run(tool, CASES[tool].valid, served)


@pytest.mark.parametrize("tool", v8_view())
def test_a_refused_call_to_each_tool_gives_the_finding_its_contract_names(
    tool: str, served: Callable[[Call], Session]
) -> None:
    _run(tool, CASES[tool].refused, served)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand debug call`` (spec 009, FR-046 to FR-048, research R10; beads bhn-li5a and bhn-mol-rk7c.2).

Each test runs ``main()``, the production path: the edge, the chain on surface ``debug`` and what the process prints.
The ``test_job_*`` tests call a tool that runs as a job and wait for its final result."""

from __future__ import annotations

import io
import itertools
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from benchhand.cli import debug, main
from benchhand.cli import edge as edge_module
from benchhand.cli.edge import Edge, Host
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs import journal as journal_module
from benchhand_core.middleware import Chain, Surface, ToolBody
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.build import RunInputs
from benchhand_core.tools import wiring
from test_cli_exit_codes import _envelope
from test_server_build import (  # noqa: F401 - `_locked`, `served` and `world` are fixtures
    Served,
    World,
    _initialised,
    _locked,
    _no_freecad,
    _ok,
    _save,
    _serve,
    served,
    world,
)

SECRET = "hunter2-SEEDED-SECRET-9f3a"
CHECK_TOOL = "machine.list"
"""A shipped read tool whose body the tests replace; it takes no arguments."""
SURFACE_NAMES = [
    "env.doctor",
    "flow.advance",
    "flow.guide",
    "flow.loop_back",
    "jobs.cancel",
    "jobs.result",
    "jobs.status",
    "machine.edit",
    "machine.list",
    "machine.new",
    "machine.show",
    "model.build",
    "project.open",
    "record.approve_decision",
    "record.edit",
    "record.list",
    "record.read",
    "record.write_decision",
    "record.write_exploration",
    "release.approve",
    "release.compose",
    "release.prepare",
    "release.withdraw",
    "result.retrieve",
    "sdk.describe",
    "serve.start",
    "serve.status",
    "serve.stop",
    "version.delete",
    "version.diff",
    "version.list",
    "version.restore",
    "version.save",
    "version.verify",
    "write.replay",
]
"""The tools the ``debug`` surface offers: every registered tool except the admin ones, and except ``provider.cli``,
which an edge with no provider host, as here outside a project, neither lists nor dispatches."""


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working directory outside a project and a PATH with a ``uv`` of the test's own."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\necho "uv 0.9.7"\n', encoding="utf-8")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


@pytest.fixture
def surfaces(monkeypatch: pytest.MonkeyPatch) -> list[Surface]:
    """The surface of each chain call of the test."""
    seen: list[Surface] = []
    original = Chain.call

    def spy(self: Chain, tool_name: str, raw_arguments: bytes, context: Any) -> Envelope:
        seen.append(context.surface)
        return original(self, tool_name, raw_arguments, context)

    monkeypatch.setattr(Chain, "call", spy)
    return seen


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _stdin(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))


def _replace_body(
    monkeypatch: pytest.MonkeyPatch, body: Callable[[], Envelope], tool: str = CHECK_TOOL
) -> None:
    def factory(_inputs: RunInputs) -> ToolBody:
        return lambda _call: body()

    monkeypatch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, tool: factory}))


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope["findings"]]


def test_a_read_tool_prints_its_envelope_on_stdout_through_the_debug_surface(
    machine: Path, surfaces: list[Surface], capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(["debug", "call", "env.doctor", '{"allow_unsupported": false}', "--json"], capsys)
    envelope = json.loads(out)
    assert (envelope["status"], envelope["provenance"]["tool"]) == ("ok", "env.doctor")
    # no project, so the FEA gate is skipped, and every required check passes or is skipped
    assert envelope["payload"]["status"] == "pass"
    assert (code, envelope["verdict"]) == (0, "pass")
    assert err == "debug call: pass\n"
    assert surfaces == [Surface.debug]

    # the text output shows the payload, and no argument means {}
    code, text, _err = _run(["debug", "call", "env.doctor"], capsys)
    # the findings come before the payload
    assert text.startswith("warning doctor.") and "\nwarning doctor.freecad.warn freecad:" in "\n" + text
    assert (code, json.loads(text[text.index("{\n") :])["status"]) == (0, "pass")


def test_a_dash_reads_the_arguments_from_stdin(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stdin(monkeypatch, b'{"allow_unsupported": false}\n')
    code, out, _err = _run(["debug", "call", "env.doctor", "-", "--json"], capsys)
    envelope = json.loads(out)
    assert (code, envelope["status"], envelope["payload"]["status"]) == (0, "ok", "pass")
    _stdin(monkeypatch, b'{"allow_unsupported": 3}')
    code, out, _err = _run(["debug", "call", "env.doctor", "-", "--json"], capsys)
    assert (code, _codes(json.loads(out))) == (1, [codes.VALIDATION_ARGUMENT_INVALID])


def test_valid_json_just_past_the_bound_on_stdin_gets_the_chains_size_finding(
    machine: Path,
    surfaces: list[Surface],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command reads one byte past the bound, and that prefix is no JSON: it goes to the chain as it is, so the
    finding is the chain's size finding, not ``cli.debug.json_invalid``."""
    valid = json.dumps({"allow_unsupported": False, "pad": "x" * 300}).encode()
    json.loads(valid)
    _stdin(monkeypatch, valid)
    args = ["debug", "call", "env.doctor", "-", "--json", "--limit", "chain.max_arguments_bytes=200"]
    code, out, _err = _run(args, capsys)
    envelope = json.loads(out)
    assert (code, envelope["status"], _codes(envelope)) == (
        1,
        "error",
        [codes.VALIDATION_ARGUMENTS_TOO_LARGE],
    )
    assert surfaces == [Surface.debug]


def test_invalid_json_is_an_error_located_at_the_argument(
    machine: Path, surfaces: list[Surface], capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(["debug", "call", "env.doctor", '{"allow_unsupported": ', "--json"], capsys)
    envelope = json.loads(out)
    [finding] = envelope["findings"]
    assert (code, envelope["status"], finding["code"]) == (1, "error", "cli.debug.json_invalid")
    assert (finding["argument"]["pointer"], finding["subject"]) == ("", "env.doctor")
    assert finding["message"] == (
        "the arguments are not JSON: Expecting value at line 1 column 23, so the call was not made"
    )
    assert err == ""
    assert surfaces == []  # nothing was called

    code, text, _err = _run(["debug", "call", "env.doctor", "nope"], capsys)
    assert (code, text.splitlines()[0].startswith("error cli.debug.json_invalid arguments: ")) == (1, True)


def test_valid_json_that_fails_the_schema_is_spec_011s_finding(
    machine: Path, surfaces: list[Surface], capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(["debug", "call", "env.doctor", '{"allow_unsupported": "yes"}', "--json"], capsys)
    envelope = json.loads(out)
    [finding] = envelope["findings"]
    assert (code, envelope["status"], finding["code"]) == (1, "error", codes.VALIDATION_ARGUMENT_INVALID)
    assert finding["argument"]["pointer"] == "/allow_unsupported"
    assert err == ""
    assert surfaces == [Surface.debug]


@pytest.mark.parametrize("name", ["no.such.tool", "env.setup", "policy.set", "config.set"])
def test_an_unknown_or_admin_name_exits_2_with_the_names_the_surface_offers(
    name: str, machine: Path, surfaces: list[Surface], capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(["debug", "call", name, "{}", "--json"], capsys)
    assert (code, out) == (2, "")
    lines = err.splitlines()
    assert lines[0] == "Usage: benchhand debug call [OPTIONS] TOOL [JSON]"
    offered = [line.strip() for line in lines[3:]]
    assert offered == SURFACE_NAMES
    assert surfaces == []


def test_the_names_offered_are_the_tools_of_the_debug_surface(make_edge: Callable[..., Edge]) -> None:
    """The list the usage error prints is the registry's own view of the surface: ``env.setup`` is a registered tool
    that the ``cli`` surface runs and the ``debug`` surface leaves out, so it is never offered."""
    edge = make_edge(["debug", "call"])
    assert sorted(edge.registry.view(Surface.debug)) == SURFACE_NAMES
    assert {"env.setup", "config.set"} <= set(edge.registry.view(Surface.cli))
    assert not {"env.setup", "config.set"} & set(SURFACE_NAMES)


def test_a_check_whose_obligations_pass_and_are_unknown_is_unknown_and_exits_1(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """IR-085 (FR-006): a verdict of ``unknown`` never passes."""
    _replace_body(
        monkeypatch,
        lambda: build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_, Verdict.unknown])),
    )
    code, out, err = _run(["debug", "call", CHECK_TOOL, "{}", "--json"], capsys)
    envelope = json.loads(out)
    assert (code, envelope["status"], envelope["verdict"]) == (1, "ok", "unknown")
    assert err == "debug call: unknown\n"


def test_a_passing_check_exits_0(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _replace_body(monkeypatch, lambda: build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_])))
    code, out, err = _run(["debug", "call", CHECK_TOOL, "--json"], capsys)
    assert (code, json.loads(out)["verdict"], err) == (0, "pass", "debug call: pass\n")


def test_a_pending_start_with_no_job_service_is_never_taken_for_a_result(
    machine: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fail closed (FR-048): outside a project the run has no job service to wait on, so the ``pending`` start goes
    to stderr, stdout stays empty and the exit code is 1."""
    _replace_body(monkeypatch, lambda: _envelope("pending", job=True))
    code, out, err = _run(["debug", "call", CHECK_TOOL, "{}"], capsys)
    assert (code, out) == (1, "")
    assert json.loads(err.splitlines()[0])["status"] == "pending"
    assert err.splitlines()[1] == debug.JOB_NOT_HELD


def test_debug_arguments_secret_absent(
    machine: Path, private_user_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A secret in the arguments is in no output: not on stdout, not on stderr, and not in the audit file or any
    other file the run wrote, whether the arguments are invalid JSON, fail the schema or name an unknown field."""
    attempts = [
        f'{{"allow_unsupported": {SECRET}',
        f'{{"allow_unsupported": "{SECRET}"}}',
        f'{{"{SECRET}": "{SECRET}"}}',
        f"{SECRET}",
    ]
    printed = ""
    for text in attempts:
        for flag in ([], ["--json"]):
            code, out, err = _run(["debug", "call", "env.doctor", text, *flag], capsys)
            assert code == 1
            printed += out + err
    assert SECRET not in printed
    files = [path for root in (tmp_path, private_user_state) for path in root.rglob("*") if path.is_file()]
    audit = [path for path in files if path.name.endswith(".jsonl")]
    assert audit, "the chain wrote no audit entry, so the scan below would prove nothing"
    assert [path for path in files if SECRET.encode() in path.read_bytes()] == []


# --- a tool that runs as a job (FR-048, bhn-mol-rk7c.2) -------------------------------------------------------------
# The job is a real ``model.build`` of a saved lamp-fdm version, run by the run's own job service on the fixture kernel
# provider of ``test_server_build.py``, through the real chain and its finaliser. Each test is over 1 s (a provider
# process), so they run in the heavy tier.


GENEROUS_WRITER_MS = 120_000
"""The journal's writer wait and hold in a test that runs a real job: contention on a loaded host isn't the test."""


@pytest.fixture
def lamp_build(lamp_project: tuple[World, str], monkeypatch: pytest.MonkeyPatch) -> tuple[World, str]:
    """``lamp_project`` with generous writer limits for the job service ``main()`` opens (``jobs.writer_wait_ms`` and
    ``jobs.writer_hold_ms``), so ordinary load on a CI host doesn't answer ``jobs.journal_busy`` to a start that
    these tests run to its end. ``lamp_project`` keeps the limits the project's settings give."""
    opened = edge_module.project_job_service

    def generous(root: Path, **limits: int | None) -> Any:
        return opened(
            root, **{**limits, "writer_wait_ms": GENEROUS_WRITER_MS, "writer_hold_ms": GENEROUS_WRITER_MS}
        )

    monkeypatch.setattr(edge_module, "project_job_service", generous)
    return lamp_project


@pytest.fixture
def lamp_project(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    monkeypatch: pytest.MonkeyPatch,
    _locked: None,  # noqa: PT019, F811 - the imported fixture: each fixture provider is launched in a built environment
) -> tuple[World, str]:
    """A lamp-fdm project with a saved version no build has built, and ``main()`` run in it with the kernel tools on:
    the world and the version. A build on the fixture providers is whole (``env/lock.txt`` is written), so attach, which
    fails a job on a missing required output, lets it complete."""
    _initialised(world, served)
    saver = _serve(world, world.lamp, served)
    _ok(saver.call("project.open", {}))
    version = _save(saver)
    saver.end()
    made = world.host(world.lamp)
    monkeypatch.setattr(Host, "current", classmethod(lambda _cls: made))
    return world, version


def _audit(lamp: Path) -> list[dict[str, Any]]:
    """Every audit entry of the project, in the order written."""
    folder = lamp / ".benchhand" / "logs" / "audit"
    lines = [line for path in sorted(folder.glob("*.jsonl")) for line in path.read_text().splitlines()]
    return [json.loads(line) for line in lines]


def test_job_completed_prints_final_result(
    lamp_build: tuple[World, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-048: the ``pending`` start is on stderr, the job's final envelope is the only thing on stdout, and the exit
    code is the final envelope's by FR-006."""
    _world, version = lamp_build
    code, out, err = _run(
        ["debug", "call", "model.build", json.dumps({"version": version}), "--json"], capsys
    )
    started = json.loads(err.splitlines()[0])
    final = json.loads(out)
    assert (started["status"], final["status"], code) == ("pending", "ok", 0)
    assert (final["payload"]["job_id"], final["payload"]["version"]) == (started["job"]["jobId"], version)
    assert {row["state"] for row in final["payload"]["parts"]} == {"built"}
    assert err.splitlines()[1:] == ["debug call: ok"]


def test_a_busy_journal_prints_the_busy_refusal_and_its_retry_and_exits_non_zero(
    lamp_project: tuple[World, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """bhn-nx9ff: a start the journal can't take answers ``jobs.journal_busy`` on the default limits, never a
    ``pending`` start: the refusal and the same call to make again are on stdout, stderr holds no ``pending`` line,
    nothing is journaled, and the exit is non-zero (FR-006). Each read of the journal's clock is 10 s after the
    last, so the start transaction is held past the default ``writer_hold_ms`` however fast the host is."""
    opened, version = lamp_project
    ticks = itertools.count(step=10)
    monkeypatch.setattr(journal_module, "time", SimpleNamespace(monotonic=lambda: float(next(ticks))))
    given = {"version": version}

    code, out, err = _run(["debug", "call", "model.build", json.dumps(given), "--json"], capsys)

    final = json.loads(out)
    assert (code, final["status"], _codes(final)) == (1, "error", ["jobs.journal_busy"])
    assert [(each["tool"], each["arguments"]) for each in final["next_actions"]] == [("model.build", given)]
    assert "pending" not in err
    with closing(sqlite3.connect(opened.lamp / ".benchhand" / "jobs.sqlite")) as database:
        assert database.execute("SELECT count(*) FROM jobs").fetchone() == (0,)


def test_job_interrupted_wait_says_the_wait_was_interrupted_and_names_the_job(
    lamp_build: tuple[World, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-048: an interrupt of the wait prints a ``refused`` ``jobs.not_finalised`` on stdout that says the wait was
    interrupted, not that the job was, names the job id and gives ``jobs.result`` of the job as the next action;
    exit 1 by FR-006."""
    _world, version = lamp_build

    def interrupt() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(debug, "_pause", interrupt)
    code, out, err = _run(
        ["debug", "call", "model.build", json.dumps({"version": version}), "--json"], capsys
    )
    final = json.loads(out)
    job_id = json.loads(err.splitlines()[0])["job"]["jobId"]
    assert (code, final["status"], [each["code"] for each in final["findings"]]) == (
        1,
        "refused",
        ["jobs.not_finalised"],
    )
    assert final["findings"][0]["message"].startswith(
        f"the wait for job {job_id} was interrupted, so its result"
    )
    assert "was interrupted and has no result" not in final["reason"]
    assert [(each["tool"], each["arguments"]) for each in final["next_actions"]] == [
        ("jobs.result", {"job_id": job_id})
    ]


def test_job_wait_past_its_bound_is_refused_with_wait_timed_out(
    lamp_build: tuple[World, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A job that is still running when the wait's bound passes, as a keyed retry's attached job of another process
    can be, ends the wait with a ``refused`` ``jobs.wait_timed_out`` that names the job, with ``jobs.status`` of it as
    the next action; exit 1. The long hook deadline in force is 3600 s, so the bound is 3660 s."""
    _world, _version = lamp_build
    running = _envelope("pending", job=True)
    handle = running.job
    assert handle is not None
    _replace_body(monkeypatch, lambda: running, "version.list")
    monkeypatch.setattr(debug, "job_status", lambda _service, _job_id: debug.Answered(handle))
    clock = [0.0]
    monkeypatch.setattr(debug, "_now", lambda: clock[0])
    monkeypatch.setattr(debug, "_pause", lambda: clock.__setitem__(0, clock[0] + 1000.0))
    code, out, err = _run(["debug", "call", "version.list", "--json"], capsys)
    final = json.loads(out)
    assert json.loads(err.splitlines()[0])["job"]["jobId"] == "job-1"
    assert (code, final["status"], [each["code"] for each in final["findings"]]) == (
        1,
        "refused",
        ["jobs.wait_timed_out"],
    )
    assert final["findings"][0]["message"].startswith("job job-1 was still not over after 3660 s")
    assert [(each["tool"], each["arguments"]) for each in final["next_actions"]] == [
        ("jobs.status", {"job_id": "job-1"})
    ]


def test_job_final_result_is_stamped_and_audited(
    lamp_build: tuple[World, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-048, spec 011 FR-062: the final envelope carries the stamp spec 011's finaliser gave it, and the audit log
    holds the call's entry, with the job's id, beside the start's."""
    project, version = lamp_build
    _code, out, err = _run(
        ["debug", "call", "model.build", json.dumps({"version": version}), "--json"], capsys
    )
    job_id = json.loads(err.splitlines()[0])["job"]["jobId"]
    final = json.loads(out)
    assert final["provenance"]["tool"] == "model.build"
    entries = [entry for entry in _audit(project.lamp) if entry["tool"] == "model.build"]
    assert [(entry["status"], entry["job_id"]) for entry in entries] == [("pending", job_id), ("ok", job_id)]
    assert entries[-1]["provenance"] == final["provenance"]

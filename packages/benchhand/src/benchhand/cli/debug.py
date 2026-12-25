# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand debug call TOOL [JSON]`` (spec 009, FR-046 to FR-048; research R10).

The command calls one tool through the chain as an MCP client does, on surface ``debug``, in process and with no
server: the registry is the edge's own, which ``build_chain`` binds to every tool body. The names it offers are
the tools that surface admits, which leaves out each ``admin`` tool (``ToolRegistry.view``). The chain's own refusal of
a name stays the enforcement.

- An unknown name, or an ``admin`` one, is a usage error: nothing on stdout, the names the surface offers on stderr,
  exit 2.
- The arguments are the positional JSON, or standard input when it is ``-``, and ``{}`` when it is left out. Text
  that isn't JSON is the ``error`` envelope with ``cli.debug.json_invalid`` at the arguments, exit 1; the finding
  gives the position of the fault and never the text. Valid JSON goes to ``Chain.call`` as the bytes given, so a
  schema failure or an over-budget argument is spec 011's own finding. Arguments over the chain's bound aren't
  syntax-checked: a prefix of them says nothing of the whole, so the chain's size finding is what is reported.
- The envelope is printed as ``--json`` or text, and the exit code is the mapping's (FR-048).

A tool that runs as a job answers ``pending``. The command prints that envelope on stderr and waits for the job to
end: it asks the run's job service for the job's status until the job is ``succeeded``, ``failed``, ``cancelled`` or
``interrupted``, then calls ``jobs.result`` through the chain, which reads the result spec 011's finaliser stamped and
audited when the job ended. It prints that final envelope on stdout and exits by it (FR-048). A job that ended
``interrupted``, which has no kept result, prints ``jobs.result``'s own answer for it: a ``refused`` envelope with the
call that started the job as its next action. A wait that is interrupted (Ctrl-C) says only that: a ``refused``
``jobs.not_finalised`` that names the job and gives ``jobs.result`` of it as the next action, because the job may still
run, or end ``cancelled`` as the run stops it. A wait that outlasts the job's deadline, which a keyed retry that
attached to another process's running job can reach, is a ``refused`` ``jobs.wait_timed_out`` that names the job and
gives ``jobs.status`` of it. A run with no job service, a start that no job service holds, prints the ``pending``
envelope on stderr, leaves stdout empty and exits 1, so a job's start is never taken for its result."""

from __future__ import annotations

import json
import sys
import time
from typing import Annotated

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import FindingArgument
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus, ReRunCall
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs import Answered, job_status
from benchhand_core.jobs.errors import NotFinalised
from benchhand_core.middleware import JobServiceShuttingDown, JobServiceUnavailable, Surface
from benchhand_core.record.finding import argument, error
from pydantic import ValidationError

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope, render_json

JSON_INVALID = "cli.debug.json_invalid"
USAGE_EXIT = 2
NO_ARGUMENTS = b"{}"
"""The arguments of a call given none: the empty object."""
JOB_NOT_HELD = "debug call: the tool started a job, and this run has no job service to wait for it"
JOB_RESULT_UNREADABLE = "cli.debug.job_result_unreadable"
JOBS_RESULT = "jobs.result"
POLL_SECONDS = 0.05
"""How long the wait for a job sleeps between two asks of its status."""
WAIT_MARGIN_SECONDS = 60.0
"""What the wait for a job allows beyond the job's own deadline, which is the long hook deadline in force
(``providers.long_hook_timeout_s``): the stop of a provider request that passed it, and the finalising that follows."""
WAIT_TIMED_OUT = "jobs.wait_timed_out"
JOBS_STATUS = "jobs.status"
ENDED = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted})
"""The statuses of a job that has ended, which is the end of the wait."""

debug = typer.Typer(no_args_is_help=True, help="Call a tool through the chain, as an MCP client would.")


@debug.callback()
def debug_callback() -> None:
    """Call a tool through the chain, as an MCP client would."""


@debug.command("call")
def debug_call(  # noqa: PLR0913  (each command takes --limit, --project and --json)
    ctx: typer.Context,
    tool: Annotated[str, typer.Argument(metavar="TOOL", help="A tool name the debug surface offers.")],
    arguments: Annotated[
        str | None,
        typer.Argument(metavar="JSON", help="The arguments as JSON, or - for standard input; default {}."),
    ] = None,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Call TOOL with the JSON arguments through the chain, on the debug surface, and print its envelope. A tool
    name that the surface doesn't offer, an admin tool included, exits 2 with the names it does."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(USAGE_EXIT)
    edge.check_project_given(project)
    _require_offered(edge, tool)
    raw = _arguments(edge, arguments)
    invalid = _not_json(edge, tool, raw) if len(raw) <= _bound(edge) else None
    if invalid is not None:
        _leave(edge, invalid, json_output)
    envelope = edge.call(tool, raw, surface=Surface.debug)
    if envelope.status is EnvelopeStatus.pending:
        typer.echo(render_json(envelope), err=True)
        envelope = _final(edge, envelope)
    _leave(edge, envelope, json_output)


def _final(edge: Edge, pending: Envelope) -> Envelope:
    """The final result of the job ``pending`` names, after the wait for its end (FR-048). An envelope with no job, or
    a run with no job service, is no result: the command exits 1 with nothing on stdout."""
    if pending.job is None or edge.runtime is None:
        typer.echo(JOB_NOT_HELD, err=True)
        raise typer.Exit(1)
    job_id = pending.job.job_id
    try:
        ended = _wait_for_end(edge, job_id)
    except KeyboardInterrupt:
        return _interrupted(job_id)
    if not ended:
        return _timed_out(job_id, _wait_limit(edge))
    result = edge.call(JOBS_RESULT, json.dumps({"job_id": job_id}).encode(), surface=Surface.debug)
    return _kept(result) if result.status is EnvelopeStatus.ok else result


def _pause() -> None:
    time.sleep(POLL_SECONDS)


def _now() -> float:
    return time.monotonic()


def _wait_limit(edge: Edge) -> float:
    """The most seconds the wait for a job takes: the job's deadline, the long hook deadline in force, and a margin."""
    return edge.limits.values["providers.long_hook_timeout_s"].value + WAIT_MARGIN_SECONDS


def _wait_for_end(edge: Edge, job_id: str) -> bool:
    """Ask the job service for the job's status, between pauses, until the job ended, which is True; False when the
    job is still not over after ``_wait_limit``. Each ask reaps the job if its work is over, which is what finalises
    it (spec 004). An answer that isn't a status, or a service that is gone, ends the wait: ``jobs.result`` then gives
    the reason."""
    assert edge.runtime is not None  # noqa: S101 - _final checked it
    due = _now() + _wait_limit(edge)
    while True:
        _pause()
        try:
            answer = edge.runtime.jobs.run(lambda service: job_status(service, job_id))
        except (JobServiceUnavailable, JobServiceShuttingDown):
            return True
        if not isinstance(answer, Answered) or answer.handle.status in ENDED:
            return True
        if _now() >= due:
            return False


def _kept(result: Envelope) -> Envelope:
    """The final envelope inside an ``ok`` ``jobs.result``: the one the finaliser kept, as it kept it."""
    payload = result.payload
    kept = payload.get("result") if isinstance(payload, dict) else None
    try:
        return Envelope.model_validate(kept)
    except ValidationError:
        finding = error(
            JOB_RESULT_UNREADABLE,
            JOBS_RESULT,
            "the job's kept result is not an envelope",
            subject=JOBS_RESULT,
        )
        return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _interrupted(job_id: str) -> Envelope:
    """The result of a wait that was interrupted: ``refused`` with ``jobs.not_finalised``. It says the wait was
    interrupted, not that the job was: the job may still run, or end ``cancelled`` as the run stops it. Its next action
    is ``jobs.result`` of the job."""
    message = (
        f"the wait for job {job_id} was interrupted, so its result is unknown: the job may still run, or end cancelled "
        f"as this command stops it; read its result with jobs.result of job {job_id}"
    )
    return _not_waited(NotFinalised.code, message, ReRunCall(tool=JOBS_RESULT, arguments={"job_id": job_id}))


def _timed_out(job_id: str, seconds: float) -> Envelope:
    """The result of a wait past its bound: ``refused`` with ``jobs.wait_timed_out``, and ``jobs.status`` of the job
    as the next action, because the job is not over and may be another process's."""
    message = (
        f"job {job_id} was still not over after {seconds:g} s, so the wait ended: read its status with jobs.status of "
        f"job {job_id}, and its result with jobs.result once it has ended"
    )
    return _not_waited(WAIT_TIMED_OUT, message, ReRunCall(tool=JOBS_STATUS, arguments={"job_id": job_id}))


def _not_waited(code: str, message: str, call: ReRunCall) -> Envelope:
    """A ``refused`` envelope whose one finding is ``code``, and whose next action is ``call``."""
    finding = error(code, JOBS_RESULT, message, subject=JOBS_RESULT)
    action = EnvelopeNextAction(
        tool=call.tool, arguments=dict(call.arguments), reason=message, needs_user=False
    )
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action])
    )


def _leave(edge: Edge, envelope: Envelope, as_json: bool) -> None:
    """Print ``envelope`` and exit with its code."""
    raise typer.Exit(
        print_envelope(envelope, command="debug call", as_json=as_json, home=edge.home, show=_show_payload)
    )


def _show_payload(envelope: Envelope) -> str:
    """The payload of an ``ok`` envelope as indented JSON, so the text output shows what the tool returned."""
    if envelope.payload is None:
        return ""
    return json.dumps(envelope.payload, indent=2) + "\n"


def _require_offered(edge: Edge, tool: str) -> None:
    """A usage error unless the debug surface offers ``tool``: the names it does offer on stderr, nothing on stdout."""
    offered = sorted(edge.registry.view(Surface.debug))
    if tool in offered:
        return
    typer.echo("Usage: benchhand debug call [OPTIONS] TOOL [JSON]", err=True)
    typer.echo("", err=True)
    typer.echo("Error: that name is not a tool the debug surface offers. It offers:", err=True)
    for name in offered:
        typer.echo(f"  {name}", err=True)
    raise typer.Exit(USAGE_EXIT)


def _bound(edge: Edge) -> int:
    """The chain's bound on the argument bytes."""
    return edge.limits.values["chain.max_arguments_bytes"].value


def _arguments(edge: Edge, given: str | None) -> bytes:
    """The argument bytes: the positional text, standard input for ``-``, or the empty object. Standard input is read
    to one byte past the chain's own bound, so a stream with no end can't hold the command, and the chain refuses
    what it is given over the bound."""
    if given is None:
        return NO_ARGUMENTS
    if given == "-":
        return sys.stdin.buffer.read(_bound(edge) + 1)
    return given.encode("utf-8", errors="surrogateescape")


def _not_json(edge: Edge, tool: str, raw: bytes) -> Envelope | None:
    """The ``error`` envelope of ``raw`` when it isn't JSON text, else None. The finding names the position of the
    fault, never the text, and the arguments as a whole."""
    try:
        json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        where = "the arguments are not UTF-8 text"
    except json.JSONDecodeError as fault:
        where = f"the arguments are not JSON: {fault.msg} at line {fault.lineno} column {fault.colno}"
    except (ValueError, RecursionError):
        return None  # JSON the parser can't hold, such as a very deep one: the chain's own bound answers it
    else:
        return None
    schema = edge.registry.schemas(tool).input.id
    finding = argument(
        JSON_INVALID,
        FindingArgument(pointer="", schema_path=schema),
        tool,
        f"{where}, so the call was not made",
    )
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))

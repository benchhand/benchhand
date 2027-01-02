# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs``: ``timing <id>`` (bead bhn-b6npy), where a finished job's time went, and ``watch <id>``, which
follows a job until it ends (bead bhn-ttpum, ``jobs_watch.py``).

The command runs ``jobs.result`` through the chain, on the project folder ``--project DIR`` names or the working
directory, over a read-only lookup of the project's journal, so it reads a job that an earlier ``benchhand mcp`` ran
and never opens a job service, whose start would prune old jobs and delete their kept results. It
prints the handle and the ``timing`` of that answer, never the kept result, as a table or, with ``--json``, as the
envelope whose payload is ``{"job": ..., "timing": ...}``. A job that isn't finished, or isn't known, prints the
refusal ``jobs.result`` gives, and exits as any refused call does."""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.jobs_watch import jobs_watch
from benchhand.cli.output import print_envelope

RESULT_TOOL = "jobs.result"
NOT_REPORTED = "not reported"

jobs = typer.Typer(no_args_is_help=True, help="Follow a job, and read what it did.")


@jobs.callback()
def jobs_callback() -> None:
    """Follow a job, and read what it did."""


jobs.command("watch")(jobs_watch)


def timing_envelope(result: Envelope) -> Envelope:
    """``result``, a ``jobs.result`` answer, with a payload of the job's handle and its timing alone: the kept result
    stays out, as it can be large and holds nothing the timing needs. An answer that isn't ``ok`` is as it is."""
    payload = result.payload
    if result.status is not EnvelopeStatus.ok or not isinstance(payload, dict):
        return result
    return result.model_copy(update={"payload": {"job": payload["job"], "timing": payload["timing"]}})


def _seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f} s"


def _stage_line(stage: dict[str, Any]) -> str:
    detail = f" {stage['detail']}" if stage.get("detail") else ""
    return f"  {stage['stage']}{detail}: {_seconds(stage['seconds'])}, from {_seconds(stage['offset_s'])}"


def _reused(timing: dict[str, Any]) -> str:
    reused = timing.get("cache_reused")
    if reused is None:
        return NOT_REPORTED
    return (
        ", ".join(f"{each['stage']}{' ' + each['detail'] if each.get('detail') else ''}" for each in reused)
        or "nothing"
    )


def timing_text(envelope: Envelope) -> str:
    """The lines of ``envelope``'s timing: the job, its recorded lifecycle times, the span of its timed stages, each top-level stage and the slowest stages."""
    payload: Any = envelope.payload
    job, timing = payload["job"], payload["timing"]
    lines = [
        f"job {job['jobId']} ({job['kind']}, {job['status']})",
        f"created to started (recorded): {_seconds(timing.get('created_to_started_s'))}",
        f"started to finished (recorded, reap included): {_seconds(timing.get('started_to_finished_s'))}",
        f"timed stages span: {_seconds(timing.get('stages_s'))}",
        "top-level stages:",
        *[f"  {each['stage']}: {_seconds(each['seconds'])}" for each in timing["top_level"]],
        "slowest stages:",
        *[_stage_line(each) for each in timing["slowest"]],
        f"cache reused: {_reused(timing)}",
    ]
    return "".join(f"{line}\n" for line in lines)


@jobs.command("timing")
def jobs_timing(
    ctx: typer.Context,
    job_id: Annotated[
        str, typer.Argument(metavar="JOB", help="The id of a finished job, such as a build's.")
    ],
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Show where a finished job's time went: its recorded lifecycle times, each top-level stage of a build and its
    slowest stages. Reads the job's kept result, and writes nothing."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.require_project(project, tool=RESULT_TOOL, as_json=json_output)
    result = edge.call(RESULT_TOOL, json.dumps({"job_id": job_id}).encode())
    raise typer.Exit(
        print_envelope(
            timing_envelope(result),
            command="jobs timing",
            as_json=json_output,
            home=edge.home,
            show=timing_text,
        )
    )

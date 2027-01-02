# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs timing <id>`` (bead bhn-b6npy): where a finished job's time went, read from the project's journal by
a run that is not the one that built it. The tests run ``main()``, the production path. No time is asserted, only the
structure and the order of the stages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.jobs import timing_envelope, timing_text
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.record.finding import error
from test_cli_debug_call import (  # noqa: F401 - the fixtures of the real build the tests read back
    _run,
    lamp_build,
    lamp_project,
    machine,
)
from test_server_build import (  # noqa: F401 - `_locked`, `served` and `world` are fixtures
    TOP_ORDER,
    World,
    _locked,
    _no_freecad,
    served,
    world,
)

TIMING: dict[str, Any] = {
    "queue_wait_s": 1.0,
    "run_s": 12.5,
    "stages_s": 12.0,
    "top_level": [{"stage": "parts", "seconds": 3.0}, {"stage": "process", "seconds": 8.0}],
    "slowest": [
        {"stage": "process", "offset_s": 3.1, "seconds": 8.0},
        {"stage": "request", "detail": "kernel-cadquery kernel/build", "offset_s": 0.1, "seconds": 2.5},
    ],
}


def _result(**timing: Any) -> Envelope:
    job = {"jobId": "job-01", "kind": "model/build", "status": "succeeded"}
    payload = {"job": job, "result": {"big": "x" * 1000}, "timing": {**TIMING, **timing}}
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))


def test_the_printed_envelope_holds_the_handle_and_the_timing_and_no_kept_result() -> None:
    shown = timing_envelope(_result())

    assert shown.payload == {"job": _result().payload["job"], "timing": TIMING}  # type: ignore[index]


def test_a_refusal_prints_as_jobs_result_gave_it() -> None:
    refused = build(
        ResultParts(
            status=EnvelopeStatus.error, findings=[error("jobs.unknown_job", "jobs.result", "no such job")]
        )
    )

    assert timing_envelope(refused) is refused


def test_the_text_lists_the_waits_each_stage_and_says_the_cache_is_not_reported() -> None:
    lines = timing_text(timing_envelope(_result())).splitlines()

    assert lines == [
        "job job-01 (model/build, succeeded)",
        "queue wait: 1.0 s",
        "run: 12.5 s",
        "stages: 12.0 s",
        "top-level stages:",
        "  parts: 3.0 s",
        "  process: 8.0 s",
        "slowest stages:",
        "  process: 8.0 s, from 3.1 s",
        "  request kernel-cadquery kernel/build: 2.5 s, from 0.1 s",
        "cache reused: not reported",
    ]


def test_a_wait_the_job_never_had_prints_a_dash_and_what_the_cache_reused_prints_when_reported() -> None:
    shown = timing_envelope(_result(cache_reused=[{"stage": "part", "detail": "LMP-0001"}]))
    payload: Any = shown.payload
    del payload["timing"]["run_s"]

    text = timing_text(shown)

    assert "run: -\n" in text and text.endswith("cache reused: part LMP-0001\n")


def test_outside_a_project_the_command_is_refused_and_no_job_is_read(
    machine: Path,  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, _err = _run(["jobs", "timing", "job-01", "--json"], capsys)

    envelope = json.loads(out)
    assert (code, envelope["status"], envelope["findings"][0]["code"]) == (
        1,
        "refused",
        "cli.project_required",
    )


def test_a_job_the_journal_never_held_is_unknown(
    lamp_project: tuple[World, str],  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, _err = _run(["jobs", "timing", "job-nope", "--json"], capsys)

    envelope = json.loads(out)
    assert (code, envelope["status"], [each["code"] for each in envelope["findings"]]) == (
        1,
        "error",
        ["jobs.unknown_job"],
    )


def test_a_finished_build_reads_back_its_timing_in_another_run_as_json_and_as_text(
    lamp_build: tuple[World, str],  # noqa: F811 - the imported fixture
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Over 1 s: a real build through a provider process, read back by a second ``main()`` that opens the project's
    journal afresh, as ``benchhand jobs timing`` does after a server ended. Heavy tier (``tests/heavy-tests.txt``)."""
    _world, version = lamp_build
    _code, _out, err = _run(
        ["debug", "call", "model.build", json.dumps({"version": version}), "--json"], capsys
    )
    job_id = json.loads(err.splitlines()[0])["job"]["jobId"]

    code, out, err = _run(["jobs", "timing", job_id, "--json"], capsys)

    envelope = json.loads(out)
    payload = envelope["payload"]
    assert (code, envelope["status"], sorted(payload), err) == (
        0,
        "ok",
        ["job", "timing"],
        "jobs timing: ok\n",
    )
    assert payload["job"]["jobId"] == job_id
    timing = payload["timing"]
    names = [each["stage"] for each in timing["top_level"]]
    assert names == [name for name in TOP_ORDER if name in names] and names[0] == "parts", timing
    assert 0 < len(timing["slowest"]) <= 5 and "cache_reused" not in timing, timing

    code, text, _err = _run(["jobs", "timing", job_id], capsys)

    assert code == 0
    assert text.splitlines()[0] == f"job {job_id} (model/build, succeeded)"
    assert "top-level stages:\n  parts: " in text and text.endswith("cache reused: not reported\n")

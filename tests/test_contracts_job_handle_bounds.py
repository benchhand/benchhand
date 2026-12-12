# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""jobs/job.schema.json 2.0.0 (spec 004 FR-058; spec 011 FR-063, A8): every string, timestamp and number of a
JobHandle carries a bound, so a serialised handle has a largest size. The largest handle the published schema
accepts fits JOB_HANDLE_MAX_BYTES in RFC 8785 form. JobJournalEntry shares the bounded scalars, and no budget
covers it, so nothing here sizes one."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin

import pytest
import rfc8785
from benchhand_contracts import Envelope, schema_at, violations
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_core.jobs import JobService, JobSpec, JobStart
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.limits import JOB_HANDLE_MAX_BYTES
from pydantic import ValidationError

JOB_CONTRACT = "https://benchhand.github.io/benchhand/contracts/jobs/job.schema.json"
HANDLE_ID = f"{JOB_CONTRACT}#/$defs/JobHandle"

# Characters in falling order of their RFC 8785 size: a C0 control is escaped as \u00XX (6 bytes), a character
# outside the BMP is 4 bytes of UTF-8 and one character to maxLength, a quote is escaped (2 bytes), a letter is 1.
CHARACTERS = ("\u0001", "\U0001f600", '"', "a")
# What a pattern may ask for before the repeated character: nothing, or an absolute path's /.
PREFIXES = ("", "/")
# The longest Timestamp: every field at its widest, a leap second and three fractional digits.
LONGEST_TIMESTAMP = "9999-12-31T23:59:60.999Z"
# The longest RFC 8785 form of a double in [0, 1], 24 bytes: 17 significant digits after "0.00000". A smaller
# value takes an exponent and at most 23 bytes, such as 1.2345678901234567e-308.
LONGEST_UNIT_FRACTION = 1.2345678901234567e-06
# A string schema without a maxLength must refuse every candidate this long, or the string is unbounded.
PROBE_LENGTH = 1024

STARTUP_SECONDS = 120.0


def _size(value: Any) -> int:
    return len(rfc8785.dumps(value))


def _accepts(schema_id: str, value: Any) -> bool:
    return not violations(schema_id, value)


def _child(schema_id: str, *parts: str) -> str:
    base, fragment = urldefrag(schema_id)
    escaped = (part.replace("~", "~0").replace("/", "~1") for part in parts)
    return f"{base}#{fragment}/{'/'.join(escaped)}"


def _largest(schema_id: str) -> Any:
    """The accepted value of the schema at `schema_id` with the longest RFC 8785 form: the longer branch of a
    union, every property of an object, each string at its longest and each number at its longest bound."""
    schema = schema_at(schema_id)
    if "$ref" in schema:
        return _largest(urljoin(schema_id, schema["$ref"]))
    for keyword in ("oneOf", "anyOf"):
        if keyword in schema:
            return max(
                (_largest(_child(schema_id, keyword, str(i))) for i in range(len(schema[keyword]))), key=_size
            )
    if "enum" in schema:
        return max(schema["enum"], key=_size)
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    return max((_LARGEST_OF_TYPE[kind](schema_id, schema) for kind in types), key=_size)


def _largest_object(schema_id: str, schema: dict[str, Any]) -> dict[str, Any]:
    assert schema.get("additionalProperties") is False, f"{schema_id} is open, so it has no largest form"
    return {name: _largest(_child(schema_id, "properties", name)) for name in schema["properties"]}


def _largest_integer(schema_id: str, schema: dict[str, Any]) -> int:
    assert {"minimum", "maximum"} <= schema.keys(), f"{schema_id} is an unbounded integer"
    return max((schema["minimum"], schema["maximum"]), key=_size)


def _largest_number(schema_id: str, schema: dict[str, Any]) -> float:
    assert (schema.get("minimum"), schema.get("maximum")) == (0, 1), f"{schema_id}: no known longest number"
    return LONGEST_UNIT_FRACTION


def _longest_run(schema_id: str, schema: dict[str, Any], prefix: str, character: str) -> str | None:
    """`prefix` and then `character` repeated, at the longest length the schema accepts, or None."""
    if "maxLength" in schema:
        upper = schema["maxLength"]
    else:
        assert not _accepts(schema_id, prefix + character * PROBE_LENGTH), (
            f"{schema_id} is an unbounded string"
        )
        upper = PROBE_LENGTH - 1
    for length in range(upper, len(prefix), -1):
        value = prefix + character * (length - len(prefix))
        if _accepts(schema_id, value):
            return value
    return None


def _string_candidates(schema_id: str, schema: dict[str, Any]) -> Iterator[str]:
    yield LONGEST_TIMESTAMP
    for prefix in PREFIXES:
        for character in CHARACTERS:
            run = _longest_run(schema_id, schema, prefix, character)
            if run is not None:
                yield run


def _largest_string(schema_id: str, schema: dict[str, Any]) -> str:
    accepted = [value for value in _string_candidates(schema_id, schema) if _accepts(schema_id, value)]
    assert accepted, f"{schema_id} accepts none of the candidate strings"
    return max(accepted, key=_size)


def _null(schema_id: str, schema: dict[str, Any]) -> None:
    return None


_LARGEST_OF_TYPE: dict[str, Callable[[str, dict[str, Any]], Any]] = {
    "object": _largest_object,
    "integer": _largest_integer,
    "number": _largest_number,
    "string": _largest_string,
    "null": _null,
}


def _interrupted_handle() -> dict[str, Any]:
    (handle,) = [job for job in schema_at(JOB_CONTRACT)["examples"] if job["status"] == "interrupted"]
    return handle


def test_the_largest_handle_fits_the_budget() -> None:
    handle = _largest(HANDLE_ID)
    assert violations(HANDLE_ID, handle) == []
    size = _size(handle)
    print(f"largest JobHandle: {size} bytes of RFC 8785 JSON; JOB_HANDLE_MAX_BYTES is {JOB_HANDLE_MAX_BYTES}")
    assert size <= JOB_HANDLE_MAX_BYTES


def test_the_largest_handle_takes_every_field_at_its_bound() -> None:
    handle = _largest(HANDLE_ID)
    assert set(handle) == set(schema_at(HANDLE_ID)["properties"])
    assert None not in (handle["resultPath"], handle["exitCode"], handle["error"], handle["finishedAt"])
    assert None not in handle["progress"].values()
    # Each string sits at its maxLength in its costliest accepted character.
    assert (len(handle["logPath"]), handle["logPath"][1]) == (512, "\U0001f600")
    assert handle["error"] == "\u0001" * 500
    assert (handle["exitCode"], handle["createdAt"]) == (-255, LONGEST_TIMESTAMP)


@pytest.mark.parametrize("exit_code", [-255, 0, 1, 255])
def test_an_exit_status_from_minus_255_to_255_is_accepted(exit_code: int) -> None:
    handle = {**_interrupted_handle(), "exitCode": exit_code}
    assert violations(HANDLE_ID, handle) == []
    assert JobHandle.model_validate(handle).exit_code == exit_code


@pytest.mark.parametrize("exit_code", [-256, 256])
def test_an_exit_status_past_255_is_refused(exit_code: int) -> None:
    handle = {**_interrupted_handle(), "exitCode": exit_code}
    assert {violation.pointer for violation in violations(HANDLE_ID, handle)} == {"/exitCode"}
    with pytest.raises(ValidationError):
        JobHandle.model_validate(handle)


def test_a_timestamp_takes_up_to_three_fractional_digits_and_z() -> None:
    handle = {**_interrupted_handle(), "createdAt": "2026-03-02T10:02:00.123Z"}
    assert violations(HANDLE_ID, handle) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("createdAt", "2026-03-02T10:02:00.1234Z"),
        ("createdAt", "2026-03-02T11:02:00+01:00"),
        ("finishedAt", "2026-03-02T10:41:37+00:00"),
        ("logPath", "/work/lamp/.benchhand/logs/jobs/5b07d3e8c912\n.log"),
        ("logPath", "/" + "a" * 512),
        ("error", "x" * 501),
        ("progress", {"fraction": 0.25, "message": "x" * 501}),
    ],
)
def test_a_field_past_its_bound_is_refused(field: str, value: Any) -> None:
    handle = {**_interrupted_handle(), field: value}
    assert {violation.pointer.split("/")[1] for violation in violations(HANDLE_ID, handle)} == {field}


def test_a_timestamp_the_handle_accepts_survives_the_model_into_an_envelope() -> None:
    """A generated JobHandle holds a UtcTimestamp as the string it was given, so a nested model writes .412Z
    back as .412Z, not pydantic's .412000Z, which the pattern refuses."""
    stamps = {"createdAt": "2026-03-02T10:02:00.412Z", "startedAt": "2026-03-02T10:02:01.4Z"}
    model = JobHandle.model_validate({**_interrupted_handle(), **stamps})
    (example,) = [
        envelope for envelope in schema_at(Envelope.published_schema_id)["examples"] if "job" in envelope
    ]
    wire = Envelope(**{**example, "job": model}).to_wire()
    assert {field: wire["job"][field] for field in stamps} == stamps
    assert violations(Envelope.published_schema_id, wire) == []


class _EmptyResult:
    """A finaliser for a job whose handle is under test, not its result."""

    def finalise(self, finished: FinishedJob) -> bytes:
        return b"{}"


def _unkeyed(spec: JobSpec) -> JobStart:
    return JobStart(tool="jobs.start", arguments={}, spec=spec, finaliser=_EmptyResult())


def _finished(service: JobService, job_id: str) -> JobHandle:
    deadline = time.monotonic() + STARTUP_SECONDS
    while service.status(job_id).status in (JobStatus.queued, JobStatus.running):
        assert time.monotonic() < deadline, f"job {job_id} did not finish"
        time.sleep(0.02)
    return service.status(job_id)


def test_the_services_handles_validate(tmp_path: Path) -> None:
    write_result = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{}')"
    with JobService(tmp_path, grace_seconds=0.5) as service:
        succeeded = service.start(_unkeyed(JobSpec("kernel/build", [sys.executable, "-c", write_result])))
        failed = service.start(
            _unkeyed(JobSpec("kernel/build", [sys.executable, "-c", "raise SystemExit(3)"]))
        )
        running = service.start(
            _unkeyed(JobSpec("kernel/build", [sys.executable, "-c", "import time; time.sleep(600)"]))
        )
        progressed = service.report_progress(running.job_id, fraction=0.5, message="building")
        ended = [_finished(service, succeeded.job_id), _finished(service, failed.job_id)]
        ended.append(service.cancel(running.job_id))
    assert [handle.status for handle in ended] == [JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled]
    for handle in [succeeded, failed, running, progressed, *ended]:
        wire = handle.model_dump(mode="json", by_alias=True, exclude_unset=True)
        assert violations(HANDLE_ID, wire) == [], wire

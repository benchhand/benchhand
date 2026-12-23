# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each sink holds provider-supplied text as written, cut at its byte limit (FR-004, FR-012, FR-023, FR-073; ADR-0026 cut 9)."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import benchhand_core.providers.deadlines as deadlines_module
import pytest
from benchhand_core.providers import (
    ProviderFailure,
    failure_finding,
    sinks,
)
from job_support import wait_until

from .support import (
    KILLED_SECONDS,
    WAIT_SECONDS,
    Release,
    Session,
    assert_output_invalid,
    build_request,
    listing,
    outcome_of_call,
    raised_failure,
    request_in,
)

# ---- FR-004, FR-012, FR-023, FR-073: each sink holds provider-supplied text as written, cut at its byte limit

MARKER = "SINK_MARKER_7F3A!!"  # 18 bytes. Text is never scanned or masked (ADR-0026), so it shows as written.


CUT_LOG = MARKER + "\u00e9" * 2039  # 4096 bytes: the `$/log` limit


CUT_PROGRESS = MARKER + "\u00e9" * 247  # 512 bytes: the `$/progress` message limit


CUT_ERROR = MARKER + "\u00e9" * 2039  # 4096 bytes: the provider error message limit


STDERR_TEXT = "\u00e9" * 5000 + MARKER  # 10018 bytes; its last 4096 are the failure tail


STDERR_TAIL = "\u00e9" * 2039 + MARKER


SINK_LOG = "\u00e9" * 3000  # 6000 bytes, within the schema's 4000 characters


SINK_PROGRESS = "\u00e9" * 300  # 600 bytes, within the schema's 500 characters


def long_notes() -> list[dict[str, Any]]:
    """A `$/log` and a `$/progress` of the request, each longer than its sink's byte limit."""
    return [
        {"jsonrpc": "2.0", "method": "$/log", "params": {"level": "error", "message": MARKER + SINK_LOG}},
        {
            "jsonrpc": "2.0",
            "method": "$/progress",
            "params": {"id": "@id", "fraction": 0.5, "message": MARKER + SINK_PROGRESS},
        },
    ]


@dataclasses.dataclass
class Seen:
    """What the caller of a call sees through its sinks."""

    mcp: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    progress: list[dict[str, Any]] = dataclasses.field(default_factory=list)


def sink_session(session: Callable[..., Session], config: dict[str, Any]) -> tuple[Session, Seen]:
    seen = Seen()
    each = session(config, mcp_log=lambda level, text: seen.mcp.append((level, text)))
    each.connection.set_client_log_level("debug")
    each.connection.start()
    return each, seen


def assert_note_sinks(seen: Seen, caplog: pytest.LogCaptureFixture) -> None:
    """The `$/log` and the `$/progress` of `long_notes()` reached each sink as written, cut at its limit."""
    assert wait_until(lambda: len(seen.progress) == 1)
    assert seen.mcp == [("error", CUT_LOG)]
    assert seen.progress[0]["message"] == CUT_PROGRESS
    records = [record for record in caplog.records if hasattr(record, "provider_log_bytes")]
    assert [record.getMessage() for record in records] == [f"provider synthetic: {CUT_LOG}"]
    assert records[0].provider_log_bytes == 4096  # type: ignore[attr-defined]


def stderr_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if hasattr(record, "provider_stderr_bytes")]


def test_sinks_a_success_holds_log_and_progress_text_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each, seen = sink_session(session, {"stderr_text": STDERR_TEXT})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
        assert_note_sinks(seen, caplog)
    assert stderr_records(caplog) == []  # a success shows no stderr tail


def test_sinks_a_provider_failure_holds_its_error_message_and_notes_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    error = {"code": -32007, "message": MARKER + "\u00e9" * 3000, "data": {"code": "external-missing"}}
    each, seen = sink_session(session, {"hook_error": error})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.message == CUT_ERROR
    assert failure_finding(failure, "synthetic").message == CUT_ERROR


def test_sinks_an_exit_shows_the_stderr_tail_as_written_at_4_kib_in_the_finding_and_the_host_log(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each, seen = sink_session(session, {"fault": "exit-on-hook", "stderr_text": STDERR_TEXT})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.stderr_tail.decode() == STDERR_TAIL
    assert len(failure.stderr_tail) == 4096
    assert failure_finding(failure, "synthetic").message == (
        "the provider exited: the provider closed its output\n"
        f"the provider's standard error ended with:\n{STDERR_TAIL}"
    )
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4096  # type: ignore[attr-defined]
    assert record.getMessage() == (
        f"provider synthetic: the end of its standard error (4096 bytes): {STDERR_TAIL}"
    )


def test_sinks_a_cancel_holds_the_error_message_and_notes_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture, release: Release
) -> None:
    each, seen = sink_session(session, release.config())
    request = request_in(
        1,
        hold="never",
        on_cancel="cancelled",
        cancel_message=MARKER + "\u00e9" * 3000,
        before_result=long_notes(),
    )
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(request, progress=seen.progress.append)
        assert wait_until(lambda: "kernel/build" in each.methods())
        assert each.connection.cancel(future)
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert (failure.code, failure.message) == ("provider.request_cancelled", CUT_ERROR)


def test_sinks_a_cancel_the_provider_cannot_stop_shows_the_stderr_tail_as_written_at_4_kib(
    session: Callable[..., Session],
    caplog: pytest.LogCaptureFixture,
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    each, seen = sink_session(session, release.config(stderr_text=STDERR_TEXT))
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(1, hold="never", before_result=long_notes()), progress=seen.progress.append
        )
        assert wait_until(lambda: "kernel/build" in each.methods())
        assert each.connection.cancel(future)
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.code == "provider.request_cancelled"
    assert failure.stderr_tail.decode() == STDERR_TAIL
    assert failure_finding(failure, "synthetic").message.endswith(
        f"the provider's standard error ended with:\n{STDERR_TAIL}"
    )
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4096  # type: ignore[attr-defined]


# ---- FR-073, ADR-0026 cut 9: every text a provider supplies is cut before a diagnostic holds it, with literal byte counts

ODD = "x" + MARKER  # 19 bytes: the multi-byte text after it puts a byte limit inside a character


STDERR_ODD = "\u00e9" * 5000 + ODD  # 10019 bytes; the last 4096 start in the middle of an \u00e9


STDERR_ODD_TAIL = (
    "\u00e9" * 2038 + ODD
)  # 4095 bytes, which is as much of the last 4096 as is whole characters


def utf8_len(text: str | bytes) -> int:
    return len(text if isinstance(text, bytes) else text.encode("utf-8"))


def test_caps_cap_cuts_on_a_character_boundary_from_either_end() -> None:
    text = "x" + "\u00e9" * 10  # 21 bytes
    assert (utf8_len(sinks.cap(text, 20)), utf8_len(sinks.cap(text, 21))) == (19, 21)
    assert sinks.cap(text, 20) == "x" + "\u00e9" * 9
    assert (sinks.cap(text, 20, keep_end=True), utf8_len(sinks.cap(text, 20, keep_end=True))) == (
        "\u00e9" * 10,
        20,
    )
    assert sinks.cap(text, 0) == ""


def test_caps_stderr_tail_is_valid_utf8_within_the_limit_whatever_the_bytes() -> None:
    invalid = sinks.stderr_tail(b"\xff" * 4096, 4096)  # each invalid byte decodes to a 3-byte U+FFFD
    assert (utf8_len(invalid), invalid.decode("utf-8")[:2]) == (4095, "\ufffd\ufffd")
    cut = sinks.stderr_tail("\u00e9".encode() * 100, 99)  # the last 99 bytes begin inside an \u00e9
    assert (utf8_len(cut), cut.decode("utf-8")) == (98, "\u00e9" * 49)
    assert sinks.stderr_tail(b"boom\n", 4096) == b"boom\n"


def test_caps_an_exit_with_the_tail_limit_inside_a_character_shows_whole_characters_only(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"fault": "exit-on-hook", "stderr_text": STDERR_ODD})
    each.connection.start()
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.stderr_tail) == 4095
    assert failure.stderr_tail.decode("utf-8") == STDERR_ODD_TAIL  # strict: valid, and no U+FFFD
    message = failure_finding(failure, "synthetic").message
    assert utf8_len(message.split(":\n", 1)[1]) == 4095
    assert "\ufffd" not in message
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4095  # type: ignore[attr-defined]
    assert utf8_len(record.getMessage().split("): ", 1)[1]) == 4095


def test_caps_the_configured_tail_limit_binds_the_displayed_tail(session: Callable[..., Session]) -> None:
    each = session({"fault": "exit-on-hook", "stderr_text": STDERR_ODD}, stderr_sizes=(65536, 100))
    each.connection.start()
    failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.stderr_tail) == 99
    assert failure.stderr_tail.decode("utf-8") == "\u00e9" * 40 + ODD


def test_caps_an_initialize_error_message_is_cut_at_4_kib_inside_a_character(
    session: Callable[..., Session],
) -> None:
    long = ODD + "\u00e9" * 3000  # 4096 falls between the two bytes of an \u00e9: 19 + 2 * 2038 = 4095
    for code, number, lead in (
        ("required-feature-missing", -32002, "the provider requires a feature the host lacks: "),
        ("internal-error", -32603, "the provider answered initialize with internal-error: "),
    ):
        error = {"code": number, "message": long, "data": {"code": code}}
        each = session({"error": error})
        with pytest.raises(ProviderFailure) as raised:
            each.connection.start()
        assert utf8_len(raised.value.message) == utf8_len(lead) + 4095
        assert raised.value.message == lead + "x" + MARKER + "\u00e9" * 2038


def test_caps_a_hook_errors_fix_becomes_the_findings_action_cut_at_512_bytes(
    session: Callable[..., Session],
) -> None:
    fix = ODD + "\u00e9" * 600  # 19 + 2 * 246 = 511 of the first 512 bytes
    error = {"code": -32007, "message": "missing", "data": {"code": "external-missing", "fix": fix}}
    each = session({"hook_error": error})
    each.connection.start()
    failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.fix or "") == 511
    action = failure_finding(failure, "synthetic", "kernel", "build").action
    assert action == ODD + "\u00e9" * 246
    assert utf8_len(action or "") == 511


def test_caps_a_hook_errors_big_detail_is_dropped_with_a_note_and_a_small_one_kept(
    session: Callable[..., Session],
) -> None:
    big = {"log": "y" * 5000}
    kept = {"log": "y" * 4000}  # serialises to 4012 bytes
    for detail, expected in (
        (big, "dropped: the detail was 5011 bytes, over 4096"),
        (kept, kept),
    ):
        error = {"code": -32007, "message": "m", "data": {"code": "external-missing", "detail": detail}}
        each = session({"hook_error": error})
        each.connection.start()
        failure = raised_failure(each.connection.call(request_in(0)))
        assert failure.detail == {"detail": expected}


def test_caps_an_initialize_error_data_is_bounded_like_a_hook_errors(session: Callable[..., Session]) -> None:
    data = {"code": "required-feature-missing", "fix": "z" * 2000, "detail": ["w" * 5000]}
    each = session({"error": {"code": -32002, "message": "m", "data": data}})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    detail = raised.value.detail
    assert detail is not None
    assert (detail["code"], utf8_len(detail["fix"])) == ("required-feature-missing", 512)
    assert detail["detail"] == "dropped: the detail was 5004 bytes, over 4096"


def test_caps_a_coverage_reason_is_cut_at_4_kib_inside_a_character(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    reason = ODD + "\u00e9" * 3000
    config = {"result": {"coverage": {"status": "unknown", "reason": reason}}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert outcome.failure is None
    assert outcome.reason == ODD + "\u00e9" * 2038
    assert utf8_len(outcome.reason or "") == 4095


def test_caps_an_artifact_failure_quotes_the_provider_path_at_512_bytes_inside_a_character(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    path = "/elsewhere/" + "\u00e9" * 3000  # 11 bytes, then \u00e9: 512 falls after 11 + 2 * 250 = 511
    outcome, _ = outcome_of_call(session, tmp_path, {"result": {"artifacts": [listing(path, b"data")]}})
    message = assert_output_invalid(outcome).message
    assert message == "the artifact /elsewhere/" + "\u00e9" * 250 + " is not beneath the request's outDir"
    assert utf8_len(message) == len("the artifact  is not beneath the request's outDir") + 511


def test_caps_a_duplicate_key_of_the_parser_is_quoted_at_512_bytes_inside_a_character(
    session: Callable[..., Session],
) -> None:
    key = "\u00e9" * 600
    each = session({"raw_reply": f'{{"{key}": 1, "{key}": 2}}', "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    lead = (
        "framing error on standard output: duplicate key '"  # the excerpt holds 15 + 248 \u00e9 = 511 bytes
    )
    assert raised.value.message == lead + "\u00e9" * 248
    assert utf8_len(raised.value.message) == utf8_len("framing error on standard output: ") + 511


def test_caps_the_unknown_methods_remembered_are_bounded_in_size_and_number(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    notes = [
        {"jsonrpc": "2.0", "method": f"x-vendor/{n:03d}" + "\u00e9" * 100, "params": {}} for n in range(70)
    ]
    each = session({"after_initialized": notes})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert each.connection.call(build_request()).result(timeout=KILLED_SECONDS)["coverage"] == {
            "status": "pass"
        }
    dropped = [r.getMessage() for r in caplog.records if "unknown method from the provider" in r.getMessage()]
    assert len(dropped) == 64
    assert max(utf8_len(message.split(": ", 1)[1]) for message in dropped) <= 80 + 2  # the quotes of `%r`
    assert sum("no more are remembered" in r.getMessage() for r in caplog.records) == 1
    names = each.connection._dropped  # noqa: SLF001 - the bound is the point
    assert (len(names), max(utf8_len(name) for name in names)) == (64, 80)


def test_caps_a_schema_violation_quotes_the_providers_value_at_512_bytes() -> None:
    """A malformed reply's validator message quotes the provider's value; the failure quotes at most 512 bytes."""
    from benchhand_contracts import ContractViolation
    from benchhand_core.providers.wire import violation_failure

    huge = "\u00e9" * 3000  # 6,000 bytes of two-byte characters
    found = [ContractViolation("provider", "/error/message", "/x", f"[{huge!r}] is not of type 'string'")]
    failure = violation_failure(found, "the initialize reply")
    quoted = failure.message.split(": ", 1)[1]
    assert len(quoted.encode("utf-8")) <= 512
    assert failure.message.startswith("the initialize reply breaks the protocol schema at /error/message: ")

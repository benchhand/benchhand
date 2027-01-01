# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider half of the conformance kit against real provider processes (spec 010 FR-057, FR-059,
SC-011, SC-012): a provider written without the runtime passes every case, each deliberate defect fails the
case that guards it, and every message the kit sends or judges comes from the schema's examples."""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
import threading
import time
import types
from contextlib import redirect_stderr, redirect_stdout
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider import command, contract, framing
from benchhand_provider.conformance import (
    EXIT_FAILED,
    EXIT_INCOMPLETE,
    EXIT_PASSED,
    Report,
    Timers,
    load_inputs,
    run_conformance,
)
from benchhand_provider.conformance import expect as kit_expect
from benchhand_provider.conformance import messages as kit_messages
from benchhand_provider.conformance import session as kit_session
from benchhand_provider.conformance.cases import CASES, Kit, refusals
from benchhand_provider.conformance.runner import CaseResult
from benchhand_provider.conformance.session import CaseFailure, Session, provider_environment

PACKAGE = Path(__file__).resolve().parents[1]
KIT = PACKAGE / "src" / "benchhand_provider" / "conformance"
FIXTURES = Path(__file__).parent / "fixtures"
FAULTY = FIXTURES / "faulty_provider.py"
RAW = FIXTURES / "raw_provider.py"
RAW_OPTIONS = [
    "--manifest",
    str(FIXTURES / "raw-provider.toml"),
    "--inputs",
    str(FIXTURES / "raw-inputs.json"),
]
RAW_INPUTS_ONLY = ["--inputs", str(FIXTURES / "raw-inputs.json")]
FAULTY_OPTIONS = [
    "--manifest",
    str(FIXTURES / "faulty-provider.toml"),
    "--inputs",
    str(FIXTURES / "raw-inputs.json"),
]
FAST = ["--cancel-grace", "1", "--shutdown-timeout", "2"]
FAST_TIMERS = Timers(cancel_grace=1.0, shutdown=2.0, exit=2.0)
WAIT = 10.0
SCHEMA_URL = "https://benchhand.dev/contracts/provider/protocol.schema.json"


Results = dict[str, dict[str, str]]
"""The kit's ``--format json`` report by case name: each entry holds ``status``, ``summary`` and ``detail``."""


def _results(printed: str) -> Results:
    """The report by case name. A case reported twice is an error: indexing would keep only the last row."""
    rows = json.loads(printed)
    names = [entry["name"] for entry in rows]
    assert len(names) == len(set(names)), f"a case is reported more than once: {names}"
    return {entry["name"]: entry for entry in rows}


def _kit(
    capsys: pytest.CaptureFixture[str], script: Path, mode: str | None, *options: str, only: str | None = None
) -> tuple[int, Results]:
    """The kit's command line against ``script``; its exit status and its JSON report by case name."""
    selected = ["--only", only] if only else []
    provider = [sys.executable, str(script), *([mode] if mode else [])]
    status = command.main(["conformance", "--format", "json", *options, *FAST, *selected, "--", *provider])
    return status, _results(capsys.readouterr().out)


def _said(results: Results, case: str) -> str:
    """What the report says about ``case``: its summary and its detail."""
    return f"{results[case]['summary']}\n{results[case]['detail']}"


def _statuses(results: Results) -> dict[str, str]:
    return {name: entry["status"] for name, entry in results.items() if name != "write-scope"}


def _published_invalid() -> set[tuple[str, int]]:
    """Every invalid example of the published schema, read straight from the packaged file."""
    path = files("benchhand_contracts") / "examples" / "provider" / "protocol.examples.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return {
        (entry["schema_id"].rpartition("/")[2], index)
        for entry in cases
        for index, _ in enumerate(entry["invalid"])
    }


# The exit statuses ----------------------------------------------------------------------------------


def test_the_kit_exits_0_for_a_provider_written_without_the_runtime(
    full_run: tuple[int, Results, Wire],
) -> None:
    status, results, _ = full_run
    assert status == EXIT_PASSED == 0, results
    assert _statuses(results) == {case.name: "pass" for case in CASES}
    assert results["write-scope"]["status"] == "unknown"  # the one row that is not a case, reported once


def test_the_cases_run_in_the_order_their_groups_join() -> None:
    """The kit reports and runs its cases in ``CASES`` order, which joins the four case modules in turn."""
    assert [case.name for case in CASES] == [
        "schema-refusals",
        "request-examples",
        "initialize-examples",
        "hook-examples",
        "cancel-examples",
        "request-ids",
        "framing-recoverable",
        "framing-fatal",
        "message-limits",
        "before-initialize",
        "version-range",
        "initialize",
        "features",
        "unknown-method",
        "call",
        "coverage",
        "concurrent",
        "cancel",
        "timeout",
        "crash",
        "exit-in-flight",
        "shutdown",
        "shutdown-in-flight",
    ]


def test_the_raw_provider_imports_no_benchhand_code() -> None:
    tree = ast.parse(RAW.read_text(encoding="utf-8"))
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        for name in (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
    }
    assert not {name for name in imported if "benchhand" in name}
    assert imported <= set(sys.stdlib_module_names)


def test_a_run_without_a_manifest_or_inputs_is_incomplete_and_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, results = _kit(capsys, RAW, None, only="initialize,cancel")
    assert status == EXIT_INCOMPLETE == 2, results
    assert _statuses(results) == {"initialize": "incomplete", "cancel": "incomplete"}
    assert "no --manifest given" in _said(results, "initialize")
    assert "no `slow` input given for cli/run" in _said(results, "cancel")


def test_the_default_report_is_text_with_the_counts_and_the_write_scope_warning(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--format`` defaults to text, and JSON is a separate serializer: a fixed mixed report, no provider run."""
    report = Report(
        results=[
            CaseResult("initialize", "negotiated 1", "pass"),
            CaseResult("call", "cli/run failed", "fail", "provider-timeout: no answer\nwithin the grace"),
            CaseResult("cancel", "no `slow` input given", "incomplete"),
            CaseResult("coverage", "no manifest", "incomplete"),
            CaseResult("crash", "not a provider on stdio", "not-applicable"),
        ]
    )
    monkeypatch.setattr(command, "run_conformance", lambda *_args, **_kwargs: report)
    status = command.main(["conformance", "--", "provider"])
    assert status == EXIT_FAILED
    assert capsys.readouterr().out.splitlines() == [
        "PASS           initialize: negotiated 1",
        "FAIL           call: cli/run failed",
        "               provider-timeout: no answer",
        "               within the grace",
        "INCOMPLETE     cancel: no `slow` input given",
        "INCOMPLETE     coverage: no manifest",
        "NOT-APPLICABLE crash: not a provider on stdio",
        "UNKNOWN        write-scope: a hook writes only in its own outDir (protocol section 4)",
        "               watched only in the project root and the TMPDIR each session gets; writes to the "
        "provider's package directory, HOME or any other path are unchecked",
        "1 passed, 1 failed, 2 incomplete, 1 not applicable",
    ]


def test_a_command_that_does_not_start_leaves_the_run_incomplete_and_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = command.main(["conformance", "--only", "initialize", "--", "/nonexistent/provider"])
    assert status == 2
    assert "provider-spawn-failed" in capsys.readouterr().err


def test_a_failed_case_beats_an_incomplete_one_and_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    status, results = _kit(
        capsys,
        FAULTY,
        "needs-network",
        "--manifest",
        str(FIXTURES / "faulty-provider.toml"),
        only="initialize,cancel",
    )
    assert status == EXIT_FAILED == 1, results
    assert _statuses(results) == {"initialize": "fail", "cancel": "incomplete"}


# Each fault fails the case that guards it -------------------------------------------------------------

# A defect a provider author can make with the runtime: (mode, case, what the failure must say).
RUNTIME_FAULTS = [
    ("hang", "cancel", "provider-timeout"),
    ("crash", "call", "provider-exited with status 3"),
    ("stray-stdout", "call", "provider-protocol-violation"),
    ("write-outside", "call", "a write outside the request's outDir"),
    ("edit-existing", "call", "product.yaml was modified"),
    ("delete-existing", "call", "benchhand.toml was deleted"),
    ("write-tmp", "call", "a write outside the request's outDir"),
    ("deletes-earlier-out-dir", "call", "was deleted"),
    ("fifo-in-out-dir", "call", "without listing them"),
    ("depth-64-result", "call", "a reply that can't go on the wire"),
    ("deep-error-detail", "call", "a reply that can't go on the wire"),
    ("drops-bad-responses", "framing-recoverable", "a response without jsonrpc"),
    ("unlisted-file", "call", "without listing them"),
    ("bad-digest", "call", "doesn't match its bytes or sha256"),
    ("ignores-artifacts-feature", "features", "sent artifacts without the feature"),
    ("unknown-without-reason", "call", "the provider produced an invalid"),
    ("raises", "call", "cli/run failed: RuntimeError"),
    ("deep-output", "call", "the provider produced an invalid"),
    ("strict-extras", "request-examples", "unknown fields are ignored"),
    ("needs-network", "initialize", "provider-declaration-mismatch: needs"),
    ("kernel-hook", "initialize", "provider-declaration-mismatch: kinds"),
]
# A violation the runtime prevents, so only a provider written on stdio can make it.
RAW_FAULTS = [
    ("close-stdout", "initialize", "closed its standard output but still ran"),
    ("early-notify", "initialize", "$/log arrived before the host sent initialized"),
    ("duplicate-reply", "cancel", "a second reply to request"),
    ("progress-after-reply", "call", "which isn't a hook request in flight"),
    ("late-cancel", "cancel", "within the 1 s cancel grace"),
    ("log-flood", "timeout", "within the 1 s cancel grace"),
    ("reply-after-shutdown", "shutdown-in-flight", "after the answer to shutdown"),
    ("work-after-cancel", "cancel", "late.txt was created after the reply"),
    ("delete-after-cancel", "cancel", "partial.txt was deleted after the reply"),
    ("progress-after-shutdown", "shutdown-in-flight", "which isn't a hook request in flight"),
    ("unsolicited-null-error", "call", "an unsolicited error with a null id"),
    ("float-id", "call", ".0 is not a JSON integer"),
    ("rejects-fifth", "concurrent", "call 5 of 16 got internal-error"),
    ("no-max-in-flight", "initialize", "must state maxInFlight"),
    ("unsafe-int-output", "call", "an integer outside"),
    ("wrong-error-code", "unknown-method", "must have code -32601"),
    ("unknown-notification", "call", "the notification $/cancelRequest"),
    ("sends-request", "call", "the provider sent the request $/log"),
    ("no-schema-path", "request-examples", "must carry the schema path of its violation"),
    ("no-schema-path", "initialize-examples", "#/$defs/InitializeParams/required), not None"),
    ("no-schema-path", "hook-examples", "#/$defs/CliRunParams/required), not None"),
    ("lax-input", "hook-examples", "CliRunInput with remove-property /command must get invalid-params"),
    ("lax-notifications", "cancel-examples", "Notification with remove-property /jsonrpc cancelled request"),
    ("replays-ids", "request-ids", "a second reply to request"),
    (
        "rejects-extra-input",
        "hook-examples",
        "CliRunInput with add-unknown-property /x-conformance-unknown got error input-unsupported, "
        "the same params without it coverage pass, 0 artifacts",
    ),
]
# A provider that speaks 1..2 and always picks 2: without a manifest, only the offer itself refutes it.
UNSTATED_RANGE_FAULTS = [
    ("picks-highest", "call", "initialize chose protocol version 2, outside the offered range 1..1"),
    ("picks-highest", "version-range", "initialize chose protocol version 2, outside the offered range 1..1"),
]


@pytest.mark.parametrize(("mode", "case", "expected"), RUNTIME_FAULTS)
def test_a_fault_of_a_provider_on_the_runtime_fails_its_case_and_the_kit_exits_1(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, expected: str
) -> None:
    status, results = _kit(capsys, FAULTY, mode, *FAULTY_OPTIONS, only=case)
    assert status == EXIT_FAILED, results
    assert results[case]["status"] == "fail"
    assert expected in _said(results, case)


@pytest.mark.parametrize(("mode", "case", "expected"), RAW_FAULTS)
def test_a_fault_of_a_provider_on_stdio_fails_its_case_and_the_kit_exits_1(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, expected: str
) -> None:
    status, results = _kit(capsys, RAW, mode, *RAW_OPTIONS, only=case)
    assert status == EXIT_FAILED, results
    assert results[case]["status"] == "fail"
    assert expected in _said(results, case)


@pytest.mark.parametrize(("mode", "case", "expected"), UNSTATED_RANGE_FAULTS)
def test_a_version_outside_the_offered_range_fails_without_a_manifest(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, expected: str
) -> None:
    inputs = ["--inputs", str(FIXTURES / "raw-inputs.json")]
    status, results = _kit(capsys, RAW, mode, *inputs, only=case)
    assert status == 1, results
    assert results[case]["status"] == "fail"
    assert expected in _said(results, case)


def test_a_provider_that_floods_its_log_and_ignores_the_cancel_fails_and_exits_1(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``floods`` queues about 8 MB of $/log, then hangs: the kit reads all of it and times the call out."""
    status, results = _kit(capsys, FAULTY, "floods", *FAULTY_OPTIONS, "--hook-timeout", "2", only="call")
    assert status == 1, results
    assert results["call"]["status"] == "fail"
    said = _said(results, "call")
    assert "provider-timeout: cli/run past its deadline got no answer within the 1 s cancel grace" in said
    assert "flooding" in said  # the provider got past its last write: the kit kept reading


@pytest.mark.parametrize(
    ("mode", "case", "note"),
    [
        ("returns-after-cancel", "cancel", "coverage pass"),  # a single result after a cancel is allowed
        ("requires-cancel", "features", "requires ['cancel']"),
        ("requires-progress", "features", "requires ['progress']"),
        ("requires-artifacts", "initialize-examples", "1 valid"),  # the example doesn't offer artifacts
        ("prints-at-startup", "initialize", "manifest agrees"),
    ],
)
def test_conformant_behaviour_that_looks_like_a_fault_passes(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, note: str
) -> None:
    status, results = _kit(capsys, FAULTY, mode, *FAULTY_OPTIONS, only=case)
    assert status == EXIT_PASSED, results
    assert results[case]["status"] == "pass"
    assert note in _said(results, case)


@pytest.mark.parametrize(
    ("mode", "case", "note"),
    [
        ("relative-schema-path", "request-examples", "requests"),  # "#/$defs/..." names the same path
        ("relative-schema-path", "initialize-examples", "mutations"),
        ("relative-schema-path", "hook-examples", "1 valid"),
        ("one-in-flight", "cancel-examples", "4 malformed each left a fresh call running"),  # never 2 at once
    ],
)
def test_conformant_behaviour_of_a_provider_on_stdio_passes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, mode: str, case: str, note: str
) -> None:
    # inputs without a manifest: the cases that need a declared hook must still run, not need the manifest
    wire = _wire(monkeypatch)
    status, results = _kit(capsys, RAW, mode, *RAW_INPUTS_ONLY, only=case)
    assert status == EXIT_PASSED, results
    assert results[case]["status"] == "pass"
    assert note in _said(results, case)
    # "1 valid" is printed whatever the mutations did, so read what reached the wire: each invalid example
    # the case is for, among them the 6 of the declared `cli/run` hook.
    reached = {(definition, index) for definition, kind, index in wire.sources() if kind == "invalid"}
    assert reached == _published_invalid_sent_by(case)
    assert wire.origin_errors == []


def test_a_slow_call_that_may_have_finished_on_its_own_leaves_cancel_examples_incomplete(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``finishes-soon`` answers each slow call with a result 0.75 s in: after a malformed cancel, timing
    can't tell a call that kept running from one the cancel stopped."""
    status, results = _kit(capsys, RAW, "finishes-soon", *RAW_OPTIONS, only="cancel-examples")
    assert status == EXIT_INCOMPLETE, results
    assert results["cancel-examples"]["status"] == "incomplete"
    assert "timing can't tell whether it kept running" in _said(results, "cancel-examples")


def test_a_provider_that_claims_stdout_before_printing_passes_with_unbuffered_output() -> None:
    report = _run_case([sys.executable, "-u", str(FAULTY), "claims-early"], "call")
    assert report == ("pass", "")


def test_output_flushed_to_stdout_before_the_claim_fails_the_kit() -> None:
    status, detail = _run_case([sys.executable, "-u", str(FAULTY), "prints-at-startup"], "initialize")
    assert status == "fail"
    assert "provider-protocol-violation" in detail


def _run_case(provider: list[str], case: str) -> tuple[str, str]:
    from benchhand_provider.conformance import run_conformance

    report = run_conformance(provider, only=[case], timers=FAST_TIMERS)
    (result,) = report.results
    return result.status, "" if result.status == "pass" else result.detail


def test_a_notification_read_before_initialized_is_early_however_long_it_takes_to_judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The arrival time is taken when the frame is read, not once it is judged: judging the early $/log is
    held here until after initialized was sent, and the $/log must still count as early."""
    judge = Session._judge_frame
    reading_log, release = threading.Event(), threading.Event()

    def slow_judge(self: Session, body: bytes) -> dict[str, object]:
        if b"$/log" in body:
            reading_log.set()
            release.wait(WAIT)
        return judge(self, body)

    monkeypatch.setattr(Session, "_judge_frame", slow_judge)
    kit = Kit([sys.executable, str(RAW), "early-notify"], tmp_path, provider_environment([]), FAST_TIMERS)
    with pytest.raises(CaseFailure, match=r"\$/log arrived before the host sent initialized"):  # noqa: PT012
        with kit.session() as session:
            kit.initialize(session)
            assert reading_log.wait(WAIT)
            session.initialized()
            release.set()
            session.sentinel()


def test_closing_a_session_keeps_the_last_of_the_log_a_slow_stderr_reader_has_not_read_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_read = kit_session.os.read

    def slow_read(fd: int, size: int) -> bytes:
        if threading.current_thread().name == kit_session.STDERR_READER:
            time.sleep(0.2)  # the reader lags behind a provider that has already exited
        return real_read(fd, size)

    monkeypatch.setattr(kit_session.os, "read", slow_read)
    session = Session(
        [sys.executable, "-c", "import sys; sys.stderr.write('last words')"],
        project_root=tmp_path,
        tmp_dir=tmp_path,
        env=provider_environment([]),
        timers=FAST_TIMERS,
    )
    session.process.wait(WAIT)
    session.close()
    assert session.stderr_tail() == "last words"


# Every invalid example of the schema is refused with its schema path (SC-012) --------------------------


def test_the_kit_judges_exactly_the_invalid_examples_of_the_published_schema() -> None:
    judged = {invalid.key for invalid, _ in refusals()}
    assert judged == _published_invalid()


def test_every_invalid_example_is_refused_with_its_schema_path() -> None:
    paths = {invalid.key: path for invalid, path in refusals()}
    assert set(paths) == _published_invalid()
    # A refusal inside a schema the protocol refers to is reported at that schema's own path: support_map's
    # feature slugs are store/features', and a kernel step's vectors are project/shared's ProjectVec3.
    referred = (
        SCHEMA_URL + "#/",
        "https://benchhand.dev/contracts/store/features.schema.json#/",
        "https://benchhand.dev/contracts/project/shared.schema.json#/",
    )
    assert all(path.startswith(referred) for path in paths.values())
    assert paths[("KernelSupportFeature", 2)] == f"{referred[1]}$defs/FeatureSlug/type"
    # Literal paths, one for each kind of mutation and each side of the wire.
    assert paths[("HookDecl", 0)] == f"{SCHEMA_URL}#/$defs/HookDecl/required"
    assert paths[("HookDecl", 1)] == f"{SCHEMA_URL}#/$defs/HookDecl/additionalProperties"
    assert paths[("HookDecl", 2)] == f"{SCHEMA_URL}#/$defs/HookKind/enum"
    assert paths[("InitializeParams", 0)] == f"{SCHEMA_URL}#/$defs/InitializeParams/required"
    assert paths[("ErrorResponse", 2)] == f"{SCHEMA_URL}#/$defs/ErrorResponse/properties/jsonrpc/const"
    assert paths[("protocol.schema.json", 0)] == f"{SCHEMA_URL}#/$defs/Request/required"


def test_the_schema_refusals_case_passes_without_a_provider(capsys: pytest.CaptureFixture[str]) -> None:
    status = command.main(
        ["conformance", "--format", "json", "--only", "schema-refusals", "--", "/nonexistent/provider"]
    )
    results = _results(capsys.readouterr().out)
    assert status == EXIT_PASSED
    assert results["schema-refusals"]["status"] == "pass"
    assert (
        f"{len(_published_invalid())} invalid examples refused, 27 of them also sent to the provider"
        in _said(results, "schema-refusals")
    )


# What the kit writes to a provider: every frame, read back off the wire ---------------------------------

BOM = b"\xef\xbb\xbf"
NOT_AN_OBJECT = "x-conformance"
"""The one JSON value the kit sends that isn't an object: the probe of a message that isn't one."""
EMPTY_BODIES = {b"", b"{}"}
"""The bodies of the fatal framing probes, after a header block the provider must refuse before any body."""
EXTRAS = {"x-conformance-unknown", "x-conformance-pad"}
"""The fields a case adds to a copy of an example: an unknown field it must ignore, and padding."""
SET = {
    "Request": {"/id", "/method", "/params"},
    "Notification": {"/method", "/params"},
    # /jsonrpc is removed by the probe of a response without it.
    "SuccessResponse": {"/id", "/result", "/jsonrpc"},
    "ErrorResponse": {"/id", "/error/code", "/error/message", "/error/data/code"},
    "InitializeParams": {
        "/protocolVersion",
        "/minProtocolVersion",
        "/capabilities/hooks",
        "/capabilities/features",
        "/limits/maxMessageBytes",
        "/projectRoot",
    },
    "HookParamsBase": {"/projectRoot", "/outDir", "/input"},
    # The unmutated source of a hook's own tolerated mutation: moved onto scratch, or sent as the input.
    "CliRunParams": {"/projectRoot", "/outDir"},
    "CliRunInput": set(),
    "CancelParams": {"/id"},
    "protocol.schema.json": {"/id"},
}
"""For a copy of each valid example, the fields a case may set or remove. Everything else is the example's."""
MOVED = {"/id", "/params", "/projectRoot", "/outDir", "/input"}
"""For an invalid example: an id moved onto a fresh one, and params and paths moved onto scratch. Each
keeps its JSON type and its presence, so the mutation itself goes on the wire unchanged."""
OPAQUE = {"/input", "/result"}
"""Case data rather than shape: a hook's input (from ``--inputs``) and the null result of a dropped response."""
HOST_SENT = ("Request", "Notification", "InitializeParams", "HookParamsBase", "CancelParams")
CLI_RUN_OWN = ("CliRunParams", "CliRunInput")


def _json_type(value: Any) -> str:
    return type(value).__name__ if not isinstance(value, dict) else "object"


def _check_origin(value: Any) -> None:
    """``value`` is a copy of its source example, changed only as ``SET`` or ``MOVED`` allows."""
    if isinstance(value, list):  # the batch probe
        for item in value:
            _check_origin(item)
        return
    if value == NOT_AN_OBJECT:
        return
    assert isinstance(value, kit_messages.Message), f"a body that isn't a copy of an example: {value!r:.200}"
    definition, kind, _ = value.source
    changed = SET[definition] if kind == "valid" else MOVED
    _compare(value, kit_messages.example_at(value.source), changed, kind == "invalid", "")


def _compare(value: dict[str, Any], example: dict[str, Any], changed: set[str], moved: bool, at: str) -> None:
    where = f"a copy of {getattr(value, 'source', 'the example')} at {at or '/'}"
    for key in sorted(set(value) | set(example)):
        path = f"{at}/{key}"
        if key in EXTRAS and key not in example:
            continue
        if path in changed:
            _check_changed(value, example, key, path, moved)
            continue
        assert key in value and key in example, f"{path} was added or removed in {where}"
        if isinstance(value[key], kit_messages.Message):
            _check_origin(value[key])
        elif isinstance(value[key], dict) and isinstance(example[key], dict):
            _compare(value[key], example[key], changed, moved, path)
        else:
            assert value[key] == example[key], f"{path} differs from the example in {where}"


def _check_changed(value: dict[str, Any], example: dict[str, Any], key: str, path: str, moved: bool) -> None:
    if moved:
        assert (key in value) == (key in example), f"{path} of an invalid example was added or removed"
        assert _json_type(value.get(key)) == _json_type(example.get(key)), f"{path} was retyped"
    given = value.get(key)
    if isinstance(given, kit_messages.Message):
        _check_origin(given)
    elif path in OPAQUE:
        return
    elif isinstance(given, dict):
        assert isinstance(example.get(key), dict), f"{path} is an object written by hand"
        _compare(given, example[key], set(), moved, path)


def _lenient(body: bytes) -> Any:
    """``body`` as JSON, a later duplicate key winning: the duplicate-key probe."""
    return json.loads(body, object_pairs_hook=dict)


def _decoded(body: bytes) -> list[Any]:
    """What ``body`` can encode: itself, or one of the kit's byte-level probes undone (a missing last
    byte, a byte order mark, a duplicate key)."""
    found = []
    for candidate in (body, body + b"}", body.removeprefix(BOM)):
        try:
            found.append(_lenient(candidate))
        except ValueError:
            continue
    return found


class Wire:
    """Every frame a ``Session`` writes, each body resolved to the message object it encodes."""

    def __init__(self) -> None:
        self.objects: list[Any] = []
        self.frames: list[tuple[bytes, Any]] = []
        self.origin_errors: list[str] = []

    def resolve(self, raw: bytes) -> Any:
        end = raw.find(b"\n\r\n")
        body = b"" if end < 0 else raw[end + 3 :]
        if body in EMPTY_BODIES:
            return None
        for value in _decoded(body):
            for made in reversed(self.objects):
                if made == value:
                    return made
            if value == NOT_AN_OBJECT:
                return value
        raise AssertionError(f"a body that no message of the kit encodes: {body[:200]!r}")

    def sources(self) -> set[tuple[str, str, int]]:
        found: set[tuple[str, str, int]] = set()
        stack = [value for _, value in self.frames]
        while stack:
            value = stack.pop()
            if isinstance(value, kit_messages.Message):
                found.add(value.source)
            if isinstance(value, dict):
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)
        return found


def _wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Record every message the kit makes or encodes, and every frame it writes. A frame that can't be resolved
    to a message, or isn't a copy of an example, is recorded in `origin_errors` with its raw bytes and still
    forwarded, so the provider judges it as it would."""
    wire = Wire()
    tag, dumps, send_bytes = kit_messages._tag, framing.dumps, Session.send_bytes

    def made(value: Any, source: tuple[str, str, int]) -> kit_messages.Message:
        message = tag(value, source)
        wire.objects.append(message)
        return message

    def encoded(value: Any) -> bytes:
        wire.objects.append(value)
        return dumps(value)

    def written(self: Session, raw: bytes, **options: Any) -> None:
        value = None
        try:
            value = wire.resolve(raw)
            if value is not None:
                _check_origin(value)
        except AssertionError as error:
            wire.origin_errors.append(str(error))
        wire.frames.append((raw, value))
        send_bytes(self, raw, **options)

    monkeypatch.setattr(kit_messages, "_tag", made)
    monkeypatch.setattr(framing, "dumps", encoded)
    monkeypatch.setattr(Session, "send_bytes", written)
    return wire


@pytest.fixture(scope="module")
def full_run() -> tuple[int, Results, Wire]:
    """One full run of the kit against the raw provider, with every message and frame recorded, shared by the
    cases that judge its exit status and its wire: a run takes seconds (it waits out cancel graces)."""
    printed = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        wire = _wire(patch)
        provider = [sys.executable, str(RAW)]
        with redirect_stdout(printed), redirect_stderr(io.StringIO()):
            status = command.main(["conformance", "--format", "json", *RAW_OPTIONS, *FAST, "--", *provider])
    return status, _results(printed.getvalue()), wire


def _published(definitions: tuple[str, ...]) -> set[tuple[str, int]]:
    return {key for key in _published_invalid() if key[0] in definitions}


def _published_root_requests() -> set[tuple[str, int]]:
    """The root schema's invalid examples that mutate a request, read straight from the packaged file."""
    path = files("benchhand_contracts") / "examples" / "provider" / "protocol.examples.json"
    (root,) = [e for e in json.loads(path.read_text(encoding="utf-8"))["cases"] if "#" not in e["schema_id"]]
    return {
        ("protocol.schema.json", index)
        for index, entry in enumerate(root["invalid"])
        if {"id", "method"} <= set(root["valid"][entry["example"]])
    }


def _published_invalid_sent_by(case: str) -> set[tuple[str, int]]:
    """The invalid examples the named examples case sends: its own messages, and for the hook case the 6 of
    the declared ``cli/run`` hook's params and input."""
    sent = {
        "request-examples": ("Request",),
        "initialize-examples": ("InitializeParams",),
        "hook-examples": ("HookParamsBase", *CLI_RUN_OWN),
        "cancel-examples": ("CancelParams", "Notification"),
    }[case]
    root = _published_root_requests() if case == "request-examples" else set()
    return _published(sent) | root


def test_each_invalid_example_of_a_message_a_host_sends_goes_on_the_wire(
    full_run: tuple[int, Results, Wire],
) -> None:
    """Read back off the wire, not from the kit's own list of what it sends: every invalid example of a
    host message, of the root schema's requests, and of the declared ``cli/run`` hook's own params and
    input."""
    reached = {(definition, index) for definition, kind, index in full_run[2].sources() if kind == "invalid"}
    expected = _published((*HOST_SENT, *CLI_RUN_OWN)) | _published_root_requests()
    assert reached == expected


# Every message the kit sends comes from the schema's examples (FR-059) ---------------------------------


def test_the_message_builders_rebuild_no_nested_object() -> None:
    """``messages.py`` copies each shape from an example and sets single fields; it writes no object with
    fields (the empty input of a hook without a ``Request`` example aside)."""
    tree = ast.parse((KIT / "messages.py").read_text(encoding="utf-8"))
    literals = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Dict) and node.keys]
    assert literals == []


def test_the_kit_refuses_to_send_a_message_that_isnt_a_copy_of_an_example(tmp_path: Path) -> None:
    kit = Kit([sys.executable, str(RAW)], tmp_path, provider_environment([]), FAST_TIMERS)
    with kit.session() as session:
        with pytest.raises(AssertionError, match="only messages that come from the schema's examples"):
            session.send({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        kit.initialize(session)
        session.initialized()


def test_each_frame_a_full_run_writes_is_a_copy_of_a_schema_example(
    full_run: tuple[int, Results, Wire],
) -> None:
    status, results, wire = full_run
    assert status == EXIT_PASSED, results
    assert wire.origin_errors == []
    assert len(wire.frames) > 150
    raw_probes = [
        value for raw, value in wire.frames if value is None or not raw.startswith(b"Content-Length")
    ]
    assert len(raw_probes) >= 10  # the framing probes are read back too, not only what goes through send
    assert {source[0] for source in wire.sources()} >= {
        "Request",
        "Notification",
        "SuccessResponse",
        "InitializeParams",
        "HookParamsBase",
        "CancelParams",
        "CliRunParams",
        "CliRunInput",
        "protocol.schema.json",
    }


def test_the_wire_check_refuses_a_body_or_a_nested_object_written_by_hand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = _wire(monkeypatch)
    with pytest.raises(AssertionError, match="no message of the kit encodes"):
        wire.resolve(framing.encode_frame(b'{"jsonrpc":"2.0","id":1,"method":"x-conformance/y"}'))
    request = kit_messages.request(1, "cli/run", None)
    request["params"] = {"projectRoot": "/a", "outDir": "/a/out", "input": {}}
    with pytest.raises(AssertionError, match="/params/outDir differs from the example"):
        _check_origin(request)
    request["params"] = {"x-conformance/hand": True}
    with pytest.raises(AssertionError, match="added or removed"):
        _check_origin(request)
    params = kit_messages.hook_params("cli/run", "/a", "/a/out", None)
    params["outDir"] = 7
    _check_origin(params)  # a valid example's outDir may be set to anything a case needs
    invalid = kit_messages.invalid_examples()[0].instance
    invalid["x"] = 1
    with pytest.raises(AssertionError, match="added or removed"):
        _check_origin(invalid)


def test_an_initialize_message_is_the_example_with_only_the_fields_a_case_sets() -> None:
    example = kit_messages.examples("InitializeParams")[0][0]
    built = kit_messages.initialize_params(
        features=("progress", "cancel"), versions=(1, 1), limit=16777216, project_root="/work/lamp"
    )
    assert built["host"] == example["host"]
    assert built["limits"] == example["limits"]
    assert built["projectRoot"] == example["projectRoot"]
    assert built["protocolVersion"] == 1
    assert built["capabilities"]["features"] == ["progress", "cancel"]
    assert built["capabilities"]["hooks"][:2] == ["kernel", "cad-app"]


def test_the_requests_the_kit_sends_to_a_hook_take_their_input_from_the_request_example() -> None:
    assert kit_messages.default_input("cli/run") == {"command": "probe", "args": []}
    assert kit_messages.default_input("kernel/build") == {}
    assert contract.hook_method("cli", "run") == "cli/run"
    assert framing.MAX_DEPTH == 64


# Typed call inputs ------------------------------------------------------------------------------------


def _inputs_file(folder: Path, call: Any) -> Path:
    path = folder / "conformance-inputs.json"
    path.write_text(json.dumps({"cli/run": {"call": call}}), encoding="utf-8")
    return path


def test_an_input_names_a_fixture_beside_its_file_and_the_outdir_and_project_root_of_each_call(
    tmp_path: Path,
) -> None:
    calls = [
        {"command": "probe", "args": []},
        {
            "command": "probe",
            "args": ["${inputsDir}/model.py", "${outDir}/part.step", "${projectRoot}/x", "${other}"],
        },
    ]
    kit = Kit(
        command=[],
        scratch=tmp_path,
        env={},
        inputs=load_inputs(_inputs_file(tmp_path, calls)),
    )
    root = tmp_path / "project"
    stand_in = types.SimpleNamespace(project_root=root, next_id=lambda: 7, kit_paths=set())
    session: Any = stand_in

    params = kit.hook_params(session, "cli/run", index=1)

    assert kit.call_count("cli/run") == 2
    assert params["outDir"] == f"{root}/out/7"
    assert params["input"] == {
        "command": "probe",
        "args": [f"{tmp_path}/model.py", f"{root}/out/7/part.step", f"{root}/x", "${other}"],
    }
    assert (root / "out" / "7").is_dir()


def _fixtures_inputs(folder: Path, declared: Any) -> Path:
    path = folder / "conformance-inputs.json"
    path.write_text(
        json.dumps({"$fixtures": declared, "cli/run": {"call": {"command": "probe", "args": []}}}),
        encoding="utf-8",
    )
    return path


def test_a_fixtures_folder_the_file_declares_is_copied_into_each_sessions_project_root(
    tmp_path: Path,
) -> None:
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "box.step").write_text("STEP", encoding="utf-8")
    kit_folder = tmp_path / "kit"
    kit_folder.mkdir()
    inputs = load_inputs(_fixtures_inputs(kit_folder, "../shared"))
    assert inputs.fixtures == (tmp_path / "shared").resolve()
    assert "$fixtures" not in inputs
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    kit = Kit(
        command=[sys.executable, str(RAW)], scratch=scratch, env={}, inputs=inputs, fixtures=inputs.fixtures
    )

    for _ in range(2):
        with kit.session() as session:
            assert (session.project_root / "fixtures" / "box.step").read_text(encoding="utf-8") == "STEP"
            session.close()

    assert (tmp_path / "shared" / "box.step").read_text(encoding="utf-8") == "STEP"


def test_a_file_without_fixtures_seeds_no_fixtures_folder(tmp_path: Path) -> None:
    inputs = load_inputs(_inputs_file(tmp_path, {"command": "probe", "args": []}))
    assert inputs.fixtures is None
    kit = Kit(command=[sys.executable, str(RAW)], scratch=tmp_path / "s", env={}, inputs=inputs)
    (tmp_path / "s").mkdir()
    with kit.session() as session:
        assert not (session.project_root / "fixtures").exists()
        session.close()


@pytest.mark.parametrize(
    ("declared", "diagnostic"),
    [
        ("missing", r"\$fixtures names missing, which is not a folder"),
        ("/etc", r"\$fixtures must be a folder, relative to this file"),
        ("", r"\$fixtures must be a folder, relative to this file"),
        (3, r"\$fixtures must be a folder, relative to this file"),
        (["a"], r"\$fixtures must be a folder, relative to this file"),
        (None, r"\$fixtures must be a folder, relative to this file"),
    ],
    ids=["absent", "absolute", "empty", "int", "list", "null"],
)
def test_a_fixtures_key_that_is_not_an_existing_relative_folder_is_refused(
    tmp_path: Path, declared: Any, diagnostic: str
) -> None:
    with pytest.raises(kit_session.SuiteError, match=diagnostic):
        load_inputs(_fixtures_inputs(tmp_path, declared))


def test_a_fixtures_folder_holding_a_link_is_refused_before_any_provider_runs(tmp_path: Path) -> None:
    (tmp_path / "shared").mkdir()
    (tmp_path / "real.step").write_text("STEP", encoding="utf-8")
    (tmp_path / "shared" / "linked.step").symlink_to(tmp_path / "real.step")
    started = tmp_path / "started"
    command_line = [sys.executable, "-c", f"open({str(started)!r}, 'w').close()"]

    with pytest.raises(kit_session.SuiteError, match=r"holds a symlink, linked\.step"):
        run_conformance(command_line, inputs=load_inputs(_fixtures_inputs(tmp_path, "shared")))

    assert not started.exists()
    assert (tmp_path / "real.step").read_text(encoding="utf-8") == "STEP"


def test_a_kit_given_a_fixtures_folder_with_a_link_in_a_subfolder_refuses_it_before_launch(
    tmp_path: Path,
) -> None:
    (tmp_path / "shared" / "sub").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (tmp_path / "shared" / "sub" / "dir-link").symlink_to(tmp_path / "outside", target_is_directory=True)
    (tmp_path / "scratch").mkdir()
    started = tmp_path / "started"
    kit = Kit(
        command=[sys.executable, "-c", f"open({str(started)!r}, 'w').close()"],
        scratch=tmp_path / "scratch",
        env={},
        fixtures=tmp_path / "shared",
    )
    with pytest.raises(kit_session.SuiteError, match=r"holds a symlink, sub/dir-link"), kit.session():
        pass
    assert not started.exists()


def test_the_call_case_puts_each_call_input_and_names_the_one_that_fails(tmp_path: Path) -> None:
    command_line = [sys.executable, str(RAW)]
    both = [{"command": "probe", "args": []}, {"command": "probe", "args": ["--outside"]}]
    passed = run_conformance(command_line, inputs=load_inputs(_inputs_file(tmp_path, both)), only=["call"])
    assert [(r.status, r.detail) for r in passed.results] == [
        (
            "pass",
            "cli/run (call 1): coverage pass, 0 artifacts; cli/run (call 2): coverage unknown, 0 artifacts",
        )
    ]

    second_bad = [{"command": "probe", "args": []}, {"command": "BAD", "args": []}]
    failed = run_conformance(
        command_line, inputs=load_inputs(_inputs_file(tmp_path, second_bad)), only=["call"]
    )
    assert [r.status for r in failed.results] == ["fail"]
    assert failed.results[0].detail.startswith("cli/run (call 2) failed: invalid-params: ")
    assert failed.exit_code == EXIT_FAILED


@pytest.mark.parametrize(
    "call", [[], [{"command": "probe", "args": []}, "probe"], "probe"], ids=["empty", "not_objects", "string"]
)
def test_a_call_input_that_is_not_an_object_or_a_list_of_objects_is_refused(
    tmp_path: Path, call: Any
) -> None:
    with pytest.raises(kit_session.SuiteError, match=r"cli/run\.call must be one of"):
        load_inputs(_inputs_file(tmp_path, call))


def test_only_a_call_input_may_be_a_list(tmp_path: Path) -> None:
    path = tmp_path / "conformance-inputs.json"
    path.write_text(json.dumps({"cli/run": {"slow": [{"command": "probe", "args": []}]}}), encoding="utf-8")
    with pytest.raises(kit_session.SuiteError, match=r"cli/run\.slow must be one of"):
        load_inputs(path)


# Each call answers its input, with the typed output the contract defines ---------------------------------

TYPED = FIXTURES / "typed_provider.py"
MEASURE = {
    "operation": "measure",
    "geometry": [
        {
            "pn": pn,
            "step": {"path": f"/work/{pn}.step", "sha256": "a" * 64},
            "glb": {"path": f"/work/{pn}.glb", "sha256": "b" * 64},
            "source": "reused",
        }
        for pn in ("LMP-0001", "LMP-0002")
    ],
    "from": {"pn": "LMP-0001"},
    "to": {"pn": "LMP-0002"},
}
FIVE_MM = {"output": {"operation": "measure", "values": {"distance_mm": 5.0}}}


def _typed_call(tmp_path: Path, mode: str, **entry: Any) -> Any:
    """The ``call`` case against the typed provider in ``mode``, for ``cli``-less ``kernel/inspect`` input."""
    path = tmp_path / "conformance-inputs.json"
    path.write_text(json.dumps({"kernel/inspect": {"call": MEASURE, **entry}}), encoding="utf-8")
    command_line = [sys.executable, str(TYPED), mode]
    return run_conformance(command_line, inputs=load_inputs(path), only=["call"], timers=FAST_TIMERS).results[
        0
    ]


def test_a_call_gives_the_typed_output_the_inputs_file_expects(tmp_path: Path) -> None:
    for entry in ({}, {"expect": {"coverage": "pass", "artifacts": [], **FIVE_MM}}):
        result = _typed_call(tmp_path, "ok", **entry)
        assert (result.status, result.detail) == ("pass", "kernel/inspect: coverage pass, 0 artifacts")


@pytest.mark.parametrize(
    ("mode", "entry", "reason"),
    [
        pytest.param(
            "no-output", {}, "the result has no output, which KernelInspectOutput requires", id="empty"
        ),
        pytest.param(
            "no-output",
            {"expect": FIVE_MM},
            "the result has no output, which KernelInspectOutput requires",
            id="empty_expecting",
        ),
        pytest.param("invalid-output", {}, "its output breaks KernelInspectOutput at /", id="invalid"),
        pytest.param(
            "wrong-distance",
            {"expect": FIVE_MM},
            "output.values.distance_mm is 9.0, expected 5.0",
            id="wrong_value",
        ),
        pytest.param(
            "ok",
            {"expect": {"coverage": "fail"}},
            "its coverage is pass, expected fail",
            id="wrong_coverage",
        ),
        pytest.param(
            "ok",
            {"expect": {"artifacts": [{"role": "section", "path": "${outDir}/x.svg"}]}},
            "it lists [], expected ",
            id="missing_artifact",
        ),
    ],
)
def test_a_call_fails_when_its_first_reply_isnt_the_typed_answer(
    tmp_path: Path, mode: str, entry: dict[str, Any], reason: str
) -> None:
    result = _typed_call(tmp_path, mode, **entry)
    assert result.status == "fail"
    assert result.detail.startswith("kernel/inspect didn't answer its input: "), result.detail
    assert reason in result.detail


@pytest.mark.parametrize(
    ("mode", "entry", "detail"),
    [
        pytest.param(
            "second-errors", {}, "kernel/inspect, the second time failed: internal-error: ", id="error"
        ),
        pytest.param(
            "second-no-output",
            {},
            "kernel/inspect, the second time didn't answer its input: the result has no output",
            id="empty",
        ),
        pytest.param(
            "second-wrong-distance",
            {"expect": FIVE_MM},
            "kernel/inspect, the second time didn't answer its input: output.values.distance_mm is 9.0",
            id="wrong_value",
        ),
    ],
)
def test_a_call_fails_when_its_second_reply_isnt_the_typed_answer_though_the_result_is_nondeterministic(
    tmp_path: Path, mode: str, entry: dict[str, Any], detail: str
) -> None:
    result = _typed_call(tmp_path, mode, **entry)
    assert result.status == "fail"
    assert result.detail.startswith(detail), result.detail


SECTION_SVG = {"artifacts": [{"role": "section", "path": "${outDir}/section.svg"}], **FIVE_MM}


def test_a_call_takes_a_listed_artifact_that_has_bytes(tmp_path: Path) -> None:
    result = _typed_call(tmp_path, "section", expect=SECTION_SVG)
    assert (result.status, result.detail) == ("pass", "kernel/inspect: coverage pass, 1 artifacts")


def test_a_call_fails_when_a_listed_artifact_is_an_empty_file(tmp_path: Path) -> None:
    result = _typed_call(tmp_path, "empty-section", expect=SECTION_SVG)
    assert result.status == "fail"
    assert result.detail.startswith("kernel/inspect didn't answer its input: artifact "), result.detail
    assert result.detail.endswith("section.svg is empty")


def test_a_call_fails_when_a_hook_with_a_call_input_wasnt_declared(tmp_path: Path) -> None:
    """The provider declares only ``kernel/inspect``: the manifest-agreement check allows a subset, so the
    ``call`` case itself must see the ``kernel/build`` fixtures it would otherwise skip."""
    path = tmp_path / "conformance-inputs.json"
    path.write_text(
        json.dumps({"kernel/inspect": {"call": MEASURE}, "kernel/build": {"call": {"stage": "parts"}}}),
        encoding="utf-8",
    )
    command_line = [sys.executable, str(TYPED), "ok"]
    result = run_conformance(
        command_line, inputs=load_inputs(path), only=["call"], timers=FAST_TIMERS
    ).results[0]
    assert result.status == "fail"
    assert "kernel/build, which initialize didn't declare" in result.detail, result.detail


def test_a_call_input_that_breaks_its_typed_definition_is_a_fault_of_the_inputs_file(tmp_path: Path) -> None:
    path = tmp_path / "conformance-inputs.json"
    path.write_text(json.dumps({"kernel/inspect": {"call": {"operation": "measure"}}}), encoding="utf-8")
    command_line = [sys.executable, str(TYPED), "ok"]
    with pytest.raises(
        kit_session.SuiteError, match=r"isn't a valid kernel/inspect input: it breaks KernelInspectInput"
    ):
        run_conformance(command_line, inputs=load_inputs(path), only=["call"], timers=FAST_TIMERS)


def test_the_second_expansion_of_a_call_input_is_checked_against_its_typed_definition_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each put expands the input afresh, so a defect in an expansion that only the second one has still
    stops the case before that request is sent."""
    path = tmp_path / "conformance-inputs.json"
    path.write_text(json.dumps({"kernel/inspect": {"call": MEASURE}}), encoding="utf-8")
    real, seen = kit_expect.input_problem, []

    def second_is_broken(method: str, value: Any) -> str | None:
        seen.append(value)
        return real(method, value) if len(seen) == 1 else "it breaks KernelInspectInput at /second"

    monkeypatch.setattr(kit_expect, "input_problem", second_is_broken)
    command_line = [sys.executable, str(TYPED), "ok"]
    with pytest.raises(kit_session.SuiteError, match=r"isn't a valid kernel/inspect input: .*/second"):
        run_conformance(command_line, inputs=load_inputs(path), only=["call"], timers=FAST_TIMERS)
    assert len(seen) == 2


def test_an_expect_entry_needs_one_call_and_names_only_what_the_kit_checks(tmp_path: Path) -> None:
    path = tmp_path / "conformance-inputs.json"
    path.write_text(
        json.dumps({"kernel/inspect": {"call": [MEASURE, MEASURE], "expect": [FIVE_MM]}}), encoding="utf-8"
    )
    with pytest.raises(kit_session.SuiteError, match=r"needs one entry for each of its `call` inputs"):
        load_inputs(path)
    path.write_text(
        json.dumps({"kernel/inspect": {"call": MEASURE, "expect": {"values": {}}}}), encoding="utf-8"
    )
    with pytest.raises(kit_session.SuiteError, match=r"names \['values'\]"):
        load_inputs(path)


# What the kit can't check is reported ----------------------------------------------------------------


def test_the_write_guarantee_outside_the_watched_directories_is_reported_unknown(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, results = _kit(capsys, RAW, None, *RAW_OPTIONS, only="call")
    assert status == 0, results
    assert results["write-scope"]["status"] == "unknown"
    assert "a hook writes only in its own outDir" in results["write-scope"]["summary"]
    assert "package directory, HOME or any other path are unchecked" in results["write-scope"]["detail"]
    status = command.main(["conformance", "--format", "json", "--only", "schema-refusals", "--", "x"])
    entries = json.loads(capsys.readouterr().out)
    assert status == 0
    assert [e["status"] for e in entries] == ["pass", "unknown"]


# The fault provider's late reply never races the host's exit ---------------------------------------------


def _frame(message: dict[str, Any]) -> bytes:
    body = json.dumps(message, separators=(",", ":")).encode("ascii")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def _frames(raw: bytes) -> list[dict[str, Any]]:
    found = []
    while raw:
        head, _, raw = raw.partition(b"\r\n\r\n")
        length = int(head.split(b":")[1])
        found.append(json.loads(raw[:length]))
        raw = raw[length:]
    return found


def test_reply_after_shutdown_always_writes_its_late_reply_even_when_exit_follows_at_once(
    tmp_path: Path,
) -> None:
    """Every message is written in one go, so ``exit`` is read the moment the answer to shutdown is sent."""
    initialize = {
        "protocolVersion": 1,
        "host": {"name": "t", "version": "0"},
        "capabilities": {"hooks": [], "features": []},
        "limits": {},
    }
    call = {
        "projectRoot": str(tmp_path),
        "outDir": str(tmp_path / "out"),
        "input": {"command": "probe", "args": ["--slow"]},
    }
    wire = b"".join(
        _frame(m)
        for m in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": initialize},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "cli/run", "params": call},
            {"jsonrpc": "2.0", "id": 3, "method": "shutdown"},
            {"jsonrpc": "2.0", "method": "exit"},
        )
    )
    for _ in range(40):
        done = subprocess.run(
            [sys.executable, str(RAW), "reply-after-shutdown"],
            input=wire,
            capture_output=True,
            timeout=WAIT,
            check=False,
        )
        replies = [(m["id"], "error" in m) for m in _frames(done.stdout) if "id" in m]
        assert replies == [(1, False), (3, False), (2, True)]
        assert done.returncode == 0

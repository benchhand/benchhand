# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider half of the conformance kit against real provider processes (spec 010 FR-057, FR-059,
SC-011, SC-012): a provider written without the runtime passes every case, each deliberate defect fails the
case that guards it, and every message the kit sends or judges comes from the schema's examples."""

from __future__ import annotations

import ast
import json
import re
import sys
import threading
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider import command, contract, framing
from benchhand_provider.conformance import EXIT_FAILED, EXIT_INCOMPLETE, EXIT_PASSED, Timers
from benchhand_provider.conformance import messages as kit_messages
from benchhand_provider.conformance.cases import CASES, Kit, live, refusals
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
FAULTY_OPTIONS = [
    "--manifest",
    str(FIXTURES / "faulty-provider.toml"),
    "--inputs",
    str(FIXTURES / "raw-inputs.json"),
]
FAST = ["--cancel-grace", "1", "--shutdown-timeout", "2"]
FAST_TIMERS = Timers(cancel_grace=1.0, shutdown=2.0, exit=2.0)
WAIT = 10.0
SCHEMA_URL = "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json"


def _kit(
    capsys: pytest.CaptureFixture[str], script: Path, mode: str | None, *options: str, only: str | None = None
) -> tuple[int, str]:
    """The kit's command line against ``script``; its exit status and what it printed."""
    selected = ["--only", only] if only else []
    provider = [sys.executable, str(script), *([mode] if mode else [])]
    status = command.main(["conformance", *options, *FAST, *selected, "--", *provider])
    captured = capsys.readouterr()
    return status, captured.out + captured.err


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
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, out = _kit(capsys, RAW, None, *RAW_OPTIONS)
    assert status == EXIT_PASSED == 0, out
    assert f"{len(CASES)} passed, 0 failed, 0 incomplete, 0 not applicable" in out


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
    status, out = _kit(capsys, RAW, None, only="initialize,cancel")
    assert status == EXIT_INCOMPLETE == 2, out
    assert "0 passed, 0 failed, 2 incomplete, 0 not applicable" in out
    assert "no --manifest given" in out
    assert "no `slow` input given for cli/run" in out


def test_a_command_that_does_not_start_leaves_the_run_incomplete_and_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = command.main(["conformance", "--only", "initialize", "--", "/nonexistent/provider"])
    assert status == 2
    assert "provider-spawn-failed" in capsys.readouterr().err


def test_a_failed_case_beats_an_incomplete_one_and_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    status, out = _kit(
        capsys,
        FAULTY,
        "needs-network",
        "--manifest",
        str(FIXTURES / "faulty-provider.toml"),
        only="initialize,cancel",
    )
    assert status == EXIT_FAILED == 1, out
    assert "FAIL           initialize" in out
    assert "INCOMPLETE     cancel" in out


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
]


@pytest.mark.parametrize(("mode", "case", "expected"), RUNTIME_FAULTS)
def test_a_fault_of_a_provider_on_the_runtime_fails_its_case_and_the_kit_exits_1(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, expected: str
) -> None:
    status, out = _kit(capsys, FAULTY, mode, *FAULTY_OPTIONS, only=case)
    assert status == EXIT_FAILED, out
    assert f"FAIL           {case}:" in out
    assert expected in out


@pytest.mark.parametrize(("mode", "case", "expected"), RAW_FAULTS)
def test_a_fault_of_a_provider_on_stdio_fails_its_case_and_the_kit_exits_1(
    capsys: pytest.CaptureFixture[str], mode: str, case: str, expected: str
) -> None:
    status, out = _kit(capsys, RAW, mode, *RAW_OPTIONS, only=case)
    assert status == EXIT_FAILED, out
    assert f"FAIL           {case}:" in out
    assert expected in out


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
    status, out = _kit(capsys, FAULTY, mode, *FAULTY_OPTIONS, only=case)
    assert status == EXIT_PASSED, out
    assert note in out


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


# Every invalid example of the schema is refused with its schema path (SC-012) --------------------------


def test_the_kit_judges_exactly_the_invalid_examples_of_the_published_schema() -> None:
    judged = {invalid.key for invalid, _ in refusals()}
    assert judged == _published_invalid()
    assert len(judged) == 83


def test_every_invalid_example_is_refused_with_its_schema_path() -> None:
    paths = {invalid.key: path for invalid, path in refusals()}
    assert set(paths) == _published_invalid()
    assert all(path.startswith(SCHEMA_URL + "#/") for path in paths.values())
    # Literal paths, one for each kind of mutation and each side of the wire.
    assert paths[("HookDecl", 0)] == f"{SCHEMA_URL}#/$defs/HookDecl/required"
    assert paths[("HookDecl", 1)] == f"{SCHEMA_URL}#/$defs/HookDecl/additionalProperties"
    assert paths[("HookDecl", 2)] == f"{SCHEMA_URL}#/$defs/HookKind/enum"
    assert paths[("InitializeParams", 0)] == f"{SCHEMA_URL}#/$defs/InitializeParams/required"
    assert paths[("ErrorResponse", 2)] == f"{SCHEMA_URL}#/$defs/ErrorResponse/properties/jsonrpc/const"
    assert paths[("protocol.schema.json", 0)] == f"{SCHEMA_URL}#/$defs/Request/required"


def test_the_schema_refusals_case_passes_without_a_provider(capsys: pytest.CaptureFixture[str]) -> None:
    status = command.main(["conformance", "--only", "schema-refusals", "--", "/nonexistent/provider"])
    out = capsys.readouterr().out
    assert status == EXIT_PASSED
    assert "83 invalid examples refused, 21 of them also sent to the provider" in out


def _recording(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every message a ``Session`` is asked to send from now on."""
    sent: list[Any] = []
    send = Session.send

    def record(self: Session, message: Any, **options: Any) -> None:
        sent.append(message)
        send(self, message, **options)

    monkeypatch.setattr(Session, "send", record)
    return sent


def _sources(sent: list[Any]) -> set[tuple[str, str, int]]:
    """The example entry of every message and of every params object among ``sent``."""
    found = set()
    for message in sent:
        found.add(message.source)
        params = message.get("params")
        if isinstance(params, kit_messages.Message):
            found.add(params.source)
    return found


def test_each_invalid_example_of_a_message_a_host_sends_is_put_to_the_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _recording(monkeypatch)
    kit = Kit([sys.executable, str(RAW)], tmp_path, provider_environment([]), FAST_TIMERS)
    for name in ("request-examples", "initialize-examples", "hook-examples", "cancel-examples"):
        (case,) = [c for c in CASES if c.name == name]
        case.run(kit)
    reached = {(definition, index) for definition, kind, index in _sources(sent) if kind == "invalid"}
    live_examples = [invalid for invalid, _ in refusals() if live(invalid)]
    assert len(live_examples) == 21
    # A HookParamsBase mutation reaches a hook as the same mutation of the hook's own params.
    for invalid in live_examples:
        if invalid.definition != "HookParamsBase":
            assert invalid.key in reached, invalid.describe()
            continue
        key = invalid.pointer.removeprefix("/")
        calls = [m["params"] for m in sent if m.get("method") == "cli/run"]
        assert any(
            (key in p and key in invalid.instance and p[key] == invalid.instance[key])
            or (key not in p and key not in invalid.instance)
            for p in calls
        ), invalid.describe()


# Every message the kit sends comes from the schema's examples (FR-059) ---------------------------------


def test_no_case_message_is_written_by_hand() -> None:
    for path in sorted(KIT.glob("*.py")):
        if path.name == "messages.py":
            continue
        assert not re.search(r"""["']jsonrpc["']\s*:""", path.read_text(encoding="utf-8")), path.name


def test_the_kit_refuses_to_send_a_message_that_isnt_a_copy_of_an_example(tmp_path: Path) -> None:
    kit = Kit([sys.executable, str(RAW)], tmp_path, provider_environment([]), FAST_TIMERS)
    with kit.session() as session:
        with pytest.raises(AssertionError, match="only messages that come from the schema's examples"):
            session.send({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        kit.initialize(session)
        session.initialized()


def test_each_message_a_full_run_sends_is_a_copy_of_a_schema_example(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _recording(monkeypatch)
    status, out = _kit(capsys, RAW, None, *RAW_OPTIONS)
    assert status == EXIT_PASSED, out
    assert len(sent) > 150
    for message in sent:
        assert isinstance(message, kit_messages.Message)
        example = kit_messages.example_at(message.source)
        assert set(message) <= set(example) | {"x-conformance-unknown"}, (message, example)
        params = message.get("params")
        verbatim = message.source[0] == "protocol.schema.json"  # a root example, sent as it is
        if isinstance(params, dict) and message.source[1] == "valid" and not verbatim:
            assert isinstance(params, kit_messages.Message), message
            assert set(params) <= set(kit_messages.example_at(params.source)) | {
                "x-conformance-unknown",
                "x-conformance-pad",
                "minProtocolVersion",  # optional in the schema, so absent from the example; a case sets it
            }
    sources = _sources(sent)
    assert {definition for definition, _, _ in sources} >= {
        "Request",
        "Notification",
        "SuccessResponse",
        "InitializeParams",
        "HookParamsBase",
        "CancelParams",
        "protocol.schema.json",
    }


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

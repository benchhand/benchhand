# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kit's host half: a fake provider that commits one protocol fault, for a test of the host (FR-058, protocol
section 11).

    python -m benchhand_provider.conformance.fake_provider FAULT [--at initialize|hook] [--spawn-child PIDFILE]

The provider answers ``initialize`` with the ``InitializeResult`` example of the published schema (the hook
``kernel/build``, at most four requests in flight), and every hook request with a passing result, until its
fault strikes. ``FAULT`` is one of:

- ``none``: no fault; the provider that a host uses after another one failed;
- a malformed frame, sent in place of the reply to ``initialize`` or, with ``--at hook``, of the reply to the first
  hook request: ``missing-content-length``, ``duplicate-content-length``, ``oversized-body``, ``deep-nesting``,
  ``duplicate-keys``, ``long-header-line``, ``too-many-headers`` and ``batch``. ``stray-stdout`` writes a line
  outside a frame in the same place, and ``stray-byte`` writes one invalid header byte, with no newline after it,
  and leaves standard output open. The fake hangs after each, so only the host's reaction ends it;
- ``hang-initialize``: never answers ``initialize``;
- ``hang-hook``: writes ``request <id> held`` to standard error on a hook request, then reads nothing more, so a
  cancel isn't seen either;
- ``ignore-cancel``: writes ``request <id> held`` to standard error on a hook request, then ``cancel ignored: <id>``
  on a ``$/cancelRequest``, and never answers the request;
- ``exit-mid-request``: writes ``boom`` to standard error and exits with status 3 on a hook request;
- ``progress-unknown-id``: sends ``$/progress`` for an id nobody asked about, then a valid ``$/progress`` for the
  request, then answers the request;
- ``invalid:<definition>:<index>``: sends the invalid example ``<index>`` of ``$defs/<definition>`` of the schema,
  in the place of a message that would carry it (``INVALID_AT_INITIALIZE`` and ``INVALID_AT_HOOK``). A definition
  the host never receives is in ``NOT_SENT`` with the reason.

``--spawn-child PIDFILE`` starts a child that sleeps, in the provider's process group, and writes its pid to
``PIDFILE`` before the provider reads anything: the process a group kill, or the provider's own end, must reach.

``none`` is a negative fixture for the provider half of the kit, not a known-good control: it accepts ``shutdown``
before ``initialize`` and answers an unknown request as a hook, which the provider-half cases refuse. The
passing control for that half is a conforming reference provider.

The provider writes ``fake-provider ready`` to standard error once it is set up, before it reads a frame, so a
test can start its clock from that line and not from the interpreter's start.

Every message is a copy of an ``examples`` entry of the schema (``messages``, FR-059). Only the malformed frames
are bytes, because no message can hold them.
"""

from __future__ import annotations

import argparse
import copy
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from benchhand_provider import framing
from benchhand_provider.conformance import messages
from benchhand_provider.conformance.messages import Message

PROVIDER_NAME = "fake-provider"
UNKNOWN_ID = 4242
"""The id that ``progress-unknown-id`` reports on: the host never sent it."""
EXIT_STATUS = 3
HOOK = {"kind": "kernel", "id": "build"}
INVALID_PREFIX = "invalid:"

_NO_BODY = b"Content-Length: 2\r\n\r\n{}"


def _with_first_member_twice(message: Message) -> bytes:
    """The body of ``message`` with its first member repeated at the end: a duplicate key, which no message holds."""
    body = framing.dumps(message)
    return body[:-1] + b"," + body[1 : body.index(b",")] + b"}"


def _frame_faults() -> dict[str, bytes]:
    """Each malformed frame, as the bytes that replace a reply (protocol section 1)."""
    nested = b'{"a":' * (framing.MAX_DEPTH + 1) + b"1" + b"}" * (framing.MAX_DEPTH + 1)
    return {
        "missing-content-length": b"X-Pad: 1\r\n\r\n{}",
        "duplicate-content-length": b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        "oversized-body": b"Content-Length: %d\r\n\r\n" % (framing.DEFAULT_MAX_MESSAGE_BYTES + 1),
        "deep-nesting": framing.encode_frame(nested),
        "duplicate-keys": framing.encode_frame(_with_first_member_twice(messages.notification("$/log"))),
        "long-header-line": b"X-Pad: " + b"a" * framing.MAX_HEADER_LINE + b"\r\n\r\n",
        "too-many-headers": b"X-Pad: 1\r\n" * framing.MAX_HEADER_LINES + _NO_BODY,
        "batch": framing.encode_frame(b"[]"),
        "stray-stdout": b"stray output\n",
        "stray-byte": b"{",
    }


FRAME_FAULTS = _frame_faults()
HANGS = ("hang-initialize", "hang-hook")
OTHER_FAULTS = ("none", "ignore-cancel", "exit-mid-request", "progress-unknown-id")

# What carries each invalid example the host receives. A builder gets the id of the request it answers and the
# invalid instance, and returns the messages to send in the place of the answer.
Builder = Callable[[int, Any], list[Message]]


def _result() -> dict[str, Any]:
    """A passing hook result, from the ``SuccessResponse`` example."""
    return copy.deepcopy(messages.valid_examples("SuccessResponse")[0]["result"])


def _error_response(request_id: int, error: Any) -> Message:
    message = messages.failure(request_id, 0, "", "")
    message["error"] = error
    return message


def _initialize_result(**changes: Any) -> dict[str, Any]:
    """The ``InitializeResult`` example that this provider answers with: the hook ``kernel/build``, the example's
    limits otherwise."""
    result = copy.deepcopy(messages.examples("InitializeResult")[0][0])
    result["provider"]["name"] = PROVIDER_NAME
    result["hooks"] = [dict(HOOK)]
    return {**result, **changes}


def _in_result(field: str, wrap: Callable[[Any], Any]) -> Builder:
    """A passing result whose ``field`` holds the invalid instance, as ``wrap`` puts it."""
    return lambda request_id, bad: [messages.success(request_id, {**_result(), field: wrap(bad)})]


def _progress(request_id: int) -> Message:
    """A ``$/progress`` notification for ``request_id``, from the ``ProgressParams`` example."""
    params = messages.valid_examples("ProgressParams")[0]
    params["id"] = request_id
    return messages.notification("$/progress", params)


def _alone(_: int, bad: Any) -> list[Message]:
    return [bad]


INVALID_AT_INITIALIZE: dict[str, Builder] = {
    "InitializeResult": lambda request_id, bad: [messages.success(request_id, bad)],
    "HookDecl": lambda request_id, bad: [messages.success(request_id, _initialize_result(hooks=[bad]))],
    "Limits": lambda request_id, bad: [messages.success(request_id, _initialize_result(limits=bad))],
    "Needs": lambda request_id, bad: [messages.success(request_id, _initialize_result(needs=bad))],
}
"""The definitions the reply to ``initialize`` carries: each invalid instance goes where the valid one would be."""

INVALID_AT_HOOK: dict[str, Builder] = {
    messages.ROOT: _alone,
    "Request": _alone,
    "Notification": _alone,
    "SuccessResponse": _alone,
    "ErrorResponse": _alone,
    "ProgressParams": lambda _, bad: [messages.notification("$/progress", bad)],
    "LogParams": lambda _, bad: [messages.notification("$/log", bad)],
    "ErrorObject": lambda request_id, bad: [_error_response(request_id, bad)],
    "HookResultBase": lambda request_id, bad: [messages.success(request_id, bad)],
    "Coverage": _in_result("coverage", lambda bad: bad),
    "Artifact": _in_result("artifacts", lambda bad: [bad]),
}
"""The definitions a hook's answer, or a message beside it, carries."""

NOT_SENT: dict[str, str] = {
    "InitializeParams": "the host sends it, and refuses an invalid one before it is sent",
    "CancelParams": "the host sends it, and refuses an invalid one before it is sent",
    "HookParamsBase": "the host sends it, and refuses an invalid one before it is sent",
    "CliRunParams": "the host sends it, and refuses an invalid one before it is sent",
    "CliRunInput": "the host sends it, and refuses an invalid one before it is sent",
    "KernelBuildPart": "it is inside the open `input` of a hook, which the host carries as it is (FR-063)",
    "KernelBuildPartResult": "it is inside the open `output` of a hook result, which the host carries as it is (FR-063)",
    "KernelFileRef": "it is inside the open `input` or `output` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelIdentity": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelBuildInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelBuildPartsInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelPartRequest": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelBuildAssembleInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "PartGeometry": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "ExportTree": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "ExportTreeNode": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "ExportTreeLeaf": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelInterferenceOccurrence": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelBuildOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelBuildPartsOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelPartResult": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelPartDiagnostics": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelBuildAssembleOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelExportInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelExportOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelInspectInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelPartRef": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelFaceRef": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelPointRef": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelMeasureInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelSectionInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelMassPropsInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelInterferenceInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelInspectPartsInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelWallThicknessInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelJointSweepInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelSweepJoint": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelSweepFit": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelStepQueryInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelStepFaces": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelStepBounds": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelStepDistance": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelStepFace": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelDiffInput": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelDiffPair": "it is inside the open `input` of a kernel hook, which the host carries as it is (FR-063)",
    "KernelMeasureOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSectionOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelMassPropsOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelInterferenceOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelInspectPartsOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelWallThicknessPart": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelWallThicknessOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelJointSweepOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepRun": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepPass": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepFail": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepBoundary": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepUnknown": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelSweepFixed": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelStepQueryOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelStepFacesValue": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelStepBoundsValue": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelStepDistanceValue": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelDiffOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "KernelQueryInvalidOutput": "it is inside the open `output` of a kernel hook result, which the host carries as it is (FR-063)",
    "CadAppUnfoldInput": "the host sends it, and refuses an invalid one before it is sent",
    "CadAppUnfoldOutput": "it is inside the open `output` of a hook result; the host's cad-app/unfold check refuses it",
    "CadAppUnfoldFlatSize": "it is inside a CadAppUnfoldOutput, which the host's cad-app/unfold check refuses",
    "CadAppUnfoldBend": "it is inside a CadAppUnfoldOutput, which the host's cad-app/unfold check refuses",
    "CadAppUnfoldWarning": "it is inside a CadAppUnfoldOutput, which the host's cad-app/unfold check refuses",
    **dict.fromkeys(
        (
            "CadAppDocumentExportInput",
            "CadAppRotation",
            "CadAppDocumentVersion",
            "CadAppDocumentMaterial",
            "CadAppDocumentPart",
            "CadAppDocumentSubassembly",
            "CadAppDocumentOccurrence",
            "CadAppDocumentJoint",
        ),
        "it is inside the `input` of a cad-app/document-export request, which the host sends",
    ),
    **dict.fromkeys(
        ("CadAppDocumentExportOutput", "CadAppDocumentProperties", "CadAppDocumentObject"),
        "it is inside the open `output` of a cad-app/document-export result, which the host carries as it is",
    ),
    "SolverMeshInput": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverGroupRequest": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverMeshOutput": "it is inside the open `output` of a solver hook result, which the host carries as it is (FR-063)",
    "SolverGroupCount": "it is inside the open `output` of a solver hook result, which the host carries as it is (FR-063)",
    "SolverGroupMap": "it is the group map file a solver/mesh hook writes, which the host carries as a path and never reads",
    "SolverGroup": "it is the group map file a solver/mesh hook writes, which the host carries as a path and never reads",
    "SolverDensityInput": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverElasticMaterial": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverDensityCase": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverDensityLoad": "it is inside the open `input` of a solver hook, which the host carries as it is (FR-063)",
    "SolverDensityOutput": "it is inside the open `output` of a solver hook result, which the host carries as it is (FR-063)",
}
"""The definitions with invalid examples that this provider doesn't send to the host, each with its reason."""


class FakeProvider:
    """One fake provider on a pair of streams: reads the host's frames and commits its fault."""

    def __init__(self, fault: str, at: str, stdin: IO[bytes], stdout: IO[bytes]) -> None:
        self._fault = fault
        self._at = at
        self._stdin = stdin
        self._stdout = stdout
        self._handlers: dict[str, Callable[[dict[str, Any]], None]] = {
            "initialize": self._on_initialize,
            "shutdown": lambda message: self._send(messages.success(message["id"])),
            "$/cancelRequest": self._on_cancel,
        }
        self._faulty_frame = FRAME_FAULTS.get(fault)
        self._invalid = self._find_invalid(fault)

    @staticmethod
    def _find_invalid(fault: str) -> messages.Invalid | None:
        if not fault.startswith(INVALID_PREFIX):
            return None
        _, definition, index = fault.split(":")
        for each in messages.invalid_examples():
            if (each.definition, each.index) == (definition, int(index)):
                return each
        raise SystemExit(f"{fault}: the schema has no such invalid example")

    def run(self) -> None:
        """Serve until the host closes standard input or says `exit`."""
        while True:
            body = framing.read_frame(self._stdin, lambda: 1 << 25)
            if body is None:
                return
            message = framing.loads_strict(body)
            method = message.get("method")
            if method == "exit":
                return
            handler = self._handlers.get(method)
            if handler is not None:
                handler(message)
            elif "id" in message and method is not None:
                self._on_hook(message)

    def _send(self, message: Any) -> None:
        self._stdout.write(framing.encode_frame(framing.dumps(message)))
        self._stdout.flush()

    def _send_raw(self, data: bytes) -> None:
        self._stdout.write(data)
        self._stdout.flush()

    def _on_initialize(self, message: dict[str, Any]) -> None:
        request_id = message["id"]
        if self._fault == "hang-initialize":
            hang()
        if self._faulty_frame is not None and self._at == "initialize":
            self._commit_frame()
        if self._invalid is not None and self._invalid.definition in INVALID_AT_INITIALIZE:
            for each in INVALID_AT_INITIALIZE[self._invalid.definition](request_id, self._invalid.instance):
                self._send(each)
            return
        self._send(messages.success(request_id, _initialize_result()))

    def _commit_frame(self) -> None:
        assert self._faulty_frame is not None
        self._send_raw(self._faulty_frame)
        hang()

    def _on_cancel(self, message: dict[str, Any]) -> None:
        if self._fault == "ignore-cancel":
            note(f"cancel ignored: {message['params']['id']}")

    def _on_hook(self, message: dict[str, Any]) -> None:
        request_id = message["id"]
        if self._faulty_frame is not None and self._at == "hook":
            self._commit_frame()
        if self._fault in ("hang-hook", "ignore-cancel"):
            note(f"request {request_id} held")
        if self._fault == "hang-hook":
            hang()
        if self._fault == "exit-mid-request":
            note("boom")
            raise SystemExit(EXIT_STATUS)
        if self._fault == "progress-unknown-id":
            self._send(_progress(UNKNOWN_ID))
            self._send(_progress(request_id))
        if self._invalid is not None and self._invalid.definition in INVALID_AT_HOOK:
            for each in INVALID_AT_HOOK[self._invalid.definition](request_id, self._invalid.instance):
                self._send(each)
            return
        if self._fault != "ignore-cancel":
            self._send(messages.success(request_id, _result()))


def note(line: str) -> None:
    """One line on standard error, the human log of protocol section 1."""
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def hang() -> None:
    """Never return: the host's timer, or its kill, ends the provider."""
    while True:
        time.sleep(60)


def spawn_child(pid_file: Path) -> None:
    """Start a child that sleeps, in this process group, and record its pid."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    pid_file.write_text(str(child.pid))


def faults() -> list[str]:
    """Every fault but the invalid examples, which are ``invalid:<definition>:<index>``."""
    return [*FRAME_FAULTS, *HANGS, *OTHER_FAULTS]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fake_provider", description=(__doc__ or "").split("\n")[0])
    parser.add_argument("fault", help="one of: " + ", ".join(faults()) + ", or invalid:<definition>:<index>")
    parser.add_argument("--at", choices=("initialize", "hook"), default="initialize")
    parser.add_argument("--spawn-child", type=Path, metavar="PIDFILE")
    args = parser.parse_args(argv)
    if args.fault not in faults() and not args.fault.startswith(INVALID_PREFIX):
        parser.error(f"unknown fault {args.fault!r}")
    if args.spawn_child is not None:
        spawn_child(args.spawn_child)
    note("fake-provider ready")
    FakeProvider(args.fault, args.at, sys.stdin.buffer, sys.stdout.buffer).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

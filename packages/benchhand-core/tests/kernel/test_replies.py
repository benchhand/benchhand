# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel tool takes of a hook's reply when the reply has no output (spec 016, FR-034, FR-035, FR-053).

A ``fail`` or ``unknown`` coverage with no output is one ``error`` finding and no output. A reason that opens with
``kernel.<code>: `` gives the finding that code and the rest as its message; any other reason keeps the code the tool
names. An output that breaks the hook's contract is ``kernel.reply_invalid``. Each case builds the reply a provider
host hands over and reads the answer's findings, never an English text."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import Answer, answer_export, answer_inspect
from benchhand_core.providers.calls import HookOutcome

SUBJECT = "LMP-0001"


def _reply(coverage: str, reason: str | None, result: dict[str, Any] | None = None) -> KernelReply:
    return KernelReply(HookOutcome(coverage, reason, result), "kernel-cadquery")


def _only(answer: Answer) -> tuple[str, str, Severity, str | None]:
    assert answer.output is None and not answer.refused
    (found,) = answer.findings
    return found.code, found.message, found.severity, found.subject


REASONS = [
    pytest.param(
        "kernel.mesh_broken: the STEP has no solid", "kernel.mesh_broken", "the STEP has no solid", id="code"
    ),
    pytest.param(
        "kernel.mesh_broken: first line\nsecond line",
        "kernel.mesh_broken",
        "first line\nsecond line",
        id="code-and-a-reason-of-two-lines",
    ),
    pytest.param("the STEP has no solid", None, "the STEP has no solid", id="no-code"),
    pytest.param(None, None, "the provider gave no reason", id="no-reason"),
    pytest.param("", None, "the provider gave no reason", id="empty-reason"),
    pytest.param("Kernel.mesh_broken: x", None, "Kernel.mesh_broken: x", id="capital-prefix"),
    pytest.param("kernel.mesh_broken:x", None, "kernel.mesh_broken:x", id="no-space"),
    pytest.param("mesh kernel.mesh_broken: x", None, "mesh kernel.mesh_broken: x", id="code-not-first"),
    pytest.param("kernel.Mesh2: x", None, "kernel.Mesh2: x", id="code-with-a-digit-or-capital"),
]
"""A coverage reason, the code it opens with (None for no code, so the tool's own) and the message of the finding."""
NO_FILES = {"output": {"kernel": {"name": "build123d", "version": "0.13.0"}, "files": [], "checks": []}}
A_FILE = {
    "pn": SUBJECT,
    "format": "stl",
    "path": "/out/parts/LMP-0001/part.stl",
    "sha256": "a" * 64,
    "bytes": 10,
}
ONE_FILE = {"output": {**NO_FILES["output"], "files": [A_FILE], "checks": []}}  # type: ignore[dict-item]


@pytest.mark.parametrize("coverage", ["fail", "unknown", "pass"])
@pytest.mark.parametrize(("reason", "code", "message"), REASONS)
def test_a_reply_with_no_output_is_one_error_with_the_code_its_reason_opens_with_else_reply_invalid(
    coverage: str, reason: str | None, code: str | None, message: str
) -> None:
    for answer in (
        answer_export(_reply(coverage, reason, {}), SUBJECT),
        answer_inspect(_reply(coverage, reason, {}), SUBJECT, "bounding_box"),
        answer_export(_reply(coverage, reason, None), SUBJECT),
    ):
        assert _only(answer) == (code or "kernel.reply_invalid", message, Severity.error, SUBJECT)


@pytest.mark.parametrize("coverage", ["fail", "unknown"])
@pytest.mark.parametrize(("reason", "code", "message"), REASONS)
def test_an_export_reply_that_lists_no_file_and_isn_t_a_pass_is_an_error_naming_why(
    coverage: str, reason: str | None, code: str | None, message: str
) -> None:
    answer = answer_export(_reply(coverage, reason, NO_FILES), SUBJECT)

    assert _only(answer) == (code or "kernel.export_failed", message, Severity.error, SUBJECT)


@pytest.mark.parametrize(
    ("coverage", "warned"), [("pass", []), ("unknown", ["kernel.coverage_unknown"]), ("fail", [])]
)
def test_an_export_reply_that_lists_files_is_kept_and_only_an_unknown_coverage_adds_a_warning(
    coverage: str, warned: list[str]
) -> None:
    answer = answer_export(_reply(coverage, "one mesh wasn't judged", ONE_FILE), SUBJECT)

    assert answer.output is not None and not answer.refused
    assert [each.code for each in answer.findings] == warned
    assert [(each.severity, each.subject, each.message) for each in answer.findings] == [
        (Severity.warning, SUBJECT, "one mesh wasn't judged")
    ] * len(warned)


def test_an_export_reply_that_passes_with_no_file_is_kept_with_no_finding() -> None:
    answer = answer_export(_reply("pass", None, NO_FILES), SUBJECT)

    assert answer.output is not None and answer.findings == ()


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(lambda reply: answer_export(reply, SUBJECT), id="export"),
        pytest.param(lambda reply: answer_inspect(reply, SUBJECT, "bounding_box"), id="inspect"),
    ],
)
def test_an_output_that_breaks_the_hook_s_contract_is_reply_invalid_and_no_output(answer: Any) -> None:
    reply = _reply("pass", None, {"output": {"not": "an output"}})

    result = answer(reply)

    assert _only(result)[0::2] == ("kernel.reply_invalid", Severity.error)
    assert result.findings[0].subject == SUBJECT


@pytest.mark.parametrize("reason", ["kernel.mesh_broken: ", "kernel.mesh_broken:  \n"])
@pytest.mark.parametrize("coverage", ["fail", "unknown"])
@pytest.mark.parametrize("kind", ["export", "inspect"])
def test_a_reason_that_is_only_a_code_is_still_an_error_finding(
    kind: str, coverage: str, reason: str
) -> None:
    """Bead bhn-ikjej: a reason that names only a code is still one error finding with that code and a message
    naming it, never a refusal of the finding contract."""
    reply = _reply(coverage, reason, {"coverage": {"status": coverage}})

    answer = answer_export(reply, SUBJECT) if kind == "export" else answer_inspect(reply, SUBJECT, "measure")

    assert answer.output is None
    (finding,) = answer.findings
    assert (finding.code, finding.severity) == ("kernel.mesh_broken", Severity.error)
    assert finding.message

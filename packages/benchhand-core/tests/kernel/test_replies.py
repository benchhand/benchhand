# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel tool takes of a hook's reply when it names a code but no result (spec 016, FR-034, FR-035)."""

from __future__ import annotations

import pytest
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_export, answer_inspect
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.record.finding import Severity

CODE = "kernel.mesh_broken"


def _reply(coverage: str, reason: str) -> KernelReply:
    return KernelReply(HookOutcome(coverage, reason, {"coverage": {"status": coverage}}), "kernel-build123d")


@pytest.mark.parametrize("reason", [f"{CODE}: ", f"{CODE}:  \n"])
@pytest.mark.parametrize("coverage", ["fail", "unknown"])
@pytest.mark.parametrize("kind", ["export", "inspect"])
def test_a_reason_that_is_only_a_code_is_still_an_error_finding(
    kind: str, coverage: str, reason: str
) -> None:
    reply = _reply(coverage, reason)

    answer = (
        answer_export(reply, "part.step")
        if kind == "export"
        else answer_inspect(reply, "part.step", "measure")
    )

    assert answer.output is None
    (finding,) = answer.findings
    assert finding.code == CODE
    assert finding.severity == Severity.error
    assert finding.message


def test_a_reason_after_its_code_is_the_message() -> None:
    answer = answer_export(_reply("fail", f"{CODE}: the mesh has a hole"), "part.step")

    (finding,) = answer.findings
    assert (finding.code, finding.message) == (CODE, "the mesh has a hole")

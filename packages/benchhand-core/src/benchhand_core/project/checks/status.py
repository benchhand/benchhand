# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a save check finds, and how its findings become one check result (design-v8.7 §2, Check results).

A check gives :class:`Issue` values, each a finding with the status it stands for: ``fail``, ``unknown`` or ``warn``.
A check that finds nothing is ``pass``. The result's status is the worst of its issues, in the order ``fail``,
``unknown``, ``warn``: an ``unknown`` is never read as a pass (constitution V), and every issue stays in the
result's ``report``, so a worse one never hides another."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Unpack

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)

from benchhand_core.record.finding import FindingFields, error, warning

FAIL = CheckResultStatus.fail
UNKNOWN = CheckResultStatus.unknown
WARN = CheckResultStatus.warn
PASS = CheckResultStatus.pass_

# The subject of a save check: the whole project, as the save sees it.
SUBJECT = "project"
_SEVERITY_ORDER = (FAIL, UNKNOWN, WARN)


@dataclass(frozen=True)
class Issue:
    """One finding of a check and the status it gives the check."""

    status: CheckResultStatus
    finding: Finding


def issue(
    status: CheckResultStatus, code: str, path: str, message: str, **optional: Unpack[FindingFields]
) -> Issue:
    """The issue ``code`` about the file ``path``. A ``fail`` is a blocking finding; ``unknown`` and ``warn`` are not."""
    build = error if status is FAIL else warning
    return Issue(status, build(code, path, message, **optional))


def worst(issues: Iterable[Issue]) -> Issue | None:
    """The first issue of the worst status, or ``None`` when there is none."""
    found = list(issues)
    for status in _SEVERITY_ORDER:
        for each in found:
            if each.status is status:
                return each
    return None


def result(check: str, issues: Iterable[Issue], *, subject: str = SUBJECT) -> CheckResult:
    """The save result of ``check`` on ``subject``: ``pass`` for no issue, else the worst status with its code as the
    reason. Every issue is in ``report["findings"]``, each with the status it stands for."""
    found = tuple(issues)
    top = worst(found)
    if top is None:
        return CheckResult(
            milestone=CheckResultMilestone.save,
            check=check,
            subject=subject,
            status=PASS,
            message=f"{check}: no findings",
        )
    count = sum(1 for each in found if each.status is top.status)
    message = f"{check}: {top.status.value}, {count} finding(s); first: {top.finding.message}"
    listed = [
        {"status": each.status.value, **each.finding.model_dump(mode="json", exclude_none=True)}
        for each in found
    ]
    return CheckResult(
        milestone=CheckResultMilestone.save,
        check=check,
        subject=subject,
        status=top.status,
        reason=top.finding.code,
        message=message,
        report={"findings": listed},
    )

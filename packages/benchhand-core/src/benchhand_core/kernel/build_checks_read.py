# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a finished build's checks say, for the reply that hands its kept result back (bead bhn-69j78).

A ``model/build`` job that exited 0 is ``succeeded`` in the job journal, whatever its checks found: the status is
the process's. So ``jobs.result`` of a credited build doesn't read as a pass on that alone. :func:`checks_read`
gives the reply's verdict from the build milestone's results of the build's own ``checks.json``, ``fail`` with any
``fail``, ``unknown`` with any ``warn`` or ``unknown``, ``pass`` only when every judged result passes, and
``not_assessed`` when none was judged. It also gives an error for each failing check, the first
``FAILS_NAMED`` of them, and one information finding that counts the results by status, so an agent never has
to open the job folder to learn that checks failed."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import Verdict

from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS
from benchhand_core.record.finding import Finding, error, info

CHECK_FAILED = "build.check_failed"
CHECKS_COUNTED = "build.checks_counted"
FAILS_NAMED = 50
"""The most failing checks the reply names one by one; the count names them all."""
_BUILD = "build"
_STATUSES = ("fail", "warn", "unknown", "pass", "not_applicable")
_UNJUDGED = frozenset({"not_applicable"})
_MESSAGE_MAX = 2000
_FAILED_ACTION = (
    "Fix what the check names and save a new version, or record why it stands at release with a waiver."
)


@dataclass(frozen=True)
class ChecksRead:
    """The verdict of a build's checks and the findings that say why."""

    verdict: Verdict
    findings: tuple[Finding, ...]


def checks_read(job_id: str, checks: Sequence[Mapping[str, Any]]) -> ChecksRead:
    """The verdict and findings of the build ``job_id`` from ``checks``, the results of its ``checks.json``: only
    those of the build milestone count."""
    built = [each for each in checks if each.get("milestone") == _BUILD]
    path = f"{JOB_DIRS}/{JOB_DIR_PREFIX}{job_id}/checks.json"
    by = Counter(str(each.get("status")) for each in built)
    failing = [each for each in built if each.get("status") == "fail"]
    found = [_failed(path, each) for each in failing[:FAILS_NAMED]]
    found.append(info(CHECKS_COUNTED, path, _counted(by, len(built), len(failing)), subject=job_id))
    return ChecksRead(_verdict(by), tuple(found))


def _verdict(by: Counter[str]) -> Verdict:
    judged = {status for status, count in by.items() if count and status not in _UNJUDGED}
    if "fail" in judged:
        return Verdict.fail
    if judged - {"pass"}:  # warn, unknown, or a status no contract names
        return Verdict.unknown
    return Verdict.pass_ if judged else Verdict.not_assessed


def _failed(path: str, each: Mapping[str, Any]) -> Finding:
    check, subject = str(each.get("check")), str(each.get("subject"))
    message = f"{check} fails on {subject}: {each.get('message', '')}"[:_MESSAGE_MAX]
    return error(CHECK_FAILED, path, message, subject=f"{check}/{subject}", action=_FAILED_ACTION)


def _counted(by: Counter[str], total: int, failing: int) -> str:
    parts = ", ".join(f"{by[status]} {status}" for status in _STATUSES if by[status])
    text = f"the build ran {total} build checks" + (f": {parts}" if parts else "")
    if failing > FAILS_NAMED:
        text += f"; the first {FAILS_NAMED} of the {failing} that fail are named"
    return text + ". The job's succeeded status means only that the build ran to its end."

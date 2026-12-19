# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One finding per doctor check that isn't ``pass`` or ``skip`` (spec 009, FR-009, FR-021, FR-063; ledger 009-M1).

The finding's code is ``doctor.<check id>.<status>``, its subject the check id and its ``action`` the check's fix.
Its severity is ``error`` for a failed required check and ``warning`` for every other: an optional check never
blocks, and a required check that is ``warn`` or ``unknown`` is not a failure. Where a check is about a file, the
finding names it as the check's own finding did: a ``host_path`` shown with ``~`` for the user's configuration, or
the project's ``path``, with the line and column. The envelope builder orders the findings (spec 008, FR-008)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck

__all__ = ["doctor_findings"]

_LOCATION = ("path", "pointer", "host_path", "line", "column")
_QUIET = (CheckStatus.pass_, CheckStatus.skip)


def doctor_findings(
    checks: Sequence[DoctorCheck], places: Mapping[str, Finding] | None = None
) -> list[Finding]:
    """A finding for each of ``checks`` that isn't ``pass`` or ``skip``, in the checks' order. ``places`` maps a
    check id to the finding that says where the check's file is; its location fields are copied."""
    found = places or {}
    return [_finding(check, found.get(check.id)) for check in checks if check.status not in _QUIET]


def _finding(check: DoctorCheck, place: Finding | None) -> Finding:
    failed = check.status is CheckStatus.fail and check.required
    fields: dict[str, object] = {
        "code": f"doctor.{check.id}.{check.status.value}",
        "severity": Severity.error if failed else Severity.warning,
        "message": _message(check),
        "subject": check.id,
    }
    if check.fix is not None:
        fields["action"] = check.fix
    if place is not None:
        fields |= {name: getattr(place, name) for name in _LOCATION if getattr(place, name) is not None}
    return Finding.model_validate(fields)


def _message(check: DoctorCheck) -> str:
    """The check's own message fact when it has one (a configuration or record finding's), else its reason, else
    its title and status."""
    for fact in check.facts or []:
        if fact.name == "message":
            return fact.value
    return check.reason or f"{check.title}: {check.status.value}."

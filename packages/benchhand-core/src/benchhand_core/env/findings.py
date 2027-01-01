# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One finding per doctor check that isn't ``pass`` or ``skip`` (spec 009, FR-009, FR-021, FR-063; ledger 009-M1).

The finding's code is ``doctor.<check id>.<status>``, its subject the check id and its ``action`` the check's fix.
Every code is a literal of the registry (``codes/doctor.py``), so the id part is the check's own id only for a check
the package knows (``uv``, ``git``, ``config``, ``freecad``, ...). A check whose id holds a provider's name
(``provider.manifest.*``, ``provider.environment.*``) or an agent host's registration (``host.claude_code``) has its
family's code, such as ``doctor.provider.environment.warn``; the finding's subject is still the exact id. The
doctor's refusal of a check source is ``doctor.doctor_source.<status>`` and any other id is ``doctor.check.<status>``.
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
_FAMILIES = ("provider.manifest", "provider.environment", "doctor_source", "host")
_KNOWN = frozenset(
    (
        "uv",
        "git",
        "config",
        "fea.solver",
        "viewer.threejs",
        "freecad",
        "kernel.readback",
        "kernel.readback.lock",
        "provider.manifests",
        "provider.names",
    )
)

# One entry for each code, each a literal that the code scan reads and ``codes.py`` registers.
_CODES: Mapping[tuple[str, str], Mapping[str, str]] = {
    ("uv", "fail"): {"code": "doctor.uv.fail"},
    ("uv", "warn"): {"code": "doctor.uv.warn"},
    ("uv", "unknown"): {"code": "doctor.uv.unknown"},
    ("git", "fail"): {"code": "doctor.git.fail"},
    ("git", "warn"): {"code": "doctor.git.warn"},
    ("git", "unknown"): {"code": "doctor.git.unknown"},
    ("config", "fail"): {"code": "doctor.config.fail"},
    ("config", "warn"): {"code": "doctor.config.warn"},
    ("config", "unknown"): {"code": "doctor.config.unknown"},
    ("fea.solver", "fail"): {"code": "doctor.fea.solver.fail"},
    ("fea.solver", "warn"): {"code": "doctor.fea.solver.warn"},
    ("fea.solver", "unknown"): {"code": "doctor.fea.solver.unknown"},
    ("viewer.threejs", "fail"): {"code": "doctor.viewer.threejs.fail"},
    ("viewer.threejs", "warn"): {"code": "doctor.viewer.threejs.warn"},
    ("viewer.threejs", "unknown"): {"code": "doctor.viewer.threejs.unknown"},
    ("freecad", "fail"): {"code": "doctor.freecad.fail"},
    ("freecad", "warn"): {"code": "doctor.freecad.warn"},
    ("freecad", "unknown"): {"code": "doctor.freecad.unknown"},
    ("kernel.readback", "fail"): {"code": "doctor.kernel.readback.fail"},
    ("kernel.readback", "warn"): {"code": "doctor.kernel.readback.warn"},
    ("kernel.readback", "unknown"): {"code": "doctor.kernel.readback.unknown"},
    ("kernel.readback.lock", "fail"): {"code": "doctor.kernel.readback.lock.fail"},
    ("kernel.readback.lock", "warn"): {"code": "doctor.kernel.readback.lock.warn"},
    ("kernel.readback.lock", "unknown"): {"code": "doctor.kernel.readback.lock.unknown"},
    ("provider.manifests", "fail"): {"code": "doctor.provider.manifests.fail"},
    ("provider.manifests", "warn"): {"code": "doctor.provider.manifests.warn"},
    ("provider.manifests", "unknown"): {"code": "doctor.provider.manifests.unknown"},
    ("provider.names", "fail"): {"code": "doctor.provider.names.fail"},
    ("provider.names", "warn"): {"code": "doctor.provider.names.warn"},
    ("provider.names", "unknown"): {"code": "doctor.provider.names.unknown"},
    ("provider.manifest", "fail"): {"code": "doctor.provider.manifest.fail"},
    ("provider.manifest", "warn"): {"code": "doctor.provider.manifest.warn"},
    ("provider.manifest", "unknown"): {"code": "doctor.provider.manifest.unknown"},
    ("provider.environment", "fail"): {"code": "doctor.provider.environment.fail"},
    ("provider.environment", "warn"): {"code": "doctor.provider.environment.warn"},
    ("provider.environment", "unknown"): {"code": "doctor.provider.environment.unknown"},
    ("host", "fail"): {"code": "doctor.host.fail"},
    ("host", "warn"): {"code": "doctor.host.warn"},
    ("host", "unknown"): {"code": "doctor.host.unknown"},
    ("doctor_source", "fail"): {"code": "doctor.doctor_source.fail"},
    ("doctor_source", "warn"): {"code": "doctor.doctor_source.warn"},
    ("doctor_source", "unknown"): {"code": "doctor.doctor_source.unknown"},
    ("check", "fail"): {"code": "doctor.check.fail"},
    ("check", "warn"): {"code": "doctor.check.warn"},
    ("check", "unknown"): {"code": "doctor.check.unknown"},
}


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
        **_CODES[_family(check.id), check.status.value],
        "severity": Severity.error if failed else Severity.warning,
        "message": _message(check),
        "subject": check.id,
    }
    if check.fix is not None:
        fields["action"] = check.fix
    if place is not None:
        fields |= {name: getattr(place, name) for name in _LOCATION if getattr(place, name) is not None}
    return Finding.model_validate(fields)


def _family(check_id: str) -> str:
    """The check id a code names: the id of a known check, else the family of a provider's or a refused source's
    check, else ``check``."""
    if check_id in _KNOWN:
        return check_id
    return next((name for name in _FAMILIES if check_id.startswith(name)), "check")


def _message(check: DoctorCheck) -> str:
    """The check's own message fact when it has one (a configuration or record finding's), else its reason, else
    its title and status."""
    for fact in check.facts or []:
        if fact.name == "message":
            return fact.value
    return check.reason or f"{check.title}: {check.status.value}."

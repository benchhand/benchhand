# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``DoctorService`` (spec 009, FR-019 to FR-030; research R7): runs a fixed, ordered list of check sources,
isolates each, folds the required checks into the report's status and times the run.

The service takes values. It reads no environment variable and evaluates no flag; the edge passes the version
and the sources. Fail closed: a source that raises, returns nothing or returns data that breaks the contract
is an ``unknown`` check with a fixed reason, never a pass and never absent. A reason holds the exception's class
and, for an OS error, its errno name; it never quotes host paths, values or OS text."""

from __future__ import annotations

import errno
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from benchhand_contracts import validation
from benchhand_contracts.models.env.doctor_schema import (
    CheckStatus,
    DoctorCheck,
    DoctorReport,
    DoctorStatus,
)
from benchhand_contracts.models.provider.warm_state_schema import WarmState

from .checks import DOCTOR_CHECK_SCHEMA_ID, CheckSource, ProviderNameError, provider_id_segments

_FIX = "Run benchhand doctor again; if the check stays unknown, report its id."
PROVIDER_NAMES_CHECK_ID = "provider.names"
ENVIRONMENT_CHECK_PREFIX = "provider.environment."


def fold_status(checks: Sequence[DoctorCheck]) -> DoctorStatus:
    """FR-022: only required checks count. ``fail`` if one fails; else ``unknown`` if one is unknown or every
    required check is skipped (no required check counts as all skipped); else ``pass``. A required warn or
    skip counts toward ``pass``; an optional check never changes the status."""
    required = [check.status for check in checks if check.required]
    if CheckStatus.fail in required:
        return DoctorStatus.fail
    if CheckStatus.unknown in required:
        return DoctorStatus.unknown
    if all(status is CheckStatus.skip for status in required):
        return DoctorStatus.unknown
    return DoctorStatus.pass_


class DoctorService:
    """Runs ``sources`` in their given order and builds the ``DoctorReport``."""

    def __init__(
        self,
        sources: Iterable[CheckSource],
        *,
        benchhand_version: str,
        provider_names: Iterable[str] = (),
        warm_states: Mapping[str, WarmState] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = tuple(sources)
        self._version = benchhand_version
        self._provider_names = tuple(provider_names)
        self._warm_states = dict(warm_states or {})
        self._clock = clock
        # Every source's identity is read once, here, and never again: ``run`` and a later read can't change it.
        self._identities = _snapshot_identities(self._sources)
        ids = [identity["id"] for identity in self._identities if identity is not None]
        if len(set(ids)) != len(ids):
            raise ValueError("two check sources have one id")
        if not benchhand_version:
            raise ValueError("benchhand_version is empty")
        if any(not check_id.startswith(ENVIRONMENT_CHECK_PREFIX) for check_id in self._warm_states):
            raise ValueError("a warm-up state is for an environment check only")

    def run(self, *, results_unknown: bool = False) -> DoctorReport:
        """Run every source, in order, and fold the report."""
        started = self._clock()
        collision = self._provider_name_check()
        collected, accepted = ([], False) if collision else self._collect()
        checks = [collision] if collision else _with_warm(collected, self._warm_states)
        unknown = not collision and (results_unknown or accepted)
        elapsed_ms = max(0, round((self._clock() - started) * 1000))
        return DoctorReport(
            status=fold_status(checks),
            checks=checks,
            results_unknown=unknown,
            benchhand_version=self._version,
            elapsed_ms=elapsed_ms,
        )

    def _provider_name_check(self) -> DoctorCheck | None:
        try:
            provider_id_segments(self._provider_names)
        except ProviderNameError as error:
            return DoctorCheck(
                id=PROVIDER_NAMES_CHECK_ID,
                title="Provider names",
                owner="doctor",
                required=True,
                status=CheckStatus.fail,
                fix=f"{error}. Rename one provider.",
            )
        return None

    def _collect(self) -> tuple[list[DoctorCheck], bool]:
        """The checks of every source, in order, and whether a source accepted an unsupported FreeCAD (FR-029)."""
        checks: list[DoctorCheck] = []
        accepted = False
        seen: set[str] = set()
        every_id = {identity["id"] for identity in self._identities if identity is not None}
        for index, (source, identity) in enumerate(zip(self._sources, self._identities, strict=True)):
            if identity is None:
                produced = [_refused(index, every_id | seen)]
            else:
                # Every other source's fallback id is reserved up front, so a source can't pre-empt it.
                produced, flag = _run_source(source, identity, seen | (every_id - {identity["id"]}))
                accepted = accepted or flag
            seen.update(check.id for check in produced)
            checks.extend(produced)
        return checks, accepted


_Identity = dict[str, Any]


def _snapshot_identities(sources: Sequence[CheckSource]) -> list[_Identity | None]:
    """Each source's id, title, owner and required flag, or ``None`` for a source whose identity can't be read
    or doesn't build a valid check."""
    identities: list[_Identity | None] = []
    for source in sources:
        try:
            identity = {
                "id": source.id,
                "title": source.title,
                "owner": source.owner,
                "required": source.required,
            }
            _fallback(identity, "probe")
        except Exception:  # noqa: BLE001 - FR-030: a source whose identity breaks is refused, not trusted.
            identities.append(None)
        else:
            identities.append(identity)
    return identities


def _with_warm(checks: list[DoctorCheck], warm_states: Mapping[str, WarmState]) -> list[DoctorCheck]:
    """Each environment check named in ``warm_states`` gets its ``warm`` (FR-024). A state that breaks the
    contract (a progress line with a line feed, say) makes that check ``unknown``, never a check with a bad
    state and never a pass."""
    filled: list[DoctorCheck] = []
    for check in checks:
        state = warm_states.get(check.id)
        if state is None:
            filled.append(check)
            continue
        candidate = _checked(check.model_copy(update={"warm": state}))
        identity = {"id": check.id, "title": check.title, "owner": check.owner, "required": check.required}
        filled.append(candidate or _fallback(identity, "The warm-up state breaks the doctor contract."))
    return filled


def _refused(index: int, taken: set[str]) -> DoctorCheck:
    check_id = f"doctor_source_{index}"
    while check_id in taken:
        check_id += "_x"
    return _fallback(
        {"id": check_id, "title": "Check source", "owner": "doctor", "required": True},
        "The source's identity could not be read, so it was not run.",
    )


def _run_source(source: CheckSource, identity: _Identity, taken: set[str]) -> tuple[list[DoctorCheck], bool]:
    """The source's checks and its ``results_unknown`` (FR-029), both read inside the isolation: a source that
    raises, or whose flag can't be read, is that source's unknown check, and its flag then counts as true, so a
    report never claims known results on a source it couldn't read."""
    try:
        raw = list(source.run())
        accepted = _accepted_unsupported(source)
    except Exception as error:  # noqa: BLE001 - FR-030: any failure in a source is that source's unknown check.
        return [_fallback(identity, _reason_of(error))], _flag_after_failure(source)
    return _judged(raw, identity, taken), accepted


def _accepted_unsupported(source: CheckSource) -> bool:
    """FR-029: a source that accepted an unsupported FreeCAD says so through ``results_unknown``, true after the
    run, and the report then says its results are UNKNOWN."""
    return getattr(source, "results_unknown", False) is True


def _flag_after_failure(source: CheckSource) -> bool:
    """The flag of a source whose run failed: its own when it can be read, else true (fail closed)."""
    try:
        return _accepted_unsupported(source)
    except Exception:  # noqa: BLE001 - a flag that can't be read is not a "no".
        return True


def _judged(raw: list[Any], identity: _Identity, taken: set[str]) -> list[DoctorCheck]:
    if not raw:
        return [_fallback(identity, "The source returned no checks.")]
    checks = [_checked(item) for item in raw]
    if any(check is None for check in checks):
        return [_fallback(identity, "The source returned a check that breaks the doctor contract.")]
    valid = [check for check in checks if check is not None]
    ids = [check.id for check in valid]
    if len(set(ids)) != len(ids) or taken.intersection(ids):
        return [_fallback(identity, "The source returned a check id that is already in the report.")]
    return valid


def _checked(item: Any) -> DoctorCheck | None:
    """A copy of ``item`` built from its wire form, or ``None`` unless it is a check the contract accepts."""
    if not isinstance(item, DoctorCheck):
        return None
    try:
        wire = item.model_dump(mode="json", by_alias=True, exclude_none=True)
        if validation.violations(DOCTOR_CHECK_SCHEMA_ID, wire):
            return None
        return DoctorCheck.model_validate(wire)
    except Exception:  # noqa: BLE001 - a check that can't be read back is invalid.
        return None


def _reason_of(error: Exception) -> str:
    detail = type(error).__name__
    if isinstance(error, OSError) and type(error.errno) is int and error.errno in errno.errorcode:
        detail = errno.errorcode[error.errno]
    return f"The check could not run ({detail})."


def _fallback(identity: _Identity, reason: str) -> DoctorCheck:
    return DoctorCheck(**identity, status=CheckStatus.unknown, reason=reason, fix=_FIX)

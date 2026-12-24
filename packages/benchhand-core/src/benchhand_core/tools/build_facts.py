# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build facts of the advisory flow engine (design-v8.7 §5 Flow graph and §5 Build; §14 M3.8; bead
bhn-ni4ib.9): what a condition of flow.toml reads as ``build``, M3.7's results for the newest version.

:func:`build_reader` gives the flow tools' bodies a :data:`~benchhand_core.flow.advisory.BuildChecks` over the run's
job service. The build fact is the newest version's most recent ``model.build`` attempt, chosen from the project's
job journal before any job directory is looked at: the committed ``model/build`` row of the highest job id whose
call named that version (``JobService.newest_attempts``). A job id is a ULID, so its first 48 bits are the
millisecond it was made in; its other 80 are random, so two attempts made in the same millisecond have no order.

The fact is that attempt's ``checks.json``, each check ``{check, subject, status}``, only when its committed row says
it succeeded, its kept result, read by that row alone (``JobService.kept_of``), names the newest version's commit,
and its job directory holds its receipt, its checks and the outputs the receipt lists, as ``jobs.result`` credits a
build (:func:`~benchhand_core.kernel.build_evidence.credited_checks`). Anything else is why ``build`` is unknown, and
an older attempt never stands in:

- no job service, a job service of another folder, or a journal that is off or can't be read;
- no committed attempt of the version, or one whose row can't be verified or whose id has no time to order it by;
- two newest attempts made in the same millisecond, or an attempt this session holds whose row may be newer and
  isn't committed yet, as a journal busy at its start leaves one: memory and queued writes are never credit;
- a newest attempt that failed, is queued or running, or was cancelled or interrupted;
- a kept result that is gone, can't be read or names another commit, and evidence that doesn't hold."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus

from benchhand_core.flow.advisory import BuildChecks
from benchhand_core.jobs import JobError, JobService
from benchhand_core.jobs.journal import JournalError, UnverifiableEntry
from benchhand_core.jobs.service_reads import Attempts
from benchhand_core.kernel.build_evidence import credited_checks
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.project.ulid import is_ulid, ulid_ms
from benchhand_core.tools.ports import JobServicePort, JobServiceUnavailable

__all__ = ["build_reader", "open_jobs"]

_PREFIX = "it reads build, and no build of the newest version {version} is credited: "
_NO_SERVICE = (
    "it reads build, and this run has no job journal to credit a build of the newest version {version} from"
)
_ELSEWHERE = "the run's job journal is another folder's"
_NO_JOURNAL = "the job journal can't be read ({why})"
_NONE = "the job journal holds no model.build of it"
_UNVERIFIABLE = "a job journal row that may be its newest model.build can't be verified ({rule})"
_UNORDERED = "its newest model.build {job_id} has no time to order it by"
_TIED = (
    "its newest model.builds {first} and {second} started in the same millisecond, so neither is the newest"
)
_UNCOMMITTED = "its model.build {job_id} of this session may be newer and isn't committed to the job journal"
_NOT_SUCCEEDED = "its newest model.build {job_id} is {status}"
_UNKEPT = "its newest model.build {job_id} has no kept result to read ({why})"
_OTHER_COMMIT = "its newest model.build {job_id} built another commit"
_CHECK_FIELDS = ("check", "subject", "status")


def build_reader(jobs: JobServicePort) -> BuildChecks:
    """The reader of the newest version's build over the job service ``jobs``."""

    def read(folder: Path, version: str, commit: str) -> list[dict[str, Any]] | str:
        try:
            found = jobs.run(lambda service: _newest(service, folder, version, commit))
        except JobServiceUnavailable:
            return _NO_SERVICE.format(version=version)
        return found if isinstance(found, list) else _PREFIX.format(version=version) + found

    return read


def open_jobs(jobs: JobServicePort) -> None:
    """Start the run's job service, when it has one and it hasn't started, so a caller that then takes the store
    lock never waits for it: the service's start may take that lock itself to remove a stale job directory."""
    with suppress(JobServiceUnavailable):  # a run with no job service has none to start
        jobs.run(lambda _service: None)


def _newest(service: JobService, folder: Path, version: str, commit: str) -> list[dict[str, Any]] | str:
    """On the job thread: the checks of the newest attempt of ``version`` once credited, else why not."""
    if Path(folder).resolve() != service.project_root:
        return _ELSEWHERE
    try:
        attempts = service.newest_attempts(PARENT_KIND, ("version", version), 2)
    except JournalError as failed:
        return _NO_JOURNAL.format(why=type(failed).__name__)
    newest = _chosen(attempts)
    if isinstance(newest, str):
        return newest
    if newest.status is not JobStatus.succeeded:
        return _NOT_SUCCEEDED.format(job_id=newest.job_id, status=newest.status.value)
    try:
        kept = service.kept_of(newest)
    except JobError as unkept:
        return _UNKEPT.format(job_id=newest.job_id, why=type(unkept).__name__)
    payload = kept.get("payload")
    if not isinstance(payload, Mapping) or payload.get("version_commit") != commit:
        return _OTHER_COMMIT.format(job_id=newest.job_id)
    found = credited_checks(folder, newest.job_id, kept)
    if isinstance(found, Finding):
        return found.message
    return [{key: check.get(key) for key in _CHECK_FIELDS} for check in found]


def _chosen(attempts: Attempts) -> JobJournalEntry | str:
    """The committed row of the newest attempt, once nothing in ``attempts`` may be as new or newer; else why."""
    if not attempts.committed:
        return _UNCOMMITTED.format(job_id=attempts.in_session[-1]) if attempts.in_session else _NONE
    newest = attempts.committed[0]
    if isinstance(newest, UnverifiableEntry):
        return _UNVERIFIABLE.format(rule=newest.rule.value)
    if not is_ulid(newest.job_id):
        return _UNORDERED.format(job_id=newest.job_id)
    made = ulid_ms(newest.job_id)
    for other in attempts.committed[1:]:
        other_id = other.job_id
        if other_id is None or not is_ulid(other_id) or ulid_ms(other_id) >= made:
            return _TIED.format(first=newest.job_id, second=other_id or "of an unreadable row")
    for job_id in attempts.in_session:
        if job_id != newest.job_id and (not is_ulid(job_id) or ulid_ms(job_id) >= made):
            return _UNCOMMITTED.format(job_id=job_id)
    return newest

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build facts of the advisory flow engine (design-v8.7 §5 Flow graph and §5 Build; §14 M3.8; bead
bhn-ni4ib.9): what a condition of flow.toml reads as ``build``, M3.7's results for the newest version.

:func:`build_reader` gives the flow tools' bodies a :data:`~benchhand_core.flow.advisory.BuildChecks` over the run's
job service. The build fact is the newest version's most recent ``model.build`` attempt, chosen from the project's
job journal before any job directory is looked at: the committed ``model/build`` row whose call named that version
and that the journal admitted last, by the ``seq`` its start transaction gave it (``JobService.newest_attempts``),
never by a clock or a job id. The journal's prune never deletes that row while an older attempt of the version
stays (jobs/journal.py).

The fact is that attempt's ``checks.json``, each check ``{check, subject, status, reason, message}``, only when its committed row says
it succeeded, its kept result, read by that row alone (``JobService.kept_of``), names the newest version's commit,
its row is of this host, and its job directory holds its receipt, its checks and the outputs the receipt lists, as
``jobs.result`` credits a build (:func:`~benchhand_core.kernel.build_evidence.credited_checks`). Anything else is why ``build`` is unknown, and
an older attempt never stands in:

- no job service, a job service of another folder, or a journal that is off or can't be read;
- no committed attempt of the version, or a newest one whose row can't be verified or has no ``seq``, as a row the
  handoff copied or an earlier build wrote has none;
- an attempt this session holds whose row may be newer and isn't committed yet, as a journal busy at its start
  leaves one: memory and queued writes are never credit;
- a newest attempt that failed, is queued or running, or was cancelled or interrupted;
- a newest attempt another host ran, as a synced project or a changed host name shows one, which ``jobs.result``
  can't check either (spec 004 FR-016);
- a kept result that is gone, can't be read or names another commit, and evidence that doesn't hold;
- a newest attempt that built some parts of the version, not all: its kept result has no ``attach``, which only a
  build of every part has, so one part's checks never pass a condition over the whole version (bead bhn-fv377);
- a committed row that is no longer the one selected once its evidence held, as another service's start of the
  version admitted meanwhile leaves."""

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
from benchhand_core.jobs.recovery import of_another_host
from benchhand_core.jobs.service_reads import Attempts
from benchhand_core.kernel.build_evidence import credited_checks
from benchhand_core.kernel.jobs import PARENT_KIND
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
_UNORDERED = "its newest model.build {job_id} has no admission order in the job journal"
_UNCOMMITTED = "its model.build {job_id} of this session may be newer and isn't committed to the job journal"
_NOT_SUCCEEDED = "its newest model.build {job_id} is {status}"
_UNKEPT = "its newest model.build {job_id} has no kept result to read ({why})"
_ELSEWHERE_HOST = "its newest model.build {job_id} ran on another host, so it can't be checked from here"
_OTHER_COMMIT = "its newest model.build {job_id} built another commit"
_SOME_PARTS = "its newest model.build {job_id} built some of its parts, not the whole version"
_RESELECTED = "its model.build {job_id} is no longer its newest, as read once its evidence held"
_CHECK_FIELDS = ("check", "subject", "status", "reason", "message")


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
    """On the job thread: the checks of the newest attempt of ``version`` once credited, else why not. Once its
    evidence holds, the attempt is selected again, and a read is credit only when the same committed row is still
    the one selected: an attempt admitted while the evidence was read is newer."""
    if Path(folder).resolve() != service.project_root:
        return _ELSEWHERE
    newest = _selected(service, version)
    if isinstance(newest, str):
        return newest
    if newest.status is not JobStatus.succeeded:
        return _NOT_SUCCEEDED.format(job_id=newest.job_id, status=newest.status.value)
    if of_another_host(newest):  # jobs.result's check of a row it doesn't hold (spec 004 FR-016)
        return _ELSEWHERE_HOST.format(job_id=newest.job_id)
    try:
        kept = service.kept_of(newest)
    except JobError as unkept:
        return _UNKEPT.format(job_id=newest.job_id, why=type(unkept).__name__)
    payload = kept.get("payload")
    if not isinstance(payload, Mapping) or payload.get("version_commit") != commit:
        return _OTHER_COMMIT.format(job_id=newest.job_id)
    if not isinstance(payload.get("attach"), Mapping):  # only a build of every part is attached (model.build)
        return _SOME_PARTS.format(job_id=newest.job_id)
    found = credited_checks(folder, newest.job_id, kept)
    if isinstance(found, Finding):
        return found.message
    again = _selected(service, version)
    if again != newest:
        return again if isinstance(again, str) else _RESELECTED.format(job_id=newest.job_id)
    return [{key: check.get(key) for key in _CHECK_FIELDS} for check in found]


def _selected(service: JobService, version: str) -> JobJournalEntry | str:
    """The committed row of the newest admitted attempt of ``version`` (:func:`_chosen`), else why not."""
    try:
        attempts = service.newest_attempts(PARENT_KIND, ("version", version), 1)
    except JournalError as failed:
        return _NO_JOURNAL.format(why=type(failed).__name__)
    return _chosen(attempts)


def _chosen(attempts: Attempts) -> JobJournalEntry | str:
    """The committed row of the newest admitted attempt, once nothing of this session may be newer; else why."""
    if not attempts.committed:
        return _UNCOMMITTED.format(job_id=attempts.in_session[-1][0]) if attempts.in_session else _NONE
    newest = attempts.committed[0]
    entry = newest.entry
    if isinstance(entry, UnverifiableEntry):
        return _UNVERIFIABLE.format(rule=entry.rule.value)
    if newest.seq is None:
        return _UNORDERED.format(job_id=entry.job_id)
    for job_id, seq in attempts.in_session:
        if job_id != entry.job_id and (seq is None or seq > newest.seq):
            return _UNCOMMITTED.format(job_id=job_id)
    return entry

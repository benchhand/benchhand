# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The run: a job service killed outright on a copy of a project, a new service started on the copy, and the checks."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import (
    Answered,
    Delivered,
    JobService,
    StartReport,
    job_result,
    job_status,
)

from .owner import LONG_KIND, TOOL

OWNER = Path(__file__).with_name("owner.py")
STATE_FOLDER = ".benchhand"
"""The folder the service writes in; the digest leaves it out."""
REPORT_SECONDS = 120.0
"""How long the run waits for the job service process to report its jobs, and to end once killed."""


@dataclass(frozen=True)
class Report:
    files: int
    digest_before: str
    digest_after: str
    owner_returncode: int
    start_report: StartReport
    answers: list[str]
    problems: list[str]


def tree_digest(root: Path) -> tuple[str, int]:
    """The sha256 of a manifest of every entry under ``root``, leaving out the top-level ``.benchhand/``, and the
    entry count. The manifest holds one JSON line per entry, sorted by relative path: the path, its type (file or
    link) and the file's own sha256 or the link's target text, so a changed type, a moved byte or a removed file
    each change it. A link is never followed. A folder that can't be read stops the run."""
    entries: list[tuple[str, str, str]] = []

    def unreadable(error: OSError) -> None:
        raise SystemExit(f"the project copy has a folder that can't be read: {error.__class__.__name__}")

    for folder, subfolders, names in os.walk(root, onerror=unreadable):
        if Path(folder) == root and STATE_FOLDER in subfolders:
            subfolders.remove(STATE_FOLDER)
        links = [name for name in subfolders if Path(folder, name).is_symlink()]
        for name in [*names, *links]:
            path = Path(folder, name)
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                entries.append((relative, "link", os.readlink(path)))
                continue
            file_digest = hashlib.sha256()
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    file_digest.update(block)
            entries.append((relative, "file", file_digest.hexdigest()))
    manifest = hashlib.sha256()
    for entry in sorted(entries):
        manifest.update(json.dumps(entry).encode() + b"\n")
    return manifest.hexdigest(), len(entries)


def _first_line(stream: IO[str], seconds: float) -> str | None:
    """The first line ``stream`` gives within ``seconds``, "" when it closes first, None when the time runs out,
    partial line or not: the read runs in a daemon thread, which the caller's kill of the owner ends."""
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.append(stream.readline()), daemon=True)
    reader.start()
    reader.join(seconds)
    return lines[0] if lines else None


def _kill_owner(project: Path) -> tuple[dict[str, str], int]:
    """Start the job service process on ``project``, read the ids of its two jobs once the short one succeeded and
    the long one runs, kill the process with SIGKILL, and return the ids and its return code."""
    owner = subprocess.Popen([sys.executable, str(OWNER), str(project)], stdout=subprocess.PIPE, text=True)
    try:
        if owner.stdout is None:
            raise RuntimeError("the job service process has no output pipe")
        line = _first_line(owner.stdout, REPORT_SECONDS)
        if line is None:
            raise SystemExit(f"the job service process reported no jobs within {REPORT_SECONDS:.0f} seconds")
        if not line:
            raise SystemExit("the job service process ended before it reported its jobs")
        ids: dict[str, str] = json.loads(line)
    finally:
        owner.kill()
        owner.wait(timeout=REPORT_SECONDS)
        if owner.stdout is not None:
            owner.stdout.close()
    return ids, owner.returncode


def _answers(service: JobService, ids: dict[str, str], problems: list[str]) -> list[str]:
    """The answers of the new service about both jobs, and a problem for each that isn't the one expected."""
    short, long = job_status(service, ids["short"]), job_status(service, ids["long"])
    kept, unkept = job_result(service, ids["short"]), job_result(service, ids["long"])
    lines = []
    if isinstance(short, Answered) and isinstance(kept, Delivered):
        finalised = kept.payload.result.get("status")
        lines.append(
            f"short job {ids['short']}: status {short.handle.status.value}, exit code {short.handle.exit_code}; "
            f"its kept result is an envelope with status {finalised}"
        )
        if (short.handle.status, short.handle.exit_code, finalised) != (
            JobStatus.succeeded,
            0,
            EnvelopeStatus.ok.value,
        ):
            problems.append("the short job did not answer succeeded with exit code 0 and an ok result")
    else:
        lines.append(f"short job {ids['short']}: {type(short).__name__}, result {type(kept).__name__}")
        problems.append("the short job has no final status or no kept result")
    if isinstance(long, Answered) and long.rerun_call is not None:
        call = long.rerun_call
        lines.append(
            f"long job {ids['long']}: status {long.handle.status.value}, exit code {long.handle.exit_code}; "
            f"re-run call {call.tool} with arguments {json.dumps(call.arguments, sort_keys=True)}"
        )
        expected = (JobStatus.interrupted, None, TOOL, {"kind": LONG_KIND, "arguments": {}})
        if (long.handle.status, long.handle.exit_code, call.tool, call.arguments) != expected:
            problems.append("the long job did not answer interrupted with the call that started it")
    else:
        lines.append(f"long job {ids['long']}: {type(long).__name__} with no re-run call")
        problems.append("the long job has no interrupted answer with a re-run call")
    lines.append(f"long job's result: {getattr(unkept, 'code', type(unkept).__name__)}")
    return lines


def run(project: Path) -> Report:
    project = project.resolve()
    if (project / STATE_FOLDER / "state.sqlite").exists():
        raise SystemExit("the project copy already holds a state database; run on a fresh copy")
    before, files = tree_digest(project)
    ids, returncode = _kill_owner(project)
    problems: list[str] = []
    with JobService(project) as service:
        start_report = service.start_report
        answers = _answers(service, ids, problems)
    after, files_after = tree_digest(project)
    if returncode != -signal.SIGKILL:
        problems.append("the job service process did not end by SIGKILL")
    if not start_report.journal_available:
        problems.append("the journal is off")
    if start_report.interrupted != (ids["long"],):
        problems.append("the start report does not list the long job, and only it, as interrupted")
    if start_report.unjudged_staging:
        problems.append("the start kept staging folders it could not judge")
    if (after, files_after) != (before, files):
        problems.append("the project copy changed outside .benchhand/")
    return Report(files, before, after, returncode, start_report, answers, problems)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report and the offline viewer of a build, in its job directory (design-v8.7 §10 Reports and PDF; M4.1, M4.2;
M3.7d, bead bhn-ni4ib.42).

A build whose assembly is credited publishes both, before its outputs are measured, so ``outputs_present`` and the
receipt describe them with the rest. ``viewer/index.html`` is rendered from the verified bytes of the product GLB
the ``assemble`` stage gave (:func:`~benchhand_core.viewer.render_viewer`). ``report/report.json``,
``report/index.html``, ``report/report.pdf`` and ``report/bom.csv`` are rendered from one
:func:`~benchhand_core.report.build_report` over the record the build read before any part ran
(:class:`~benchhand_core.report.build.ReportSource`), the assembly's scene the ``assemble`` stage was sent, each
part's revision in the version's manifest, and the build's matched results of its checks.

Both documents are rendered whole before any file is published, and each file is bounded by
:data:`DOCUMENT_MAX_BYTES`: the viewer's page is sized before it is rendered, ``report.json`` before Typst sets it,
and every rendered file before it is published. A document that can't be rendered or is past the bound is an error,
``build.viewer_refused`` or ``build.report_refused``, and nothing of either is published. Each file goes through
:func:`~benchhand_core.project.job.publish_in_job`, create-only: an entry already at a role is ``build.path_refused``,
and the rest isn't published. Any of these errors fails the build, which then has no receipt.

:class:`Documents` gives the sha256 and size of each file this build published, the bytes the measurement must find
at its role. :func:`withdraw_documents` removes the files a build published once it ends with no receipt: each only
while its role still holds those very bytes, so a file another writer put there stays."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult

from benchhand_core.checks.outputs import DOCUMENT_ROLES, OUTPUT_MAX_BYTES, PlannedOutput, measure
from benchhand_core.kernel.scene import Built
from benchhand_core.project.job import PATH_REFUSED, Job, open_job_folder, publish_in_job
from benchhand_core.record.finding import error
from benchhand_core.report import JSON_PATH, BuildOutcome, ReportRefusedError, build_report, render_report
from benchhand_core.report.build import ReportSource
from benchhand_core.viewer import INDEX_PATH as VIEWER_INDEX
from benchhand_core.viewer import ViewerError, render_viewer, viewer_size

__all__ = [
    "DOCUMENT_MAX_BYTES",
    "REPORT_REFUSED",
    "VIEWER_REFUSED",
    "DocumentInputs",
    "Documents",
    "publish_documents",
    "withdraw_documents",
]

REPORT_REFUSED = "build.report_refused"
VIEWER_REFUSED = "build.viewer_refused"
DOCUMENT_MAX_BYTES = OUTPUT_MAX_BYTES
"""The most bytes of one document file: the bound of every output the build measures, so a file the build publishes
is one it can measure. Read at each call."""
_PROJECT = "project"
_MESSAGE_MAX = 4000
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class DocumentInputs:
    """What a build's documents are rendered from: the assembly's ``scene`` the ``assemble`` stage was sent, the
    verified bytes ``glb`` of its product GLB, the build's matched ``checks`` and the record ``source`` the build
    read before any part ran."""

    scene: Built
    glb: bytes
    checks: Sequence[CheckResult]
    source: ReportSource


@dataclass(frozen=True)
class Documents:
    """The documents of one build: the sha256 and size of each file published, by its role, and the error that
    stopped them, when one did."""

    published: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    error: Finding | None = None


def publish_documents(job: Job, inputs: DocumentInputs) -> Documents:
    """Render the viewer and the report of ``inputs`` and publish every file of both in ``job``'s directory."""
    rendered = _rendered(job, inputs)
    if isinstance(rendered, Finding):
        return Documents(error=rendered)
    published: dict[str, tuple[str, int]] = {}
    for role in DOCUMENT_ROLES:
        data = rendered[role]
        written = _publish(job, role, data)
        if isinstance(written, Finding):
            return Documents(published, written)
        published[role] = (hashlib.sha256(data).hexdigest(), len(data))
    return Documents(published)


def _rendered(job: Job, inputs: DocumentInputs) -> dict[str, bytes] | Finding:
    limit = DOCUMENT_MAX_BYTES
    viewer = _viewer(inputs.glb, limit)
    if isinstance(viewer, Finding):
        return viewer
    report = _report(job, inputs, limit)
    if isinstance(report, Finding):
        return report
    return {**viewer, **report}


def _viewer(glb: bytes, limit: int) -> dict[str, bytes] | Finding:
    """The viewer's page, sized before it is rendered, so a GLB too large to inline is never encoded."""
    size = viewer_size(glb)
    if size > limit:
        message = (
            f"{VIEWER_INDEX} would be {size} bytes with the product GLB inlined, past the {limit} it may hold"
        )
        return _refused(VIEWER_REFUSED, VIEWER_INDEX, message)
    try:
        page = render_viewer(glb).encode("utf-8")
    except ViewerError as refused:
        return _refused(VIEWER_REFUSED, VIEWER_INDEX, str(refused))
    if len(page) > limit:
        return _refused(
            VIEWER_REFUSED, VIEWER_INDEX, f"{VIEWER_INDEX} is {len(page)} bytes, past the {limit}"
        )
    return {VIEWER_INDEX: page}


def _report(job: Job, inputs: DocumentInputs, limit: int) -> dict[str, bytes] | Finding:
    """Every file of the report, rendered once from the build's record; ``report.json`` is bounded before Typst
    sets it, and every file before any is published."""
    try:
        report = build_report(
            inputs.source, BuildOutcome(inputs.scene, inputs.checks), job.revisions, job.version
        )
        rendered = render_report(report, limit=limit)
    except ReportRefusedError as refused:
        detail = "; ".join(f"{each.path}: {each.message}" for each in refused.findings[:1])
        return _refused(REPORT_REFUSED, JSON_PATH, f"{refused}" + (f" ({detail})" if detail else ""))
    files = {role: rendered.get(role) for role in DOCUMENT_ROLES[1:]}
    for role, data in files.items():
        if data is None:
            return _refused(REPORT_REFUSED, role, f"the report's render gave no {role}")
        if len(data) > limit:
            return _refused(
                REPORT_REFUSED, role, f"{role} is {len(data)} bytes, past the {limit} it may hold"
            )
    return {role: data for role, data in files.items() if data is not None}


def _refused(code: str, path: str, why: str) -> Finding:
    message = f"the build has no {path} and no receipt: {why}"
    return error(code, path, message[:_MESSAGE_MAX], subject=_PROJECT)


def _publish(job: Job, role: str, data: bytes) -> Path | Finding:
    """Publish ``data`` at ``role``, create-only; an entry already there, such as a link or another writer's file,
    is ``build.path_refused`` and stays as it was."""
    try:
        return publish_in_job(job, role, data)
    except FileExistsError:
        message = f"{role} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, role, message, subject=_PROJECT)


def withdraw_documents(job: Job, published: Mapping[str, tuple[str, int]]) -> None:
    """Remove each file of ``published`` from ``job``'s directory while its role still holds the bytes the build
    published there, read with no link followed and unlinked only while the name still names that very file. A
    role that holds anything else, or a job directory that isn't the job's any more, is left as it is."""
    if not published:
        return
    root = open_job_folder(job)
    if isinstance(root, Finding):
        return
    try:
        for role, expected in published.items():
            _withdraw(root, role, expected)
    finally:
        os.close(root)


def _withdraw(root: int, role: str, expected: tuple[str, int]) -> None:
    *folders, name = role.split("/")
    try:
        fd = os.dup(root)
    except OSError:
        return
    try:
        for each in folders:
            child = os.open(each, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        (found,) = measure([PlannedOutput(name, _PROJECT)], fd)
        if found.found is None or found.identity is None:
            return
        if (found.found["sha256"], found.found["size"]) != expected:
            return
        now = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if (now.st_dev, now.st_ino) == found.identity[:2]:
            os.unlink(name, dir_fd=fd)
            os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)

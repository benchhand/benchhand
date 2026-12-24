# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report and the offline viewer of a build, in its job directory (design-v8.7 §10 Reports and PDF; M4.1, M4.2;
M3.7d, bead bhn-ni4ib.42).

A build whose assembly is credited publishes both, before its outputs are measured, so ``outputs_present`` and the
receipt describe them with the rest. ``viewer/index.html`` is rendered from the verified bytes of the product GLB
the ``assemble`` stage gave (:func:`~benchhand_core.viewer.render_viewer`). ``report/report.json``,
``report/index.html`` and ``report/report.pdf`` are rendered from one :func:`~benchhand_core.report.build_report`
over the staged source, the assembly's scene, each part's revision in the version's manifest, and the build's
matched results of its checks. Every file of a document is rendered before any is published, and each goes through
:func:`~benchhand_core.project.job.publish_in_job`, create-only: an entry already at a role, such as a link, is
``build.path_refused``, and the rest of that document isn't published.

A document that can't be rendered is published not at all, and gives a warning that says why: the product GLB
isn't a whole GLB 2.0 (``build.viewer_refused``), or the report can't be built or set (``build.report_refused``).
Its roles then hold no bytes, so ``outputs_present`` fails them with ``output.missing``, never a pass."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult

from benchhand_core.kernel.scene import Built
from benchhand_core.project.job import PATH_REFUSED, Job, publish_in_job
from benchhand_core.record.finding import error, warning
from benchhand_core.report import INDEX_PATH as REPORT_INDEX
from benchhand_core.report import (
    JSON_PATH,
    PDF_PATH,
    BuildOutcome,
    ReportRefusedError,
    build_report,
    render_report,
)
from benchhand_core.viewer import INDEX_PATH as VIEWER_INDEX
from benchhand_core.viewer import ViewerError, render_viewer

__all__ = ["REPORT_REFUSED", "REPORT_ROLES", "VIEWER_REFUSED", "publish_documents"]

REPORT_REFUSED = "build.report_refused"
VIEWER_REFUSED = "build.viewer_refused"
REPORT_ROLES = (JSON_PATH, REPORT_INDEX, PDF_PATH)
"""The report's files the build plans (``checks.outputs``), in the order they are published."""
_PROJECT = "project"
_MESSAGE_MAX = 4000


def _viewer(glb: bytes) -> dict[str, bytes] | Finding:
    try:
        return {VIEWER_INDEX: render_viewer(glb).encode("utf-8")}
    except ViewerError as refused:
        return warning(VIEWER_REFUSED, VIEWER_INDEX, str(refused)[:_MESSAGE_MAX], subject=_PROJECT)


def _report(job: Job, scene: Built, checks: Sequence[CheckResult]) -> dict[str, bytes] | Finding:
    try:
        report = build_report(job.source, BuildOutcome(scene, checks), job.revisions, job.version)
        rendered = render_report(report)
    except ReportRefusedError as refused:
        detail = "; ".join(f"{each.path}: {each.message}" for each in refused.findings[:1])
        message = f"the build has no report: {refused}" + (f" ({detail})" if detail else "")
        return warning(REPORT_REFUSED, JSON_PATH, message[:_MESSAGE_MAX], subject=_PROJECT)
    return {role: rendered[role] for role in REPORT_ROLES}


def publish_documents(job: Job, scene: Built, glb: bytes, checks: Sequence[CheckResult]) -> list[Finding]:
    """Publish the viewer of the product GLB ``glb`` and the report of ``scene`` with the matched ``checks`` in
    ``job``'s directory. Gives a warning for each document that isn't published, or the refusal of a write."""
    findings: list[Finding] = []
    for rendered in (_viewer(glb), _report(job, scene, checks)):
        if isinstance(rendered, Finding):
            findings.append(rendered)
            continue
        for role, data in rendered.items():
            published = _publish(job, role, data)
            if isinstance(published, Finding):
                findings.append(published)
                break
    return findings


def _publish(job: Job, role: str, data: bytes) -> Path | Finding:
    """Publish ``data`` at ``role``, create-only; an entry already there, such as a link, is ``build.path_refused``
    and stays as it was."""
    try:
        return publish_in_job(job, role, data)
    except FileExistsError:
        message = f"{role} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, role, message, subject=_PROJECT)

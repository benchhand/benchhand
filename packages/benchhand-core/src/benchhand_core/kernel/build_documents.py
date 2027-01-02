# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report and the offline viewer of a build, in its job directory (design-v8.7 §10 Reports and PDF; M4.1, M4.2;
M3.7d, bead bhn-ni4ib.42).

A build whose assembly is credited publishes both, before its outputs are measured, so ``outputs_present`` and the
receipt describe them with the rest. ``viewer/index.html`` is rendered from the verified bytes of the scene GLB
the ``assemble`` stage gave (:func:`~benchhand_core.viewer.render_viewer`): every occurrence, the context and the
existing parts too, each with its role (M6.3a), once its marks are the scene's: each occurrence of the tree the stage
was sent, by instance path, part number, role and ``hidden``, no other, and no geometry outside one, else
``build.viewer_refused`` (PR #1443 review r1). ``report/report.json``,
``report/index.html``, ``report/report.pdf`` and ``report/bom.csv`` are rendered from one
:func:`~benchhand_core.report.build_report` over the record the build read before any part ran
(:class:`~benchhand_core.report.build.ReportSource`), the assembly's scene the ``assemble`` stage was sent, each
part's revision in the version's manifest, and the build's matched results of its checks. A project with assembly
operations also gets ``report/assembly.html``, the build guide, and its viewer the report's steps, so its step
control shows the scene at each step (M4.10). The report is rendered first, so the viewer holds the same steps.

Both documents are rendered whole before any file is published, and each file is bounded by
:data:`DOCUMENT_MAX_BYTES`: the viewer's page is sized before it is rendered, ``report.json`` before Typst sets it,
and every rendered file before it is published. A document that can't be rendered or is past the bound is an error,
``build.viewer_refused`` or ``build.report_refused``, and nothing of either is published. Each file goes through
:func:`~benchhand_core.project.job.publish_in_job`, create-only: an entry already at a role is ``build.path_refused``,
and the rest isn't published. Any of these errors fails the build, which then has no receipt.

:class:`Documents` gives the sha256 and size of each file this build published, the bytes the measurement must find
at its role. A build that ends with no receipt leaves the files it published where they are: no unlink can tell its
own file from an edit another writer made in place since, and with no receipt nothing credits them. Once the late
recheck withdrew a result the report holds, though, :func:`retire_documents` removes each file this build published,
by its identity, so never another writer's,
before anything else is written, then :func:`republish_documents` renders both again from the corrected results and
puts the new files in their place (bead bhn-vuawl), so a failed build's report shows no pass the build withdrew, and
a kill or a refusal on the way leaves no file of the old set."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmInfillSuggestion
from benchhand_contracts.models.provider.protocol_schema import ExportTree
from benchhand_contracts.models.report.report_schema import ReportAnalysisCase, ReportStep
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport

from benchhand_core.checks.outputs import DOCUMENT_ROLES, GUIDE_ROLE, OUTPUT_MAX_BYTES
from benchhand_core.kernel.field_image import FieldImage
from benchhand_core.kernel.scene import Built
from benchhand_core.project.job import PATH_REFUSED, Job, publish_in_job, retire_own_in_job
from benchhand_core.record.finding import error
from benchhand_core.report import JSON_PATH, BuildOutcome, ReportRefusedError, build_report, render_report
from benchhand_core.report.build import ReportSource
from benchhand_core.viewer import INDEX_PATH as VIEWER_INDEX
from benchhand_core.viewer import ViewerError, render_viewer, scene_joints, scene_marks, viewer_size

__all__ = [
    "DOCUMENT_MAX_BYTES",
    "REPORT_REFUSED",
    "VIEWER_REFUSED",
    "DocumentInputs",
    "Documents",
    "Retired",
    "publish_documents",
    "put_documents",
    "render_documents",
    "republish_documents",
    "retire_documents",
]

REPORT_REFUSED = "build.report_refused"
VIEWER_REFUSED = "build.viewer_refused"
DOCUMENT_MAX_BYTES = OUTPUT_MAX_BYTES
"""The most bytes of one document file: the bound of every output the build measures, so a file the build publishes
is one it can measure. Read at each call."""
_PROJECT = "project"
_MESSAGE_MAX = 4000


@dataclass(frozen=True)
class DocumentInputs:
    """What a build's documents are rendered from: the assembly's ``scene`` the ``assemble`` stage was sent, the
    verified bytes ``glb`` of its scene GLB, the build's matched ``checks`` and the record ``source`` the build
    read before any part ran, the ``infill`` suggestions of its FDM parts, by part number, the solver reports,
    ``analyses``, its FEA results hold, and the ``images`` of its load cases."""

    scene: Built
    glb: bytes
    checks: Sequence[CheckResult]
    source: ReportSource
    infill: Mapping[str, FdmInfillSuggestion] = field(default_factory=dict)
    analyses: Sequence[AnalysisReport] = ()
    images: Mapping[str, FieldImage] = field(default_factory=dict)
    """The pictures of its load cases, by role: the report shows them, and no check reads them."""


@dataclass(frozen=True)
class Documents:
    """The documents of one build: the sha256 and size of each file published, by its role, the error that stopped
    them, when one did, and the ``roles`` the build set out to publish: :data:`DOCUMENT_ROLES`, and the build guide
    too for a report with steps."""

    published: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    error: Finding | None = None
    roles: tuple[str, ...] = DOCUMENT_ROLES

    @property
    def whole(self) -> bool:
        """True when every role set out is published and no error stopped any."""
        return self.error is None and set(self.published) == set(self.roles)


def publish_documents(job: Job, inputs: DocumentInputs) -> Documents:
    """Render the viewer and the report of ``inputs`` and publish every file of both in ``job``'s directory."""
    rendered = _rendered(job, inputs)
    if isinstance(rendered, Finding):
        return Documents(error=rendered)
    roles = tuple(role for role in (*DOCUMENT_ROLES, GUIDE_ROLE) if role in rendered)
    published: dict[str, tuple[str, int]] = {}
    for role in roles:
        data = rendered[role]
        written = _publish(job, role, data)
        if isinstance(written, Finding):
            return Documents(published, written, roles)
        published[role] = (hashlib.sha256(data).hexdigest(), len(data))
    return Documents(published, roles=roles)


def republish_documents(job: Job, inputs: DocumentInputs, roles: Sequence[str]) -> Documents:
    """Render the viewer and the report of ``inputs`` again and put each file at one of ``roles``, once
    :func:`retire_documents` took the old one away (bead bhn-vuawl): for a build with no receipt whose results
    changed since, so no file credits a result the build withdrew. A refused render puts none; else as
    :func:`put_documents`."""
    rendered = _rendered(job, inputs)
    if isinstance(rendered, Finding):
        return Documents(error=rendered, roles=tuple(roles))
    return put_documents(job, rendered, roles)


def render_documents(job: Job, inputs: DocumentInputs) -> dict[str, bytes] | Finding:
    """The bytes of every file of the viewer and the report of ``inputs``, by role, or the refusal of either."""
    return _rendered(job, inputs)


def put_documents(job: Job, rendered: Mapping[str, bytes], roles: Sequence[str]) -> Documents:
    """Put each ``rendered`` file at one of ``roles``, once :func:`retire_documents` took the old one away. Each is
    put create-only, so a file another writer put at a role since its retirement stays as it is (bead bhn-lv50v). The
    sha256 and size of each file put, by role, and the first refusal, which leaves the files put before it."""
    published: dict[str, tuple[str, int]] = {}
    for role in roles:
        data = rendered.get(role)
        if data is None:
            continue
        written = _publish(job, role, data)
        if isinstance(written, Finding):
            return Documents(published, written, tuple(roles))
        published[role] = (hashlib.sha256(data).hexdigest(), len(data))
    return Documents(published, roles=tuple(roles))


@dataclass(frozen=True)
class Retired:
    """What :func:`retire_documents` did: the ``foreign`` roles, where another writer's file, or none, stood in place of
    the one this build published and stays as it is, and the first refusal, when one stopped a role."""

    foreign: frozenset[str] = frozenset()
    error: Finding | None = None


def retire_documents(job: Job, published: Mapping[str, tuple[str, int]], roles: Sequence[str]) -> Retired:
    """Remove the file this build published at each of ``roles``, whose sha256 and size ``published`` gives, the whole
    set before anything is rendered or written again, so a kill or a refusal after it leaves no file of the old
    report, at worst none at all (PR #1489 delta review, P0). Each goes by its identity
    (:func:`~benchhand_core.project.job.retire_own_in_job`), so a file another writer put at a role, even just before
    it is retired, is never removed (bead bhn-tt5n3). The foreign roles and the first refusal, after trying each."""
    foreign: set[str] = set()
    refused: list[Finding] = []
    for role in roles:
        held = published.get(role)
        done = False if held is None else retire_own_in_job(job, role, held)
        if isinstance(done, Finding):
            refused.append(done)
        elif not done:
            foreign.add(role)
    return Retired(frozenset(foreign), refused[0] if refused else None)


def _rendered(job: Job, inputs: DocumentInputs) -> dict[str, bytes] | Finding:
    """Both documents, the report first, since the viewer holds its steps. Steps only add to the viewer's page, so a
    GLB too large to inline with none is refused before the report is built."""
    limit = DOCUMENT_MAX_BYTES
    unfit = _unfit(inputs.glb, (), limit)
    if unfit is not None:
        return unfit
    report = _report(job, inputs, limit)
    if isinstance(report, Finding):
        return report
    files, steps, analyses = report
    viewer = _viewer(inputs.glb, inputs.scene.tree, (steps, analyses), limit)
    if isinstance(viewer, Finding):
        return viewer
    return {**viewer, **files}


def _viewer(
    glb: bytes,
    tree: ExportTree,
    report: tuple[Sequence[ReportStep], Sequence[ReportAnalysisCase]],
    limit: int,
) -> dict[str, bytes] | Finding:
    """The viewer's page of the scene of ``tree``, the trees the build pinned, sized before it is rendered, so a GLB
    too large to inline is never encoded, and refused when the GLB doesn't depict that scene, its occurrences and
    its joints."""
    steps, analyses = report
    unfit = _unfit(glb, steps, limit, analyses)
    if unfit is not None:
        return unfit
    try:
        scene = [*scene_marks(tree.scene), *scene_joints(tree)]
        page = render_viewer(glb, scene, steps, analyses).encode("utf-8")
    except ViewerError as refused:
        return _refused(VIEWER_REFUSED, VIEWER_INDEX, str(refused))
    if len(page) > limit:
        return _refused(
            VIEWER_REFUSED, VIEWER_INDEX, f"{VIEWER_INDEX} is {len(page)} bytes, past the {limit}"
        )
    return {VIEWER_INDEX: page}


def _unfit(
    glb: bytes, steps: Sequence[ReportStep], limit: int, analyses: Sequence[ReportAnalysisCase] = ()
) -> Finding | None:
    """``build.viewer_refused`` when the viewer's page of ``glb``, ``steps`` and ``analyses`` would be past
    ``limit``."""
    size = viewer_size(glb, steps, analyses)
    if size <= limit:
        return None
    message = (
        f"{VIEWER_INDEX} would be {size} bytes with the product GLB inlined, past the {limit} it may hold"
    )
    return _refused(VIEWER_REFUSED, VIEWER_INDEX, message)


def _report(
    job: Job, inputs: DocumentInputs, limit: int
) -> tuple[dict[str, bytes], Sequence[ReportStep], Sequence[ReportAnalysisCase]] | Finding:
    """Every file of the report, rendered once from the build's record, the build guide among them when it has
    steps, its steps and its analyses; ``report.json`` is bounded before Typst sets it, and every file before any is
    published."""
    try:
        report = build_report(
            inputs.source,
            BuildOutcome(
                inputs.scene,
                inputs.checks,
                inputs.analyses,
                infill=inputs.infill,
                images={role: (found.data, found.caption) for role, found in inputs.images.items()},
            ),
            job.revisions,
            job.version,
        )
        rendered = render_report(
            report, limit=limit, images={role: found.data for role, found in inputs.images.items()}
        )
    except ReportRefusedError as refused:
        detail = "; ".join(f"{each.path}: {each.message}" for each in refused.findings[:1])
        return _refused(REPORT_REFUSED, JSON_PATH, f"{refused}" + (f" ({detail})" if detail else ""))
    roles = (*DOCUMENT_ROLES[1:], GUIDE_ROLE) if report.steps else DOCUMENT_ROLES[1:]
    files = {role: rendered.get(role) for role in roles}
    for role, data in files.items():
        if data is None:
            return _refused(REPORT_REFUSED, role, f"the report's render gave no {role}")
        if len(data) > limit:
            return _refused(
                REPORT_REFUSED, role, f"{role} is {len(data)} bytes, past the {limit} it may hold"
            )
    return {role: data for role, data in files.items() if data is not None}, report.steps, report.analyses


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

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.diff`` tool body: the geometry diff of two versions (design-v8.7 §8; spec 016, FR-039 to FR-042,
FR-065; M4.4, bead bhn-hdcaj.4).

Each side is resolved once. On a v8 project each side is a saved version, such as ``0.1.0``, read from its attached
build, ``<P>/builds/<version commit>``, read whole (:func:`~benchhand_core.kernel.attach.attached_build`): each
part's STEP is the one its receipt lists (:func:`~benchhand_core.kernel.geometry_diff.step_role`), held to its
sha256. Which parts the side holds is the version's, not the receipt's: each part the version commit's tree models
(:func:`~benchhand_core.kernel.built_version.needed_parts`) must have its row and its STEP, so a receipt that leaves
a part out never reads as a removed part. A version with no attached build, or whose build lacks a part, is refused
with ``kernel.geometry_missing``, which says why; a ref naming anything but a whole build of the version keeps
``build.wrong_version``; nothing is built. A staged build, ``{staged: <job id>}``, is refused on a v8 project: its
job directory isn't a kept build, and one of some parts is never attached. On a project of the old layout each
side is read through the call's version reader, as the inspect tools read them.

The fast path (:func:`~benchhand_core.kernel.geometry_diff.fast_rows`) settles the parts that need no kernel. The
rest go in one ``kernel/inspect`` ``diff`` request with ``budget_s``, the smaller of ``kernel.diff_time_budget_s``
and what the call's 30 s leave after the link's cleanup reserve and ``kernel.diff_reply_headroom_s``, each as the
limits in force give it (a project's or the run's value, else the default). With no budget left, nothing is sent, those parts are ``unknown`` with ``budget`` and
``budget_s`` is 0. A reply that fails, or gives no usable row for a part, leaves the fast path's rows and that part
``unknown`` with ``provider_failed``, never unchanged, and the reply's findings become the call's warnings. The
result measures and holds no verdict; nothing of the project is written: the STEP files are copied below the
call's request root, which is removed."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.diff_schema import DiffInput, DiffStagedBuildRef, VersionDiffResult

from benchhand_core.config import in_force
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.kernel import estimate
from benchhand_core.kernel.attach import AttachedBuild, attached_build, attached_output, build_ref
from benchhand_core.kernel.built_version import needed_parts
from benchhand_core.kernel.common import VersionReader, error_envelope, no_project
from benchhand_core.kernel.drift import STEP_CAP
from benchhand_core.kernel.geometry_diff import (
    PartStep,
    data_sha256,
    fast_rows,
    merged_rows,
    step_role,
    unknown_rows,
)
from benchhand_core.kernel.limits import ENTRIES
from benchhand_core.kernel.link import CLEANUP_RESERVE_S, KernelLink, KernelReply, with_request_root
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.kernel.versions import GEOMETRY_MISSING
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.committed import committed_version
from benchhand_core.project.job import saved_commit
from benchhand_core.project.open import Opened, handle_site, inspect_project
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["Partition", "budget_after", "budget_of", "diff_body", "partition"]

TOOL = "model.diff"
_BUILD_FIRST = "Build the version with model.build, then call again."
_NAME_SAVED = "Name the saved version whose build model.build attached, then call again."
Side = dict[str, PartStep]


class _Refused(Exception):
    def __init__(self, envelope: Envelope) -> None:
        super().__init__("refused")
        self.envelope = envelope


def budget_of(call: CallState) -> float:
    """The budget in force for the call's exact partition, in seconds: ``kernel.diff_time_budget_s``, capped by what
    the call's long-call bound leaves after the link's cleanup reserve and ``kernel.diff_reply_headroom_s``; 0 when
    nothing is left. Each limit is the value in force for the call (a project's or the run's), else its default."""
    return budget_after(time.monotonic() - call.facts.started)


def budget_after(elapsed: float) -> float:
    """The budget :func:`budget_of` gives a call ``elapsed`` seconds after it began."""
    left = estimate.LONG_CALL_S - CLEANUP_RESERVE_S - elapsed
    headroom = in_force.value(ENTRIES["kernel.diff_reply_headroom_s"])
    return max(0.0, min(float(in_force.value(ENTRIES["kernel.diff_time_budget_s"])), left - headroom))


@dataclass(frozen=True)
class Partition:
    """A diff reply of the kernel: its rows, None when it gave none that can be used, its findings, each a warning,
    and the providers it used."""

    rows: list[dict[str, Any]] | None
    findings: list[Finding]
    uses: tuple[Any, ...]


def partition(
    call: CallState,
    link: KernelLink,
    pairs: Sequence[tuple[PartStep, PartStep]],
    budget: float,
    out_dir: Path,
) -> Partition:
    """One ``kernel/inspect`` ``diff`` request of the exact partition of each pair, A's STEP and B's, run under
    ``budget`` with ``out_dir`` as the folder the request's empty output folder goes in."""
    asked = [{"pn": a.pn, "a": _geometry(a), "b": _geometry(b)} for a, b in pairs]
    # empty: the host refuses a reply whose outDir holds files it doesn't list
    kernel_out = out_dir / "kernel"
    make_dirs(kernel_out)
    reply = link.send(call, "inspect", kernel_out, {"operation": "diff", "budget_s": budget, "pairs": asked})
    rows, findings = _answered(reply)
    return Partition(rows, findings, reply.uses)


def diff_body(link: KernelLink, versions: VersionReader, *, v8: bool) -> ToolBody:
    """The body of ``model.diff`` over ``link``: a v8 project's saved versions read from ``builds/`` when ``v8``,
    and an old-layout project's selectors through ``versions``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return no_project()
        arguments = call.input
        assert isinstance(arguments, DiffInput)  # the body runs only on validated arguments

        def run(out_dir: Path) -> Envelope:
            try:
                a = _side(call, (versions, v8), arguments.a, out_dir / "a")
                b = _side(call, (versions, v8), arguments.b, out_dir / "b")
            except _Refused as refused:
                return refused.envelope
            return _compared(call, link, (arguments, a, b), out_dir)

        return with_request_root(ProjectLayout(root), TOOL, run)

    return body


def _selector(named: DiffStagedBuildRef | str) -> str | Mapping[str, str]:
    """The selector a side names, as the call named it."""
    return {"staged": named.staged} if isinstance(named, DiffStagedBuildRef) else named


def _side(
    call: CallState, reading: tuple[VersionReader, bool], named: DiffStagedBuildRef | str, folder: Path
) -> Side:
    versions, v8 = reading
    if v8:
        if isinstance(named, DiffStagedBuildRef):
            raise _staged(named.staged)
        return _attached_side(call, named, folder)
    found = versions(call, _selector(named))
    if isinstance(found, Envelope):
        raise _Refused(found)
    side: Side = {}
    for pn, files in sorted(found.geometry.items()):
        data = _read(files.step, files.step_sha256)
        if data is None:
            message = f"the STEP of {pn} in {found.key} isn't the bytes its build lists any more"
            raise _Refused(error_envelope([error(GEOMETRY_MISSING, str(files.step), message, subject=pn)]))
        side[pn] = PartStep(pn, files.step, files.step_sha256, data_sha256(data))
    return side


def _read(path: Path, sha256: str) -> bytes | None:
    try:
        data = read_regular(path, STEP_CAP)
    except (OSError, ValueError):
        return None
    return data if hashlib.sha256(data).hexdigest() == sha256 else None


def _missing(version: str, why: str) -> _Refused:
    message = f"{version} has no whole attached build to compare: {why}"
    finding = error(GEOMETRY_MISSING, "builds", message, subject=version, action=_BUILD_FIRST)
    return _Refused(error_envelope([finding]))


def _staged(job_id: str) -> _Refused:
    message = (
        f"the staged build {job_id} isn't compared on a v8 project: model.diff reads only a saved version's "
        "attached build, builds/<V>, and a job directory, such as one of some parts, is no attached build"
    )
    finding = error(GEOMETRY_MISSING, "builds", message, subject=job_id, action=_NAME_SAVED)
    return _Refused(error_envelope([finding]))


def _attached_side(call: CallState, version: str, folder: Path) -> Side:
    """A saved version's parts from its attached build, each STEP copied into ``folder``."""
    root = call.context.project_root
    assert root is not None
    opened = inspect_project(root)
    if not isinstance(opened, Opened):
        raise _Refused(error_envelope([opened.finding]))
    commit = saved_commit(opened, version)
    if isinstance(commit, Finding):
        raise _Refused(error_envelope([commit]))
    site = handle_site(opened)
    if isinstance(site, Finding):
        raise _Refused(error_envelope([site]))
    if site.store.repo.references.get(build_ref(opened.project_id, commit)) is None:
        raise _missing(version, "no build of it is attached")
    found = attached_build(site.store, opened.project_id, pygit2.Oid(hex=commit))
    if not isinstance(found, AttachedBuild):
        raise _Refused(error_envelope([found]))  # build.wrong_version: the ref names no whole build of it
    make_dirs(folder)
    side: Side = {}
    for pn in _covered(root, (version, commit), found):
        role = step_role(found.receipt["outputs"], pn)
        data = attached_output(site.store, opened.project_id, found, role, STEP_CAP) if role else None
        if not isinstance(data, bytes):
            raise _missing(version, f"its STEP of {pn} can't be read as its receipt lists it")
        path = folder / f"{pn}.step"
        path.write_bytes(data)
        side[pn] = PartStep(pn, path, hashlib.sha256(data).hexdigest(), data_sha256(data))
    return side


def _covered(root: Path, saved: tuple[str, str], found: AttachedBuild) -> list[str]:
    """The parts of the saved version's side: each part its commit's tree models, which the build's receipt must
    have a row of, and each other part of its manifest the receipt has a row of. A row of a part its manifest
    doesn't list is refused, so a receipt never adds a part to the diff."""
    version, commit = saved
    committed = committed_version(root, commit)
    if committed is None:
        raise _missing(version, "git holds no manifest of it in the folder its tag records")
    needed = needed_parts(committed, None)
    rows = {str(row["pn"]) for row in found.receipt["parts"]}
    missing = [pn for pn in needed if pn not in rows]
    if missing:
        raise _missing(
            version, f"its build has no row of {', '.join(missing)}, which the version models"[:4000]
        )
    foreign = sorted(rows - set(committed.manifest.parts))
    if foreign:
        raise _missing(
            version,
            f"its build has a row of {', '.join(foreign)}, which the version's manifest doesn't list"[:4000],
        )
    return sorted({*needed, *rows})


def _geometry(step: PartStep) -> dict[str, Any]:
    ref = {"path": str(step.path), "sha256": step.sha256}
    return {"pn": step.pn, "step": ref, "glb": ref, "source": "built"}


def _compared(
    call: CallState, link: KernelLink, sides: tuple[DiffInput, Side, Side], out_dir: Path
) -> Envelope:
    arguments, a, b = sides
    settled, pending = fast_rows(a, b)
    budget = budget_of(call)
    findings: list[Finding] = []
    uses: tuple[Any, ...] = ()
    answered: list[dict[str, Any]] | None = None
    if pending and budget <= 0:
        settled |= unknown_rows(pending, "budget")
        pending = []
    elif pending:
        found = partition(call, link, [(a[pn], b[pn]) for pn in pending], budget, out_dir)
        answered, findings, uses = found.rows, found.findings, found.uses
    rows = merged_rows(settled, pending, answered)
    complete = not any(
        row["state"] in ("unknown", "error") or row.get("method") == "approximate" for row in rows
    )
    payload = VersionDiffResult.model_validate(
        {
            "a": _selector(arguments.a),
            "b": _selector(arguments.b),
            "parts": rows,
            "budget_s": budget,
            "complete": complete,
        }
    )
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            findings=findings,
            payload=payload.model_dump(mode="json", by_alias=True, exclude_none=True),
            provider_uses=uses,
        )
    )


def _answered(reply: KernelReply) -> tuple[list[dict[str, Any]] | None, list[Finding]]:
    """The rows of a diff reply, None when it gave none that can be used, and its findings, each a warning: the
    diff still answers for every part."""
    answer = answer_inspect(reply, TOOL, "diff")
    findings = [warning(each.code, TOOL, each.message, subject=TOOL) for each in answer.findings]
    output = answer.output
    rows = getattr(output, "rows", None) if output is not None else None
    if rows is None:
        return None, findings
    return [row.model_dump(mode="json", by_alias=True, exclude_none=True) for row in rows], findings

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.diff`` tool body: the geometry diff of two versions (design-v8.7 §8; spec 016, FR-039 to FR-042,
FR-065; M4.4, bead bhn-hdcaj.4).

Each side is resolved once. On a v8 project a saved version, such as ``0.1.0``, is read from its attached build,
``<P>/builds/<version commit>``, read whole (:func:`~benchhand_core.kernel.attach.attached_build`): each part's STEP
is the one its receipt lists (:func:`~benchhand_core.kernel.geometry_diff.step_role`), held to its sha256. A
version with no whole attached build is refused with ``kernel.geometry_missing``, which says why; nothing is built.
A staged build, ``{staged: <job id>}``, and a version of the old layout are read through the call's version reader,
as the inspect tools read them.

The fast path (:func:`~benchhand_core.kernel.geometry_diff.fast_rows`) settles the parts that need no kernel. The
rest go in one ``kernel/inspect`` ``diff`` request with ``budget_s``, the smaller of ``kernel.diff_time_budget_s``
and what the call's 30 s leave after the link's cleanup reserve and ``kernel.diff_reply_headroom_s``, the defaults
of ``KernelSettings``. With no budget left, nothing is sent, those parts are ``unknown`` with ``budget`` and
``budget_s`` is 0. A reply that fails, or gives no usable row for a part, leaves the fast path's rows and that part
``unknown`` with ``provider_failed``, never unchanged, and the reply's findings become the call's warnings. The
result measures and holds no verdict; nothing of the project is written: the STEP files are copied below the
call's request root, which is removed."""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.kernel.settings_schema import KernelSettings
from benchhand_contracts.models.model.diff_schema import DiffInput, DiffStagedBuildRef, VersionDiffResult

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.kernel import estimate
from benchhand_core.kernel.attach import AttachedBuild, attached_build, attached_output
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
from benchhand_core.kernel.link import CLEANUP_RESERVE_S, KernelLink, KernelReply, request_root
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.kernel.versions import GEOMETRY_MISSING
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.job import saved_commit
from benchhand_core.project.open import Opened, handle_site, inspect_project
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["diff_body"]

TOOL = "model.diff"
_SAVED = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-.+)?")
_BUILD_FIRST = "Build the version with model.build, then call again."
Side = dict[str, PartStep]


class _Refused(Exception):
    def __init__(self, envelope: Envelope) -> None:
        super().__init__("refused")
        self.envelope = envelope


def budget_of(call: CallState, settings: KernelSettings | None = None) -> float:
    """The budget in force for the call's exact partition, in seconds: ``kernel.diff_time_budget_s``, capped by what
    the call's long-call bound leaves after the link's cleanup reserve and ``kernel.diff_reply_headroom_s``; 0 when
    nothing is left."""
    limits = settings or KernelSettings()
    left = call.facts.started + estimate.LONG_CALL_S - CLEANUP_RESERVE_S - time.monotonic()
    return max(0.0, min(float(limits.diff_time_budget_s), left - limits.diff_reply_headroom_s))


def diff_body(link: KernelLink, versions: VersionReader, *, v8: bool) -> ToolBody:
    """The body of ``model.diff`` over ``link``: a v8 project's saved versions read from ``builds/`` when ``v8``,
    and any other selector through ``versions``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return no_project()
        arguments = call.input
        assert isinstance(arguments, DiffInput)  # the body runs only on validated arguments
        with request_root(ProjectLayout(root)) as out_dir:
            try:
                a = _side(call, (versions, v8), arguments.a, out_dir / "a")
                b = _side(call, (versions, v8), arguments.b, out_dir / "b")
            except _Refused as refused:
                return refused.envelope
            return _compared(call, link, (arguments, a, b), out_dir)

    return body


def _selector(named: DiffStagedBuildRef | str) -> str | Mapping[str, str]:
    """The selector a side names, as the call named it."""
    return {"staged": named.staged} if isinstance(named, DiffStagedBuildRef) else named


def _side(
    call: CallState, reading: tuple[VersionReader, bool], named: DiffStagedBuildRef | str, folder: Path
) -> Side:
    versions, v8 = reading
    selector = _selector(named)
    if v8 and isinstance(selector, str) and _SAVED.fullmatch(selector):
        return _attached_side(call, selector, folder)
    found = versions(call, selector)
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
    found = attached_build(site.store, opened.project_id, pygit2.Oid(hex=commit))
    if not isinstance(found, AttachedBuild):
        raise _missing(version, found.message)
    make_dirs(folder)
    side: Side = {}
    for row in found.receipt["parts"]:
        pn = row["pn"]
        role = step_role(found.receipt["outputs"], pn)
        data = attached_output(site.store, opened.project_id, found, role, STEP_CAP) if role else None
        if data is None:
            raise _missing(version, f"its STEP of {pn} can't be read as its receipt lists it")
        path = folder / f"{pn}.step"
        path.write_bytes(data)
        side[pn] = PartStep(pn, path, hashlib.sha256(data).hexdigest(), data_sha256(data))
    return side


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
        pairs = [{"pn": pn, "a": _geometry(a[pn]), "b": _geometry(b[pn])} for pn in pending]
        kernel_out = (
            out_dir / "kernel"
        )  # empty: the host refuses a reply whose outDir holds files it doesn't list
        make_dirs(kernel_out)
        asked = {"operation": "diff", "budget_s": budget, "pairs": pairs}
        reply = link.send(call, "inspect", kernel_out, asked)
        answered, findings = _answered(reply)
        uses = reply.uses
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

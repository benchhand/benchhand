# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The five inspect tools: ``model.measure``, ``model.section``, ``model.mass_props``, ``model.interference`` and
``model.inspect`` (spec 016, FR-034 to FR-038, FR-053, FR-065; bead bhn-2h1vj).

Each body resolves the version the call names once (``kernel.versions``), builds the one ``kernel/inspect`` request
of its operation from the version's geometry, with only the declarations the operation reads, and gives the provider's
measured values as the payload. A tool measures and never judges: no payload holds a verdict over the record, and
the strict Boolean report is a report. The record isn't written. ``model.section`` also saves its drawing, from the
host's verified copy of the provider's file, under ``.benchhand/exports/<version>/section.svg``.

``model.inspect`` of ``{step, select}`` queries a STEP file in the project that isn't a part of the record: the
file is opened through the call's step interface, so spec 011's containment judges its path and the stamp names its
bytes, and the provider reads it once and checks the digest the host took.

What each operation reads of the version:

- ``measure``: the geometry of the parts its two references name, or of every part when both are points.
- ``section`` and ``inspect``: the parts named, else every part with geometry.
- ``mass_props``: the same, and each part's density from its record's material (none where the record has none, so
  that part has no mass).
- ``interference``: the placed occurrences of the version's product tree whose part has geometry. An occurrence
  whose part has none is left out and named in the result's ``envelope.items_left_out`` warning."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.inspect_schema import (
    InspectInput,
    InspectInput1,
    InterferenceInput,
    MassPropsInput,
    MeasureInput,
    SectionInput,
)
from benchhand_contracts.models.provider.protocol_schema import (
    Artifact,
    ExportTreeLeaf,
    ExportTreeNode,
    KernelFileRef,
    KernelInspectPartsInput,
    KernelInterferenceInput,
    KernelMassPropsInput,
    KernelMeasureInput,
    KernelPointRef,
    KernelSectionInput,
    KernelStepQueryInput,
)
from pydantic import BaseModel

from benchhand_core.envelope.builder import LeftOut, ResultParts, build
from benchhand_core.kernel.common import error_envelope, geometry_of, no_project, resolved, selector_of
from benchhand_core.kernel.link import KernelLink, KernelReply, request_root
from benchhand_core.kernel.replies import Answer, answer_inspect, finding_of
from benchhand_core.kernel.staging import (
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    prepare_destinations,
)
from benchhand_core.kernel.trees import TreeRefusedError, assembly_tree
from benchhand_core.kernel.versions import GEOMETRY_MISSING, PartFiles, ResolvedVersion
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import Severity
from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "INSPECT_TOOLS",
    "inspect_body",
]

SVG_NAME, SVG_ROLE, SVG_MEDIA_TYPE = "section.svg", "section", "image/svg+xml"
STEP_READ_CAP = 1 << 30
"""The most bytes of a STEP file a query reads, 1 GiB (FR-070)."""
STEP_INVALID = "kernel.step_unreadable"
_INSPECT = "inspect"


class RequestRefused(Exception):
    """A call the host refuses before it sends anything: ``findings`` say why."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings


@dataclass(frozen=True)
class Plan:
    """One request: the tool's payload ``operation``, the ``request`` model, the ``svg`` destination of a section,
    the occurrences it ``left_out``, and the operation ``asked`` of the provider when it isn't the payload's (a STEP
    query is asked as ``step_query`` and answered as ``inspect``)."""

    operation: str
    request: BaseModel
    svg: Path | None = None
    left_out: LeftOut | None = None
    asked: str | None = None


def _refuse(code: str, subject: str, message: str) -> RequestRefused:
    return RequestRefused(finding_of(code, Severity.error, subject, message))


def _select(version: ResolvedVersion, pns: Sequence[str] | None, tool: str) -> list[PartFiles]:
    """The files of the parts ``pns`` names that the version has, or every part when none is named. A named part
    the version lacks is left for the provider's one refusal. A version with nothing to send is refused."""
    names = list(version.geometry) if pns is None else list(dict.fromkeys(pns))
    chosen = [version.geometry[pn] for pn in names if pn in version.geometry]
    if not chosen:
        raise _refuse(
            GEOMETRY_MISSING, tool, f"{version.key} holds no built geometry for the parts the call names"
        )
    return chosen


def _dumped(models: Sequence[BaseModel]) -> list[dict[str, Any]]:
    return [each.model_dump(mode="json", by_alias=True) for each in models]


def _measure(arguments: MeasureInput, version: ResolvedVersion, _out: Path) -> Plan:
    named = [each.pn for each in (arguments.from_, arguments.to) if not isinstance(each, KernelPointRef)]
    request = KernelMeasureInput(
        operation="measure",
        geometry=geometry_of(_select(version, named or None, "model.measure")),
        from_=arguments.from_,
        to=arguments.to,
    )
    return Plan("measure", request)


def _section(arguments: SectionInput, version: ResolvedVersion, out_dir: Path) -> Plan:
    svg = out_dir / SVG_NAME
    request = KernelSectionInput.model_validate(
        {
            "operation": "section",
            "geometry": _dumped(geometry_of(_select(version, arguments.parts, "model.section"))),
            "plane": arguments.plane.model_dump(mode="json"),
            "parts": arguments.parts,
            "svg": str(svg),
        }
    )
    return Plan("section", request, svg=svg)


def _mass_props(arguments: MassPropsInput, version: ResolvedVersion, _out: Path) -> Plan:
    files = _select(version, arguments.parts, "model.mass_props")
    densities = [
        {"pn": each.pn, "gPerCm3": version.declarations[each.pn].density_g_cm3}
        for each in files
        if each.pn in version.declarations and version.declarations[each.pn].density_g_cm3 is not None
    ]
    request = KernelMassPropsInput.model_validate(
        {
            "operation": "mass_props",
            "geometry": _dumped(geometry_of(files)),
            "parts": arguments.parts,
            "densities": densities or None,
        }
    )
    return Plan("mass_props", request)


def _leaves(node: ExportTreeNode) -> Iterator[ExportTreeLeaf]:
    for child in node.children:
        if isinstance(child, ExportTreeLeaf):
            yield child
        else:
            yield from _leaves(child)


def _occurrences(version: ResolvedVersion) -> tuple[list[ExportTreeLeaf], list[str]]:
    """The product tree's leaves whose part has geometry, and the occurrence of each leaf that is left out."""
    try:
        tree = assembly_tree(version.key, version.record.assembly, version.record.parts)
    except TreeRefusedError as refused:
        raise _refuse(refused.code, version.key, str(refused)) from None
    leaves = list(_leaves(tree.product))
    kept = [leaf for leaf in leaves if leaf.pn in version.geometry]
    return kept, [leaf.occurrence for leaf in leaves if leaf.pn not in version.geometry]


def _interference(arguments: InterferenceInput, version: ResolvedVersion, _out: Path) -> Plan:
    kept, dropped = _occurrences(version)
    if len(kept) < 2:
        raise _refuse(
            GEOMETRY_MISSING,
            "model.interference",
            f"{version.key} has fewer than two placed occurrences with built geometry to check",
        )
    pairs = None if arguments.pairs is None else [{"a": each.a, "b": each.b} for each in arguments.pairs]
    request = KernelInterferenceInput.model_validate(
        {
            "operation": "interference",
            "geometry": _dumped(
                geometry_of([version.geometry[pn] for pn in dict.fromkeys(leaf.pn for leaf in kept)])
            ),
            "occurrences": [leaf.model_dump(mode="json", by_alias=True) for leaf in kept],
            "pairs": pairs,
        }
    )
    left_out = (
        LeftOut(
            subject="model.interference",
            items=dropped,
            reason="the version holds no built geometry for their parts",
        )
        if dropped
        else None
    )
    return Plan("interference", request, left_out=left_out)


def _parts(arguments: InspectInput1, version: ResolvedVersion, _out: Path) -> Plan:
    request = KernelInspectPartsInput(
        operation="inspect",
        geometry=geometry_of(_select(version, arguments.parts, "model.inspect")),
        parts=arguments.parts,
    )
    return Plan("inspect", request)


_BUILDERS: Mapping[str, Callable[[Any, ResolvedVersion, Path], Plan]] = {
    "model.measure": _measure,
    "model.section": _section,
    "model.mass_props": _mass_props,
    "model.interference": _interference,
    "model.inspect": _parts,
}
INSPECT_TOOLS = frozenset(_BUILDERS)


def _step_file(call: CallState, relative: str) -> KernelFileRef:
    """The STEP file ``relative``, opened through the call's step interface and hashed as read."""
    try:
        handle = call.report.open_input(relative)
    except InputOutsideRoots as refused:
        raise RequestRefused(refused.finding) from None
    except OSError as failure:
        raise _refuse(STEP_INVALID, relative, f"the STEP file can't be opened ({failure.strerror})") from None
    digest = hashlib.sha256()
    with handle:
        data = handle.read(STEP_READ_CAP + 1)
        digest.update(data)
    if len(data) > STEP_READ_CAP:
        raise _refuse(STEP_INVALID, relative, "the STEP file is over 1 GiB, so it isn't read")
    root = call.context.project_root
    assert root is not None  # an opened input needs a project root
    return KernelFileRef(path=str(root / relative), sha256=digest.hexdigest())


# --------------------------------------------------------------------------- the reply


def _artifact_of(key_folder: Path, saved: VerifiedArtifact) -> Artifact:
    path = key_folder / SVG_NAME
    return Artifact.model_validate(
        {
            "path": str(path),
            "mediaType": SVG_MEDIA_TYPE,
            "role": SVG_ROLE,
            "bytes": saved.size,
            "sha256": saved.sha256,
        }
    )


def _drawing(plan: Plan, out_dir: Path, reply: KernelReply) -> VerifiedArtifact | None:
    """The verified copy of the section drawing, when the provider wrote one, matched to its destination."""
    if plan.svg is None or not reply.outcome.artifacts:
        return None
    expected = [ExpectedOutput(SVG_ROLE, SVG_ROLE, str(plan.svg))]
    matched = match_outputs(str(out_dir), expected, reply.outcome.artifacts)
    return matched[SVG_ROLE][SVG_ROLE]


def _payload(answer: Answer, plan: Plan, svg: str | None) -> dict[str, Any]:
    """The tool's payload from the reply's values: the drawing's project-relative path replaces the provider's."""
    values = answer.output.values.model_dump(mode="json", by_alias=True, exclude_none=True)  # type: ignore[attr-defined]
    values.pop("svg", None)
    if svg is not None:
        values["svg"] = svg
    if plan.asked == "step_query":
        return {"operation": plan.operation, "step": values}
    return {"operation": plan.operation, **values}


def _finish(
    call: CallState, tool: str, planned: tuple[ResolvedVersion | None, Plan], sent: tuple[Path, KernelReply]
) -> Envelope:
    version, plan = planned
    out_dir, reply = sent
    answer = answer_inspect(reply, tool, plan.asked or plan.operation)
    findings = [*(version.findings if version else ()), *answer.findings]
    if answer.output is None:
        return error_envelope(findings, reply.uses)
    try:
        saved = _drawing(plan, out_dir, reply)
    except KernelStagingError as refused:
        return error_envelope(
            [finding_of(refused.code, Severity.error, tool, refused.message), *findings], reply.uses
        )
    artifacts: list[Artifact] = []
    relative: str | None = None
    if saved is not None and version is not None:
        root = call.context.project_root
        assert root is not None
        make_dirs(version.exports)
        write_atomic(version.exports / SVG_NAME, saved.data)
        relative = (version.exports / SVG_NAME).relative_to(root).as_posix()
        artifacts.append(_artifact_of(version.exports, saved))
    payload = _payload(answer, plan, relative)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            findings=findings,
            payload=payload,
            artifacts=artifacts,
            provider_uses=reply.uses,
            left_out=plan.left_out,
        )
    )


# --------------------------------------------------------------------------- the bodies


def _step_plan(call: CallState, arguments: InspectInput) -> Plan:
    root = arguments.root
    assert root.step is not None and root.select is not None  # the contract holds step and select together
    request = KernelStepQueryInput(
        operation="step_query", step=_step_file(call, root.step), select=root.select
    )
    return Plan("inspect", request, asked="step_query")


def _planned(call: CallState, tool: str, out_dir: Path) -> tuple[ResolvedVersion | None, Plan] | Envelope:
    """The version of the call, if it names one, and the request to send, or the envelope that ends the call."""
    arguments = call.input
    try:
        if isinstance(arguments, InspectInput) and arguments.root.step is not None:
            return None, _step_plan(call, arguments)
        named = arguments.root if isinstance(arguments, InspectInput) else arguments
        version = resolved(call, selector_of(named.version))  # type: ignore[attr-defined]
        if isinstance(version, Envelope):
            return version
        prepared = _BUILDERS[tool](named, version, out_dir)
        if prepared.svg is not None:
            prepare_destinations(str(out_dir), [ExpectedOutput(SVG_ROLE, SVG_ROLE, str(prepared.svg))])
        return version, prepared
    except RequestRefused as refused:
        return error_envelope(refused.findings)
    except KernelStagingError as refused:
        return error_envelope([finding_of(refused.code, Severity.error, tool, refused.message)])


def inspect_body(tool: str, link: KernelLink) -> ToolBody:
    """The body of the inspect tool ``tool`` over ``link``."""
    if tool not in INSPECT_TOOLS:
        raise ValueError(f"{tool} is no inspect tool")

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return no_project()
        with request_root(ProjectLayout(root)) as out_dir:
            planned = _planned(call, tool, out_dir)
            if isinstance(planned, Envelope):
                return planned
            wire = planned[1].request.model_dump(mode="json", by_alias=True, exclude_none=True)
            reply = link.send(call, _INSPECT, out_dir, wire)
            return _finish(call, tool, planned, (out_dir, reply))

    return body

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
- ``interference``: the placed occurrences of the version's product tree whose part has geometry, placed as the
  version's build placed them (``ResolvedVersion.placements``). An occurrence whose part has none is left out and
  named in the result's ``envelope.items_left_out`` warning. A staged build whose placements can't be known is
  refused with ``kernel.placements_moved``, and nothing is sent.
- ``inspect`` of parts: also each part's process. A part whose declared process has no process checks gets
  ``process_checks``, ``not_applicable`` with its reason, beside the provider's values and apart from the strict
  Boolean report (FR-038).

Before anything is sent, the call's work is estimated (``kernel.estimate``, spec 011 FR-011): over 30 s it is refused
with ``kernel.job_required``, as no job service runs yet. The estimate is from metadata and comes before the bulk
reads it weighs: a sealed version is estimated before its bundle is verified (its record snapshot's reader still
hashes first, a known gap design v8 removes with the seal), and a STEP file from its size before it is read, and again
after each chunk, so one that grows while it is read is refused once it passes the threshold. An interference's explicit pairs are checked first, as the provider checks them, so a malformed query gets
its own ``kernel.query_invalid`` and never the estimate's refusal."""

from __future__ import annotations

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
from benchhand_core.kernel.common import (
    VersionReader,
    error_envelope,
    geometry_of,
    no_project,
    publish_export,
    resolved,
    selector_of,
)
from benchhand_core.kernel.estimate import (
    hash_seconds,
    interference_seconds,
    job_required,
    pass_seconds,
    step_bytes,
)
from benchhand_core.kernel.link import KernelLink, KernelReply, with_request_root
from benchhand_core.kernel.replies import Answer, answer_inspect, finding_of
from benchhand_core.kernel.staging import (
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    prepare_destinations,
)
from benchhand_core.kernel.trees import TreeRefusedError, assembly_tree
from benchhand_core.kernel.versions import GEOMETRY_MISSING, PartFiles, Preflight, ResolvedVersion, SceneTree
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import Severity
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "INSPECT_TOOLS",
    "inspect_body",
]

SVG_NAME, SVG_ROLE, SVG_MEDIA_TYPE = "section.svg", "section", "image/svg+xml"
STEP_READ_CAP = 1 << 30
"""The most bytes of a STEP file a query reads, 1 GiB (FR-070)."""
STEP_INVALID = "kernel.step_unreadable"
QUERY_INVALID = "kernel.query_invalid"
_CHUNK = 1 << 20
_INSPECT = "inspect"
_TREE_MODEL = "interference"
PROCESS_CHECK_KINDS = frozenset(
    {
        "fdm",
        "resin",
        "cnc",
        "laser",
        "waterjet",
        "plasma",
        "sheet_forming",
        "casting",
        "moulding",
        "extrusion",
        "drilling",
        "reaming",
        "tapping",
        "finishing",
        "coating",
        "joining",
        "inspection",
        "purchased",
    }
)
"""The processes with process checks: the route kinds of the record evidence's check table, kept here when M5.7
slice (e) deleted it (manufacturing_intent.py:2578 PROCESS_CHECKS)."""
"""The model name of the tree an interference reads its leaves from: a fixed slug, as a staged build's job id isn't
one, and only the leaves are sent."""


class RequestRefused(Exception):
    """A call the host refuses before it sends anything: ``findings`` say why."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings


@dataclass(frozen=True)
class Plan:
    """One request: the tool's payload ``operation``, the ``request`` model, the ``seconds`` its work is estimated
    at, the ``svg`` destination of a section, the occurrences it ``left_out``, and the operation ``asked`` of the
    provider when it isn't the payload's (a STEP query is asked as ``step_query`` and answered as ``inspect``)."""

    operation: str
    request: BaseModel
    seconds: float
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


def _seconds(operation: str, files: Sequence[PartFiles]) -> float:
    return pass_seconds(operation, [step_bytes(each.step) for each in files])


def _measure(arguments: MeasureInput, version: ResolvedVersion, _out: Path) -> Plan:
    named = [each.pn for each in (arguments.from_, arguments.to) if not isinstance(each, KernelPointRef)]
    files = _select(version, named or None, "model.measure")
    request = KernelMeasureInput(
        operation="measure", geometry=geometry_of(files), from_=arguments.from_, to=arguments.to
    )
    return Plan("measure", request, _seconds("measure", files))


def _section(arguments: SectionInput, version: ResolvedVersion, out_dir: Path) -> Plan:
    svg = out_dir / SVG_NAME
    files = _select(version, arguments.parts, "model.section")
    request = KernelSectionInput.model_validate(
        {
            "operation": "section",
            "geometry": _dumped(geometry_of(files)),
            "plane": arguments.plane.model_dump(mode="json"),
            "parts": arguments.parts,
            "svg": str(svg),
        }
    )
    return Plan("section", request, _seconds("section", files), svg=svg)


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
    return Plan("mass_props", request, _seconds("mass_props", files))


def _leaves(node: ExportTreeNode) -> Iterator[ExportTreeLeaf]:
    for child in node.children:
        if isinstance(child, ExportTreeLeaf):
            yield child
        else:
            yield from _leaves(child)


def _occurrences(version: ResolvedVersion) -> tuple[list[ExportTreeLeaf], list[str]]:
    """The product tree's leaves whose part has geometry, and the occurrence of each leaf that is left out. A
    version whose placements can't be known is refused with their finding."""
    placements = version.placements
    if isinstance(placements, Finding):
        raise RequestRefused(placements)
    if isinstance(placements, SceneTree):  # a v8 version's occurrences are its scene tree's (design-v8.7 §2)
        leaves = list(_leaves(placements.tree.scene))
        return _kept_leaves(leaves, version)
    try:
        tree = assembly_tree(_TREE_MODEL, placements.assembly, placements.parts)
    except TreeRefusedError as refused:
        raise _refuse(refused.code, version.key, str(refused)) from None
    return _kept_leaves(list(_leaves(tree.product)), version)


def _kept_leaves(
    leaves: list[ExportTreeLeaf], version: ResolvedVersion
) -> tuple[list[ExportTreeLeaf], list[str]]:
    kept = [leaf for leaf in leaves if leaf.pn in version.geometry]
    return kept, [leaf.occurrence for leaf in leaves if leaf.pn not in version.geometry]


def _check_pairs(arguments: InterferenceInput, held: set[str]) -> None:
    """Refuse an explicit pair the provider would refuse, with its message: one that names an occurrence the request
    doesn't hold, or one occurrence twice."""
    for each in arguments.pairs or []:
        for name in (each.a, each.b):
            if name not in held:
                raise _refuse(
                    QUERY_INVALID,
                    "model.interference",
                    f"a pair names the occurrence {name}, which the request doesn't hold",
                )
        if each.a == each.b:
            raise _refuse(QUERY_INVALID, "model.interference", f"a pair names the occurrence {each.a} twice")


def _interference(arguments: InterferenceInput, version: ResolvedVersion, _out: Path) -> Plan:
    kept, dropped = _occurrences(version)
    if len(kept) < 2:
        raise _refuse(
            GEOMETRY_MISSING,
            "model.interference",
            f"{version.key} has fewer than two placed occurrences with built geometry to check",
        )
    _check_pairs(arguments, {leaf.occurrence for leaf in kept})
    pairs = None if arguments.pairs is None else [{"a": each.a, "b": each.b} for each in arguments.pairs]
    files = [version.geometry[pn] for pn in dict.fromkeys(leaf.pn for leaf in kept)]
    seconds = interference_seconds(
        {each.pn: step_bytes(each.step) for each in files},
        {leaf.occurrence: leaf.pn for leaf in kept},
        None if arguments.pairs is None else [(each.a, each.b) for each in arguments.pairs],
    )
    request = KernelInterferenceInput.model_validate(
        {
            "operation": "interference",
            "geometry": _dumped(geometry_of(files)),
            # the viewer role is for assemble; the interference request refuses it (ExportTreeLeaf.role)
            "occurrences": [leaf.model_dump(mode="json", by_alias=True, exclude={"role"}) for leaf in kept],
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
    return Plan("interference", request, seconds, left_out=left_out)


def _parts(arguments: InspectInput1, version: ResolvedVersion, _out: Path) -> Plan:
    files = _select(version, arguments.parts, "model.inspect")
    request = KernelInspectPartsInput(operation="inspect", geometry=geometry_of(files), parts=arguments.parts)
    return Plan("inspect", request, _seconds("inspect", files))


_BUILDERS: Mapping[str, Callable[[Any, ResolvedVersion, Path], Plan]] = {
    "model.measure": _measure,
    "model.section": _section,
    "model.mass_props": _mass_props,
    "model.interference": _interference,
    "model.inspect": _parts,
}
INSPECT_TOOLS = frozenset(_BUILDERS)


def _weighed(tool: str, relative: str, size: int) -> None:
    """Refuse a STEP file of ``size`` bytes that is over 1 GiB or over the long-call estimate."""
    if size > STEP_READ_CAP:
        raise _refuse(STEP_INVALID, relative, "the STEP file is over 1 GiB, so it isn't read")
    if refused_call := job_required(tool, pass_seconds("step_query", [size])):
        raise RequestRefused(refused_call)


def _step_file(call: CallState, tool: str, relative: str) -> tuple[KernelFileRef, int]:
    """The STEP file ``relative``, opened through the call's step interface, weighed from its size before it is read
    (a file over 1 GiB, or over the long-call estimate, is refused unread), then hashed as read, and its size. The
    bytes read so far are weighed again after each chunk, so a file that grows while it is read is refused as soon as
    it passes either bound."""
    try:
        handle = call.report.open_input(relative)
    except InputOutsideRoots as refused:
        raise RequestRefused(refused.finding) from None
    except OSError as failure:
        raise _refuse(STEP_INVALID, relative, f"the STEP file can't be opened ({failure.strerror})") from None
    with handle:
        _weighed(tool, relative, handle.size())
        size = 0
        while chunk := handle.read(_CHUNK):
            size += len(chunk)
            _weighed(tool, relative, size)
    root = call.context.project_root
    assert root is not None  # an opened input needs a project root
    return KernelFileRef(path=str(root / relative), sha256=handle.hexdigest()), size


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


def _process_checks(version: ResolvedVersion, pn: str) -> dict[str, str] | None:
    """The ``process_checks`` of part ``pn``: ``not_applicable`` when the process its record declares has no process
    checks (FR-038), else None. A part with no declared process (a staged part whose record moved) gets none."""
    found = version.declarations.get(pn)
    process = None if found is None else found.process
    if process is None or process in PROCESS_CHECK_KINDS:
        return None
    reason = f"the process {process} of {pn} has no process checks, so none applies to it"
    return {"status": "not_applicable", "process": process, "reason": reason}


def _payload(answer: Answer, plan: Plan, svg: str | None, version: ResolvedVersion | None) -> dict[str, Any]:
    """The tool's payload from the reply's values: the drawing's project-relative path replaces the provider's, and a
    static inspection's rows carry each part's process applicability from the version's declarations."""
    values = answer.output.values.model_dump(mode="json", by_alias=True, exclude_none=True)  # type: ignore[attr-defined]
    values.pop("svg", None)
    if svg is not None:
        values["svg"] = svg
    if plan.asked == "step_query":
        return {"operation": plan.operation, "step": values}
    if plan.operation == "inspect" and version is not None:
        for row in values.get("parts", []):
            checks = _process_checks(version, row["pn"])
            if checks is not None:
                row["process_checks"] = checks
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
    artifacts: list[Artifact] = []
    relative: str | None = None
    try:
        saved = _drawing(plan, out_dir, reply)
        if saved is not None and version is not None:
            root = call.context.project_root
            assert root is not None
            relative = publish_export(root, version, SVG_NAME, saved.data).relative_to(root).as_posix()
            artifacts.append(_artifact_of(version.exports, saved))
    except KernelStagingError as refused:
        return error_envelope(
            [finding_of(refused.code, Severity.error, tool, refused.message), *findings], reply.uses
        )
    payload = _payload(answer, plan, relative, version)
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


def _step_plan(call: CallState, tool: str, arguments: InspectInput) -> Plan:
    root = arguments.root
    assert root.step is not None and root.select is not None  # the contract holds step and select together
    step, size = _step_file(call, tool, root.step)
    request = KernelStepQueryInput(operation="step_query", step=step, select=root.select)
    return Plan("inspect", request, pass_seconds("step_query", [size]), asked="step_query")


def _over(tool: str, plan: Plan, version: ResolvedVersion) -> Finding | None:
    """The estimate's refusal of ``plan`` on ``version``: the operation and the hashing of the version's files."""
    return job_required(tool, plan.seconds + hash_seconds(version.hashed_bytes))


def _preflight(tool: str, named: Any, out_dir: Path) -> Preflight:
    """The decision on a sealed version before its bundle is verified. A request the builder refuses is left to that
    refusal, once the version is read."""

    def decide(version: ResolvedVersion) -> Finding | None:
        try:
            return _over(tool, _BUILDERS[tool](named, version, out_dir), version)
        except RequestRefused:
            return None

    return decide


def _named_parts(named: Any) -> list[str] | None:
    """The parts a call names, which it needs geometry of, as its request builder selects them: a measure's parts,
    or the ``parts`` of the others; None, every part of the version, when it names none."""
    if isinstance(named, MeasureInput):
        pns = [each.pn for each in (named.from_, named.to) if not isinstance(each, KernelPointRef)]
        return pns or None
    found = getattr(named, "parts", None)
    return None if found is None else list(found)


def _planned(
    call: CallState, tool: str, out_dir: Path, versions: VersionReader
) -> tuple[ResolvedVersion | None, Plan] | Envelope:
    """The version of the call, if it names one, and the request to send, or the envelope that ends the call."""
    arguments = call.input
    try:
        if isinstance(arguments, InspectInput) and arguments.root.step is not None:
            return None, _step_plan(call, tool, arguments)
        named = arguments.root if isinstance(arguments, InspectInput) else arguments
        selector = selector_of(named.version)  # type: ignore[attr-defined]
        version = versions(call, selector, _preflight(tool, named, out_dir), _named_parts(named))
        if isinstance(version, Envelope):
            return version
        prepared = _BUILDERS[tool](named, version, out_dir)
        if refused := _over(tool, prepared, version):
            return error_envelope([refused, *version.findings])
        if prepared.svg is not None:
            prepare_destinations(str(out_dir), [ExpectedOutput(SVG_ROLE, SVG_ROLE, str(prepared.svg))])
        return version, prepared
    except RequestRefused as refused:
        return error_envelope(refused.findings)  # nothing was sent
    except KernelStagingError as refused:
        return error_envelope([finding_of(refused.code, Severity.error, tool, refused.message)])


def inspect_body(tool: str, link: KernelLink, versions: VersionReader = resolved) -> ToolBody:
    """The body of the inspect tool ``tool`` over ``link``, reading its version through ``versions``."""
    if tool not in INSPECT_TOOLS:
        raise ValueError(f"{tool} is no inspect tool")

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return no_project()

        def run(out_dir: Path) -> Envelope:
            planned = _planned(call, tool, out_dir, versions)
            if isinstance(planned, Envelope):
                return planned
            wire = planned[1].request.model_dump(mode="json", by_alias=True, exclude_none=True)
            reply = link.send(call, _INSPECT, out_dir, wire)
            return _finish(call, tool, planned, (out_dir, reply))

        return with_request_root(ProjectLayout(root), tool, run)

    return body

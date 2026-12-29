# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``draw_sheet`` operation of ``kernel/inspect``, which kernel-build123d serves (design-v8.7 §10 Part sheets,
Draw; ``contracts/provider/protocol.tsp``, ``KernelDrawSheetInput``).

It reads the part's STEP and the ``features.json`` that holds the part's entry, each once and checked against its
sha256 as every inspection reads its inputs (``benchhand_kernel.inspection``), and draws the sheet from them. A drawn
sheet answers coverage ``pass`` with the painted list and the annotation model; a refused one answers ``fail`` with
its findings and no sheet, and so does a sheet whose reply would pass the ``maxMessageBytes`` initialize
negotiated, or 12 MiB of JSON, with ``drawing.over_budget``. An input file the provider can't use, or a features file
that breaks ``store/features``, gives one ``KernelQueryInvalidOutput`` finding, as any inspection does."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import build123d as bd
from benchhand_contracts.models.provider.protocol_schema import (
    Coverage,
    KernelDrawSheetInput,
    KernelIdentity,
    KernelInspectOutput,
    Status,
)
from benchhand_provider import Context, HookParamsBase, HookResultBase, framing

from benchhand_kernel.drawing import fits
from benchhand_kernel.drawing.compose import Asked, draw_sheet
from benchhand_kernel.drawing.findings import OVER_BUDGET, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.sheet import painted_list
from benchhand_kernel.drawing.titleblock import Title
from benchhand_kernel.inspection import Refusal, Work, read_features, refused, scratch, verified_copy

MAX_FINDINGS = 1000
"""The most findings a refused sheet's reply carries, in the order the stage found them (``bounded``)."""
REPLY_ENVELOPE_BYTES = 4096
"""What a reply keeps of the negotiated maxMessageBytes for its JSON-RPC envelope, its coverage, its operation and
its kernel's name and version, a few hundred bytes; the sheet's values get the rest, so even the protocol's least
limit, 64 KiB, carries a sheet that fits it."""
MAX_REPLY_BYTES = 12 * 1024 * 1024
"""The most a drawn sheet's values may hold as JSON: inside the protocol's 16 MiB default frame, with room for the
reply's envelope, so a sheet past it is refused with ``drawing.over_budget`` rather than failing on the wire."""


def _features(request: KernelDrawSheetInput, root: Path) -> dict[str, Any]:
    """The part's features by id, from the request's features file (:func:`~benchhand_kernel.inspection.read_features`)."""
    return read_features(request.features, request.pn, root)


def _shape(request: KernelDrawSheetInput, work: Work) -> bd.Shape:
    """The part's STEP, read by OCCT from its verified copy; one it can't read, or that holds no face, is refused."""
    copy = verified_copy(request.step, work, "the part's STEP")
    try:
        shape = bd.import_step(str(copy))
    except Exception as failure:  # noqa: BLE001 (OCCT's reader raises whatever it meets)
        raise Refusal("kernel.input_unreadable", f"the part's STEP can't be read: {failure}"[:4000]) from None
    if not shape.faces():
        raise Refusal("kernel.input_unreadable", "the part's STEP holds no face")
    return shape


def _title(request: KernelDrawSheetInput) -> Title:
    block = request.title_block
    return Title(request.pn, block.title, block.material, block.finish or "", block.revision, block.date)


def _values(
    request: KernelDrawSheetInput, shape: bd.Shape, features: dict[str, Any], ctx: Context
) -> tuple[dict[str, Any], Coverage]:
    try:
        fitted = fits.from_request(request.fits)
        asked = Asked(request.drawing, request.defaults, fitted, fits.FIT_DIAMETER in ctx.features)
        sheet = draw_sheet(shape, features, asked, _title(request))
        values = {"sheet": painted_list(sheet), "annotations": sheet.model.contract()}
        _reply_budget(values, min(ctx.max_message_bytes - REPLY_ENVELOPE_BYTES, MAX_REPLY_BYTES))
    except DrawingRefused as refusal:
        findings = [{"code": f.code, "message": f.message[:4000]} for f in bounded(refusal.findings)]
        reason = f"the sheet is refused: {findings[0]['code']}: {findings[0]['message']}"[:4000]
        return {"findings": findings}, Coverage(status=Status.fail, reason=reason)
    return values, Coverage(status=Status.pass_)


def bounded(findings: list[Finding]) -> list[Finding]:
    """At most ``MAX_FINDINGS`` of a refusal's findings, in order. The core waives a refusal whose every finding is
    ``drawing.unsupported``, so when the first ``MAX_FINDINGS`` are all that and a later finding isn't, the first such
    finding takes the last place: a cut reply never reads as a sheet the layer can't draw when it is a failed one."""
    kept = findings[:MAX_FINDINGS]
    if any(f.code != UNSUPPORTED for f in kept):
        return kept
    hard = next((f for f in findings[MAX_FINDINGS:] if f.code != UNSUPPORTED), None)
    return kept if hard is None else [*kept[:-1], hard]


def _reply_budget(values: dict[str, Any], budget: int) -> None:
    """The sheet's values, encoded as the reply carries them, within ``budget``, so a sheet past the negotiated
    message limit or ``MAX_REPLY_BYTES`` is refused as ``drawing.over_budget`` rather than by the transport."""
    size = len(framing.dumps(values))
    if size > budget:
        message = f"the reply takes {size} bytes; a draw_sheet reply holds {budget}"
        raise DrawingRefused([Finding(OVER_BUDGET, message)])


def serve_draw_sheet(
    request: KernelDrawSheetInput, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Answer one ``draw_sheet`` request."""
    # the sheet is the reply's output, not an artifact: of ctx, only the negotiated message limit and features matter
    try:
        with scratch(Path(params.out_dir), Path(params.project_root)) as work:
            features = _features(request, work.root)
            shape = _shape(request, work)
            values, coverage = _values(request, shape, features, ctx)
    except Refusal as refusal:
        return refused(request.operation, refusal, kernel)
    output = KernelInspectOutput.model_validate(
        {"operation": request.operation, "kernel": kernel.model_dump(mode="json"), "values": values}
    )
    return HookResultBase(
        coverage=coverage,
        artifacts=[],
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )

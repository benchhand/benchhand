# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``draw_sheet`` operation of ``kernel/inspect``, which kernel-build123d serves (design-v8.7 §10 Part sheets,
Draw; ``contracts/provider/protocol.tsp``, ``KernelDrawSheetInput``).

It reads the part's STEP and the ``features.json`` that holds the part's entry, each once and checked against its
sha256 as every inspection reads its inputs (``benchhand_kernel.inspection``), and draws the sheet from them. A drawn
sheet answers coverage ``pass`` with the painted list and the annotation model; a refused one answers ``fail`` with
its findings and no sheet. An input file the provider can't use, or a features file that breaks
``store/features``, gives one ``KernelQueryInvalidOutput`` finding, as any inspection does."""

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
from benchhand_contracts.models.store.features_schema import FeaturesDocument
from benchhand_provider import Context, HookParamsBase, HookResultBase
from pydantic import ValidationError

from benchhand_kernel.drawing.compose import draw_sheet
from benchhand_kernel.drawing.findings import DrawingRefused
from benchhand_kernel.drawing.sheet import painted_list
from benchhand_kernel.drawing.titleblock import Title
from benchhand_kernel.inspection import Refusal, read_verified, refused, scratch, verified_copy

MAX_FINDINGS = 1000


def _features(request: KernelDrawSheetInput) -> dict[str, Any]:
    """The part's features by id, from the request's features file; none when the file holds no entry for it."""
    data = read_verified(request.features, "features.json")
    try:
        document = FeaturesDocument.model_validate_json(data)
    except ValidationError as failure:
        raise Refusal(
            "kernel.input_unreadable", f"features.json breaks store/features: {failure.errors()[0]['msg']}"
        ) from None
    entry = document.parts.get(request.pn)
    if entry is None:
        return {}
    return {
        name: feature.model_dump(mode="json", exclude_none=True) for name, feature in entry.features.items()
    }


def _title(request: KernelDrawSheetInput) -> Title:
    block = request.title_block
    return Title(request.pn, block.title, block.material, block.finish or "", block.revision, block.date)


def _values(
    request: KernelDrawSheetInput, shape: bd.Shape, features: dict[str, Any]
) -> tuple[dict[str, Any], Coverage]:
    try:
        sheet = draw_sheet(shape, features, request.drawing, request.defaults, _title(request))
    except DrawingRefused as refusal:
        findings = [{"code": f.code, "message": f.message[:4000]} for f in refusal.findings[:MAX_FINDINGS]]
        reason = f"the sheet is refused: {findings[0]['code']}: {findings[0]['message']}"[:4000]
        return {"findings": findings}, Coverage(status=Status.fail, reason=reason)
    values = {"sheet": painted_list(sheet), "annotations": sheet.model.contract()}
    return values, Coverage(status=Status.pass_)


def serve_draw_sheet(
    request: KernelDrawSheetInput, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Answer one ``draw_sheet`` request."""
    del ctx  # the sheet is the reply's output, not an artifact
    try:
        with scratch(Path(params.out_dir)) as work:
            features = _features(request)
            shape = bd.import_step(str(verified_copy(request.step, work, "the part's STEP")))
            values, coverage = _values(request, shape, features)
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

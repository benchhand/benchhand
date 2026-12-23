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

import json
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
from benchhand_contracts.validation import violations
from benchhand_provider import Context, HookParamsBase, HookResultBase, framing

from benchhand_kernel.drawing.compose import draw_sheet
from benchhand_kernel.drawing.findings import OVER_BUDGET, DrawingRefused, Finding
from benchhand_kernel.drawing.sheet import painted_list
from benchhand_kernel.drawing.titleblock import Title
from benchhand_kernel.inspection import Refusal, read_verified, refused, scratch, verified_copy

MAX_FINDINGS = 1000
REPLY_ENVELOPE_BYTES = 4096
"""What a reply keeps of the negotiated maxMessageBytes for its JSON-RPC envelope, its coverage, its operation and
its kernel's name and version, a few hundred bytes; the sheet's values get the rest, so even the protocol's least
limit, 64 KiB, carries a sheet that fits it."""
MAX_REPLY_BYTES = 12 * 1024 * 1024
"""The most a drawn sheet's values may hold as JSON: inside the protocol's 16 MiB default frame, with room for the
reply's envelope, so a sheet past it is refused with ``drawing.over_budget`` rather than failing on the wire."""


FEATURES_SCHEMA = "https://benchhand.dev/contracts/store/features.schema.json"


def _constant(name: str) -> float:
    raise ValueError(f"{name} is not JSON")


def _features(request: KernelDrawSheetInput) -> dict[str, Any]:
    """The part's features by id, from the request's features file; none when the file holds no entry for it. The
    file's JSON is held to ``store/features`` as it is, so a ``false`` is never read as 0 nor a ``null`` dropped."""
    data = read_verified(request.features, "features.json")
    try:
        raw = json.loads(data, parse_constant=_constant)
    except (ValueError, UnicodeDecodeError) as failure:
        raise Refusal("kernel.input_unreadable", f"features.json is not JSON: {failure}") from None
    found = violations(FEATURES_SCHEMA, raw)
    if found:
        first = found[0]
        where = first.pointer or "/"
        raise Refusal(
            "kernel.input_unreadable",
            f"features.json breaks store/features at {where}: {first.message}"[:4000],
        )
    document = FeaturesDocument.model_validate(raw)
    entry = document.parts.get(request.pn)
    if entry is None:
        return {}
    return {
        name: feature.model_dump(mode="json", exclude_none=True) for name, feature in entry.features.items()
    }


def _shape(request: KernelDrawSheetInput, work: Path) -> bd.Shape:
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
    request: KernelDrawSheetInput, shape: bd.Shape, features: dict[str, Any], max_message_bytes: int
) -> tuple[dict[str, Any], Coverage]:
    try:
        sheet = draw_sheet(shape, features, request.drawing, request.defaults, _title(request))
        values = {"sheet": painted_list(sheet), "annotations": sheet.model.contract()}
        _reply_budget(values, min(max_message_bytes - REPLY_ENVELOPE_BYTES, MAX_REPLY_BYTES))
    except DrawingRefused as refusal:
        findings = [{"code": f.code, "message": f.message[:4000]} for f in refusal.findings[:MAX_FINDINGS]]
        reason = f"the sheet is refused: {findings[0]['code']}: {findings[0]['message']}"[:4000]
        return {"findings": findings}, Coverage(status=Status.fail, reason=reason)
    return values, Coverage(status=Status.pass_)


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
    # the sheet is the reply's output, not an artifact: of ctx, only the negotiated message limit matters
    try:
        with scratch(Path(params.out_dir)) as work:
            features = _features(request)
            shape = _shape(request, work)
            values, coverage = _values(request, shape, features, ctx.max_message_bytes)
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

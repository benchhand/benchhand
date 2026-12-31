# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``draw_sheet`` operation of ``kernel/inspect``, which kernel-build123d serves (design-v8.7 §10 Part sheets,
Draw; ``contracts/provider/protocol.tsp``, ``KernelDrawSheetInput``).

It reads the part's STEP and the ``features.json`` that holds the part's entry, each once and checked against its
sha256 as every inspection reads its inputs (``benchhand_kernel.inspection``), and draws the sheet from them. A drawn
sheet answers coverage ``pass`` with the painted list and the annotation model; a refused one answers ``fail`` with
its findings and no sheet, and so does a sheet whose reply would pass the ``maxMessageBytes`` initialize
negotiated, or 12 MiB of JSON, with ``drawing.over_budget``. A refusal's reply is held to the same limit: it keeps its first finding, the cause, and
as many later ones as fit, then a last finding that counts the rest. An input file the provider can't use, or a features file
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
"""The most findings a refused sheet's reply carries, its omission finding included, in the order the stage found
them (``bounded``)."""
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
        _reply_budget(values, _budget(ctx))
    except DrawingRefused as refusal:
        values, reason = _refusal(refusal.findings, _budget(ctx))
        return values, Coverage(status=Status.fail, reason=reason)
    return values, Coverage(status=Status.pass_)


def _budget(ctx: Context) -> int:
    """What a reply's values and reason may take as JSON: the negotiated message limit less the envelope, and no more
    than ``MAX_REPLY_BYTES``."""
    return min(ctx.max_message_bytes - REPLY_ENVELOPE_BYTES, MAX_REPLY_BYTES)


def _size(value: Any) -> int:
    """The bytes ``value`` takes in a reply, encoded as the provider sends it."""
    return len(framing.dumps(value))


def _refusal(findings: list[Finding], budget: int) -> tuple[dict[str, Any], str]:
    """A refusal's reply values and its coverage reason, within ``budget`` bytes, so the transport never replaces a
    refusal with ``message-too-large``. The first finding is the primary cause and always stays, its message cut to
    what the budget holds if need be. Each later one, a companion such as a frame drawn with the annotation that has
    no place, stays while it fits beside a last finding that says how many are omitted: those past ``MAX_FINDINGS``
    (``bounded``) and those the bytes don't hold, counted together."""
    found = [{"code": f.code, "message": f.message[:4000]} for f in bounded(findings)]
    primary, reason, used = _primary(found[0], budget)
    kept = [primary]
    reserve = _size(_omitted(found, found, len(findings), budget)) + 1  # the comma before it
    for each in found[1:]:
        used += _size(each) + 1
        if used + reserve > budget:
            break
        kept.append(each)
    if len(kept) < len(findings):
        kept.append(_omitted(kept, found[len(kept) :], len(findings) - len(kept), budget))
    return {"findings": kept}, reason


def _primary(finding: dict[str, str], budget: int) -> tuple[dict[str, str], str, int]:
    """The primary finding, its message halved until it, its reason and the findings' wrapper take no more than
    ``budget``; with the reason, and the bytes they take then."""
    while True:
        reason = f"the sheet is refused: {finding['code']}: {finding['message']}"[:4000]
        used = _size({"findings": [finding]}) + _size(reason)
        if used <= budget or not finding["message"]:
            return finding, reason, used
        finding = finding | {"message": finding["message"][: len(finding["message"]) // 2]}


def _omitted(
    kept: list[dict[str, str]], dropped: list[dict[str, str]], count: int, budget: int
) -> dict[str, str]:
    """The finding that says how many findings, ``count``, the reply omits, whether past ``MAX_FINDINGS`` or past
    ``budget`` bytes; ``dropped`` are those of them that ``bounded`` let through. It has the first finding's code,
    unless every kept finding is ``drawing.unsupported`` and a dropped one isn't: it has that one's, so the core,
    which waives a refusal whose every finding is unsupported, never reads a failed sheet as one the layer can't
    draw."""
    source = kept[0]
    if all(each["code"] == UNSUPPORTED for each in kept):
        source = next((each for each in dropped if each["code"] != UNSUPPORTED), source)
    held = f"a reply holds {budget} bytes and {MAX_FINDINGS} findings"
    return {"code": source["code"]} | {"message": f"{count} further findings are omitted: {held}"}


def bounded(findings: list[Finding]) -> list[Finding]:
    """The findings a refusal's reply carries before the bytes cut it, in order: all of them up to ``MAX_FINDINGS``,
    else the first ``MAX_FINDINGS - 1``, the last place being the omission finding's (``_refusal``). The core waives a
    refusal whose every finding is ``drawing.unsupported``, so when those are all that and a later finding isn't,
    the first such finding takes the last place kept: a cut reply never reads as a sheet the layer can't draw when it
    is a failed one."""
    if len(findings) <= MAX_FINDINGS:
        return findings
    kept = findings[: MAX_FINDINGS - 1]
    if any(f.code != UNSUPPORTED for f in kept):
        return kept
    hard = next((f for f in findings[len(kept) :] if f.code != UNSUPPORTED), None)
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

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``parts`` stage of ``kernel/build`` (spec 016, FR-002, FR-003, FR-005, FR-013, FR-018, FR-022, FR-055).

``serve_parts`` builds each requested part in the worker pool (``benchhand_kernel.pool``), each worker running
``benchhand_kernel.part:build_part``, and answers with one part result per requested part, in request order:

- a pass has its ``PartBuildRecord``'s path, relative to ``outDir``, and lists the part's STEP file, GLB and record as
  artifacts under the roles ``step``, ``glb`` and ``part-build``, which are the roles the host matches (``kernel.staging``);
- a failure has an error and no artifact, and its error names the model file and the line, so the envelope's first
  finding can name the part number, file and line (FR-003). A part whose kernel isn't this provider's fails alone with
  ``kernel.kernel_mismatch`` and runs nothing (FR-008); a worker that dies fails the part it was running with
  ``kernel.worker_died`` (FR-068); a part whose output lies outside ``outDir``, already holds a file or is a file
  the part reads, its imported STEP among them, fails alone with ``kernel.destination_refused`` and is never
  dispatched, and its worker asks the same again before it writes (``benchhand_kernel.destinations``).

Each part's printed output and OCCT messages go to the job log under its part number as the part finishes
(``benchhand_kernel.capture``). The provider writes only under the request's ``outDir`` (FR-055): the pool's scratch
folders, the request's own scratch folder with the pinned font's one verified copy (``benchhand_kernel.fonts.stage``)
and each part's files. Cancelling the request ends every worker's group and raises ``request-cancelled``.

The coverage is ``pass`` when every part passed and ``fail`` when one did not; the parts' own results carry the
reasons. The result says ``nondeterministic``: each part's ``seconds`` is the time it took, which the request doesn't
carry (protocol section 4); its files are the same for the same request. A part with a different manufacturing state also lists its state's STEP file under the role ``manufacture-step``, and a part whose request names a features file lists it under the role ``features`` (``benchhand_kernel.features``)."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    Artifact,
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelFileRef,
    KernelIdentity,
    KernelParameterVector,
    KernelPartRequest,
    KernelPartResult,
    Status,
)
from benchhand_provider import Context, Coverage, HookParamsBase, HookResultBase, RequestCancelled

from benchhand_kernel import adapters, destinations, fonts
from benchhand_kernel.capture import Forwarder
from benchhand_kernel.pool import PartJob, PartOutcome, Pool, PoolCancelled, request_scratch

WORK = "benchhand_kernel.part:build_part"
STEP_MEDIA_TYPE = "model/step"
GLB_MEDIA_TYPE = "model/gltf-binary"
RECORD_MEDIA_TYPE = "application/json"
POLL_S = 0.1


class _Font:
    """The stage's pinned font for every part: the verified copy ``fonts.stage`` wrote, or the refusal it raised."""

    def __init__(self, font: KernelFileRef | None, params: HookParamsBase, folder: Path) -> None:
        self.copy: dict[str, str] | None = None
        self.refused: dict[str, str] | None = None
        pinned = font.model_dump(mode="json", by_alias=True) if font else None
        self.pinned: dict[str, str] | None = pinned
        try:
            self.copy = fonts.stage(pinned, params.project_root, folder)
        except fonts.FontError as error:
            self.refused = {"code": error.code, "message": str(error)}


def _bound_font(part: KernelPartRequest, font: _Font) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """The verified font copy the part gets, and why it was refused: the stage's font when the part binds
    ``font_path`` to that same ref, a ``kernel.font_unusable`` refusal when it binds another, and neither when it
    binds none, so a part never reads a font it didn't bind (design-v8.7 §2 Input bindings)."""
    bound = (part.inputs or {}).get(fonts.FONT_PARAM)
    if bound is None:
        return None, None
    pinned = font.pinned
    if pinned is None or (bound.path, bound.sha256.lower()) != (pinned["path"], pinned["sha256"].lower()):
        message = f"{part.pn} binds {fonts.FONT_PARAM} to {bound.path}, which isn't the font the request pins"
        return None, {"code": fonts.CODE_UNUSABLE, "message": message}
    return font.copy, font.refused


def _parameters(part: KernelPartRequest) -> dict[str, Any]:
    """The part's parameters as JSON values, exactly as the request carries them."""
    found: dict[str, Any] = {}
    for name, value in (part.parameters or {}).items():
        found[name] = value.root if isinstance(value, KernelParameterVector) else value
    return found


def _request(
    part: KernelPartRequest, params: HookParamsBase, kernel: KernelIdentity, font: _Font
) -> dict[str, Any]:
    """The JSON request ``part.build_part`` takes for ``part``: its declared manufacturing state, with the state's
    own file, its parameters and bound inputs, and the stage's pinned font when the part binds it: its one verified
    copy, or why it was refused."""
    declared = (
        part.manufacture.model_dump(mode="json", by_alias=True, exclude_none=True)
        if part.manufacture
        else None
    )
    copy, refused = _bound_font(part, font)
    bound = {
        name: ref.model_dump(mode="json")
        for name, ref in (part.inputs or {}).items()
        if name != fonts.FONT_PARAM
    }
    return {
        "pn": part.pn,
        "name": part.name or part.pn,
        "model": part.model,
        "model_format": part.model_format.value if part.model_format is not None else "script",
        "kernel": kernel.name.value,
        "kernel_version": kernel.version,
        "step": part.outputs.step,
        "glb": part.outputs.glb,
        "record": part.outputs.record,
        "expected_solids": part.expected_solids,
        "project_root": params.project_root,
        "out_dir": params.out_dir,
        "manufacture": declared,
        "manufacture_step": part.outputs.manufacture_step,
        "features": part.outputs.features,
        "record_features": (
            part.record_features.model_dump(mode="json", exclude_none=True) if part.record_features else None
        ),
        "parameters": _parameters(part),
        "inputs": bound,
        "font": copy,
        "font_refused": refused,
        "sources": part.sources.model_dump(mode="json") if part.sources else None,
    }


def run_pool(
    pool: Pool, jobs: Sequence[PartJob], ctx: Context, deadline: float | None = None
) -> list[PartOutcome]:
    """Run ``jobs``, until ``deadline`` when one is given, and end every worker when the request is cancelled."""
    finished = threading.Event()

    def watch() -> None:
        while not finished.wait(POLL_S):
            if ctx.cancelled:
                pool.cancel()
                return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        return pool.run(jobs, deadline)
    except PoolCancelled:
        raise RequestCancelled from None
    finally:
        finished.set()
        watcher.join()


def _failed(pn: str, seconds: float, error: dict[str, Any], warnings: list[str]) -> KernelPartResult:
    return KernelPartResult.model_validate(
        {"pn": pn, "status": "fail", "seconds": seconds, "error": error, "warnings": warnings}
    )


def _result(outcome: PartOutcome, part: KernelPartRequest, out_dir: Path) -> KernelPartResult:
    """One part's result from its pool outcome."""
    value = outcome.value if isinstance(outcome.value, dict) else {}
    warnings = list(value.get("warnings", []))
    if outcome.error is not None:
        failure = outcome.error
        code = failure.code or "kernel.model_failed"
        text = f"{failure.type}: {failure.message}" + (f" ({failure.where})" if failure.where else "")
        return _failed(outcome.pn, outcome.seconds, {"code": code, "message": text[:4000]}, warnings)
    if not value.get("ok"):
        return _failed(outcome.pn, outcome.seconds, value["error"], warnings)
    record = Path(part.outputs.record).relative_to(out_dir).as_posix()
    return KernelPartResult.model_validate(
        {
            "pn": outcome.pn,
            "status": "pass",
            "seconds": outcome.seconds,
            "warnings": warnings,
            "record": record,
        }
    )


def _refused(part: KernelPartRequest, kernel: KernelIdentity) -> KernelPartResult:
    """The failure of a part whose kernel isn't this provider's: nothing of it runs (FR-008)."""
    message = f"kernel-{kernel.name.value} builds {kernel.name.value} and not {part.pn} ({part.kernel.value})"
    return _failed(part.pn, 0.0, {"code": adapters.REFUSED, "message": message}, [])


def _artifacts(ctx: Context, parts: Sequence[tuple[KernelPartRequest, KernelPartResult]]) -> list[Artifact]:
    found: list[Artifact] = []
    for part, result in parts:
        if result.status.value == "pass":
            found.append(ctx.artifact(part.outputs.step, STEP_MEDIA_TYPE, "step"))
            found.append(ctx.artifact(part.outputs.glb, GLB_MEDIA_TYPE, "glb"))
            if part.manufacture is not None and part.outputs.manufacture_step:
                found.append(ctx.artifact(part.outputs.manufacture_step, STEP_MEDIA_TYPE, "manufacture-step"))
            if part.outputs.features:
                found.append(ctx.artifact(part.outputs.features, RECORD_MEDIA_TYPE, "features"))
            found.append(ctx.artifact(part.outputs.record, RECORD_MEDIA_TYPE, "part-build"))
    return found


def _coverage(results: Sequence[KernelPartResult]) -> Coverage:
    failed = [each.pn for each in results if each.status.value != "pass"]
    if not failed:
        return Coverage(status=Status.pass_)
    listed = ", ".join(failed[:5]) + (f" and {len(failed) - 5} more" if len(failed) > 5 else "")
    return Coverage(status=Status.fail, reason=f"{len(failed)} of {len(results)} parts failed: {listed}")


def _jobs(
    parts: Sequence[KernelPartRequest],
    given: tuple[HookParamsBase, KernelIdentity, _Font],
    refused: dict[str, KernelPartResult],
) -> list[PartJob]:
    """The pool job of each part of ``parts`` whose outputs may be written (``benchhand_kernel.destinations``); each
    other part goes to ``refused`` with ``kernel.destination_refused``, never dispatched, so nothing of it is written
    and nothing its request names is removed (PR #1412 review r1, P0)."""
    params, kernel, font = given
    jobs: list[PartJob] = []
    for part in parts:
        job = PartJob(part.pn, _request(part, params, kernel, font))
        why = destinations.refusal(job.request)
        if why is None:
            jobs.append(job)
        else:
            error = {"code": destinations.DESTINATION_REFUSED, "message": why[:4000]}
            refused[part.pn] = _failed(part.pn, 0.0, error, [])
    return jobs


def serve_parts(
    stage: KernelBuildPartsInput, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Build the parts of ``stage`` and answer the ``kernel/build`` request."""
    out_dir = Path(params.out_dir)
    mine = [each for each in stage.parts if each.kernel == kernel.name]
    refused: dict[str, KernelPartResult] = {}
    with request_scratch(out_dir) as scratch:
        font = _Font(stage.font if mine else None, params, scratch)
        jobs = _jobs(mine, (params, kernel, font), refused)
        pool = Pool(out_dir, WORK, workers=stage.workers, on_done=Forwarder(ctx).outcome)
        outcomes = run_pool(pool, jobs, ctx) if jobs else []
    built = dict(zip((each.pn for each in jobs), outcomes, strict=True))
    pairs: list[tuple[KernelPartRequest, KernelPartResult]] = []
    for part in stage.parts:
        outcome = built.get(part.pn)
        result = refused.get(part.pn) or (
            _result(outcome, part, out_dir) if outcome is not None else _refused(part, kernel)
        )
        pairs.append((part, result))
    results = [result for _, result in pairs]
    output = KernelBuildPartsOutput(stage="parts", kernel=kernel, parts=results)
    return HookResultBase(
        coverage=_coverage(results),
        artifacts=_artifacts(ctx, pairs),
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
        nondeterministic=True,
    )

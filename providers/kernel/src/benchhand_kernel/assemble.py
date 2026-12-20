# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assemble`` stage of ``kernel/build`` (spec 016, FR-021, FR-022, FR-058, FR-070; research R5, R14, R17).

``serve_assemble`` writes the product file and the scene file of each exported model, as STEP AP242 and as GLB,
from the trees of the request and the geometry of every part a leaf names. The trees come from the host
(``benchhand_core.kernel.trees``, spec 006's resolver): the product tree holds what ships and the scene tree holds
everything, and the provider groups nothing of its own, so a file leaves out the check scene's references, kit
tools and size classes exactly when its tree does. Each part's geometry is a STEP file and a GLB with their sha256,
whichever kernel built the part and whether it was built now or reused. The provider reads each file once, hashes
those bytes and uses only them (``benchhand_kernel.inputs``); a STEP goes through the request's scratch for OCCT.

The work runs in one pool worker, as a part does, so OCCT's output never reaches the protocol stream and a crash
fails the request alone. The request is a file in the worker's scratch folder, because a tree can be larger than a
frame (``benchhand_kernel.frames``). The worker checks each STEP it wrote by reading it back against its tree, and
each GLB with ``benchhand_kernel.glb.check_nodes``. A request that fails answers coverage ``fail`` (``unknown`` when a geometry
file is missing) with the finding's code first in the reason, and no artifact. Two runs of one request write the same bytes (FR-019)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildAssembleInput,
    KernelBuildAssembleOutput,
    KernelIdentity,
    Status,
)
from benchhand_provider import Context, Coverage, HookParamsBase, HookResultBase

from benchhand_kernel import assembly_glb, assembly_step, glb, quiet
from benchhand_kernel.build import run_pool
from benchhand_kernel.capture import Forwarder
from benchhand_kernel.inputs import INPUT_MISSING, InputError, materialize, read_verified
from benchhand_kernel.placement import PlacementError
from benchhand_kernel.pool import PartJob, Pool

WORK = "benchhand_kernel.assemble:assemble_models"
JOB = "ASSEMBLY"
"""The name the assemble worker's scratch folder and log lines go under: ``outDir/scratch/ASSEMBLY/``."""
REQUEST_FILE = "request.json"
STEP_MEDIA_TYPE = "model/step"
GLB_MEDIA_TYPE = "model/gltf-binary"
CODE_FAILED = "kernel.assembly_failed"
CODE_TREE = "kernel.tree_refused"
CODE_GLB = "kernel.glb_invalid"
ROLES = (
    ("productStep", "product-step", STEP_MEDIA_TYPE),
    ("sceneStep", "scene-step", STEP_MEDIA_TYPE),
    ("productGlb", "product-glb", GLB_MEDIA_TYPE),
    ("sceneGlb", "scene-glb", GLB_MEDIA_TYPE),
)


class TreeRefused(Exception):
    """A request whose trees and geometry don't match, or whose placement isn't rigid."""


def _leaves(node: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    for child in node["children"]:
        if "children" in child:
            yield from _leaves(child)
        else:
            yield child


def _parts_of(root: Mapping[str, Any]) -> list[str]:
    """The part numbers of the leaves of ``root``, sorted: a set's order differs from one process to the next."""
    return sorted({leaf["pn"] for leaf in _leaves(root)})


def _check_cover(job: Mapping[str, Any]) -> None:
    """``TreeRefused`` unless the geometry holds one entry for each part a leaf names, and no other."""
    named = {pn for tree in job["trees"] for side in ("product", "scene") for pn in _parts_of(tree[side])}
    held = [each["pn"] for each in job["geometry"]]
    if len(set(held)) != len(held):
        raise TreeRefused("a part's geometry is given twice")
    if missing := sorted(named - set(held)):
        raise TreeRefused(f"no geometry for {', '.join(missing)}, which a leaf names")
    if extra := sorted(set(held) - named):
        raise TreeRefused(f"geometry for {', '.join(extra)}, which no leaf names")
    models = [tree["model"] for tree in job["trees"]]
    if models != [each["model"] for each in job["outputs"]]:
        raise TreeRefused("the outputs don't name the trees' models in the trees' order")


def _load(
    job: Mapping[str, Any], scratch: Path
) -> tuple[dict[str, Path], dict[str, tuple[dict[str, Any], bytes]]]:
    """Read each part's verified STEP and GLB once: the STEP written into ``scratch`` for OCCT, and the GLB
    parsed and checked."""
    steps: dict[str, Path] = {}
    glbs: dict[str, tuple[dict[str, Any], bytes]] = {}
    for each in job["geometry"]:
        pn = each["pn"]
        data = read_verified(each["step"]["path"], each["step"]["sha256"], f"the STEP of {pn}")
        steps[pn] = materialize(data, scratch / "steps", f"{pn}.step")
        raw = read_verified(each["glb"]["path"], each["glb"]["sha256"], f"the GLB of {pn}")
        document, binary = glb.unpack(raw)
        glb.check_nodes(document, len(binary))
        glbs[pn] = (document, binary)
    return steps, glbs


def _write_model(
    tree: Mapping[str, Any],
    output: Mapping[str, Any],
    steps: Mapping[str, Path],
    glbs: Mapping[str, tuple[dict[str, Any], bytes]],
) -> list[dict[str, str]]:
    """Write one model's four files and give each with its sha256, in the order of ``ROLES``."""
    written: list[dict[str, str]] = []
    for side in ("product", "scene"):
        root = tree[side]
        path = Path(output[f"{side}Step"])
        names = assembly_step.write_tree(root, {pn: steps[pn] for pn in _parts_of(root)}, path)
        if assembly_step.read_tree(path) != assembly_step.expected_tree(root, names):
            raise assembly_step.AssemblyError(
                f"{path.name} doesn't read back as the {side} tree of {tree['model']}"
            )
        written.append({"path": str(path)})
    for side in ("product", "scene"):
        path = Path(output[f"{side}Glb"])
        path.write_bytes(
            assembly_glb.assemble_glb(tree[side], {pn: glbs[pn] for pn in _parts_of(tree[side])})
        )
        written.append({"path": str(path)})
    for each in written:
        each["sha256"] = hashlib.sha256(Path(each["path"]).read_bytes()).hexdigest()
    return written


def _assemble(job: Mapping[str, Any], scratch: Path) -> list[dict[str, Any]]:
    _check_cover(job)
    steps, glbs = _load(job, scratch)
    quiet.install()  # after the reads: a missing file is refused without a kernel
    outputs = {each["model"]: each for each in job["outputs"]}
    models = []
    for tree in job["trees"]:
        output = outputs[tree["model"]]
        models.append({"model": tree["model"], "files": _write_model(tree, output, steps, glbs)})
    return models


def _failure(code: str, message: str, logs: list[dict[str, str]]) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message[:4000]}, "logs": logs}


def assemble_models(request: dict[str, Any]) -> dict[str, Any]:
    """The work function of the worker: write every model of the request in ``request['file']``, in the worker's
    scratch folder. A JSON value, ``{"ok", "models" or "error", "logs"}``. A failure is a value, so the pool's own
    error stays for a worker's own faults."""
    logs: list[dict[str, str]] = []
    try:
        job = json.loads(Path(request["file"]).read_bytes())
        models = _assemble(job, Path.cwd())
    except InputError as error:
        return _failure(error.code, str(error), logs)
    except (TreeRefused, PlacementError) as error:
        return _failure(CODE_TREE, str(error), logs)
    except glb.GlbError as error:
        return _failure(CODE_GLB, str(error), logs)
    except Exception as error:  # noqa: BLE001 - OCCT's own failures, and a read-back that differs, are this request's
        return _failure(CODE_FAILED, f"{type(error).__name__}: {error}", logs)
    finally:
        logs += quiet.drain(("warning", "error"))
    return {"ok": True, "models": models, "logs": logs}


def _fail(code: str, message: str) -> HookResultBase:
    """The answer to a request that wrote nothing: coverage ``fail`` with the finding's code first in the reason,
    and ``unknown`` when a geometry file is missing, since then nothing could be judged (FR-004)."""
    status = Status.unknown if code == INPUT_MISSING else Status.fail
    return HookResultBase(coverage=Coverage(status=status, reason=f"{code}: {message}"[:4000]), artifacts=[])


def serve_assemble(
    stage: KernelBuildAssembleInput, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Write the models of ``stage`` and answer the ``kernel/build`` request."""
    out_dir = Path(params.out_dir)
    job = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
    scratch = out_dir / "scratch" / JOB
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / REQUEST_FILE).write_text(json.dumps(job, sort_keys=True), encoding="utf-8")
    pool = Pool(out_dir, WORK, workers=1, on_done=Forwarder(ctx).outcome)
    (outcome,) = run_pool(pool, [PartJob(JOB, {"file": str(scratch / REQUEST_FILE)})], ctx)
    value = outcome.value if isinstance(outcome.value, dict) else {}
    if outcome.error is not None:
        failure = outcome.error
        return _fail(failure.code or CODE_FAILED, f"{failure.type}: {failure.message}")
    if not value.get("ok"):
        return _fail(value["error"]["code"], value["error"]["message"])
    artifacts = [
        ctx.artifact(file["path"], media, role)
        for model in value["models"]
        for file, (_, role, media) in zip(model["files"], ROLES, strict=True)
    ]
    output = KernelBuildAssembleOutput(stage="assemble", kernel=kernel, models=value["models"])
    return HookResultBase(
        coverage=Coverage(status=Status.pass_),
        artifacts=artifacts,
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )

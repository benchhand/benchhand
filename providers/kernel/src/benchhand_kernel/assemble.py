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
fails the request alone. The request and its result are files in the request's own scratch folder
(``benchhand_kernel.pool.request_scratch``), because a tree can be larger than a frame (``benchhand_kernel.frames``)
and the four sha256 of 8,000 models are larger than a worker's reply: the worker answers with a small acknowledgement,
and the provider reads the result, at most ``MAX_RESULT_BYTES``, from the file, which outlives the pool's cleanup,
and takes each file's path from the request. The worker writes each STEP in its scratch first, reads it once, reads
those bytes back against its tree and hashes them, and hashes each GLB from the bytes it made; each file is then
published from those bytes at its destination, created new, so a file
already there fails the request and is never written over. A request that fails answers coverage ``fail`` (``unknown`` when a geometry
file is missing) with the finding's code first in the reason, and no artifact. Two runs of one request write the same bytes (FR-019)."""

from __future__ import annotations

import hashlib
import json
import os
import re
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
from benchhand_kernel.inputs import INPUT_MISSING, InputError, materialize, read_bounded, read_verified
from benchhand_kernel.placement import PlacementError
from benchhand_kernel.pool import PartJob, Pool, request_scratch

WORK = "benchhand_kernel.assemble:assemble_models"
JOB = "ASSEMBLY"
"""The name the assemble worker's scratch folder and log lines go under: ``outDir/scratch/ASSEMBLY/``."""
REQUEST_FILE = "request.json"
RESULT_FILE = "result.json"
MAX_RESULT_BYTES = 4 << 20
"""The most the worker's result file may hold: 4 MiB. Each of the 8,000 models the contract allows takes four sha256
and its name, about 360 bytes of JSON, so the largest request's result is under 3 MB."""
SHA256 = re.compile(r"^[0-9a-f]{64}$")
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
    """``TreeRefused`` unless the geometry holds one entry for each part a leaf names, and no other, every leaf has a
    role and the outputs follow the trees."""
    named = {pn for tree in job["trees"] for side in ("product", "scene") for pn in _parts_of(tree[side])}
    held = [each["pn"] for each in job["geometry"]]
    if len(set(held)) != len(held):
        raise TreeRefused("a part's geometry is given twice")
    if missing := sorted(named - set(held)):
        raise TreeRefused(f"no geometry for {', '.join(missing)}, which a leaf names")
    if extra := sorted(set(held) - named):
        raise TreeRefused(f"geometry for {', '.join(extra)}, which no leaf names")
    roleless = sorted(
        leaf["occurrence"]
        for tree in job["trees"]
        for side in ("product", "scene")
        for leaf in _leaves(tree[side])
        if "role" not in leaf
    )
    if roleless:
        raise TreeRefused(
            f"the leaves {', '.join(roleless[:5])} have no role, which the viewer reads from the GLB"
        )
    models = [tree["model"] for tree in job["trees"]]
    if models != [each["model"] for each in job["outputs"]]:
        raise TreeRefused("the outputs don't name the trees' models in the trees' order")
    for tree in job["trees"]:
        _check_joints(tree)


def _check_joints(tree: Mapping[str, Any]) -> None:
    """``TreeRefused`` unless each joint of ``tree`` is given once, and its parent and child are leaves of the scene
    tree, from which the scene GLB places its frame and a viewer poses its child (design-v8.8 M6.3b)."""
    joints = tree.get("joints", [])
    idents = [each["joint"] for each in joints]
    if len(set(idents)) != len(idents):
        raise TreeRefused(f"a joint of {tree['model']} is given twice")
    leaves = {leaf["occurrence"] for leaf in _leaves(tree["scene"])}
    for joint in joints:
        for side in ("parent", "child"):
            if joint[side] not in leaves:
                raise TreeRefused(
                    f"the {side} of joint {joint['joint']}, {joint[side][:64]}, is no leaf of the scene of {tree['model']}"
                )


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
    parts: tuple[Mapping[str, Path], Mapping[str, tuple[dict[str, Any], bytes]]],
    scratch: Path,
) -> list[str]:
    """Write one model's four files and give the sha256 of each, in the order of ``ROLES``: each STEP as OCCT wrote
    it in ``scratch``, read once, read back and hashed from those bytes, and each GLB hashed from the bytes made;
    each published from those bytes at its destination, never over a file there (:func:`_publish_new`)."""
    steps, glbs = parts
    hashes: list[str] = []
    for side in ("product", "scene"):
        root = tree[side]
        path = Path(output[f"{side}Step"])
        written = scratch / "written" / side
        written.mkdir(parents=True, exist_ok=True)
        names = assembly_step.write_tree(root, {pn: steps[pn] for pn in _parts_of(root)}, written / path.name)
        data = read_bounded(written / path.name, f"the {side} STEP of {tree['model']}")
        readback = materialize(data, scratch / "readback" / side, path.name)
        if assembly_step.read_tree(readback) != assembly_step.expected_tree(root, names):
            raise assembly_step.AssemblyError(
                f"{path.name} doesn't read back as the {side} tree of {tree['model']}"
            )
        _publish_new(path, data)
        hashes.append(hashlib.sha256(data).hexdigest())
    for side in ("product", "scene"):
        joints = tree.get("joints", []) if side == "scene" else []
        data = assembly_glb.assemble_glb(tree[side], {pn: glbs[pn] for pn in _parts_of(tree[side])}, joints)
        _publish_new(Path(output[f"{side}Glb"]), data)
        hashes.append(hashlib.sha256(data).hexdigest())
    return hashes


_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)


def _publish_new(path: Path, data: bytes) -> None:
    """Write ``data`` as a new file at ``path``, made with ``O_EXCL``: a file or a link already there is never
    written over, and the request fails instead (``kernel.assembly_failed``)."""
    try:
        fd = os.open(path, _CREATE, 0o644)
    except FileExistsError:
        raise assembly_step.AssemblyError(f"{path.name} is already there, so it isn't written over") from None
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
    finally:
        os.close(fd)


def _assemble(job: Mapping[str, Any], scratch: Path) -> list[dict[str, Any]]:
    _check_cover(job)
    steps, glbs = _load(job, scratch)
    quiet.install()  # after the reads: a missing file is refused without a kernel
    outputs = {each["model"]: each for each in job["outputs"]}
    models = []
    for index, tree in enumerate(job["trees"]):
        output = outputs[tree["model"]]
        hashes = _write_model(tree, output, (steps, glbs), scratch / "models" / str(index))
        models.append({"model": tree["model"], "sha256": hashes})
    return models


def _failure(code: str, message: str, logs: list[dict[str, str]]) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message[:4000]}, "logs": logs}


def assemble_models(request: dict[str, Any]) -> dict[str, Any]:
    """The work function of the worker: write every model of the request in ``request['file']``, in the worker's
    scratch folder, and the sha256 of each model's files to ``request['result']``. A JSON value, ``{"ok", "error"
    when it failed, "logs"}``. A failure is a value, so the pool's own error stays for a worker's own faults."""
    logs: list[dict[str, str]] = []
    try:
        job = json.loads(Path(request["file"]).read_bytes())
        models = _assemble(job, Path.cwd())
        Path(request["result"]).write_text(json.dumps({"models": models}, sort_keys=True), encoding="utf-8")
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
    return {"ok": True, "logs": logs}


class ResultRefused(Exception):
    """A result file of the worker that is missing, too large or doesn't give four sha256 for each model in order."""


def _read_result(path: Path) -> Any:
    """The JSON of the worker's result file, read once and at most ``MAX_RESULT_BYTES``."""
    try:
        with path.open("rb") as stream:
            if os.fstat(stream.fileno()).st_size > MAX_RESULT_BYTES:
                raise ResultRefused(f"the worker's result is over the {MAX_RESULT_BYTES:,}-byte bound")
            data = stream.read(MAX_RESULT_BYTES + 1)
        if len(data) > MAX_RESULT_BYTES:
            raise ResultRefused(f"the worker's result is over the {MAX_RESULT_BYTES:,}-byte bound")
        return json.loads(data)
    except (OSError, ValueError) as error:
        raise ResultRefused(f"the worker's result can't be read: {error}") from None


def _models(job: Mapping[str, Any], path: Path) -> list[dict[str, Any]]:
    """Each model of ``job`` with its four files: the request's own paths, in the order of ``ROLES``, and the sha256
    the worker's result gives for each."""
    found = _read_result(path)
    models = found.get("models") if isinstance(found, dict) else None
    names = [each["model"] for each in job["outputs"]]
    if not isinstance(models, list):
        models = []
    if [each.get("model") if isinstance(each, dict) else None for each in models] != names:
        raise ResultRefused("the worker's result doesn't name the request's models in its order")
    answered = []
    for output, model in zip(job["outputs"], models, strict=True):
        hashes = model.get("sha256")
        if not isinstance(hashes, list) or len(hashes) != len(ROLES):
            raise ResultRefused(f"the worker's result gives no four sha256 for {output['model']}")
        if not all(isinstance(each, str) and SHA256.match(each) for each in hashes):
            raise ResultRefused(f"the worker's result gives a sha256 for {output['model']} that isn't one")
        files = [{"path": output[key], "sha256": sha} for (key, _, _), sha in zip(ROLES, hashes, strict=True)]
        answered.append({"model": output["model"], "files": files})
    return answered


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
    with request_scratch(out_dir) as scratch:
        files = {"file": str(scratch / REQUEST_FILE), "result": str(scratch / RESULT_FILE)}
        Path(files["file"]).write_text(json.dumps(job, sort_keys=True), encoding="utf-8")
        pool = Pool(out_dir, WORK, workers=1, on_done=Forwarder(ctx).outcome)
        (outcome,) = run_pool(pool, [PartJob(JOB, files)], ctx)
        value = outcome.value if isinstance(outcome.value, dict) else {}
        if outcome.error is not None:
            failure = outcome.error
            return _fail(failure.code or CODE_FAILED, f"{failure.type}: {failure.message}")
        if not value.get("ok"):
            return _fail(value["error"]["code"], value["error"]["message"])
        try:
            models = _models(job, Path(files["result"]))
        except ResultRefused as error:
            return _fail(CODE_FAILED, str(error))
    artifacts = [
        ctx.artifact(file["path"], media, role)
        for model in models
        for file, (_, role, media) in zip(model["files"], ROLES, strict=True)
    ]
    output = KernelBuildAssembleOutput(stage="assemble", kernel=kernel, models=models)
    return HookResultBase(
        coverage=Coverage(status=Status.pass_),
        artifacts=artifacts,
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel worker does with one part of a ``parts`` request (spec 016, FR-002, FR-003, FR-013, FR-019, FR-022,
FR-029; research R5): ``build_part`` is the work function the pool names, ``benchhand_kernel.part:build_part``. It
runs inside a worker, in the part's scratch folder, and for one request:

1. imports the kernel through its adapter and silences OCCT's printers (``benchhand_kernel.quiet``), before any model
   code runs;
2. refuses two bound inputs whose names differ only in case (``kernel.input_alias_conflict``) before it copies
   either, refuses text with no font path and a ``font_path`` parameter of a part that binds no font, checks the
   request's verified copy of the pinned font (``benchhand_kernel.fonts``), loads the part's ``model.py`` and calls
   its ``build`` with exactly the request's parameters, the path of a verified copy of each bound input and, when
   the part binds ``font_path``, the font copy's path, relative to the part's scratch folder, with the kernel's text
   calls bound to that copy and never to a value of ``[parameters]``. A hook that reads a parameter the request
   lacks fails the part with ``parameters.missing``, and one no hook reads is a ``parameters.unused`` warning in
   the record (``benchhand_kernel.model``);
3. writes the shape as STEP AP242 to the request's ``step`` path (``benchhand_kernel.step``), and reads that file
   back: the product name must read back as the request names it, and the shape's validity and measurements are
   the record's. A shape that reads back invalid, or with another number of solids than the request expects,
   fails the part with ``kernel.step_invalid``: the record never holds a read-back that is ``valid: false`` or
   ``solids_match: false``;
4. when the record declares a different manufacturing state, calls the model's ``build_manufacture`` the same way,
   writes that shape to ``manufacture_step`` and checks it against the installed one
   (``benchhand_kernel.manufacture``);
5. when the request names a ``features`` file, calls the model's ``drawing_features(params, shape)`` on the shape
   ``build`` returned, checks the result and writes the part's features document there, with no feature when the
   model has no such hook (``benchhand_kernel.features``). A result that breaks the contract, or whose witness
   points don't each lie on one face of the shape the STEP reads back as, fails the part with
   ``kernel.features_invalid``;
6. writes the part's ``PartBuildRecord`` to the request's ``record`` path: its STEP output with the file's sha256 and
   its data-section sha256, its metrics and read-back, the SDK report hook's values and the kernel warnings. The
   record holds nothing that changes from run to run, so the same inputs give the same bytes whatever the worker
   count.

An imported part, whose ``model_format`` is ``step`` (design-v8.7 §2), takes step 2's shape from its STEP file,
the verified copy of its sources, and runs no hook: steps 3 and 6 are the same, step 4 refuses a ``manufacture``
(``kernel.manufacture_refused``) and step 5 writes the features of its part.toml ``[features]`` table, the request's
``record_features``, none when it has none (bead bhn-jathi). Each is checked as a hook's is, and also against its
face's surface type and its kind's geometry (``benchhand_kernel.record_features``; bead bhn-4umo9): a table that
doesn't hold fails the part with ``kernel.features_invalid``, as does one a part with a model is sent, whose features
are its hook's.

It returns a JSON value, ``{"ok", "record" or "error", "warnings", "logs"}``. A failure is a value, not an exception,
so the pool's own error, which names the innermost frame of any file, stays for a worker's own faults: the error
here carries the model file, relative to the project root, and the innermost line in that file. A failed part leaves
none of its own outputs behind, and never removes a file it didn't make.

The GLB (``benchhand_kernel.glb``) is written from the shape the STEP file reads back as, and checked against it
(``benchhand_kernel.readback``): a GLB that disagrees fails the part with ``kernel.glb_disagrees``; one the check
couldn't judge passes, records ``unknown`` and a ``kernel.agreement_unknown`` warning."""

from __future__ import annotations

import hashlib
import json
import traceback
from pathlib import Path
from typing import Any

from benchhand_sdk import report, warnings

from benchhand_kernel import (
    adapters,
    destinations,
    features,
    fonts,
    glb,
    inputs,
    manufacture,
    model,
    quiet,
    readback,
    record_features,
    sources,
    step,
)

CODE_MODEL_FAILED = "kernel.model_failed"
"""The code of a part whose model, kernel or STEP write raised."""
MAX_WARNINGS = 64
MAX_TEXT = 4000
STEP_FORMAT = sources.STEP_FORMAT


def _relative(model: Path, project_root: str) -> str:
    """The model file relative to the project root, or its name when it isn't under it."""
    try:
        return model.resolve().relative_to(Path(project_root).resolve()).as_posix()
    except ValueError:
        return model.name


def _line(error: BaseException, model: Path) -> int | None:
    """The innermost line of ``error`` that is in ``model``, the file the model was loaded from, or None. A syntax
    error names its own line."""
    where = str(model.resolve())
    if isinstance(error, SyntaxError) and error.filename == where and error.lineno:
        return error.lineno
    inside = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == where]
    return inside[-1] if inside else None


def failure(
    error: BaseException, model: Path, project_root: str, loaded: Path | None = None
) -> dict[str, Any]:
    """The error a part's result carries (FR-003): its code, the error's type and message, the model file and, when
    the error came through the file it was ``loaded`` from, its verified copy or itself, the line."""
    text = f"{type(error).__name__}: {error}"[:MAX_TEXT]
    found: dict[str, Any] = {
        "code": getattr(error, "code", CODE_MODEL_FAILED),
        "message": text,
        "file": _relative(model, project_root),
    }
    line = _line(error, loaded or model)
    if line is not None:
        found["line"] = line
    return found


def _kept_warnings() -> list[str]:
    return [each[:MAX_TEXT] for each in warnings.recorded() if each][:MAX_WARNINGS]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _per_solid(read: step.ReadBack) -> dict[str, Any]:
    """The record's ``per_solid``: each solid's box and pose, or nothing for a part of none or of more than
    ``step.MAX_PER_SOLID``, whose solids the read-back didn't measure; its record then gives no expected document
    tree that checks the geometry."""
    if not 0 < len(read.per_solid) <= step.MAX_PER_SOLID:
        return {}
    return {
        "per_solid": [{"bounds_mm": list(each.bounds_mm), "pose": list(each.pose)} for each in read.per_solid]
    }


def _record(
    request: dict[str, Any],
    read: step.ReadBack,
    layout: glb.Layout,
    verdict: readback.Agreement,
    unused: list[str],
) -> dict[str, Any]:
    step_path, glb_path = Path(request["step"]), Path(request["glb"])
    pn = request["pn"]
    low, high = read.bounds_mm
    named = [
        *(
            [f"kernel.agreement_unknown: {verdict.reason}"[:MAX_TEXT]]
            if verdict.status == readback.UNKNOWN
            else []
        ),
        *([f"{model.UNUSED}: no hook read {', '.join(unused)}"[:MAX_TEXT]] if unused else []),
    ]
    warned = [*_kept_warnings()[: MAX_WARNINGS - len(named)], *named]  # the named diagnostics keep their room
    record: dict[str, Any] = {
        "pn": pn,
        "kernel": {"name": request["kernel"], "version": request["kernel_version"]},
        "outputs": [
            {
                "path": f"parts/{pn}.step",
                "sha256": _sha256(step_path),
                "step_data_sha256": step.data_section_sha256(step_path.read_bytes()),
            },
            {"path": f"parts/{pn}.glb", "sha256": _sha256(glb_path)},
        ],
        "metrics": {
            "volume_mm3": read.volume_mm3,
            "solids": read.solids,
            "faces": read.faces,
            "bounds_mm": {"min": list(low), "max": list(high)},
            **_per_solid(read),
        },
        "readback": {
            "valid": read.valid,
            "solids_match": read.solids == request["expected_solids"],
            "agreement": verdict.status,
        },
        "glb": {"faces": layout.faces, "edges_node": layout.edges_node},
        "warnings": warned,
    }
    if request.get("manufacture") is not None:
        manufactured = Path(request["manufacture_step"])
        record["outputs"].append(
            {
                "path": f"parts/{pn}.manufacture.step",
                "sha256": _sha256(manufactured),
                "step_data_sha256": step.data_section_sha256(manufactured.read_bytes()),
            }
        )
    reported = report.collected()
    if reported:
        record["report"] = reported
    return record


def _depict(read: step.ReadBack, glb_path: Path) -> tuple[glb.Layout, readback.Agreement]:
    """Write the GLB of the read-back shape and check that it depicts that shape (FR-023, FR-024). ``GlbDisagrees``
    when it doesn't; the verdict is ``agree``, or ``unknown`` when the check abstained, which passes and is
    recorded as such."""
    layout = glb.write_part_glb(read.shape, glb_path)
    verdict = readback.agreement(read.shape, glb_path.read_bytes())
    if verdict.status == readback.DISAGREE:
        raise readback.GlbDisagrees(verdict.reason)
    return layout, verdict


def _features(module: Any, shape: Any, params: model.Parameters, wanted: bool) -> dict[str, Any] | None:
    """The part's checked features from its ``drawing_features`` hook, called with the installed ``shape``: none
    when the model has no hook, and None when the request names no features file."""
    if not wanted:
        return None
    if features.hook_of(module) is None:
        return {}
    return features.checked(model.call(module, features.HOOK, params, args=(shape,)))


def _parameters(request: dict[str, Any], font: str | None) -> model.Parameters:
    """What every hook of the part gets: exactly the request's parameters, the path of a verified copy of each bound
    input, written below the part's scratch folder (``benchhand_kernel.inputs``), and the pinned font's copy when the
    part binds ``font_path``. An input that doesn't resolve beneath the project root is
    ``kernel.input_outside_project``, before it is read (design-v8.7 §2 Parameters and Input bindings). A
    ``font_path`` among the parameters of a part that binds no font is ``kernel.font_refused``
    (``benchhand_kernel.fonts.refuse_unbound_parameter``)."""
    values = dict(request.get("parameters") or {})
    fonts.refuse_unbound_parameter(values, font)
    for name, ref in sorted((request.get("inputs") or {}).items()):
        what = f"the input {name} of {request['pn']}"
        inputs.refuse_outside(ref["path"], request["project_root"], what)
        data = inputs.read_verified(ref["path"], ref["sha256"], what)
        values[name] = str(
            inputs.materialize(data, Path.cwd() / "inputs" / name, Path(ref["path"]).name).resolve()
        )
    if font is not None:
        values[fonts.FONT_PARAM] = font
    return model.Parameters(values)


def _imported(request: dict[str, Any], path: Path, wanted: bool) -> tuple[Any, None, dict[str, Any] | None]:
    """The shape of an imported part, the one top-level shape of its STEP file at ``path``, its verified copy when
    the request names its sources (design-v8.7 §2). It runs no hook, so it has no manufactured state, which a
    ``manufacture`` asks for in vain (``kernel.manufacture_refused``), and its features are its ``[features]``
    table's, none when it states none."""
    if request.get("manufacture") is not None:
        raise manufacture.ManufactureRefused(
            f"{request['pn']} is imported as STEP, which has no build_manufacture hook for its manufactured state"
        )
    _name, shape = step.read_shape(path)
    if not wanted:
        return shape, None, None
    return shape, None, features.from_record(request.get("record_features") or {})


def _shapes(
    request: dict[str, Any], path: Path, adapter: Any, params: model.Parameters, font: str | None
) -> tuple[Any, Any, dict[str, Any] | None]:
    """The installed shape, the shape of a different manufacturing state when the record declares one, and the
    part's features when the request names a features file, all from the model's own hooks with the same
    parameters (FR-026, FR-027). The model is loaded and its hooks checked against the declaration before any of
    them runs. Their text calls are bound to ``font``, the pinned font's verified copy that ``fonts.prepare`` gave,
    and never to a value of ``params`` (``benchhand_kernel.fonts.bound``). ``path`` is the model file to load, the
    verified copy ``benchhand_kernel.sources`` wrote when the request names its sources."""
    wanted = request.get("features") is not None
    if request.get("model_format") == STEP_FORMAT:
        found = _imported(request, path, wanted)
        params.check()
        return found
    if request.get("record_features"):
        raise features.FeaturesInvalid(
            f"{request['pn']} has a model, whose features are its {features.HOOK} hook's, and {features.TABLE}, which "
            "only a part imported as STEP states"
        )
    with fonts.bound(adapter, font):
        module = model.load_model(path)
        declared = request.get("manufacture")
        hook = manufacture.hook_for(module, declared, request.get("manufacture_step"))
        if wanted:
            features.hook_of(module)
        installed = adapter.shape_of(model.call(module, "build", params), path)
        made = adapter.shape_of(model.call(module, manufacture.HOOK, params), path) if hook else None
        found = _features(module, installed, params, wanted)
    params.check()
    return installed, made, found


def _manufactured(
    request: dict[str, Any], installed: step.ReadBack, shape: Any
) -> tuple[Path, step.ReadBack]:
    """Check the manufactured ``shape`` as the hook gave it, write it as its own STEP file, read it back and check that
    against the ``installed`` read-back (FR-026)."""
    path = Path(request["manufacture_step"])
    manufacture.check_made(request["manufacture"]["state"], shape)
    step.write_step(shape, request["name"], path)
    made = step.read_step(path)
    manufacture.check_state(
        request["manufacture"]["state"], installed, made, request["manufacture"]["tolerance"]
    )
    return path, made


def _aliases(request: dict[str, Any]) -> list[str]:
    """Each model parameter the part binds to a file: its bound inputs and, when it binds the pinned font,
    ``font_path``."""
    binds_font = request.get("font") is not None or request.get("font_refused") is not None
    return [*(request.get("inputs") or {}), *([fonts.FONT_PARAM] if binds_font else [])]


def _build(request: dict[str, Any], logs: list[dict[str, str]], made: destinations.Made) -> dict[str, Any]:
    """Build the part and write its files. ``logs`` takes the OCCT messages of the model's own run, and then those
    of a warning or an error level from the STEP write and read and the GLB: the writer's own banners are no news."""
    refused = request.get("font_refused")
    inputs.refuse_folded_aliases(_aliases(request), request["pn"])
    model_path = sources.staged_model(request, Path.cwd())  # read once and checked before any model code runs
    if request.get("model_format") != STEP_FORMAT:
        fonts.refuse_without_font_path(model_path, request.get("font") is not None or refused is not None)
    adapter = adapters.adapter_for(request["kernel"])  # imports the kernel, which may change OCCT's printers
    quiet.install()
    try:
        font = fonts.prepare(request.get("font"), refused, Path.cwd())
        params = _parameters(request, font)
        shape, made_shape, found = _shapes(request, model_path, adapter, params, font)
    finally:
        logs += quiet.drain()
    name = request["name"]
    step_path = made.claim(request["step"])
    try:
        step.write_step(shape, name, step_path)
        read = step.read_step(step_path)
        if read.name != name:
            raise step.StepError(f"the product name reads back as {read.name!r}, not {name!r}")
        readback.check_solids(read, request["expected_solids"])
        layout, verdict = _depict(read, made.claim(request["glb"]))
        if made_shape is not None:
            made.claim(request["manufacture_step"])
            _manufactured(request, read, made_shape)
        if found and request.get("model_format") == STEP_FORMAT:
            features.located(found, read.shape, features.TABLE)
            record_features.check(found, read.shape)
        elif found:
            features.located(found, read.shape)
    finally:
        logs += quiet.drain(("warning", "error"))
        quiet.drain()
    record = _record(request, read, layout, verdict, params.unused(request.get("parameters") or {}))
    if found is not None:
        features.write(made.claim(request["features"]), request["pn"], found)
    made.claim(request["record"]).write_bytes(
        (json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    )
    return record


def build_part(request: dict[str, Any]) -> dict[str, Any]:
    """Build one part. ``request`` holds ``pn``, ``name`` (the STEP product name), ``model`` (its ``model.py``),
    ``kernel`` and ``kernel_version``, ``step``, ``glb`` and ``record`` (the output paths), ``features`` (a path or
    None), ``out_dir``, below which every output lies, ``expected_solids`` and ``project_root``. Its outputs are
    checked before anything is read or written (:func:`benchhand_kernel.destinations.refuse`), so a failed part
    removes only files it made. The part's project imports leave the worker with it
    (:func:`benchhand_kernel.sources.isolated`)."""
    warnings.clear()
    report.reset()
    logs: list[dict[str, str]] = []
    try:
        destinations.refuse(request)
    except inputs.InputError as refused:
        error = failure(refused, Path(request["model"]), request["project_root"])
        return {"ok": False, "error": error, "warnings": [], "logs": logs}
    made = destinations.Made()
    try:
        with sources.isolated(request, Path.cwd()):
            record = _build(request, logs, made)
    except Exception as error:  # noqa: BLE001 - a failing part fails alone, whatever its model raised
        made.remove()
        return {
            "ok": False,
            "error": failure(
                error, Path(request["model"]), request["project_root"], sources.copy_of(request, Path.cwd())
            ),
            "warnings": _kept_warnings(),
            "logs": logs,
        }
    return {"ok": True, "record": record, "warnings": record["warnings"], "logs": logs}

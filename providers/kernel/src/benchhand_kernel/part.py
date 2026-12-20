# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel worker does with one part of a ``parts`` request (spec 016, FR-002, FR-003, FR-013, FR-019, FR-022,
FR-029; research R5): ``build_part`` is the work function the pool names, ``benchhand_kernel.part:build_part``. It
runs inside a worker, in the part's scratch folder, and for one request:

1. imports the kernel through its adapter and silences OCCT's printers (``benchhand_kernel.quiet``), before any model
   code runs;
2. loads the part's ``model.py`` and calls its ``build``;
3. writes the shape as STEP AP242 to the request's ``step`` path (``benchhand_kernel.step``), and reads that file
   back: the product name must read back as the request names it, and the shape's validity and measurements are
   the record's. A shape that reads back invalid, or with another number of solids than the request expects,
   fails the part with ``kernel.step_invalid``: the record never holds a read-back that is ``valid: false`` or
   ``solids_match: false``;
4. writes the part's ``PartBuildRecord`` to the request's ``record`` path: its STEP output with the file's sha256 and
   its data-section sha256, its metrics and read-back, the SDK report hook's values and the kernel warnings. The
   record holds nothing that changes from run to run, so the same inputs give the same bytes whatever the worker
   count.

It returns a JSON value, ``{"ok", "record" and "source_sha256" or "error", "warnings", "logs"}``, where
``source_sha256`` is the sha256 of the ``model.py`` bytes the model was compiled from (``model.loaded_sha256``). A
failure is a value, not an exception, so the pool's own error, which names the innermost frame of any file, stays
for a worker's own faults: the error here carries the model file, relative to the project root, and the innermost
line in that file. A failed part leaves no output behind.

Not here: the GLB, its read-back and the agreement (spec 016 task T014), so a record has no ``glb`` yet and its
``readback.agreement`` is ``unknown``; the host refuses such a record until the GLB lands. The manufacturing state
is T015's."""

from __future__ import annotations

import hashlib
import json
import traceback
from pathlib import Path
from typing import Any

from benchhand_sdk import report, warnings

from benchhand_kernel import adapters, model, quiet, step

CODE_MODEL_FAILED = "kernel.model_failed"
"""The code of a part whose model, kernel or STEP write raised."""
CODE_STEP_INVALID = "kernel.step_invalid"
"""The code of a part whose STEP file reads back as an invalid shape, or with another number of solids than the
request expects."""
MAX_WARNINGS = 64
MAX_TEXT = 4000


class StepInvalid(Exception):
    """The STEP file a part wrote reads back as a shape the record can't credit."""

    code = CODE_STEP_INVALID


def _relative(model: Path, project_root: str) -> str:
    """The model file relative to the project root, or its name when it isn't under it."""
    try:
        return model.resolve().relative_to(Path(project_root).resolve()).as_posix()
    except ValueError:
        return model.name


def _line(error: BaseException, model: Path) -> int | None:
    """The innermost line of ``error`` that is in ``model``, or None. A syntax error names its own line."""
    where = str(model.resolve())
    if isinstance(error, SyntaxError) and error.filename == where and error.lineno:
        return error.lineno
    inside = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == where]
    return inside[-1] if inside else None


def failure(error: BaseException, model: Path, project_root: str) -> dict[str, Any]:
    """The error a part's result carries (FR-003): its code, the error's type and message, the model file and, when
    the error came through that file, the line."""
    text = f"{type(error).__name__}: {error}"[:MAX_TEXT]
    found: dict[str, Any] = {
        "code": CODE_STEP_INVALID if isinstance(error, StepInvalid) else CODE_MODEL_FAILED,
        "message": text,
        "file": _relative(model, project_root),
    }
    line = _line(error, model)
    if line is not None:
        found["line"] = line
    return found


def _kept_warnings() -> list[str]:
    return [each[:MAX_TEXT] for each in warnings.recorded() if each][:MAX_WARNINGS]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _record(request: dict[str, Any], read: step.ReadBack, step_path: Path) -> dict[str, Any]:
    pn = request["pn"]
    low, high = read.bounds_mm
    record: dict[str, Any] = {
        "pn": pn,
        "kernel": {"name": request["kernel"], "version": request["kernel_version"]},
        "outputs": [
            {
                "path": f"parts/{pn}.step",
                "sha256": _sha256(step_path),
                "step_data_sha256": step.data_section_sha256(step_path.read_bytes()),
            }
        ],
        "metrics": {
            "volume_mm3": read.volume_mm3,
            "solids": read.solids,
            "faces": read.faces,
            "bounds_mm": {"min": list(low), "max": list(high)},
        },
        "readback": {
            "valid": read.valid,
            "solids_match": read.solids == request["expected_solids"],
            "agreement": "unknown",
        },
        "warnings": _kept_warnings(),
    }
    reported = report.collected()
    if reported:
        record["report"] = reported
    return record


def _check_readback(read: step.ReadBack, expected: int) -> None:
    """``StepInvalid`` when the read-back shape isn't valid or hasn't ``expected`` solids."""
    if not read.valid:
        raise StepInvalid("the STEP file reads back as an invalid shape (BRepCheck)")
    if read.solids != expected:
        solids = f"{read.solids} solid" + ("" if read.solids == 1 else "s")
        raise StepInvalid(f"the STEP file reads back with {solids}, not the {expected} the request expects")


def _build(request: dict[str, Any], logs: list[dict[str, str]]) -> tuple[dict[str, Any], str]:
    """Build the part and write its files. ``logs`` takes the OCCT messages of the model's own run, and then those
    of a warning or an error level from the STEP write and read: the writer's own banners are no news. Gives the
    record and the sha256 of the model source that was executed."""
    path = Path(request["model"])
    adapter = adapters.adapter_for(request["kernel"])  # imports the kernel, which may change OCCT's printers
    quiet.install()
    try:
        shape = adapter.load_shape(path)
    finally:
        logs += quiet.drain()
    source = model.loaded_sha256(path)
    if source is None:
        raise model.ModelError(f"{path}: its source wasn't loaded, so what was built can't be named")
    step_path, name = Path(request["step"]), request["name"]
    try:
        step.write_step(shape, name, step_path)
        read = step.read_step(step_path)
    finally:
        logs += quiet.drain(("warning", "error"))
        quiet.drain()
    if read.name != name:
        raise step.StepError(f"the product name reads back as {read.name!r}, not {name!r}")
    _check_readback(read, request["expected_solids"])
    record = _record(request, read, step_path)
    Path(request["record"]).write_bytes(
        (json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    )
    return record, source


def _remove(request: dict[str, Any]) -> None:
    for each in (request["step"], request["record"]):
        Path(each).unlink(missing_ok=True)


def build_part(request: dict[str, Any]) -> dict[str, Any]:
    """Build one part. ``request`` holds ``pn``, ``name`` (the STEP product name), ``model`` (its ``model.py``),
    ``kernel`` and ``kernel_version``, ``step`` and ``record`` (the output paths), ``expected_solids`` and
    ``project_root``."""
    warnings.clear()
    report.reset()
    model.forget_loaded()
    logs: list[dict[str, str]] = []
    try:
        record, source = _build(request, logs)
    except Exception as error:  # noqa: BLE001 - a failing part fails alone, whatever its model raised
        _remove(request)
        return {
            "ok": False,
            "error": failure(error, Path(request["model"]), request["project_root"]),
            "warnings": _kept_warnings(),
            "logs": logs,
        }
    return {
        "ok": True,
        "record": record,
        "source_sha256": source,
        "warnings": record["warnings"],
        "logs": logs,
    }

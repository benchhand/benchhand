# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The in-FreeCAD side of a job: read the job spec, run the hook's body, write the result atomically (spec 015,
FR-027 to FR-029, FR-048; research R8; data-model.md, FreeCAD job).

A hook's job script runs under ``freecadcmd`` and hands its body to :func:`main`::

    import sys
    from benchhand_cad_app_freecad.job_main import main

    def draw(spec):
        ...  # FreeCAD's work; returns a HookResultBase, or a Finding when it can't give a result

    sys.exit(main(draw))

The runner names the spec's file in :data:`JOB_SPEC_VARIABLE`, because ``freecadcmd`` opens every argument after the
script as a document. :func:`main` reads and validates the spec, calls the body, and writes a ``JobResult`` with the
spec's ``run_id`` to the spec's ``result_path``: to a temporary file in the same folder first, synced, then renamed
onto the path, so no partial result ever appears there (FR-028). A body that raises writes no result: its traceback
goes to the job's standard error, which the runner reads, and the runner fails the hook with
``freecad.job_result_invalid``. This module imports nothing of FreeCAD, and nothing of the provider's runtime but its
contract helpers.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.models.common.finding_schema import Finding
from benchhand_contracts.models.provider.freecad_job_schema import JobResult, JobSpec
from benchhand_contracts.models.provider.protocol_schema import HookResultBase
from benchhand_contracts.schema_ids import contract_id

JOB_SPEC_VARIABLE = "BENCHHAND_FREECAD_JOB_SPEC"
"""The variable that names the job spec's file."""
JOB_SCHEMA = contract_id("provider/freecad-job.schema.json")
SPEC_ID = f"{JOB_SCHEMA}#/$defs/JobSpec"
RESULT_ID = f"{JOB_SCHEMA}#/$defs/JobResult"
SPEC_MAX_BYTES = 16 * 1024 * 1024
"""A spec carries one request's params, which fit a protocol message (16 MiB)."""
EXIT_NO_SPEC = 2

Body = Callable[[JobSpec], HookResultBase | Finding]
"""A hook's FreeCAD work: the spec in, the hook's result out, or the one finding that says why there is none."""


class SpecInvalid(ValueError):
    """The job spec can't be read, or breaks ``provider/freecad-job``."""


def main(body: Body, environ: Mapping[str, str] | None = None) -> int:
    """Run ``body`` on the job's spec and write its result; the job's exit status."""
    try:
        spec = read_spec(os.environ if environ is None else environ)
    except SpecInvalid as error:
        print(f"job_main: {error}", file=sys.stderr)
        return EXIT_NO_SPEC
    write_result(Path(spec.result_path), result_of(spec, body(spec)))
    return 0


def read_spec(environ: Mapping[str, str]) -> JobSpec:
    """The job spec the runner wrote, from the file :data:`JOB_SPEC_VARIABLE` names."""
    name = environ.get(JOB_SPEC_VARIABLE)
    if not name:
        raise SpecInvalid(f"{JOB_SPEC_VARIABLE} is not set, so there is no job to run")
    try:
        with open(name, "rb") as handle:
            data = handle.read(SPEC_MAX_BYTES + 1)
        document = json.loads(data)
    except (OSError, ValueError) as error:
        raise SpecInvalid(f"the job spec {name} can't be read: {error}") from None
    if len(data) > SPEC_MAX_BYTES:
        raise SpecInvalid(f"the job spec {name} is over {SPEC_MAX_BYTES} bytes")
    found = violations(SPEC_ID, document)
    if found:
        raise SpecInvalid(f"the job spec {name} breaks provider/freecad-job: {found[0]}")
    return JobSpec.model_validate(document)


def result_of(spec: JobSpec, outcome: HookResultBase | Finding) -> JobResult:
    """The ``JobResult`` of the body's ``outcome``: ``ok`` with a result, or ``failed`` with the finding."""
    document: dict[str, Any] = {"run_id": spec.run_id}
    if isinstance(outcome, Finding):
        document |= {"status": "failed", "finding": _wire(outcome)}
    else:
        document |= {"status": "ok", "result": _wire(outcome)}
    return JobResult.model_validate(document)


def write_result(path: Path, result: JobResult) -> None:
    """Write ``result`` to ``path`` atomically: a temporary file in its folder, synced, then renamed onto it.

    A write that stops part way, by an error or the job's end, leaves nothing at ``path``; an error also removes the
    temporary file (FR-028)."""
    data = json.dumps(_wire(result), separators=(",", ":")).encode()
    handle, temporary = tempfile.mkstemp(prefix=".result.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _wire(model: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``cad-app/document-export`` hook: a build's FreeCAD document (design-v8.7 §22, O26, C-63).

The hook runs in the provider's process and leaves FreeCAD's work to two ``freecadcmd`` jobs on the job runner, each
in the selected ``freecad`` environment: ``document_export_job.py`` writes ``outDir/cad/<project>.FCStd``, and
``document_readback_job.py`` reads the saved file back into ``CadAppDocumentExportOutput``. A cancel or the host's
deadline ends the running job's group (``runner.run_job``).

What it answers:

- an ``input`` that breaks ``CadAppDocumentExportInput`` is ``invalid-params``;
- with no selected environment, or a host that didn't offer ``artifacts``, it is ``unknown`` and no job starts;
- a scene that can't be built as a document (``document_scene.py``: a reference to a part or subassembly that the
  scene doesn't list, a repeated id, a subassembly that contains itself, a rotation about no axis) is ``unknown``
  naming it, and no job starts;
- a part whose STEP isn't a regular file is outside its coverage: ``unknown``, and no job starts;
- a destination that is already occupied, by a file of an earlier run or anything else, or a ``cad`` folder that
  isn't a plain directory, is ``unknown`` naming it, and no job starts: the hook never writes over or deletes
  what it didn't create;
- a job that gives no valid result, or a STEP FreeCAD can't read, is ``unknown`` with the job's reason and no
  ``output``;
- a published document whose bytes aren't the ones the readback job read, its ``output``'s ``sha256``, as when the
  staged file was replaced after the readback, is ``unknown``, and no artifact is listed;
- otherwise ``pass``, with the document as an artifact of role ``document``, the read-back tree in ``output``, its
  ``sha256`` the artifact's, and ``nondeterministic``, because FreeCAD stamps each save with a fresh Uid and time.

Both jobs work on a staged file in a folder of this call's own, ``cad/.<project>.<random>/<project>.FCStd``, made
exclusively (a folder, so that FreeCAD finds no file to back up and keeps the name's ``.FCStd``). The hook publishes
it as ``cad/<project>.FCStd`` by ``os.link``, which never replaces, and then removes the staged folder. A
destination that someone else took after the check above, as a save from another program, makes the answer
``unknown`` and is left as it is. Whatever the outcome, the hook removes only its staged folder, and the ``cad``
folder only when this call made it and it is empty, so ``outDir`` holds only what the result lists.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    Coverage,
    HookParamsBase,
    HookResultBase,
    Status,
)
from benchhand_provider import Context, ProtocolError, contract

from benchhand_cad_app_freecad.hooks.document import (
    HOOK,
    STAGED_KEY,
    document_path,
    unknown,
)
from benchhand_cad_app_freecad.hooks.document_scene import scene_problem
from benchhand_cad_app_freecad.runner import hook_result, run_job

ID = "document-export"
INPUT_DEFINITION = "CadAppDocumentExportInput"
OUTPUT_DEFINITION = "CadAppDocumentExportOutput"
MEDIA_TYPE = "application/zip"
"""An FCStd file is a zip archive; no media type is registered for it."""
ROLE = "document"
JOBS = Path(__file__).resolve().parent
EXPORT_JOB = JOBS / "document_export_job.py"
READBACK_JOB = JOBS / "document_readback_job.py"
NO_ENVIRONMENT = "no built freecad environment was handed to the provider, so no FreeCAD job can run and no document was written"
OCCUPIED = "the document's destination {path} is already taken, so nothing was written; remove it or use a fresh outDir"
NOT_A_FOLDER = "{path} is not a plain folder, so no document was written under it"
NOT_PUBLISHED = "the document couldn't be published at {path}, so nothing was written there: {why}"
NO_ARTIFACTS = "the host didn't offer the artifacts feature, so the document can't be handed over"
NOT_READ_BACK = "the document published at {path} isn't the file the readback read, so it isn't listed"

Hook = Callable[[HookParamsBase, Context], HookResultBase]


def document_export(environment: Path | None) -> Hook:
    """The hook body, whose jobs run in the selected ``freecad`` environment ``environment``, or None without one."""

    def run(params: HookParamsBase, ctx: Context) -> HookResultBase:
        scene = checked_input(params)
        if environment is None:
            return unknown(NO_ENVIRONMENT)
        if not ctx.artifacts:
            return unknown(NO_ARTIFACTS)
        if (problem := scene_problem(scene) or unreadable_step(scene)) is not None:
            return unknown(problem)
        target = document_path(params.out_dir, scene["project"])
        if (problem := occupied(target)) is not None:
            return unknown(problem)
        made_folder = not target.parent.exists()
        stage: Path | None = None
        try:
            stage = new_stage(target, scene["project"])
            answer = exported(params, ctx, environment, target, stage / target.name)
        finally:
            discard(stage, target.parent, made_folder=made_folder)
        return answer

    return run


def new_stage(target: Path, project: str) -> Path:
    """A new, empty folder of this call's own beside ``target``, made exclusively, with ``target``'s folder."""
    target.parent.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f".{project}.", dir=target.parent))


def exported(
    params: HookParamsBase, ctx: Context, environment: Path, target: Path, staged: Path
) -> HookResultBase:
    """Run the export job and the readback job on ``staged``, then publish it at ``target``; the hook's answer."""
    staged_params = params.model_copy(update={"input": {**params.input, STAGED_KEY: str(staged)}})
    written = hook_result(run_job(HOOK, EXPORT_JOB, staged_params, ctx, environment))
    if written.coverage.status is not Status.pass_:
        return unknown(reason_of(written))
    read = hook_result(run_job(HOOK, READBACK_JOB, staged_params, ctx, environment))
    if read.coverage.status is not Status.pass_:
        return unknown(reason_of(read))
    output = checked_output(read.output)
    if (problem := publish(staged, target)) is not None:
        return unknown(problem)
    try:
        artifact = ctx.artifact(target, MEDIA_TYPE, ROLE)
    except BaseException:
        withdraw(staged, target)
        raise
    if artifact.sha256 != output.get("sha256"):
        withdraw(staged, target)
        return unknown(NOT_READ_BACK.format(path=target))
    return HookResultBase(
        coverage=Coverage(status=Status.pass_), artifacts=[artifact], nondeterministic=True, output=output
    )


def publish(staged: Path, target: Path) -> str | None:
    """Link ``staged`` at ``target`` without replacing anything, or say why not: a file that came there since the
    check, a link included, is left as it is."""
    try:
        os.link(staged, target)
    except FileExistsError:
        return OCCUPIED.format(path=target)
    except OSError as error:
        return NOT_PUBLISHED.format(path=target, why=error.strerror or error)
    return None


def withdraw(staged: Path, target: Path) -> None:
    """Unlink ``target``, the name this call's link just published, when it is still that link: the staged file's
    own inode, which the staged name still holds. A file another writer put at ``target`` since stays."""
    with contextlib.suppress(OSError):
        if os.path.samefile(staged, target) and not target.is_symlink():
            target.unlink()


def reason_of(result: HookResultBase) -> str:
    """Why a job's result isn't a pass, for an answer with no output: an unknown output would break
    ``CadAppDocumentExportOutput``."""
    return result.coverage.reason or f"the FreeCAD job's coverage is {result.coverage.status.value}"


def checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it, or ``invalid-params`` when it breaks the definition."""
    received, found = contract.receive(INPUT_DEFINITION, params.input)
    if found:
        first = found[0]
        raise ProtocolError(
            "invalid-params",
            f"the input breaks {INPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
            detail={"pointer": f"/input{first.pointer}", "schemaPath": first.schema_path},
        )
    return received


def unreadable_step(scene: dict[str, Any]) -> str | None:
    """Why a part's STEP can't be read, for the first part whose STEP isn't a regular file, or None."""
    for part in scene["parts"]:
        try:
            regular = stat.S_ISREG(os.stat(part["step"]).st_mode)
        except OSError:
            regular = False
        if not regular:
            return f"the STEP of {part['pn']} isn't a readable file, so no document was written"
    return None


def occupied(target: Path) -> str | None:
    """Why ``target`` isn't free to write, or None: its ``cad`` folder is there and isn't a plain directory, or
    anything, even a dangling link, is at ``target``. The check comes before any job, so what the hook later
    removes is only what it wrote."""
    folder = target.parent
    try:
        mode = folder.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError as error:
        return NOT_A_FOLDER.format(path=folder) + f" ({error.strerror})"
    if not stat.S_ISDIR(mode):
        return NOT_A_FOLDER.format(path=folder)
    if os.path.lexists(target):
        return OCCUPIED.format(path=target)
    return None


def checked_output(output: Any) -> dict[str, Any]:
    """The readback's ``output``, or ``internal-error`` when it breaks the definition: never a result the host
    refuses."""
    found = contract.check(OUTPUT_DEFINITION, output)
    if found:
        first = found[0]
        raise ProtocolError(
            "internal-error",
            f"the read-back document breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
        )
    return output


def discard(stage: Path | None, folder: Path, *, made_folder: bool) -> None:
    """Remove this call's staged folder, and the ``cad`` folder when this call made it and it is empty. Nothing
    else: the destination may hold a file that isn't this call's."""
    if stage is not None:
        shutil.rmtree(stage, ignore_errors=True)
    if made_folder:
        with contextlib.suppress(OSError):  # a folder that holds anything else stays
            folder.rmdir()

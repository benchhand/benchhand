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
- the bytes are bound to the export job's save: the export job reports the sha256 of the bytes it saved, the
  readback job refuses a staged file of other bytes, as one changed between the two jobs, and the hook publishes
  only a copy of those bytes. Other bytes at any step are ``unknown``, and no artifact is listed;
- otherwise ``pass``, with the document as an artifact of role ``document``, the read-back tree in ``output``, its
  ``sha256`` the export job's and the artifact's, and ``nondeterministic``, because FreeCAD stamps each save with a
  fresh Uid and time.

Both jobs work on a staged file in a folder of this call's own, ``cad/.<project>.<random>/<project>.FCStd``, made
exclusively (a folder, so that FreeCAD finds no file to back up and keeps the name's ``.FCStd``). To publish, the hook
copies the staged file once into a snapshot that it creates exclusively in that folder, hashing the bytes as it
copies, and only when they are the export job's bytes links the snapshot at ``cad/<project>.FCStd`` by ``os.link``,
which never replaces. So the published file is the bytes the hook checked, whatever happens to the staged file. The
hook never unlinks the destination, even on a refusal after the publish, as when the host's description of the file
there names other bytes: a file at that name may be another program's save by then, and it is left as it is, as is
a destination someone else took after the check above. Whatever the outcome, the hook removes only its staged
folder, and the ``cad`` folder only when this call made it and it is empty.
"""

from __future__ import annotations

import contextlib
import hashlib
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
    CHUNK_BYTES,
    DOCUMENT_MAX_BYTES,
    HOOK,
    READ_FLAGS,
    SAVED_KEY,
    STAGED_KEY,
    document_path,
    is_sha256,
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
NOT_READ_BACK = "the read-back tree isn't of the bytes the export job saved, so no document was published"
NOT_SAVED = "the staged document isn't the file the export job saved, so nothing was published at {path}"
NO_DIGEST = "the export job named no sha256 of the document it saved, so nothing was read back or published"
NOT_LISTED = (
    "the file at {path} isn't the document the export job saved, so it isn't listed; it was left as it is, since "
    "another program may have saved it there"
)
SNAPSHOT = ".published"
"""The name of the hook's snapshot of the staged file in the staged folder, the file it links at the destination: it
has no ``.FCStd``, so it is never the staged file's name."""
_WRITE_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC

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
    digest = written.output.get("sha256") if isinstance(written.output, dict) else None
    if not is_sha256(digest):
        return unknown(NO_DIGEST)
    read_params = staged_params.model_copy(update={"input": {**staged_params.input, SAVED_KEY: digest}})
    read = hook_result(run_job(HOOK, READBACK_JOB, read_params, ctx, environment))
    if read.coverage.status is not Status.pass_:
        return unknown(reason_of(read))
    output = checked_output(read.output)
    if output.get("sha256") != digest:
        return unknown(NOT_READ_BACK)
    if (problem := publish(staged, target, digest)) is not None:
        return unknown(problem)
    try:
        artifact = ctx.artifact(target, MEDIA_TYPE, ROLE)
    except (OSError, ValueError):  # no longer a regular file within the bound: someone else's by now
        return unknown(NOT_LISTED.format(path=target))
    if artifact.sha256 != digest:
        return unknown(NOT_LISTED.format(path=target))
    return HookResultBase(
        coverage=Coverage(status=Status.pass_), artifacts=[artifact], nondeterministic=True, output=output
    )


def publish(staged: Path, target: Path, digest: str) -> str | None:
    """Publish the bytes of ``staged`` at ``target`` when their sha256 is ``digest``, without replacing anything, or
    say why not. The bytes go once into a snapshot of this call's own beside ``staged``, made exclusively and hashed
    as it is written, and only a snapshot of ``digest``'s bytes is linked at ``target``: a staged file changed since
    the export job saved it publishes nothing. A file that came to ``target`` since the check, a link included, is
    left as it is."""
    snapshot = staged.with_name(SNAPSHOT)
    try:
        copied = snapshot_sha256(staged, snapshot)
    except OSError as error:
        return NOT_PUBLISHED.format(path=target, why=error.strerror or error)
    if copied != digest:
        return NOT_SAVED.format(path=target)
    try:
        os.link(snapshot, target)
    except FileExistsError:
        return OCCUPIED.format(path=target)
    except OSError as error:
        return NOT_PUBLISHED.format(path=target, why=error.strerror or error)
    return None


def snapshot_sha256(staged: Path, snapshot: Path) -> str | None:
    """Copy the regular file ``staged``, opened with no link followed, into the new file ``snapshot``, and return the
    sha256 of the bytes copied, or None for a file that isn't regular or holds more than ``DOCUMENT_MAX_BYTES``."""
    digest = hashlib.sha256()
    with os.fdopen(os.open(staged, READ_FLAGS), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            return None
        with os.fdopen(os.open(snapshot, _WRITE_NEW, 0o666), "wb") as copy:
            left = DOCUMENT_MAX_BYTES + 1
            while left > 0 and (chunk := source.read(min(CHUNK_BYTES, left))):
                digest.update(chunk)
                copy.write(chunk)
                left -= len(chunk)
    return digest.hexdigest() if left > 0 else None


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

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged build writer of ``model.build`` (spec 016 FR-014, FR-019, FR-055, FR-069, FR-071; research R3;
security review S4).

Before a kernel request is dispatched, the host makes every output destination under a fresh request root,
``outDir`` (``new_request_root``, ``part_outputs``, ``model_outputs``, ``prepare_destinations``). A destination
outside the root, or one that two outputs share, is refused with ``kernel.destination_refused`` before any
provider writes. Two destinations whose names differ only in case, such as those of the subassembly ``lmp-0001``
and the part ``LMP-0001``, are one file on a case-insensitive volume, so they are refused with
``kernel.output_alias``; names are compared by their case fold, before dispatch and again at staging. A part's files are ``outDir/parts/<pn>/part.step``, ``part.glb``, ``manufacture.step`` and
``build.json``, listed under the roles ``step``, ``glb``, ``manufacture-step`` and ``part-build``; a model's are
``outDir/models/<model>/product.step``, ``scene.step``, ``product.glb`` and ``scene.glb``, under the roles
``product-step``, ``scene-step``, ``product-glb`` and ``scene-glb``.

At the reply, the host's verification (``providers.calls.outcome_of``) refuses advertised sizes past 1 GiB for a
file or 4 GiB for the request with ``kernel.reply_too_large`` before it copies a byte
(``providers.kernel_reply``), then takes spec 010's verified copies (FR-015). ``match_outputs`` matches each expected output, by
part or model and by role, to exactly one verified artifact; a missing, swapped, duplicated or unexpected one is
refused with ``kernel.artifact_unmatched``. Only that verified copy is staged, never the provider's path.

``stage_build`` writes nothing until the last child has finished and every record has been read. It then writes the
copies and one ``PartBuildRecord`` per part through spec 003's ``BuildWriter``, and ``build.json`` last, listing
each part's outputs. A copy past 1 GiB is refused again; the 4 GiB cap is per request, so the requests of a build
may pass it together. The staged layout is ``parts/<pn>.step``, ``.glb``, ``.manufacture.step`` and
``.build.json``, and ``models/<model>/<file>``. A failure, a full disk included, removes the staging folder this
build made, so a failed build leaves nothing and no ``build.json``; a folder that already holds ``build.json`` is
left alone, because that is the publication point (FR-071). No provider writes into the record, staging or
``.benchhand/sealed/`` (FR-055): this module is the only writer of a staged build.

The host fills in each record's ``part_key``, and its ``inputs_digest``, the digest of the build's full input map
(``kernel.keys.inputs_digest`` of ``BuildContents.inputs``), which a stored record must equal to stand in. It
checks that the record names the staged outputs it was given, each
with its sha256, and refuses one that doesn't, or whose report passes its byte bound. The record is written as
canonical JSON (RFC 8785), so the same inputs give the same record bytes whatever the worker count and whether the
part was built or reused (FR-019). ``build.json`` keeps its job id and completion time, which differ between jobs,
so its digest is not compared; its ``inputs`` and ``outputs`` maps are.

Not here: the check for an accepted cancel under the project lock just before ``build.json`` is written
(FR-071), which belongs to the coordinator that calls ``stage_build``. It passes the writer it started when the
parent job did, so the record is snapshot as the build began, and a publication that takes the project lock,
checks the cancel under it and hands the held lock to spec 003's ``complete``, which writes ``build.json`` under
it. ``discard`` removes a build's unpublished folder."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from pydantic import ValidationError

from benchhand_core.kernel import keys
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.providers.artifacts import VerifiedArtifact, relative_parts
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.kernel_reply import KERNEL_REPLY_TOO_LARGE, MAX_FILE_BYTES
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import BuildWriter

KERNEL_DESTINATION_REFUSED = "kernel.destination_refused"
KERNEL_ARTIFACT_UNMATCHED = "kernel.artifact_unmatched"
KERNEL_OUTPUT_ALIAS = "kernel.output_alias"
KERNEL_RECORD_REFUSED = "kernel.record_refused"

REPORT_MAX_BYTES: Final = 102_400
"""The most bytes of a record's ``report``, as canonical JSON (``PartBuildRecord``, ``x-max-bytes``)."""

STEP, GLB, MANUFACTURE_STEP, PART_BUILD = "step", "glb", "manufacture-step", "part-build"
PRODUCT_STEP, SCENE_STEP, PRODUCT_GLB, SCENE_GLB = "product-step", "scene-step", "product-glb", "scene-glb"

_PART_FILES: Final = {
    STEP: "part.step",
    GLB: "part.glb",
    MANUFACTURE_STEP: "manufacture.step",
    PART_BUILD: "build.json",
}
_PART_STAGED: Final = {
    STEP: ".step",
    GLB: ".glb",
    MANUFACTURE_STEP: ".manufacture.step",
    PART_BUILD: ".build.json",
}
_MODEL_FILES: Final = {
    PRODUCT_STEP: "product.step",
    SCENE_STEP: "scene.step",
    PRODUCT_GLB: "product.glb",
    SCENE_GLB: "scene.glb",
}


class KernelStagingError(Exception):
    """A kernel request or build the host refuses before it writes anything staged: a destination outside the
    request root or shared, an advertised size past a cap, an artifact that doesn't match what was expected, or a
    record that doesn't hold up. ``code`` is the finding code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ExpectedOutput:
    """One file a request asks a provider to write: its part number or model, its role and its absolute path
    under the request root."""

    owner: str
    role: str
    path: str


@dataclass(frozen=True)
class BuiltPart:
    """A part ready to stage: its verified artifacts by role (``step``, ``glb``, ``part-build`` and, when the
    part has a manufacturing state, ``manufacture-step``), the sha256 of the model source it was built from, its
    revision, and its part key, which is None when the environment key doesn't cover the provider's code."""

    pn: str
    source_sha256: str
    artifacts: Mapping[str, VerifiedArtifact]
    part_key: str | None = None
    rev: str | None = None


@dataclass(frozen=True)
class BuiltModel:
    """An exported model ready to stage: its verified product and scene files by role."""

    model: str
    artifacts: Mapping[str, VerifiedArtifact]


@dataclass(frozen=True)
class BuildContents:
    """Everything a build stages: its parts, its models, and the sha256 of each record file it read, by its path
    relative to the record root."""

    parts: Sequence[BuiltPart]
    models: Sequence[BuiltModel]
    inputs: Mapping[str, str]


@dataclass(frozen=True)
class _Staged:
    """What one part or model adds to the build: each file by its path below ``build/``, and the part's row."""

    files: dict[str, bytes] = field(default_factory=dict)
    row: VersionPart | None = None


# --------------------------------------------------------------------------- before dispatch


def new_request_root(parent: Path) -> str:
    """A new, empty request root below ``parent``, which exists. Only the host's user can enter it."""
    return tempfile.mkdtemp(prefix="kernel-", dir=parent)


def part_outputs(out_dir: str, pn: str, *, manufacture: bool = False) -> tuple[ExpectedOutput, ...]:
    """The files a ``parts`` request asks for one part, each under ``<out_dir>/parts/<pn>/``."""
    roles = [STEP, GLB, PART_BUILD] + ([MANUFACTURE_STEP] if manufacture else [])
    return tuple(ExpectedOutput(pn, role, f"{out_dir}/parts/{pn}/{_PART_FILES[role]}") for role in roles)


def model_outputs(out_dir: str, model: str) -> tuple[ExpectedOutput, ...]:
    """The four files an ``assemble`` request asks for one model, each under ``<out_dir>/models/<model>/``."""
    return tuple(
        ExpectedOutput(model, role, f"{out_dir}/models/{model}/{name}") for role, name in _MODEL_FILES.items()
    )


def _beneath(out_dir: str, path: str) -> list[str]:
    try:
        return relative_parts(out_dir, path)
    except ProviderFailure:
        raise KernelStagingError(
            KERNEL_DESTINATION_REFUSED,
            f"the destination {path!r} is not a plain path beneath the request root",
        ) from None


def _claim(seen: dict[str, str], name: str, code: str, shared: str) -> None:
    """Add ``name`` to ``seen``, which maps each name's case fold to the name. A name already there is refused with
    ``code`` and the message ``shared``, and one that differs from a name there only in case with
    ``kernel.output_alias``: a case-insensitive volume holds the two as one."""
    folded = name.casefold()
    other = seen.get(folded)
    if other is None:
        seen[folded] = name
        return
    if other == name:
        raise KernelStagingError(code, shared)
    raise KernelStagingError(
        KERNEL_OUTPUT_ALIAS,
        f"{other} and {name} differ only in case, so a case-insensitive volume would keep one of them",
    )


def prepare_destinations(out_dir: str, expected: Iterable[ExpectedOutput]) -> None:
    """Refuse a destination outside ``out_dir`` or shared by two outputs, or two whose names differ only in case,
    and a root that isn't an empty folder,
    then make each destination's folder. Nothing is made when any destination is refused."""
    root = Path(out_dir)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir() or any(root.iterdir()):
        raise KernelStagingError(KERNEL_DESTINATION_REFUSED, "the request root is not a fresh, empty folder")
    seen: dict[str, str] = {}
    for output in expected:
        name = "/".join(_beneath(out_dir, output.path))
        _claim(seen, name, KERNEL_DESTINATION_REFUSED, f"two outputs share the destination {name}")
    for name in sorted(seen.values()):
        os.makedirs((root / name).parent, exist_ok=True)


# --------------------------------------------------------------------------- at the reply


def match_outputs(
    out_dir: str, expected: Iterable[ExpectedOutput], verified: Iterable[VerifiedArtifact]
) -> dict[str, dict[str, VerifiedArtifact]]:
    """Each expected output's one verified artifact, by owner and role. An output with no artifact at its
    destination, an artifact there under another role, a name listed twice, or an artifact no output expects is
    refused."""
    by_name: dict[str, VerifiedArtifact] = {}
    for artifact in verified:
        if artifact.name in by_name:
            raise KernelStagingError(KERNEL_ARTIFACT_UNMATCHED, f"the reply lists {artifact.name} twice")
        by_name[artifact.name] = artifact
    matched: dict[str, dict[str, VerifiedArtifact]] = {}
    for output in expected:
        name = "/".join(_beneath(out_dir, output.path))
        artifact = by_name.pop(name, None)
        if artifact is None:
            raise KernelStagingError(KERNEL_ARTIFACT_UNMATCHED, f"the reply has no artifact at {name}")
        if artifact.role != output.role:
            raise KernelStagingError(
                KERNEL_ARTIFACT_UNMATCHED,
                f"{name} is listed under the role {artifact.role}, not {output.role}",
            )
        matched.setdefault(output.owner, {})[output.role] = artifact
    if by_name:
        raise KernelStagingError(
            KERNEL_ARTIFACT_UNMATCHED, f"the reply lists {sorted(by_name)[0]}, which no output expects"
        )
    return matched


# --------------------------------------------------------------------------- the staged build


def _part_paths(pn: str, roles: Iterable[str]) -> dict[str, str]:
    return {role: f"parts/{pn}{_PART_STAGED[role]}" for role in roles}


def part_output_paths(pn: str, *, manufacture: bool = False) -> tuple[str, ...]:
    """The paths, relative to ``build/``, of the files a staged build holds for part ``pn`` (``_stage_part``): its
    STEP, GLB and record, and its manufacturing STEP when ``manufacture``, a part built in a manufacturing state."""
    roles = [STEP, GLB, PART_BUILD] + ([MANUFACTURE_STEP] if manufacture else [])
    return tuple(_part_paths(pn, roles).values())


def _record(part: BuiltPart, paths: Mapping[str, str], inputs: str) -> bytes:
    """The part's record as canonical JSON, with the host's part key and ``inputs``, the digest of the build's
    input map, once it is checked to name the staged outputs."""
    raw = part.artifacts[PART_BUILD].data
    try:
        record = PartBuildRecord.model_validate_json(raw)
    except ValidationError as error:
        raise KernelStagingError(
            KERNEL_RECORD_REFUSED, f"the record of {part.pn} breaks its contract"
        ) from error
    if record.pn != part.pn:
        raise KernelStagingError(KERNEL_RECORD_REFUSED, f"the record of {part.pn} names the part {record.pn}")
    # FR-025: an invalid shape or other solids fail the build; an unknown agreement stages (FR-024)
    if not (record.readback.valid and record.readback.solids_match):
        raise KernelStagingError(
            KERNEL_RECORD_REFUSED,
            f"the record of {part.pn} reads its STEP back as an invalid shape or with other solids than it declares",
        )
    listed = {output.path: output.sha256 for output in record.outputs}
    staged = {paths[role]: part.artifacts[role].sha256 for role in paths if role != PART_BUILD}
    if listed != staged or len(listed) != len(record.outputs):
        raise KernelStagingError(
            KERNEL_RECORD_REFUSED, f"the record of {part.pn} doesn't list the staged outputs"
        )
    document = record.model_copy(update={"part_key": part.part_key, "inputs_digest": inputs}).model_dump(
        mode="json", exclude_none=True
    )
    report: Any = document.get("report", {})
    if len(canonical_json(report)) > REPORT_MAX_BYTES:
        raise KernelStagingError(
            KERNEL_RECORD_REFUSED, f"the report of {part.pn} is over {REPORT_MAX_BYTES} bytes"
        )
    return canonical_json(document)


def _stage_part(part: BuiltPart, inputs: str) -> _Staged:
    roles = [role for role in _PART_STAGED if role in part.artifacts]
    if {STEP, GLB, PART_BUILD} - set(roles) or set(part.artifacts) - set(_PART_STAGED):
        raise KernelStagingError(
            KERNEL_ARTIFACT_UNMATCHED, f"the artifacts of {part.pn} are not its step, glb and record"
        )
    paths = _part_paths(part.pn, roles)
    files = {paths[role]: part.artifacts[role].data for role in roles if role != PART_BUILD}
    files[paths[PART_BUILD]] = _record(part, paths, inputs)
    return _Staged(files, VersionPart(source_sha256=part.source_sha256, rev=part.rev, outputs=sorted(files)))


def _stage_model(model: BuiltModel) -> _Staged:
    if set(model.artifacts) != set(_MODEL_FILES):
        raise KernelStagingError(
            KERNEL_ARTIFACT_UNMATCHED, f"the artifacts of {model.model} are not its product and scene files"
        )
    return _Staged(
        {f"models/{model.model}/{_MODEL_FILES[role]}": model.artifacts[role].data for role in _MODEL_FILES}
    )


def _refuse_duplicates(names: Iterable[str], what: str) -> None:
    """Refuse a name built twice, and two names that differ only in case, whose files would share a folder or a
    name on a case-insensitive volume."""
    seen: dict[str, str] = {}
    for name in names:
        _claim(seen, name, KERNEL_ARTIFACT_UNMATCHED, f"{what} {name} is built twice")


def _refuse_oversized_copies(parts: Sequence[BuiltPart], models: Sequence[BuiltModel]) -> None:
    """Refuse a copy past 1 GiB (FR-069). The 4 GiB cap is per request, and the host's verification held each reply
    to it; the requests of one build may pass it together."""
    artifacts = [a for part in parts for a in part.artifacts.values()]
    artifacts += [a for model in models for a in model.artifacts.values()]
    for artifact in artifacts:
        if artifact.size > MAX_FILE_BYTES:
            raise KernelStagingError(
                KERNEL_REPLY_TOO_LARGE, f"{artifact.name} has {artifact.size} bytes, over 1 GiB"
            )


def _remove_unpublished(writer: BuildWriter) -> None:
    """Remove the staging folder this build made, unless it holds ``build.json``: that file is the publication."""
    if not os.path.lexists(writer.layout.staged_build_manifest(writer.job_id)):
        shutil.rmtree(writer.folder, ignore_errors=True)


def discard(writer: BuildWriter) -> None:
    """Remove the staging folder ``writer`` made for a build that won't publish, unless it already holds
    ``build.json``. Safe to call again."""
    _remove_unpublished(writer)


Publication = Callable[[], AbstractContextManager[ProjectLock]]
"""The publication point of a build (FR-071): a context that holds the project lock, checks under it that the build
may still publish, raising when it may not, and gives the held lock to ``complete``."""


@dataclass(frozen=True)
class Publishing:
    """How a coordinator stages its build: into the folder ``writer`` made when the build began, with
    ``build.json`` written inside ``publication``."""

    writer: BuildWriter
    publication: Publication


def stage_build(
    layout: ProjectLayout,
    job_id: str,
    contents: BuildContents,
    *,
    completed_at: datetime | None = None,
    publishing: Publishing | None = None,
) -> str:
    """Stage the build of job ``job_id``: each part's verified copies and record, each model's files, then
    ``build.json`` last. Returns the build digest.

    Everything is read and checked before the staging folder is made, unless ``publishing`` names the folder's
    writer that the build started earlier, and a failure after that removes it, so a failed build leaves no
    folder. With ``publishing``, ``build.json`` is written inside its publication, under the lock it holds. Raises
    ``KernelStagingError`` for a refusal, spec 003's ``StagingError`` (``storage.disk_full`` for a full disk) or
    ``OSError`` for a write that failed, and what the publication raises."""
    parts, models = contents.parts, contents.models
    _refuse_duplicates((part.pn for part in parts), "the part")
    _refuse_duplicates((model.model for model in models), "the model")
    _refuse_oversized_copies(parts, models)
    inputs = keys.inputs_digest(contents.inputs)
    staged_parts = {part.pn: _stage_part(part, inputs) for part in sorted(parts, key=lambda part: part.pn)}
    staged_models = [_stage_model(model) for model in sorted(models, key=lambda model: model.model)]
    writer = BuildWriter.start(layout, job_id) if publishing is None else publishing.writer
    try:
        for staged in (*staged_parts.values(), *staged_models):
            for relative, data in staged.files.items():
                writer.write_output(relative, data)
        rows = {pn: staged.row for pn, staged in staged_parts.items() if staged.row is not None}
        if publishing is None:
            return writer.complete(contents.inputs, rows, completed_at=completed_at)
        with publishing.publication() as lock:
            return writer.complete(contents.inputs, rows, completed_at=completed_at, lock=lock)
    except BaseException:
        _remove_unpublished(writer)
        raise

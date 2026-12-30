# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The request outputs and part records of ``model.build`` (spec 016 FR-014, FR-019, FR-055, FR-069, FR-071;
research R3; security review S4).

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

``parsed_part_record`` reads a part's record as strict JSON that the published ``record/part-build`` schema accepts
before the model reads it, so a boolean in a number's place or an explicit null is refused, not coerced or dropped.
No provider writes into the project (FR-055). The old layout's staged build writer, ``stage_build``, went with that
layout (M5.7 slice (f2)): a v8 build is the job directory ``kernel.build_job`` writes."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from benchhand_contracts import violations
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from pydantic import ValidationError

from benchhand_core.middleware.parse import ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.providers.artifacts import VerifiedArtifact, relative_parts
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.kernel_reply import MAX_FILE_BYTES

KERNEL_DESTINATION_REFUSED = "kernel.destination_refused"
KERNEL_ARTIFACT_UNMATCHED = "kernel.artifact_unmatched"
KERNEL_OUTPUT_ALIAS = "kernel.output_alias"
KERNEL_RECORD_REFUSED = "kernel.record_refused"

RECORD_SCHEMA: Final = "https://benchhand.dev/contracts/record/part-build.schema.json"
_RECORD_BOUNDS: Final = ArgumentBounds(max_bytes=MAX_FILE_BYTES, max_depth=64)
"""A record is read as strict JSON within the kernel's bound of one file and 64 levels deep."""

STEP, GLB, MANUFACTURE_STEP, PART_BUILD = "step", "glb", "manufacture-step", "part-build"
PRODUCT_STEP, SCENE_STEP, PRODUCT_GLB, SCENE_GLB = "product-step", "scene-step", "product-glb", "scene-glb"

_PART_FILES: Final = {
    STEP: "part.step",
    GLB: "part.glb",
    MANUFACTURE_STEP: "manufacture.step",
    PART_BUILD: "build.json",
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


# --------------------------------------------------------------------------- a part's record


def parsed_part_record(pn: str, raw: bytes) -> PartBuildRecord:
    """The record of part ``pn``, once its bytes ``raw`` are strict JSON that the published ``record/part-build``
    schema accepts, read with no coercion. The schema refuses what the model would coerce or drop: a boolean where a
    number goes, such as in a solid's box or pose, and an explicit null where a field may only be absent. Raises
    ``KernelStagingError`` with ``kernel.record_refused`` for any other bytes."""
    refused = KernelStagingError(KERNEL_RECORD_REFUSED, f"the record of {pn} breaks its contract")
    try:
        value = parse_arguments(raw, _RECORD_BOUNDS)
    except ArgumentsRefused as error:
        raise refused from error
    if violations(RECORD_SCHEMA, value):
        raise refused
    try:
        return PartBuildRecord.model_validate_json(raw, strict=True)
    except ValidationError as error:
        raise refused from error

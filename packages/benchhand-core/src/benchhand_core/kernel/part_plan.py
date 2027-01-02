# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel requests of a job's parts, one ``parts`` stage per kernel (design-v8.7 §§2, 5 Build; M3.1, bead
bhn-ni4ib.1).

:func:`part_stages` reads the job's staged source, never the working tree, and gives each part that has a
``model``, made, bought or existing, since the scene places them all, its ``KernelPartRequest``, grouped by the
kernel that builds it: the part's ``kernel``, else ``benchhand.toml``'s ``[build] kernel``, else build123d (FR-010).
A part imported as STEP is asked the same way, its STEP file as its model with ``modelFormat`` ``step``, so its
kernel reads, writes back and measures it (design-v8.7 §2; bead bhn-jathi), with its ``[features]`` table, when it
states one, as ``recordFeatures`` (bead bhn-4umo9).
Each request carries:

- **the parameters, exactly** (TOML is authoritative): each ``[parameters]`` value as the file holds it, a long
  form ``{value, min, max}`` by its value, in name order whatever the order of the file's lines. Nothing of the
  model's own ``PARAMS`` is added; the kernel fails a part whose hooks read a name the request lacks with
  ``parameters.missing``;
- **the bound inputs**: each ``[inputs]`` binding by the model parameter, as the staged copy's path and the sha256
  the job hashed. The staged copy must be the file ``[build.inputs]`` names below this job's ``source``, so a ref
  of another job's staging is never sent under this job's recipe. A binding of ``font_path`` is the stage's pinned
  font, so the font's text calls are bound to that copy (``benchhand_kernel.fonts``). One stage pins one font: a part that binds another than the stage's first is
  ``build.font_conflict``;
- **the manufactured state** a ``manufacture = { relationship = "different", … }`` declares, with its tolerance, so
  the kernel builds both states, and refuses a ``build_manufacture`` hook the part doesn't declare
  (``kernel.manufacture_refused``) [C-22];
- its outputs below ``out_dir/parts/<pn>/``, each folder made before dispatch, its features document among them,
  so the kernel runs and validates the model's ``drawing_features`` hook whenever it has one (design-v8.7 §2
  Features). ``out_dir`` may be a function of the part's kernel, so a build plans each stage at the folder it is
  sent with.

A caller that has read the record already passes it as a :class:`PlanRecord`: the stages are then made from those
loaded files, ``benchhand.toml`` and each ``part.toml`` with its raw ``[parameters]``, and nothing of the record is
read again, so the stage a build sends is the record it pinned, whatever is edited in the staged source since.

A part that can't be asked is refused before dispatch, alone, with a named finding: its ``part.toml`` doesn't
validate (its own findings), it names a kernel no provider builds (``build.kernel_unknown``), it binds a name that
isn't in ``[build.inputs]`` or that the job didn't stage below its ``source`` (``build.input_unbound``), or its
model would be outside its folder (``build.path_refused``), or its request passes the protocol's bounds, such as
more than 1,000 parameters (``build.request_invalid``), or its ``sources`` pass the part's budget of files or bytes,
or its request a kernel worker's frame (``build.sources_too_large``, :mod:`~benchhand_core.kernel.source_budget`).
A kernel's stage that passes the protocol's bounds, such as
its count of parts, refuses each of its parts with ``build.request_invalid``. A ``benchhand.toml`` that doesn't
validate refuses every part. A part is never built from a guess. This module reads files only, so it runs where no git is installed, such as a kernel's test
environment."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.project.part_schema import PartFile, PartManufacture
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelFileRef,
    KernelName,
    KernelPartRequest,
)
from pydantic import ValidationError

from benchhand_core.config import in_force
from benchhand_core.kernel.limits import ENTRIES
from benchhand_core.kernel.source_budget import SourceBudget, SourceSizes, frame_refusal
from benchhand_core.project.load import Loaded, load_part, part_file
from benchhand_core.project.model_kernel import DEFAULT_KERNEL as DEFAULT_KERNEL_NAME
from benchhand_core.project.model_kernel import model_kernel_mismatch
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.write_limits import MOST_PER_FILE, request_overruns
from benchhand_core.record.finding import error

__all__ = [
    "DEFAULT_KERNEL",
    "FONT_CONFLICT",
    "FONT_PARAMETER",
    "INPUT_UNBOUND",
    "KERNEL_UNKNOWN",
    "SOURCES_TOO_LARGE",
    "STEP_FORMAT",
    "PartStages",
    "PlanRecord",
    "StagedFile",
    "part_stages",
]

DEFAULT_KERNEL = KernelName(DEFAULT_KERNEL_NAME)
FONT_PARAMETER = "font_path"
"""The model parameter of the pinned font (``benchhand_kernel.fonts.FONT_PARAM``)."""
KERNEL_UNKNOWN = "build.kernel_unknown"
INPUT_UNBOUND = "build.input_unbound"
FONT_CONFLICT = "build.font_conflict"
PATH_REFUSED = "build.path_refused"
REQUEST_INVALID = "build.request_invalid"
SOURCES_TOO_LARGE = "build.sources_too_large"
STEP_FORMAT = "step"
"""The request's ``modelFormat`` of a part imported as STEP, whose ``model`` is its STEP file."""
PARTS_DIR = "parts"
LIB = "lib/"
"""The project's shared model helpers, which every part's model may read."""
_ABSENT = "record.missing"
"""The loader's code for a file that isn't there: a folder below ``parts/`` with no ``part.toml`` is no part."""
EXPECTED_SOLIDS = 1
"""A v8 part is one solid: part.toml declares no components (design-v8.7 §2)."""


@dataclass(frozen=True)
class StagedFile:
    """A staged input file: its absolute path and the sha256 of its bytes."""

    path: Path
    sha256: str


@dataclass(frozen=True)
class PartStages:
    """The ``parts`` stage of each kernel, its parts in part-number order, and the findings of the parts refused
    before dispatch."""

    stages: Mapping[KernelName, KernelBuildPartsInput]
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class PlanRecord:
    """The record a plan is made from, read once: ``benchhand.toml`` and each part's ``part.toml`` by part number, as
    their loaders gave them (:func:`~benchhand_core.project.checks.loaded.load_project`). A part whose
    ``part.toml`` is absent is no part."""

    settings: Loaded[BenchhandConfig]
    parts: Mapping[str, Loaded[PartFile]]


type OutDir = Path | Callable[[KernelName], Path]
"""Where a part's outputs go: one folder, or the folder of the part's kernel."""


@dataclass(frozen=True)
class _Asked:
    kernel: KernelName
    request: KernelPartRequest
    font: KernelFileRef | None


def part_stages(  # noqa: PLR0913 - the source, the inputs and the out folder, then five options by keyword
    source: Path,
    inputs: Mapping[str, StagedFile],
    out_dir: OutDir,
    *,
    parts: Collection[str] | None = None,
    workers: int | None = None,
    make_folders: bool = True,
    record: PlanRecord | None = None,
    saved: Mapping[str, str] | None = None,
    budget: SourceBudget | None = None,
) -> PartStages:
    """The stages of the parts with a model below ``source`` (all of them, or those of ``parts``), with ``inputs`` the staged
    ``[build.inputs]`` files by name and the outputs below ``out_dir``, or below ``out_dir(kernel)`` for a part
    built on ``kernel``, whose folders are made unless ``make_folders`` is False: a build job makes them itself,
    with no link followed. The stages are made from ``record`` when it is given, read from ``source`` otherwise.
    ``saved``, the sha256 of each source file of the version by its path, gives each request its ``sources``: the
    files below its part's folder and ``lib/``, which its kernel reads once, checks and builds from (bead
    bhn-zr467). ``workers``, the parts a kernel builds at once, is ``kernel.build_workers`` in force when None. A part whose ``sources`` pass ``budget``, the one in force when None, is refused alone with
    ``build.sources_too_large``, never cut (bead bhn-unu8x)."""
    pinned = record if record is not None else _read(source, parts)
    settings = pinned.settings
    if settings.model is None:
        return PartStages({}, tuple(each for each in settings.findings if each.severity == Severity.error))
    default = _default_kernel(settings.model)
    declared = _declared(source, settings.model)
    staged = {name: each for name, each in inputs.items() if declared.get(name) == _absolute(each.path)}
    asked: list[_Asked] = []
    refused: list[Finding] = []
    sources = _Sources(source, saved, budget or SourceBudget.default())
    for pn, loaded in _wanted(pinned.parts, parts):
        found = _ask((source, pn, loaded), default, staged, (out_dir, make_folders), sources)
        if isinstance(found, _Asked):
            asked.append(found)
        elif found is not None:
            refused.extend(found)
    stages, conflicts = _stages(
        asked, in_force.value(ENTRIES["kernel.build_workers"]) if workers is None else workers
    )
    return PartStages(stages, (*refused, *conflicts))


class _Sources:
    """The ``sources`` of each part's request: each file of ``saved`` below the part's folder and ``lib/``, but its
    ``part.toml``, whose pinned values the request carries, below ``source``; none when ``saved`` is None. They are
    the files the part's key holds (:func:`~benchhand_core.kernel.part_key.key_files`). Those of one part are
    refused when they pass ``budget``."""

    def __init__(self, source: Path, saved: Mapping[str, str] | None, budget: SourceBudget) -> None:
        self._source = source
        self._saved = saved
        self._budget = budget
        self._sizes = SourceSizes(source)

    def of(self, pn: str) -> dict[str, Any] | Finding:
        """The request's ``sources`` for the part ``pn``, or ``build.sources_too_large``."""
        if self._saved is None:
            return {}
        own = part_file(pn)
        files = {
            path: sha256
            for path, sha256 in sorted(self._saved.items())
            if path.startswith((f"{PARTS_DIR}/{pn}/", LIB)) and path != own
        }
        why = self._budget.files_refusal(pn, len(files)) or self._budget.bytes_refusal(
            pn, self._sizes.total(files)
        )
        if why is not None:
            return error(SOURCES_TOO_LARGE, own, why, subject=pn)
        return {"sources": {"root": str(self._source.resolve()), "files": files}}

    def lists(self, path: str) -> bool:
        """Whether the saved version lists the file ``path``, by its path below the source; True with no ``saved``,
        which lists nothing to check against."""
        return self._saved is None or path in self._saved


def _read(source: Path, wanted: Collection[str] | None) -> PlanRecord:
    """``benchhand.toml`` and the ``part.toml`` of each part below ``source`` that ``wanted`` names, read now."""
    return PlanRecord(
        load_project_settings(source), {pn: load_part(source, pn) for pn in _part_numbers(source, wanted)}
    )


def _wanted(
    parts: Mapping[str, Loaded[PartFile]], wanted: Collection[str] | None
) -> list[tuple[str, Loaded[PartFile]]]:
    """Each part of ``parts`` that ``wanted`` names, all of them when it is None, in part-number order; a folder
    whose ``part.toml`` is absent is no part."""
    return [
        (pn, loaded)
        for pn, loaded in sorted(parts.items())
        if (wanted is None or pn in wanted) and not _absent(loaded)
    ]


def _absent(loaded: Loaded[PartFile]) -> bool:
    return loaded.model is None and [each.code for each in loaded.findings] == [_ABSENT]


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _declared(source: Path, settings: BenchhandConfig) -> dict[str, Path]:
    """Where each ``[build.inputs]`` file is staged: its path below ``source``, by input name."""
    build = settings.build
    named = (build.inputs if build is not None else None) or {}
    return {name: _absolute(source / path) for name, path in named.items()}


def _default_kernel(settings: BenchhandConfig) -> str:
    build = settings.build
    return (build.kernel if build is not None else None) or DEFAULT_KERNEL.value


def _part_numbers(source: Path, wanted: Collection[str] | None) -> list[str]:
    folder = source / PARTS_DIR
    found = (
        sorted(each.name for each in folder.iterdir() if (each / "part.toml").is_file())
        if folder.is_dir()
        else []
    )
    return found if wanted is None else [pn for pn in found if pn in wanted]


def _ask(
    part_of: tuple[Path, str, Loaded[PartFile]],
    default: str,
    inputs: Mapping[str, StagedFile],
    out: tuple[OutDir, bool],
    sources: _Sources,
) -> _Asked | list[Finding] | None:
    """The request of part ``pn`` from its ``loaded`` part.toml, with its ``sources``, the findings that refuse it, or
    None for a part with neither a model nor a STEP file. A part imported as STEP is sent its STEP file as its
    model, with ``modelFormat`` ``step``, so its kernel reads, writes back and measures it as a built part (design-v8.7
    §2; bead bhn-jathi)."""
    source, pn, loaded = part_of
    if loaded.model is None or loaded.document is None:
        return [
            each.model_copy(update={"subject": pn})
            for each in loaded.findings
            if each.severity == Severity.error
        ]
    part = loaded.model
    if over := [each.as_refusal(pn) for each in islice(request_overruns(pn, loaded.document), MOST_PER_FILE)]:
        return over  # the record reads it; the kernel's request can't hold it, so the part isn't sent
    model = _geometry(source, pn, part, sources)
    if model is None:
        return None
    kernel = _kernel(pn, part.kernel or default)
    bound = _bound(pn, part, inputs)
    listed = sources.of(pn)
    mismatch = _mismatch(
        pn, part, model, kernel, named=part.kernel is not None or default != DEFAULT_KERNEL.value
    )
    problems = [
        each for each in (kernel, model, mismatch, *bound.values(), listed) if isinstance(each, Finding)
    ]
    if (
        problems
        or isinstance(listed, Finding)
        or not isinstance(kernel, KernelName)
        or not isinstance(model, Path)
    ):
        return problems
    refs = {name: ref for name, ref in bound.items() if isinstance(ref, KernelFileRef)}
    value = {
        "pn": pn,
        "model": str(model),
        **({"modelFormat": STEP_FORMAT} if part.model is None else {}),
        "kernel": kernel.value,
        "outputs": _outputs(_out_folder(out, kernel), pn, part.manufacture),
        "expectedSolids": EXPECTED_SOLIDS,
        "parameters": _parameters(loaded.document.get("parameters") or {}),
        **({"inputs": {name: ref.model_dump(mode="json") for name, ref in refs.items()}} if refs else {}),
        **_manufacture(part.manufacture),
        **_record_features(part),
        **listed,
    }
    try:
        request = KernelPartRequest.model_validate(value)
    except ValidationError as failure:
        message = f"{pn} can't be sent to its kernel: {failure.errors()[0]['msg']}"
        return [error(REQUEST_INVALID, part_file(pn), message, subject=pn)]
    too_large = frame_refusal(pn, _frame_bytes(request))
    if too_large is not None:
        return [error(SOURCES_TOO_LARGE, part_file(pn), too_large, subject=pn)]
    return _Asked(kernel, request, refs.get(FONT_PARAMETER))


def _mismatch(
    pn: str, part: PartFile, model: Path | Finding, kernel: KernelName | Finding, *, named: bool
) -> Finding | None:
    """``part.kernel_mismatch`` for a model whose imports name another kernel than the part builds on, so no request
    of it reaches a kernel provider (bead bhn-l7ke0); a STEP import has no imports to judge."""
    if part.model is None or not isinstance(model, Path) or not isinstance(kernel, KernelName):
        return None
    return model_kernel_mismatch(pn, model, kernel.value, named=named)


def _record_features(part: PartFile) -> dict[str, Any]:
    """The request's ``recordFeatures``: the ``[features]`` table of a part imported as STEP, which its kernel checks
    against the STEP it reads back and writes as the part's features (bead bhn-4umo9). Its schema holds the table to
    a part with ``step``; one sent with a model fails the part with ``kernel.features_invalid``, never dropped."""
    if part.features is None:
        return {}
    return {"recordFeatures": part.features.model_dump(mode="json", exclude_none=True)}


def _frame_bytes(request: KernelPartRequest) -> int:
    """The bytes of ``request`` as the kernel pool frames it: compact UTF-8 JSON, as the stage holds it."""
    body = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    return len(json.dumps(body, separators=(",", ":")).encode("utf-8"))


def _out_folder(out: tuple[OutDir, bool], kernel: KernelName) -> tuple[Path, bool]:
    out_dir, make = out
    return (out_dir(kernel) if callable(out_dir) else out_dir), make


def _kernel(pn: str, name: str) -> KernelName | Finding:
    try:
        return KernelName(name)
    except ValueError:
        known = ", ".join(each.value for each in KernelName)
        message = f"{pn} builds on the kernel {name!r}, which no kernel provider builds ({known} do)"
        return error(KERNEL_UNKNOWN, part_file(pn), message, subject=pn)


def _geometry(source: Path, pn: str, part: PartFile, sources: _Sources) -> Path | Finding | None:
    """The file the request of part ``pn`` sends as its ``model``: its model.py, else the STEP file it imports, or
    None for a part with neither."""
    if part.model is not None:
        return _model_path(source, pn, part.model)
    if part.step is not None:
        return _step_path(source, pn, part.step, sources)
    return None


def _model_path(source: Path, pn: str, model: str) -> Path | Finding:
    folder = (source / PARTS_DIR / pn).resolve()
    path = (folder / model).resolve()
    if not path.is_relative_to(folder):
        return error(PATH_REFUSED, part_file(pn), f"{pn}'s model {model} is outside its folder", subject=pn)
    return path


def declared_step(source: Path, pn: str, step: str) -> Path:
    """The STEP file the ``part.toml`` of the imported part ``pn`` declares, ``step`` below its folder in the staged
    ``source``, as the path it names and never the file a link there names: the request's ``model``, which the part's
    key compares with its staged ``part.toml``."""
    return source.resolve().joinpath(PARTS_DIR, pn, *PurePosixPath(step).parts)


def _step_path(source: Path, pn: str, step: str, sources: _Sources) -> Path | Finding:
    """The declared STEP file of the imported part ``pn`` (:func:`declared_step`), its identity: the saved version
    must list it by its own manifest path, and no link may stand on the way to it, else ``build.path_refused``, so no
    other file, a sibling STEP among them, is ever sent in its place (PR #1412 review r1)."""
    parts = PurePosixPath(step).parts
    listed = PurePosixPath(PARTS_DIR, pn, *parts).as_posix()
    if not parts or any(each in ("", ".", "..") for each in parts) or not sources.lists(listed):
        message = f"{pn}'s STEP file {step} isn't a file the saved version lists below its folder"
        return error(PATH_REFUSED, part_file(pn), message, subject=pn)
    root = source.resolve()
    names = (PARTS_DIR, pn, *parts)
    if any(os.path.islink(root.joinpath(*names[:depth])) for depth in range(1, len(names) + 1)):
        message = f"{pn}'s STEP file {step} is reached through a link, so it isn't sent in place of the file it names"
        return error(PATH_REFUSED, part_file(pn), message, subject=pn)
    return declared_step(source, pn, step)


def _bound(pn: str, part: PartFile, inputs: Mapping[str, StagedFile]) -> dict[str, KernelFileRef | Finding]:
    """Each binding of the part by its model parameter: the staged file's ref, or ``build.input_unbound``."""
    bound: dict[str, KernelFileRef | Finding] = {}
    for parameter, name in sorted((part.inputs or {}).items()):
        staged = inputs.get(name)
        if staged is None:
            message = (
                f"{pn} binds {parameter} to the input {name!r}, which this job doesn't stage below its source "
                "from the version's [build.inputs]"
            )
            bound[parameter] = error(INPUT_UNBOUND, part_file(pn), message, subject=pn)
        else:
            bound[parameter] = KernelFileRef(path=str(staged.path), sha256=staged.sha256)
    return bound


def _parameters(table: Mapping[str, Any]) -> dict[str, Any]:
    """The parameters as the file holds them, each long form by its value, in name order: the model's hooks get
    them in this order, so the order of the file's lines changes neither what a hook iterates nor the part's key."""
    return {
        name: value["value"] if isinstance(value, dict) else value for name, value in sorted(table.items())
    }


def _outputs(out: tuple[Path, bool], pn: str, manufacture: PartManufacture | None) -> dict[str, str]:
    out_dir, make = out
    folder = out_dir / PARTS_DIR / pn
    if make:
        folder.mkdir(parents=True, exist_ok=True)
    outputs = {
        "step": str(folder / "part.step"),
        "glb": str(folder / "part.glb"),
        "record": str(folder / "build.json"),
        "features": str(folder / "features.json"),
    }
    if _different(manufacture):
        outputs["manufactureStep"] = str(folder / "manufacture.step")
    return outputs


def _different(manufacture: PartManufacture | None) -> bool:
    return manufacture is not None and manufacture.relationship.value == "different"


def _manufacture(manufacture: PartManufacture | None) -> dict[str, Any]:
    """The request's ``manufacture``: the different state and its tolerance, or nothing."""
    if manufacture is None or not _different(manufacture):
        return {}
    tolerance: dict[str, float] = {}
    if manufacture.volume_rel_tolerance is not None:
        tolerance["rel"] = manufacture.volume_rel_tolerance
    if manufacture.volume_abs_tolerance_mm3 is not None:
        tolerance["absMm3"] = manufacture.volume_abs_tolerance_mm3
    return {"manufacture": {"state": manufacture.state, "tolerance": tolerance}}


def _stages(
    asked: list[_Asked], workers: int
) -> tuple[dict[KernelName, KernelBuildPartsInput], list[Finding]]:
    """One stage per kernel, pinning the first font its parts bind; a part that binds another is refused."""
    grouped: dict[KernelName, list[_Asked]] = {}
    for each in asked:
        grouped.setdefault(each.kernel, []).append(each)
    stages: dict[KernelName, KernelBuildPartsInput] = {}
    refused: list[Finding] = []
    for kernel, members in grouped.items():
        font = next((each.font for each in members if each.font is not None), None)
        kept = [each for each in members if each.font is None or each.font == font]
        refused.extend(_font_conflict(each.request.pn, font) for each in members if each not in kept)
        value: dict[str, Any] = {
            "stage": "parts",
            "parts": [
                each.request.model_dump(mode="json", by_alias=True, exclude_none=True) for each in kept
            ],
            "workers": workers,
        }
        if font is not None:
            value["font"] = font.model_dump(mode="json")
        try:
            stages[kernel] = KernelBuildPartsInput.model_validate(value)
        except ValidationError as failure:
            refused.extend(_stage_invalid(each.request.pn, kernel, failure) for each in kept)
    return stages, refused


def _stage_invalid(pn: str, kernel: KernelName, failure: ValidationError) -> Finding:
    message = f"{pn} can't be sent: its {kernel.value} stage passes the protocol's bounds: {failure.errors()[0]['msg']}"
    return error(REQUEST_INVALID, part_file(pn), message, subject=pn)


def _font_conflict(pn: str, font: KernelFileRef | None) -> Finding:
    pinned = "no font" if font is None else font.path
    message = f"{pn} binds {FONT_PARAMETER} to another font than its stage pins ({pinned}), so it isn't built"
    return error(FONT_CONFLICT, part_file(pn), message, subject=pn)

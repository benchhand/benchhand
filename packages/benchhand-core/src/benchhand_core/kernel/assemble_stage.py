# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assemble`` stage of a build job: the product and scene files of the version's assembly (design-v8.7 §5
Build, §3 Build tree; spec 016 FR-021, FR-058, FR-069; research R14, R17; M3.7, bead bhn-ni4ib.8).

- **One exported model.** The project's assembly, named :data:`ASSEMBLY_MODEL`, with the product and scene trees
  :func:`~benchhand_core.kernel.scene.load_scene` gives over the staged source. A project with no assembly file,
  neither ``assembly.toml`` nor any ``assembly/*.toml``, exports none here, so its product files stay
  ``output.missing``.
- **The assembling kernel** is a fixed function of the kernels the parts were built on (research R17): the only one
  when there is one, ``build123d`` when there are both (:func:`assembling_kernel`).
- **The request** (:func:`assemble_request`) carries the tree and, for each part a leaf names, the STEP and GLB the
  ``parts`` stage wrote in its kernel's folder, each by its path with the sha256 of the host's verified copy, so the
  provider fails the request on any other bytes (FR-070). A leaf whose part has no verified geometry, or an assembly
  that places no part at all, stops the stage with ``build.assembly_incomplete`` before anything is sent. The four
  outputs lie under ``models/<model>/`` of the stage's own new output folder, ``assemble/`` in the job directory.
- **The reply** (:func:`assembly_of`, :func:`assembled`) is accounted for by its coverage, its output and its
  artifacts alone: the coverage is ``pass``, the output names the request's one model with its four destinations, in
  the request's order, each destination has exactly one verified artifact under its role, with bytes
  (:func:`~benchhand_core.kernel.staging.match_outputs`), and the sha256 the output gives each file is that
  artifact's. Anything else is the stage's failure, and no file of it is credited.

The build publishes the product STEP as ``step/product.step`` and the product GLB as ``viewer/product.glb``; the scene
files stay in the stage's folder, at the roles :data:`KEPT` names. Nothing here writes into the job directory."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    ExportTree,
    KernelBuildAssembleInput,
    KernelBuildAssembleOutput,
    KernelDrawSheetInput,
    KernelInterferenceInput,
    KernelJointSweepInput,
    KernelMountDistanceInput,
    KernelName,
    KernelToolReachInput,
)
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.kernel.build_stage import REPLY_INVALID, HostPartsKernel, PartsKernel, provider_of
from benchhand_core.kernel.interference_stage import (
    INTERFERENCE_HOOK,
    InterferenceKernel,
    KernelInterference,
    interference_of,
)
from benchhand_core.kernel.mount_stage import MOUNT_HOOK, KernelMount, MountKernel, mount_of
from benchhand_core.kernel.reach_stage import REACH_HOOK, KernelReach, ReachKernel, reach_of
from benchhand_core.kernel.sheet_stage import SHEET_KERNEL, KernelSheet, sheet_of
from benchhand_core.kernel.staging import ExpectedOutput, KernelStagingError, match_outputs
from benchhand_core.kernel.sweep_stage import SWEEP_HOOK, SWEEP_KERNEL, KernelSweep, SweepKernel, sweep_of
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import PASS, HookOutcome
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.negotiation import SWEEP_REUSE
from benchhand_core.record.finding import error

__all__ = [
    "ASSEMBLE_OUT",
    "ASSEMBLY_INCOMPLETE",
    "ASSEMBLY_MODEL",
    "KEPT",
    "PRODUCT_GLB",
    "PRODUCT_STEP",
    "BuildKernel",
    "HostKernel",
    "KernelAssembly",
    "PartFiles",
    "assemble_request",
    "assembled",
    "assembling_kernel",
    "assembly_of",
]

ASSEMBLY_MODEL = "assembly"
"""The exported model of the project's assembly: a ``KernelModelName``, the name of its folder under ``models/``."""
ASSEMBLE_OUT = "assemble"
"""The ``assemble`` stage's output folder in the job directory, fresh for its one request."""
PRODUCT_STEP = "step/product.step"
PRODUCT_GLB = "viewer/product.glb"
ASSEMBLY_INCOMPLETE = "build.assembly_incomplete"
_ASSEMBLE_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelBuildAssembleOutput")
_FILES = (
    ("productStep", "product-step", "product.step"),
    ("sceneStep", "scene-step", "scene.step"),
    ("productGlb", "product-glb", "product.glb"),
    ("sceneGlb", "scene-glb", "scene.glb"),
)
"""Each output of a model: its key in the request's ``outputs``, the role the kernel provider lists its artifact
under (``benchhand_kernel.assemble.ROLES``) and its file name, in the order the reply lists a model's files."""
PUBLISHED = {"productStep": PRODUCT_STEP, "productGlb": PRODUCT_GLB}
"""The build-tree role each product file is published as; the scene files have none."""
KEPT = {
    "sceneStep": f"{ASSEMBLE_OUT}/models/{ASSEMBLY_MODEL}/scene.step",
    "sceneGlb": f"{ASSEMBLE_OUT}/models/{ASSEMBLY_MODEL}/scene.glb",
}
"""The path in the job directory each scene file stays at, where the stage wrote it: the receipt lists it there."""


@dataclass(frozen=True)
class KernelAssembly:
    """What the ``assemble`` stage came to: the ``provider`` that answered, the validated ``output``, every verified
    artifact of the reply, and the ``finding`` of a call that gave no usable output."""

    provider: str
    output: KernelBuildAssembleOutput | None = None
    artifacts: tuple[VerifiedArtifact, ...] = ()
    finding: Finding | None = None


class BuildKernel(PartsKernel, SweepKernel, MountKernel, InterferenceKernel, ReachKernel, Protocol):
    """The way a build job reaches the kernel providers: ``kernel/build`` for both of its stages, and
    ``kernel/inspect`` for its joint sweep, its mount distances, its interference and its tool reaches."""

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        """One ``kernel/build`` request of the ``assemble`` ``stage`` on the provider of ``kernel``, writing below
        ``out_dir``."""
        ...


class HostKernel(HostPartsKernel):
    """:class:`BuildKernel` over spec 010's provider host, as :class:`HostPartsKernel` sends a ``parts`` stage, and the
    build's :class:`~benchhand_core.kernel.document_stage.DocumentExport` and its part sheets'
    :class:`~benchhand_core.kernel.sheet_stage.SheetKernel` through the same host."""

    def export_document(
        self, out_dir: Path, scene: CadAppDocumentExportInput
    ) -> HookOutcome | ProviderFailure:
        asked = scene.model_dump(mode="json", by_alias=True, exclude_none=True)
        return self.request("freecad", out_dir, asked, "cad-app/document-export")

    def unserved(self) -> str | None:
        return self._host.freecad_unserved("freecad", "cad-app", "document-export")

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        name = provider_of(kernel)
        outcome = self.request(name, out_dir, stage.model_dump(mode="json", by_alias=True, exclude_none=True))
        return assembly_of(name, outcome)

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        name = provider_of(SWEEP_KERNEL)
        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)

        def sendable(features: frozenset[str]) -> Mapping[str, Any]:
            if SWEEP_REUSE in features:
                return asked
            return {key: value for key, value in asked.items() if key != "sweep"}  # it sweeps every joint

        outcome = self._send(name, out_dir, sendable, SWEEP_HOOK)
        assert outcome is not None  # a request given whole is always sent
        return sweep_of(name, outcome)

    def mount(self, kernel: KernelName, out_dir: Path, request: KernelMountDistanceInput) -> KernelMount:
        name = provider_of(kernel)
        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        return mount_of(name, self.request(name, out_dir, asked, MOUNT_HOOK))

    def draw_sheet(self, out_dir: Path, request: KernelDrawSheetInput) -> KernelSheet:
        name = provider_of(SHEET_KERNEL)
        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        negotiated: frozenset[str] = frozenset()

        def sendable(features: frozenset[str]) -> Mapping[str, Any]:
            nonlocal negotiated
            negotiated = features
            return asked

        outcome = self._send(name, out_dir, sendable, SWEEP_HOOK)
        assert outcome is not None  # a stage given whole is always sent
        return sheet_of(name, outcome, negotiated)

    def interference(
        self, kernel: KernelName, out_dir: Path, request: KernelInterferenceInput
    ) -> KernelInterference:
        name = provider_of(kernel)
        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        return interference_of(name, self.request(name, out_dir, asked, INTERFERENCE_HOOK))

    def reach(self, kernel: KernelName, out_dir: Path, request: KernelToolReachInput) -> KernelReach:
        name = provider_of(kernel)
        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        return reach_of(name, self.request(name, out_dir, asked, REACH_HOOK))


def assembly_of(name: str, outcome: HookOutcome | ProviderFailure) -> KernelAssembly:
    """The stage's result from the hook's ``outcome``: its output, checked against the generated JSON Schema before
    the model reads it, and every verified artifact; or the finding of a failed call, of a reply whose coverage
    isn't ``pass``, or of a reply with no output its contract accepts."""
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    if failure is not None:
        return KernelAssembly(name, finding=failure_finding(failure, name, "kernel", "build"))
    assert isinstance(outcome, HookOutcome)
    raw: Any = (outcome.result or {}).get("output")
    why = None
    if outcome.coverage != PASS:
        why = f"coverage {outcome.coverage}" + (f": {outcome.reason}" if outcome.reason else "")
    elif raw is None or violations(_ASSEMBLE_OUTPUT, raw):
        why = outcome.reason or "no assemble output its contract accepts"
    if why is not None:
        message = f"the kernel/build assemble reply of {name} has {why}"[:4000]
        return KernelAssembly(name, finding=error(REPLY_INVALID, name, message, subject=ASSEMBLY_MODEL))
    return KernelAssembly(name, KernelBuildAssembleOutput.model_validate(raw), tuple(outcome.artifacts))


def assembling_kernel(kernels: Collection[KernelName]) -> KernelName:
    """The kernel whose provider assembles, from the kernels the parts were built on: the only one, or
    ``build123d`` when there are both (research R17)."""
    return next(iter(kernels)) if len(kernels) == 1 else KernelName.build123d


@dataclass(frozen=True)
class PartFiles:
    """One built part's geometry for the stage: its STEP and GLB where its kernel wrote them, each with the sha256
    of the host's verified copy."""

    step: Path
    step_sha256: str
    glb: Path
    glb_sha256: str
    source: str = "built"
    """``built`` when its kernel built it in this build, ``reused`` when its files came from a part-cache entry."""


def _leaf_parts(node: Mapping[str, Any]) -> Iterator[str]:
    for child in node.get("children", ()):
        if "pn" in child:
            yield child["pn"]
        else:
            yield from _leaf_parts(child)


def assemble_request(
    tree: ExportTree, geometry: Mapping[str, PartFiles], out_dir: Path
) -> KernelBuildAssembleInput | Finding:
    """The request of ``tree`` with the geometry of each part a leaf names, its outputs under ``out_dir``'s
    ``models/<model>/``; ``build.assembly_incomplete`` when a leaf names a part with no geometry, or when no leaf
    names a part, since a request has at least one part's geometry."""
    trees = tree.model_dump(mode="json", by_alias=True, exclude_none=True)
    named = sorted({*_leaf_parts(trees["product"]), *_leaf_parts(trees["scene"])})
    if not named:
        message = (
            "the assembly places no part, so there is nothing to assemble and the build has no product files"
        )
        return error(ASSEMBLY_INCOMPLETE, ASSEMBLE_OUT, message, subject=ASSEMBLY_MODEL)
    missing = [pn for pn in named if pn not in geometry]
    if missing:
        message = f"the assembly names {', '.join(missing)}, which has no verified geometry in this build"
        return error(ASSEMBLY_INCOMPLETE, ASSEMBLE_OUT, message[:4000], subject=missing[0])
    model = str(trees["model"])
    folder = out_dir / "models" / model
    outputs = {"model": model, **{key: str(folder / name) for key, _, name in _FILES}}
    parts = [
        {
            "pn": pn,
            "step": {"path": str(geometry[pn].step), "sha256": geometry[pn].step_sha256},
            "glb": {"path": str(geometry[pn].glb), "sha256": geometry[pn].glb_sha256},
            "source": geometry[pn].source,
        }
        for pn in named
    ]
    return KernelBuildAssembleInput.model_validate(
        {"stage": "assemble", "trees": [trees], "geometry": parts, "outputs": [outputs]}
    )


def assembled(
    out_dir: Path, stage: KernelBuildAssembleInput, reply: KernelAssembly
) -> dict[str, VerifiedArtifact] | Finding:
    """The verified artifact of each of the request's four files, by its key in ``outputs``, from ``reply``, whose
    output is present; the finding that says why no file of it is credited otherwise (the module's rules)."""
    assert reply.output is not None  # the caller handles a reply with no output
    (asked,) = stage.model_dump(mode="json", by_alias=True)["outputs"]
    destinations = [str(asked[key]) for key, _, _ in _FILES]
    models = reply.output.model_dump(mode="json", by_alias=True)["models"]
    answered = [(each["model"], [file["path"] for file in each["files"]]) for each in models]
    if answered != [(asked["model"], destinations)]:
        message = f"the reply of {reply.provider} doesn't name the request's model and its four files"
        return error(REPLY_INVALID, reply.provider, message, subject=ASSEMBLY_MODEL)
    expected = [
        ExpectedOutput(key, role, path) for (key, role, _), path in zip(_FILES, destinations, strict=True)
    ]
    try:
        matched = match_outputs(str(out_dir), expected, reply.artifacts)
    except KernelStagingError as refused:
        message = f"the reply of {reply.provider}: {refused.message}"[:4000]
        return error(refused.code, reply.provider, message, subject=ASSEMBLY_MODEL)
    files = {key: matched[key][role] for key, role, _ in _FILES}
    empty = [key for key, artifact in files.items() if artifact.size == 0 or not artifact.data]
    if empty:
        message = f"the reply of {reply.provider} has no bytes at its {empty[0]} destination"
        return error(REPLY_INVALID, reply.provider, message, subject=ASSEMBLY_MODEL)
    (named,) = models
    stale = [
        key
        for (key, _, _), file in zip(_FILES, named["files"], strict=True)
        if file["sha256"] != files[key].sha256
    ]
    if stale:
        message = (
            f"the reply of {reply.provider} gives its {stale[0]} a sha256 that isn't the verified file's"
        )
        return error(REPLY_INVALID, reply.provider, message, subject=ASSEMBLY_MODEL)
    return files

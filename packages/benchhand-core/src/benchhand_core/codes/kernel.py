# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of kernel: the kernel tools and their reuse keys (spec 016), a build's job directory and its
part requests (design-v8.7 §5 Build), and the parameters a kernel reads (design-v8.7 §2).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "build.assembly_incomplete": "a leaf of the assembly names a part this build has no verified STEP and GLB for, or the assembly places no part at all, so no assemble stage is sent and the build gets no receipt",
    "build.cancelled": "a build job's cancel was accepted before its receipt was published, so the job directory holds no receipt and the build gets no credit",
    "build.evidence_missing": "a finished build's job directory doesn't hold the receipt of that job and project, the checks its receipt names, or the outputs it lists, so the build gets no credit",
    "build.font_conflict": "a part binds font_path to another font than the first its kernel's stage pins, so the part isn't sent",
    "build.input_mismatch": "a [build.inputs] file isn't staged as the version's source with the sha256 its manifest lists, or isn't a bounded regular file, so no job is made from it",
    "build.input_unbound": "a part binds a model parameter to an input that its job doesn't stage below its source from the version's [build.inputs], so the part isn't sent",
    "build.job_unavailable": "a build runs only as a job, and the surface that was called runs no job service",
    "build.kernel_unknown": "a part builds on a kernel no kernel provider builds, so the part isn't sent",
    "build.link_skipped": "a version holds a link, which a job never materialises, so a model that opens it fails",
    "build.output_changed": "a build's published output is gone, or isn't the bytes the build measured or its kernel's verified reply gave, so the build gets no receipt",
    "build.part_not_built": "a build was cancelled or stopped before it asked a part's kernel, so the part has no output",
    "build.part_unknown": "a build request names a part its version doesn't hold, or one with no model to build, so nothing is dispatched and the build gets no receipt",
    "build.path_refused": "a job's .benchhand or tmp folder is a link, its directory was replaced, a tree entry names no file of its folder, a model is outside its part's folder or the source passes the job's bounds, so nothing is written through it",
    "build.recipe_invalid": "a version's [build.inputs] can't be recorded in a build's receipt, such as more inputs than a recipe holds, so no job is made",
    "build.request_invalid": "a part's request passes the kernel protocol's bounds, such as its count of parameters, so the part isn't sent",
    "build.reuse_unbound": "a part row of a finished build's receipt names a key that its key document doesn't give, or that the version's source and the row's environment keys no longer give, so the build gets no credit",
    "build.source_changed": "a staged assembly file of a build job's source is gone, new or other than the bytes the build read with its record, so no assemble stage is sent and the build gets no receipt",
    "build.version_unknown": "a build names a version this project's named saves didn't write, so no job is made",
    "kernel.agreement_unknown": "the check of a part's GLB against its STEP read-back couldn't judge it, so the part passed with agreement unknown",
    "kernel.assembly_failed": "a model's product or scene file couldn't be written, or doesn't read back as its tree, so the assemble request wrote nothing",
    "kernel.coverage_unknown": "a kernel hook judged only part of a request, so its coverage is unknown and the result carries the reason",
    "kernel.declaration_moved": "a part's record changed since a staged build read it, so its colour, material, process and mass are left out of a kernel tool's request",
    "kernel.export_empty": "an exported mesh file is empty, 0 bytes or a mesh with no triangle, so it isn't kept",
    "kernel.export_failed": "a kernel provider couldn't tessellate or write the meshes of an export, so it wrote none",
    "kernel.export_mesh_failed": "an exported mesh is open, wound inward or cracked, or has no mesh check, so its file isn't kept",
    "kernel.export_refused": "a staged build's job id reads as a version label, so its exports would share a folder with that version",
    "kernel.features_invalid": "a part's drawing_features hook isn't callable, or its result breaks the features contract, so the part failed and left no output",
    "kernel.font_outside_project": "a build's pinned font doesn't resolve beneath the project root, so no part of the request reads it",
    "kernel.font_refused": "a part's model draws text with no explicit font file, or the request pins no font, so no system font is used",
    "kernel.font_unusable": "a build's pinned font is missing, unreadable, differs from its sha256 or doesn't load, or a text call names another font file than its verified copy",
    "kernel.geometry_mismatch": "an input file of a kernel request hashes to another sha256 than the request names",
    "kernel.geometry_missing": "a version holds no built STEP and GLB for a part a kernel tool needs, or their bytes aren't in this clone, so nothing is sent for it",
    "kernel.glb_disagrees": "a part's GLB doesn't depict the shape its STEP file reads back as, so the part failed and left no output",
    "kernel.glb_invalid": "a GLB a kernel provider wrote or read has a node, a mesh or an accessor that doesn't hold, so it isn't used",
    "kernel.header_incompatible": "a part's inline header asks for a Python or a pin that the chosen provider's lock doesn't satisfy",
    "kernel.header_invalid": "a part's model.py has no single inline script header that names one kernel",
    "kernel.input_alias_conflict": "a part binds two inputs whose names differ only in case, so their verified copies would share a folder and the part isn't built",
    "kernel.input_missing": "an input file of a kernel request is missing, so nothing that needs it could be judged",
    "kernel.input_outside_project": "a part's bound input file doesn't resolve beneath the request's project root, so the part isn't built from it",
    "kernel.input_too_large": "an input file of a kernel request is over the 1 GiB bound, so it isn't read",
    "kernel.input_unreadable": "an input file of a kernel request isn't a regular file, can't be read or doesn't read as the shape it should be",
    "kernel.inventory_refused": "the record's assembly inventory is refused with no finding that names why, so the build checks no completeness and dispatches nothing",
    "kernel.job_required": "a kernel call is estimated to run over spec 011's 30 s long-call threshold, so it runs only as a job, and no job service runs yet: nothing is sent",
    "kernel.kernel_mismatch": "the kernel a call names isn't the kernel a part's header names",
    "kernel.manufacture_failed": "a part's manufacturing state is invalid, holds no solid or other solids than the installed state, or its volume is out of tolerance",
    "kernel.manufacture_refused": "a part's model and its record disagree on a different manufacturing state, so no hook runs",
    "kernel.model_failed": "a part's model, its kernel or its STEP write raised, so the part failed and left no output",
    "kernel.part_stopped": "a part's worker was still running it when the run's deadline passed, so the worker was killed and the part got no result",
    "kernel.part_unreached": "no worker took a part before the run's deadline, so the part never ran",
    "kernel.placements_moved": "a staged build's assembly or a part record its placements come from changed since the build read it, or the build read none, so no occurrence is placed",
    "kernel.query_invalid": "an inspection names a part, occurrence or face the request doesn't hold, or a plane or placement that isn't one, or asks for a measurement the kernel couldn't finish",
    "kernel.reply_invalid": "a kernel hook's reply breaks its contract, answers another operation than the one asked, or fails with no finding that names why",
    "kernel.reuse_unkeyed": "no environment key covers a kernel provider's code, so nothing it built is reused",
    "kernel.scratch_failed": "a part's scratch folder couldn't be made, so that part failed alone without running",
    "kernel.step_invalid": "a part's STEP file reads back as an invalid shape, or with another number of solids than its record declares, so the part failed and left no output",
    "kernel.step_unreadable": "the STEP file a model.inspect query names can't be opened or is over 1 GiB, so it isn't sent to the provider",
    "kernel.version_unknown": "a staged build has no complete build.json, or a sealed version's record snapshot doesn't read, so a kernel tool has no version to read",
    "kernel.worker_died": "the kernel worker running a part died, so that part failed and its siblings ran on a new worker",
    "parameters.missing": "a part's model reads a parameter that its part.toml's [parameters] and [inputs] don't hold, so the part failed",
    "parameters.unused": "a part's [parameters] holds a parameter that no hook of its model read",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        "kernel.agreement_unknown",
        "kernel.assembly_failed",
        "kernel.features_invalid",
        "kernel.font_outside_project",
        "kernel.font_refused",
        "kernel.font_unusable",
        "kernel.geometry_mismatch",
        "kernel.glb_disagrees",
        "kernel.glb_invalid",
        "kernel.input_alias_conflict",
        "kernel.input_missing",
        "kernel.input_outside_project",
        "kernel.input_too_large",
        "kernel.input_unreadable",
        "kernel.manufacture_failed",
        "kernel.manufacture_refused",
        "kernel.model_failed",
        "kernel.part_stopped",
        "kernel.part_unreached",
        "kernel.scratch_failed",
        "kernel.step_invalid",
        "kernel.worker_died",
        "parameters.missing",
        "parameters.unused",
    }
)

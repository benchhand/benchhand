# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version built through a job directory, without attach (design-v8.7 §5 Build, §3 Build tree; M3.7, bead
bhn-ni4ib.8).

:func:`build_version` is the work of one build job:

1. :func:`~benchhand_core.project.job.open_job` resolves the version to its commit V once and, under the project
   lock, creates ``.benchhand/tmp/job-<job_id>/`` with its owner record, ``job_id`` being the job service's id of
   this job, so the payload's ``job_id`` names the directory that holds its receipt. It then materialises V's
   source into it from git blobs, ``[build.inputs]`` included, read in the folder V's tag records. Nothing reads
   the working tree after this.
2. :func:`~benchhand_core.kernel.part_plan.part_stages` gives each kernel its ``parts`` stage from the staged record
   the build reads once (:func:`~benchhand_core.project.checks.loaded.load_project`), ``benchhand.toml`` and each
   ``part.toml`` with its ``[parameters]``: the stage is sent as it was planned, at the output folder it names, and
   the parts, the report and the assembly's scene are all made from that one read, whatever is edited in the staged
   source since.
   The request is checked before any stage is sent: each part it names must be a part of V with a model, and the
   kernel it names, when it names one, must be every such part's (spec 016 FR-008). A part that fails either is
   failed with ``build.part_unknown`` or ``kernel.kernel_mismatch``, nothing is dispatched and the others are
   ``not_run``. The rows follow the request's order, or part-number order for a build of every part.
3. Each kernel's request has its own fresh output folder, ``kernel/<kernel>/`` in the job directory, with a folder
   per part, each made from the job directory with no link followed. Each stage goes to its kernel provider
   (:class:`~benchhand_core.kernel.build_stage.PartsKernel`), and
   :func:`~benchhand_core.kernel.build_stage.stage_outcome` accounts for every part by the reply: a part is built
   only with one passing row and a non-empty STEP that is the host's verified artifact at exactly the destination
   this job planned. A part with an integer parameter isn't sent to a kernel provider that doesn't list
   ``integer-parameters``: it is failed with ``kernel.provider_outdated``, and the stage's other parts still go. A
   made part's STEP is published as the build tree's role ``step/<pn>.step``; any other
   part's stays in its kernel's folder, ``kernel/<kernel>/parts/<pn>/part.step``, its evidence. A part the
   kernel failed, a part refused before dispatch and every part of a stage whose call failed is ``failed`` with
   the code and message that say why; a build cancelled between stages leaves the rest ``not_run``. Each request
   names the part's ``sources``, every file below its folder and ``lib/`` with the sha256 the version's manifest
   lists, keyed or not: its kernel builds from verified copies of them, and a part whose kernel finds one other
   (``kernel.source_changed``) fails with ``build.source_changed`` (bead bhn-zr467). The parts are those of the
   manifest as well as of the staged folders, so a part folder gone from the job's source stops the build with
   ``build.source_changed`` before any part is asked.
2a. Reuse (:mod:`~benchhand_core.kernel.reuse`; design-v8.7 §9 Part cache, M3.9): before a stage is sent, each of
   its parts whose key's part-cache entry verifies is ``reused``: the entry's bytes are published where its
   request names them, its STEP as a built part's is, and no kernel sees it. A stage whose parts are all reused
   isn't sent. Each part its kernel built with a key is stored once the host verified its outputs, whatever the
   rest of the build does. The receipt's ``parts`` rows name each part's source and, for a part with a key, the
   key and its key document, which :mod:`~benchhand_core.kernel.build_evidence` binds to the version again. A
   reused part counts as built for the assembly, the documents and the receipt. Once every stage ran, the entries
   of each part number the build stored are evicted past the newest five (M3.10). The pause points
   ``staged(<pn>)``, once a part's key is computed, and ``dispatched(<pn>)``, just before its stage is sent, serve
   the part cache's fault tests (design-v8.7 §14, WB31 and WB32).
3a. The assembly (:mod:`~benchhand_core.kernel.assemble_stage`): a build of every part that built them all, of a
   version with an assembly, in ``assembly.toml`` or split into ``assembly/*.toml`` as its loader reads it, sends
   one ``assemble`` stage, in its own new folder ``assemble/``, made with nothing at its name before, with the
   assembly's product and scene trees (:func:`~benchhand_core.kernel.scene.load_scene`) and each leaf part's STEP
   and GLB where its kernel wrote them, with the sha256 of the verified copies. Whether the version has an assembly
   is decided from the assembly files the build read with its record, before any part ran; one gone or changed
   since stops the build with ``build.source_changed``. A destination folder that holds any entry when the request
   is due is refused with ``build.path_refused``, and nothing is sent. The product STEP and GLB are
   published as ``step/product.step`` and ``viewer/product.glb``; the scene files stay in the stage's folder, at
   ``assemble/models/assembly/scene.step`` and ``scene.glb``. A stage that fails, a reply whose coverage isn't
   ``pass`` or whose files aren't its verified artifacts, an assembly that places no part, a cancel before it, or
   any of the four files that isn't its verified bytes when measured or when the receipt is due stops the build
   with that error and no receipt, every part still ``built``. The payload's ``assembly`` is ``built`` only when
   none of that happened, whether or not a receipt is due: a build with a failed part rechecks the assembly's
   files too before it gives the assembly credit. A build of some parts, or of a version with no assembly, sends none: its ``assembly`` is
   ``not_run``.
3b. The joint sweep (:mod:`~benchhand_core.kernel.sweep_stage`; design-v8.7 §6 Motion sweeps, M3.12): when the
   expected set has a ``joint_sweep`` side to run, a build whose assembly was built sends one ``kernel/inspect``
   ``joint_sweep`` request, in its own new folder ``sweep/``, over the scene the assembly was built from at nominal,
   with every joint of the record, its ``fit`` and ``contact`` interfaces and the verified geometry of each part the
   scene places, reused or built (:func:`~benchhand_core.checks.sweep.sweep_input`). Its subjects are read against
   the record's joints (:func:`~benchhand_core.checks.sweep.sweep_results`), and a side the reply leaves out is
   ``check.not_run``. A build with no built assembly, a cancel before it, a request past its contract, or a call
   that gives no usable reply leaves each side ``unknown`` with ``sweep.not_run``, which says why, except a sweep
   the host stopped at its hook deadline: each side is then ``unknown`` with ``sweep.timeout``, whose message names
   the deadline and the ``benchhand.toml`` key that raises it (bead bhn-kfh1w). Either way the build goes on.
   The sweep is made again in every build, never cached (§9). Its inputs are the version's: the assembly's files and
   ``interfaces.toml`` are parsed from the very bytes the build read with its record, which must be the ones the
   version's manifest lists, else the build is ``build.source_changed`` before any part is asked (bead bhn-zr467),
   and the assembly's files must read the same again after the scene is loaded, else the assembly is
   ``build.source_changed`` and nothing is swept.
2b. The process plugins (:mod:`~benchhand_core.kernel.process_stage`; design-v8.7 §6; M3.7e): a build given
   ``BuildCall.processes`` (``model.build`` gives the FDM and sheet plugins) makes its expected set from their check registry,
   over the made parts' resolved materials, reads each plugin's machine from the version's snapshot, and plans their
   roles with the core's, all before any stage is sent. The materials are the record's ``materials.toml`` judged from
   the bytes the version's manifest lists: a staged file that isn't them is ``build.source_changed`` and no part is
   asked. A snapshot whose bytes aren't the manifest's ``machines`` entry, or that breaks the published schema, gives
   its plugin no machine. Once the parts stages ran, each made part its kernel built in this build is measured,
   checked and exported through its plugin, from its verified manufacturing STEP when it is built in a distinct
   manufactured state and its installed STEP otherwise, and ``print/hints.json`` is published for a build of every
   part. That manufacturing STEP is measured with the plan and listed in the receipt, as its GLB is. A print role,
   and the hints, count only as the bytes this build published there; a plugin's results count
   only while its part is still built when the outputs are measured, a ``fdm.print_readback`` pass only while
   both of its part's print roles still hold those bytes, and a ``sheet.unfold`` pass only while both of its part's
   cut roles, ``cut/<PN>.dxf`` and ``cut/<PN>.bends.json``, do; the recheck before the receipt withdraws every result
   any plugin gave for a part whose STEP, manufacturing STEP or features document it found removed or replaced, and
   every other result judged from a file it found so, through the one map of the files each was judged from
   (``_judged_from``, bead bhn-802iz), then renders the report again from what is left (bead bhn-vuawl). A reused
   part isn't run, so its process checks read
   ``check.not_run``, ``fdm.print_readback`` among them; its print files are its entry's, published from it, and
   count as this build's bytes (:mod:`~benchhand_core.kernel.reuse`).
3c. The FreeCAD document (:mod:`~benchhand_core.kernel.document_stage`; design-v8.7 §22, O26, C-45): a build given a
   ``DocumentExport`` (``model.build`` gives its host kernel) of every part, of a version with an assembly, plans the
   role ``cad/<project>.FCStd`` before any stage is sent, ``<project>`` being the last segment of the project path the
   version's manifest recorded at save, so a version built in a checkout of another folder name plans the same role.
   A project saved at its repository's root takes its ``[project] id``, else a slug of its title (lead ruling D12,
   bead bhn-mwgjv); with neither it plans no document and says so
   (``build.document_refused``). Once its assembly is built, the build derives the version's scene and the tree its
   document must read back as from the record it read before any part ran, its titles, materials and placements
   included, and from each part's verified build record that names this build's STEP, never from a later read of
   the staged source, and sends the scene to ``cad-app/document-export`` in a new folder ``document/``. It publishes
   the document at its role only when the reply is credited: the one verified document, whose bytes are the ones its
   read-back tree was read from, and that tree the expected one. A scene the record can't give is
   ``build.document_refused``, and a request the host couldn't send, as with no ``freecad`` provider, is
   ``build.document_failed``, both warnings: the role is ``output.missing`` and the receipt is due. A reply to a
   request that was sent that isn't credited (``build.document_failed``, ``build.document_mismatch``) leaves the role
   empty and fails the build, which gets no receipt; its parts and its assembly keep their results. A host where no
   supported FreeCAD serves the hook (``DocumentExport.unserved``) plans no document: the warning
   ``fcstd.freecad_missing`` says why. ``cad.document`` reads what came of it (M4.21): ``pass`` for a credited
   document, ``fail`` for a tree that isn't the expected one (``fcstd.tree_mismatch``) or a Label collision, else
   ``unknown`` with the finding's code, ``fcstd.freecad_missing`` among them. A build of some parts has none, so
   it reads ``check.not_run``.
4. The checks: the expected set of the staged record (:func:`~benchhand_core.checks.expected.expected_set`), the
   planned outputs, the core's and each process plugin's (:func:`~benchhand_core.process.run.planned_outputs`), and
   ``outputs_present``, matched
   (:func:`~benchhand_core.checks.matching.match`) so each expected pair has exactly one result. The outputs are
   measured once (:func:`~benchhand_core.checks.outputs.measure`), contained, bounded and with no link followed,
   and that one measurement makes both ``outputs_present`` and the receipt's outputs. The same scan measures the
   STEP of each built part that isn't made, in its kernel's folder: no release output, so ``outputs_present``
   doesn't count it, but the receipt lists it, and so each built part's features document in its kernel's folder,
   ``kernel/<kernel>/parts/<pn>/features.json``, and the two scene files of the assembly. Every built part's STEP
   and features document must still be its kernel's verified bytes there, else the part fails with
   ``build.output_changed``, and each
   file of the assembly its verified bytes, else the build stops with it; a file that isn't its verified bytes
   counts as missing for ``outputs_present``. ``readback``, ``mass_target`` and ``features_present`` are judged from the
   build's verified records and features documents (:mod:`~benchhand_core.kernel.core_checks`), and
   ``no_interference`` of each scene pair from one ``interference`` request over the assembly's scene
   (:mod:`~benchhand_core.kernel.interference_stage`), which asks only the pairs the result cache holds no entry of
   their exact key for, unless the build is ``fresh``: a reused pair's row is judged again with the others and its
   result marked reused (:mod:`~benchhand_core.kernel.pair_cache`); each is withdrawn, ``unknown`` with ``build.output_changed``,
   when a part it was judged from isn't its verified bytes at the final measurement. A check this build doesn't run
   yet, or a process with no plugin dispatched here, reads ``unknown`` with its reason, never ``pass``.
   The plan is made once from the record, before any stage is sent. A build whose assembly is credited, its files
   still their verified bytes, publishes its viewer page and its report first
   (:mod:`~benchhand_core.kernel.build_documents`), rendered from the record the build read before any part ran, so
   the one measurement holds them; each must be the very bytes the build published, else ``build.output_changed``.
   A document that can't be rendered or published (``build.viewer_refused``, ``build.report_refused``,
   ``build.path_refused``) stops the build with no receipt. The FreeCAD document is measured with them: its role
   holds only the very bytes the build published there, with their sha256 and size, else the build stops with
   ``build.output_changed``. A build that sent no assemble stage, of some parts or of a
   version with no assembly, has neither, with the warning ``build.documents_skipped``, and a document role counts
   as ``output.missing`` unless the documents are credited. A build that ends with no receipt leaves the document
   files it published as they are, never unlinked, since another writer may have edited one in place: with no
   receipt, nothing credits them. So does a build with a FreeCAD document it published and no receipt.
   ``checks.json`` (``store/checks``) holds the matched results.
5. ``receipt.json`` (``store/receipt``) is published last, and only when every requested part built and the
   assembly, when one was sent, did too, with both its documents, and the FreeCAD document's reply, when a request
   was sent, was credited (a reused part counts as built): the job's
   and the project's ids, the sha256 of the ``checks.json`` bytes, the recipe, the expected pairs and each planned
   output that holds bytes, then the STEP of each built part that isn't made, then each built part's features
   document, then each other file a reused part's entry gave, then the assembly's scene STEP and GLB, each with its
   sha256, size and producer. Just before it, the build asks the job's commit gate (``ThreadWork.settle``): a
   cancel the job service accepted first stops the build with ``build.cancelled``, and no receipt. An output that
   is no longer the file measured, removed or replaced since, fails the build with
   ``build.output_changed``, and no receipt, and a file of the assembly so withdraws its credit. Either rewrites
   each ``motion.hold`` result in ``checks.json`` and the build's checks as unknown with that code and no
   ``measured``: the cases ran over a scene the build no longer vouches for, and the ``cad.document`` pass of an FCStd
   so found goes the same way. So
   a job directory with a receipt has its checks and its outputs, and a job that failed a part, was cancelled or
   was killed before it has none: a job is credited only from its own receipt (ADR-0026), which
   :mod:`benchhand_core.kernel.build_evidence` checks again before any credit.

Every file goes through :func:`~benchhand_core.project.job.publish_in_job`: create-only, whole or not at all, below
the job directory opened again from the project folder with no link followed. The one exception is that rewrite of
``checks.json``, which :func:`~benchhand_core.project.job.replace_in_job` renames over the first, only once the
receipt is withheld. :mod:`~benchhand_core.kernel.attach` attaches a finished build of every part (M4.3)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future
from contextlib import ExitStack
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, get_args

from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultReusedFrom,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmInfillSuggestion, FdmMachine
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectJoint
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.project.materials_schema import MaterialMechanical, MaterialsFile
from benchhand_contracts.models.project.part_schema import PartDeclaredMass, PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelInterferenceInput,
    KernelJointSweepInput,
    KernelMountDistanceInput,
    KernelName,
    KernelPartRequest,
    KernelToolReachInput,
    KernelToolReachOutput,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.checks_schema import BuildChecks
from benchhand_contracts.models.store.features_schema import FeaturesDocument
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_contracts.models.store.result_key_schema import FeaCaseKeyDocument
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from pydantic import BaseModel, ValidationError

from benchhand_core.checks import features, motion
from benchhand_core.checks import insertion as inserting
from benchhand_core.checks import interference as interfering
from benchhand_core.checks import mount as mounting
from benchhand_core.checks import reach as reaching
from benchhand_core.checks import sweep as sweeping
from benchhand_core.checks.expected import (
    CheckRegistry,
    ExpectedSet,
    Record,
    expected_set,
    load_case_subject,
    made_parts,
    reach_subjects,
)
from benchhand_core.checks.fea import STIFFNESS, STRENGTH, unknown_results
from benchhand_core.checks.fits import LIMIT_CHECK
from benchhand_core.checks.mass import mass_is_upper_bound
from benchhand_core.checks.matching import match
from benchhand_core.checks.outputs import (
    DOCUMENT_ROLES,
    ENV_LOCK_ROLE,
    GUIDE_ROLE,
    OUTPUT_MISSING,
    SHARED_ROLES,
    Measured,
    PlannedOutput,
    changed_since,
    has_operations,
    measure,
    outputs_present,
)
from benchhand_core.checks.result_contract import breach_reason
from benchhand_core.freecad.document_input import (
    DOCUMENT_REFUSED,
    document_input,
    document_name,
    document_name_refusal,
    document_role,
)
from benchhand_core.kernel import pair_cache
from benchhand_core.kernel.assemble_stage import (
    ASSEMBLE_OUT,
    ASSEMBLY_MODEL,
    KEPT,
    PUBLISHED,
    BuildKernel,
    HostKernel,
    KernelAssembly,
    PartFiles,
    assemble_request,
    assembled,
    assembling_kernel,
)
from benchhand_core.kernel.build_documents import (
    DocumentInputs,
    Documents,
    publish_documents,
    put_documents,
    render_documents,
    republish_documents,
    retire_documents,
)
from benchhand_core.kernel.build_lock import Launches, LockSources, environment_of, publish_lock
from benchhand_core.kernel.build_stage import (
    FEATURES_ROLE,
    GLB_ROLE,
    REPLY_INVALID,
    STEP_ROLE,
    HostPartsKernel,
    KernelParts,
    PartsKernel,
    StageOutcome,
    provider_of,
    stage_outcome,
)
from benchhand_core.kernel.core_checks import Evidence, Judged, judge_features, judge_parts
from benchhand_core.kernel.document_stage import (
    CAD_DOCUMENT,
    DOCUMENT_OUT,
    DOCUMENT_PROVIDER,
    DocumentExport,
    DocumentRequest,
    document_result,
    expected_tree,
    exported,
    freecad_missing,
)
from benchhand_core.kernel.drift import BuiltParts, Drift, drift_check
from benchhand_core.kernel.fea_cache import (
    FeaHits,
    SolverIdentity,
    case_documents,
    looked_up,
    marked,
    receipt_rows,
    result_cache_of,
    store_solved,
)
from benchhand_core.kernel.fea_cache import evicted as evict_results
from benchhand_core.kernel.fea_cache import producer_of as fea_producer
from benchhand_core.kernel.fea_stage import (
    FEA_OUT,
    IMAGE_FAILED,
    SOLVER,
    SOLVER_DISTRIBUTION,
    Analysed,
    FeaPart,
    JobFiles,
    Solver,
    analyse,
    diagonal_of,
    solver_key,
    tools_changed_results,
)
from benchhand_core.kernel.field_image import FieldImage, caption_of, image_role, is_image_role
from benchhand_core.kernel.interference_stage import (
    INTERFERENCE_OPERATION,
    INTERFERENCE_OUT,
    InterferenceKernel,
)
from benchhand_core.kernel.keys import Admitting, EnvironmentKeys, export_unkeyed, runtime_of
from benchhand_core.kernel.motion_stage import MotionScene, Requests, low_fraction, motion_results
from benchhand_core.kernel.mount_stage import MOUNT_OPERATION, MOUNT_OUT, MountKernel
from benchhand_core.kernel.part_cache import Hit, lookup
from benchhand_core.kernel.part_key import MANUFACTURE_ROLE, PRINT_PROCESS, ProviderUnkeyed, part_key
from benchhand_core.kernel.part_plan import PartStages, PlanRecord, StagedFile, part_stages
from benchhand_core.kernel.plate_stage import PlateInputs, PlateRun, Plates, folded, run_plates
from benchhand_core.kernel.process_stage import (
    PRINT_KERNEL,
    Processes,
    ProcessRun,
    ReusedProcess,
    StageInputs,
    joined,
    publish_hints,
    rerun_stage,
    resolved_materials,
    resolved_snapshots,
    run_stage,
)
from benchhand_core.kernel.reach_stage import INSERTION_OUT, REACH_OPERATION, REACH_OUT, ReachKernel
from benchhand_core.kernel.result_cache import Hit as ResultHit
from benchhand_core.kernel.result_cache import store_pairs
from benchhand_core.kernel.reuse import (
    RECORD_ROLE,
    PartReuse,
    Placement,
    Reused,
    StoredWith,
    discard_staged,
    evicted,
    header_refusal,
    launch_mismatch,
    part_reuse,
    placement,
    plugin_roles,
    print_exporter,
    process_unpinned,
    producer_of,
    publish,
    source_changed,
    stage_reused,
    stored,
)
from benchhand_core.kernel.scene import Built, scene_of
from benchhand_core.kernel.scene import Refused as SceneRefused
from benchhand_core.kernel.sheet_stage import CHECK as SHEET_CHECK
from benchhand_core.kernel.sheet_stage import (
    SheetPart,
    SheetRun,
    Sheets,
    credited,
    draw_sheets,
    plan_sheets,
    sheet_role,
    uncredited,
    uncredited_limit,
)
from benchhand_core.kernel.stage_times import StageClock, Timed
from benchhand_core.kernel.sweep_stage import (
    SWEEP_HOOK,
    SWEEP_KERNEL,
    SWEEP_OPERATION,
    SWEEP_OUT,
    SweepKernel,
)
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.process.fdm.infill import suggestions as infill_suggestions
from benchhand_core.process.fdm.plates import plate_roles
from benchhand_core.process.fdm.readback import PRINT_READBACK, READBACK_ORACLE_MISSING, held, print_roles
from benchhand_core.process.plugin import Part, ProcessPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import DispatchPlan, planned_outputs
from benchhand_core.process.sheet.checks import UNFOLD as SHEET_UNFOLD
from benchhand_core.process.sheet.plugin import cut_roles
from benchhand_core.process.sheet.plugin import held as cut_held
from benchhand_core.project.assembly import (
    ASSEMBLY_FILE,
    assembly_of_files,
    assembly_sources,
    is_assembly_file,
)
from benchhand_core.project.checks.insertion_plan import insertion_plan
from benchhand_core.project.checks.loaded import RECORD_MISSING, LoadedProject, absent_file, load_project
from benchhand_core.project.checks.order import installing_subjects
from benchhand_core.project.checks.reach_plan import reach_plan
from benchhand_core.project.faults import fault_point
from benchhand_core.project.job import (
    PATH_REFUSED,
    SOURCE_DIR,
    Job,
    checks_too_large,
    empty_job_folder,
    make_new_job_folder,
    open_job,
    open_job_folder,
    publish_in_job,
    replace_in_job,
    write_receipt,
)
from benchhand_core.project.load import (
    FLOW,
    FLOW_FILE,
    INTERFACES,
    INTERFACES_FILE,
    MATERIALS,
    MATERIALS_FILE,
    PART,
    REQUIREMENTS,
    REQUIREMENTS_FILE,
    FileKind,
    Loaded,
    judge,
    part_file,
)
from benchhand_core.project.open import Opened
from benchhand_core.project.pause import pause
from benchhand_core.project.read import Refused as ReadRefused
from benchhand_core.project.read import decode, read_bytes
from benchhand_core.project.settings import CONFIG_FILE, read_project_settings
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.write_limits import record_overruns
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.deadlines import deadline_advice
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.providers.findings import HOST_SUBJECT, failure_finding, stderr_note_of
from benchhand_core.providers.host import Preflight
from benchhand_core.record.finding import Severity, error, warning
from benchhand_core.report.build import ReportSource

__all__ = [
    "BUILD_CANCELLED",
    "CHECKS_FILE",
    "CORE_PRODUCER",
    "KERNEL_MISMATCH",
    "OUTPUT_CHANGED",
    "PART_UNKNOWN",
    "BuildCall",
    "BuildDone",
    "BuildKernel",
    "HostKernel",
    "HostPartsKernel",
    "KernelParts",
    "PartsKernel",
    "build_version",
    "provider_of",
]

CHECKS_FILE = "checks.json"
CHECKS_FORMAT = "benchhand.checks/1"
CHECKS_SCHEMA = contract_id("store/checks.schema.json")
CHECKS_INVALID = "build.checks_invalid"
CORE_PRODUCER = "benchhand"
PROJECT = "project"
KERNEL_OUT = "kernel"
PART_NOT_BUILT = "build.part_not_built"
PART_UNKNOWN = "build.part_unknown"
KERNEL_MISMATCH = "kernel.kernel_mismatch"
OUTPUT_CHANGED = "build.output_changed"
BUILD_CANCELLED = "build.cancelled"
SOURCE_CHANGED = "build.source_changed"
KERNEL_SOURCE_CHANGED = "kernel.source_changed"
"""A kernel's refusal of a part whose model or a file beside it, read once, isn't the saved version's
(``benchhand_kernel.sources``): the part fails with ``build.source_changed``."""
_SAVED_PART = re.compile(r"parts/([^/]+)/part\.toml")
"""A part's ``part.toml`` as the version's manifest lists it, by its part number."""
DOCUMENTS_SKIPPED = "build.documents_skipped"
_PART_NUMBER = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")
"""A part number, as the kernel protocol's ``KernelPartNumber`` has it."""
_MESSAGE_MAX = 4000
FEA_SKIPPED = "build.fea_skipped"
READBACK_UNAVAILABLE = "build.readback_unavailable"
_READBACK_ACTION = (
    "Run benchhand doctor and follow its kernel readback check, then build the version again; the readback results "
    "stay unknown until then"
)
DONE = frozenset({"built", "reused"})
"""The states of a part this build has the outputs of: built by its kernel, or reused from a part-cache entry."""
_SOLVED_STATUSES = frozenset({"converged", "not_converged"})
"""The report statuses of a level the solver gave: the solver ran. Only a ``converged`` report is stored in the result
cache (:func:`~benchhand_core.kernel.fea_cache.store_solved`), so an unconverged or failed case solves again."""


@dataclass
class _Rows:
    """One build's job directory and staged inputs, each requested part's row, by part number, the producer of
    each STEP role the build holds, each built part's STEP role, the one it published for a made part or its
    kernel's folder's for any other, with the verified sha256 there, and the findings its reply carries."""

    job: Job
    inputs: Mapping[str, StagedFile]
    cancelled: Callable[[], bool]
    made: frozenset[str]
    assembly_source: dict[str, bytes] | Finding
    """The bytes of the staged ``assembly.toml`` and ``assembly/*.toml``, by path, as the build read them with its
    record before any part ran, or the refusal of that read: they decide whether an assembly is sent."""
    pinned: LoadedProject
    """The staged record as the build read it once, before any part ran: the assembly's scene and the report are
    made from it, never from a later read of the staged source."""
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    producers: dict[str, str] = field(default_factory=dict)
    steps: dict[str, tuple[str, str]] = field(default_factory=dict)
    features: dict[str, tuple[str, str]] = field(default_factory=dict)
    """The role and verified sha256 of each built part's features document, where its kernel wrote it."""
    glbs: dict[str, tuple[str, str]] = field(default_factory=dict)
    """The role and verified sha256 of each built part's GLB, where its kernel wrote it: its ``readback`` credits
    the GLB agreement of this file, so it is measured with the plan and listed in the receipt."""
    findings: list[Finding] = field(default_factory=list)
    errors: dict[str, Finding] = field(default_factory=dict)
    geometry: dict[str, PartFiles] = field(default_factory=dict)
    kernels: set[KernelName] = field(default_factory=set)
    assembled: dict[str, str] = field(default_factory=dict)
    """The verified sha256 of each of the four files of the ``assemble`` stage, by its role in the job directory:
    the product files where they are published, the scene files where the stage wrote them."""
    assembly_error: Finding | None = None
    """The error that stopped the ``assemble`` stage, or a file of it changed since it was verified."""
    reuse: PartReuse | None = None
    """What the build reuses and stores parts with, or None when it reuses nothing."""
    parts: dict[str, dict[str, Any]] = field(default_factory=dict)
    """The receipt's row of each part built or reused, by part number (``store/receipt`` ``ReceiptPart``)."""
    reused: dict[str, tuple[str, str]] = field(default_factory=dict)
    """Each file a reused part's entry gave that no other row measures, by its role in the job directory: its part
    and the sha256 of the bytes the lookup verified. They are measured with the plan and listed in the receipt."""
    analysis: dict[str, tuple[VerifiedArtifact | None, VerifiedArtifact | None, float | None]] = field(
        default_factory=dict
    )
    """What a static analysis reads of each part built or reused: its STEP and its ``features.json`` as the build
    verified them, and the diagonal of its build record's bounds, each None when the part has none."""
    fea: dict[str, list[CheckResult]] | None = None
    """The FEA checks' results of each part, once the build ran its analysis; None when it dispatched none."""
    motion: list[CheckResult] | None = None
    """The ``motion.hold`` results of the motion cases, once the build ran them; None when it ran none. They reach
    ``checks.json`` only through the final measurement (:func:`_credited_motion`), and the report never."""
    declared: dict[str, PartDeclaredMass] = field(default_factory=dict)
    """The declared mass of each part of the scene the motion cases ran over that declares one, by part number:
    ``checks.json`` lists each one a ``motion.hold`` result names, once (:func:`~benchhand_core.checks.motion.declared_rows`)."""
    pending: dict[str, tuple[PartKeyDocument, Mapping[str, VerifiedArtifact]]] = field(default_factory=dict)
    """Each part its kernel built with a key whose entry waits for its process plugin's files, stored once the
    plugin ran."""
    printed: dict[str, tuple[str, int]] = field(default_factory=dict)
    """The sha256 and size of each print file a reused part's entry gave, by its role, as this build published
    it: the only bytes there that count."""
    rerun: dict[str, ReusedProcess] = field(default_factory=dict)
    """What each reused part a process plugin serves is run through its plugin again over: its entry's measurements
    and the print files the build published from it."""
    fea_hits: FeaHits = field(default_factory=FeaHits)
    """The result cache's entry of each load case reused instead of solved (:mod:`~benchhand_core.kernel.fea_cache`):
    its results are marked reused, the receipt lists it, and its picture names it as its producer."""
    images: bool = False
    """Whether the build plans a picture of each load case: a solver is present, its probe giving its tools' key."""
    field_images: dict[str, FieldImage] = field(default_factory=dict)
    """The picture of each load case the build holds, by its role ``analysis/<PN>/<case>.png``: drawn here, or a
    reused case's result-cache entry's. They are for a person, shown in the report and read by no check."""
    solver_runtime: str | None = None
    """The solver provider's runtime key, which the solver's key of the build is made with."""
    solver_tools: str | None = None
    """The tools' key the solver's probe gave before any part ran, which the probe after the solves must match."""
    scene: Built | None = None
    """The assembly's trees the ``assemble`` stage was sent, over the record the build read, or None when none was
    sent: the report's BOM and the scene the joint sweep poses."""
    product_glb: bytes | None = None
    scene_glb: bytes | None = None
    """The verified bytes of the product GLB the ``assemble`` stage gave: the viewer's model."""
    documents: Documents = field(default_factory=Documents)
    """The viewer's and the report's files this build published, with their sha256 and size, and the error that
    stopped them or a file of them changed since."""
    document_inputs: DocumentInputs | None = None
    """What the viewer and the report were rendered from, once the build rendered them: the late recheck renders them
    again from its corrected results (:func:`_late_documents`)."""
    records: dict[str, bytes] = field(default_factory=dict)
    """The verified build record of each part built or reused, by part number: the FreeCAD document's measured
    solids, once the record names the part's verified STEP."""
    document_role: str | None = None
    """The role of the project's FreeCAD document, ``cad/<project>.FCStd``, once the build plans one."""
    fcstd: tuple[str, int] | None = None
    """The sha256 and size of the FreeCAD document this build published at ``document_role``, once its reply was
    credited."""
    document_error: Finding | None = None
    """The error of a ``cad-app/document-export`` request that was sent and whose reply isn't credited, or of the
    document published since changed: either fails the build."""
    document_gap: Finding | None = None
    """The warning that left a build of every part with no document, such as ``fcstd.freecad_missing``: what its
    ``cad.document`` result reads."""
    checks: CheckRegistry = field(default_factory=CheckRegistry)
    """The check registry the expected set is made from: the core's, and each process plugin's the build runs."""
    process: ProcessRun = field(default_factory=ProcessRun)
    """What the process plugins gave, once they ran (:mod:`~benchhand_core.kernel.process_stage`)."""
    machines: Mapping[str, BaseModel] = field(default_factory=dict)
    """Each process plugin's machine, by plugin id, read from the version's snapshot before any part ran."""
    machine_ids: dict[str, str] = field(default_factory=dict)
    """The id of each process plugin's machine, by plugin id, from the same snapshot."""
    plates: PlateRun = field(default_factory=PlateRun)
    """The print plates the build laid out, planned and published (:mod:`~benchhand_core.kernel.plate_stage`)."""
    manufactured: dict[str, tuple[Path, str]] = field(default_factory=dict)
    """The manufacturing STEP of each part built in a distinct manufactured state, where its kernel wrote it, with
    the verified sha256: what its process plugin measures and prints, never the installed STEP."""
    manufacture: dict[str, tuple[str, str]] = field(default_factory=dict)
    """The role and verified sha256 of each manufacturing STEP of ``manufactured``, in its kernel's folder: its
    part's process checks are judged from it, so it is measured with the plan, rechecked before the receipt and
    listed in it."""
    hints: tuple[str, int] | None = None
    """The sha256 and size of the ``print/hints.json`` this build published, once it did."""
    hinting: tuple[StageInputs, Sequence[PlannedOutput]] | None = None
    """What ``print/hints.json`` is published from, once the process plugins ran in a build of every part: it waits
    for the static analysis, whose results the infill suggestions read."""
    infill: dict[str, FdmInfillSuggestion] = field(default_factory=dict)
    """The infill suggestion of each FDM part that has one, by part number, from the build's FEA results. It reaches
    ``print/hints.json`` and the report, never ``checks.json``."""
    launches: Launches | None = None
    """The kernel's launch record, which ``env/lock.txt`` is made from, or None when it keeps none."""
    served: set[str] = field(default_factory=set)
    """The providers the build's own evidence shows ran for it outside its process run: each kernel a ``parts``
    stage replied from, the assembly's, the sweep's, one that passed its deadline too, the solver's once it gave a
    level, and the FreeCAD document's."""
    reused_keys: dict[str, set[str]] = field(default_factory=dict)
    """The runtime keys bound to each provider's reused results, by provider: each reused part's
    ``key_document.runtime_key``, its print exporter's ``key_document.exporter`` key, and the solver's of a reused
    load case's solve."""
    solver_answer: Preflight | None = None
    """The preflight accessor's answer for the solver, which its runtime key was computed from before any part ran."""
    lock: tuple[str, int] | None = None
    """The sha256 and size of the ``env/lock.txt`` this build published, once it did."""
    reused_results: list[dict[str, Any]] = field(default_factory=list)
    """The receipt's row of each result whose output the result cache gave (``store/receipt``
    ``ReceiptReusedResult``), in the order the build looked them up."""
    sheets: SheetRun = field(default_factory=SheetRun)
    """The part sheets the build planned, drew and published (:mod:`~benchhand_core.kernel.sheet_stage`)."""
    judged: list[Judged] = field(default_factory=list)
    """The ``readback``, ``mass_target``, ``features_present`` and ``no_interference`` results, each with the parts it
    was judged from: credited at the final measurement only while each is still the verified part
    (:func:`_credited_core`)."""
    late_changed: tuple[PlannedOutput, ...] = ()
    """The build's one map of lost files (bead bhn-lv50v): each part's or assembly's file the measurement found other
    than its verified bytes, each output a recheck after ``checks.json`` or after the commit gate found removed or
    replaced since the measurement, and each report file another writer holds. Every one adds to it
    (:func:`_lose`); its roles withdraw each result judged from them (:func:`_corrected`), and count as missing in
    ``outputs_present``."""
    inspected: dict[str, frozenset[str]] = field(default_factory=dict)
    """The files each ``kernel/inspect`` request the build sent was judged from, by the check it answers
    (:func:`_inspection`): the interference's, the joint sweep's, the mount distances' and the tool reach's. Any of them
    lost withdraws that check's results (:func:`_inspected_files`)."""
    bounds: dict[str, Any] = field(default_factory=dict)
    """Each built part's bounds in its model frame, by part number, as its verified build record gives them: how far
    ``assembly.insertion_access`` sweeps a part (:func:`_insertions`)."""

    @property
    def document_credited(self) -> bool:
        """True while the FreeCAD document counts: published from a credited reply, with no error since."""
        return self.fcstd is not None and self.document_error is None

    @property
    def documents_credited(self) -> bool:
        """True while the documents count: the assembly is credited, every part built or reused, and every file
        of both documents is published with no error."""
        rows = self.rows.values()
        return self.assembly == "built" and self.documents.whole and all(row["state"] in DONE for row in rows)

    @property
    def assembly(self) -> str:
        """``built`` while the ``assemble`` stage's four files are credited: published, measured as their verified
        bytes and unchanged up to the receipt. Else ``not_run``."""
        return "built" if self.assembled and self.assembly_error is None else "not_run"

    def fail(self, pn: str, code: str, message: str, action: str | None = None) -> None:
        """Record ``pn`` failed with ``code`` and ``message``, and the error the reply names it with, which carries
        the fix ``action`` when one is given."""
        text = message[:_MESSAGE_MAX]
        self.rows[pn] = {"pn": pn, "state": "failed", "error": {"code": code, "message": text}}
        self.errors[pn] = error(code, KERNEL_OUT, f"{pn}: {text}"[:_MESSAGE_MAX], subject=pn, action=action)

    def stop(self, pns: Iterable[str], state: str) -> None:
        """Record each of ``pns`` ``cancelled`` or ``not_run``, as the build stopped before its kernel built it."""
        for pn in pns:
            self.rows[pn] = {"pn": pn, "state": state}
            message = f"{pn} has no output: the build was cancelled or stopped before its kernel built it"
            self.errors[pn] = error(PART_NOT_BUILT, KERNEL_OUT, message, subject=pn)


@dataclass(frozen=True)
class BuildDone:
    """A finished build job: its job directory, its part rows in request order, the matched check results
    ``checks.json`` holds, and the findings the reply carries."""

    job: Job
    job_id: str
    rows: tuple[Mapping[str, Any], ...]
    checks: tuple[CheckResult, ...]
    findings: tuple[Finding, ...]
    errors: tuple[Finding, ...] = ()
    """An error for each part that didn't build, in the rows' order, naming the part and why, and the error of a
    build stopped before its receipt."""
    stopped: bool = False
    """True when the build published no receipt for a reason beyond its rows: a cancel accepted before the receipt,
    an output changed since it was measured, or an ``assemble`` stage that failed."""
    assembly: str = "not_run"
    """``built`` once the ``assemble`` stage published the product files, else ``not_run``."""
    attach: Mapping[str, str] | None = None
    """The ``model/build`` ``BuildAttach`` once :func:`~benchhand_core.kernel.attach.attach` ran, else None."""
    planned: tuple[str, ...] = ()
    """The role of each output the build planned before dispatch, in the plan's order: the roles its
    ``outputs_present`` measured, each of which a whole build of the version holds
    (:mod:`~benchhand_core.kernel.attach`)."""

    @property
    def failed(self) -> bool:
        """True when a part didn't build or the build was stopped before its receipt: the job ends in an error that
        carries the same payload."""
        return self.stopped or any(row["state"] not in DONE for row in self.rows)

    def payload(self) -> dict[str, Any]:
        """The ``model/build`` ``BuildPayload`` of the build."""
        payload: dict[str, Any] = {
            "job_id": self.job_id,
            "version": self.job.version,
            "version_commit": str(self.job.version_commit),
            "parts": [dict(row) for row in self.rows],
            "assembly": self.assembly,
        }
        if self.attach is not None:
            payload["attach"] = dict(self.attach)
        return payload


@dataclass(frozen=True)
class BuildCall:
    """What one build job builds: the saved ``version``, the job's id ``job_id``, which names its job directory and
    which the payload names, the ``parts`` asked in their order, None for every part, the ``kernel`` the request
    names, ``cancelled``, which the job asks between stages, ``settle``, the job's commit gate, asked just
    before the receipt: False when a cancel was accepted first, ``document``, the FreeCAD document's exporter:
    with none, the build plans no document, ``processes``, the process plugins and the kernel that measures their
    parts: with none, no plugin runs and a made part's process pair is ``unknown`` with ``process.unsupported``, and
    ``dynamics``, the port a motion case's masses and hold are sent through
    (:mod:`~benchhand_core.kernel.motion_stage`): with none, each case is ``motion.not_run``, ``drift``, what
    the build's ``drift_accepted`` is judged with (:mod:`~benchhand_core.kernel.drift`): with none, it stays
    ``check.not_built``, ``sheets``, the part sheets' kernel and painter
    (:mod:`~benchhand_core.kernel.sheet_stage`): with none, the build plans no sheet and ``drawing.sheet`` reads
    ``check.not_built``, and ``plates``, the print plates' kernel (:mod:`~benchhand_core.kernel.plate_stage`): with
    none, the build lays out no plate and ``fdm.print_readback`` reads its parts' own files alone."""

    version: str
    job_id: str
    parts: Sequence[str] | None = None
    cancelled: Callable[[], bool] = lambda: False
    kernel: KernelName | None = None
    settle: Callable[[], bool] = lambda: True
    document: DocumentExport | None = None
    processes: Processes | None = None
    dynamics: Requests | None = None
    drift: Drift | None = None
    sheets: Sheets | None = None
    plates: Plates | None = None
    stages: StageClock = field(default_factory=StageClock)
    """Where each stage's start and end go (:mod:`~benchhand_core.kernel.stage_times`): with none given, they are
    kept and written nowhere."""
    fresh: bool = False
    """``model.build``'s ``fresh``: no load case or interference pair is reused from the result cache, though each
    one run is stored. The part cache is still used."""


def build_version(
    opened: Opened,
    kernel: BuildKernel,
    call: BuildCall,
    keys: EnvironmentKeys | None = None,
    solver: Solver | None = None,
) -> BuildDone | Finding:
    """Build ``call.version`` of the open project through a job directory: its parts on ``kernel``, each reused
    from the project's part cache when its key's entry verifies, then its assembly, its FreeCAD document through
    ``call.document`` when one is given, its checks and its receipt. ``keys`` is spec 010's preflight accessor, which
    gives each kernel provider's runtime; with none, nothing is reused. ``solver`` is the static-analysis provider
    (:mod:`~benchhand_core.kernel.fea_stage`); with none, no load case is solved and the FEA checks read
    ``check.not_built``. Gives the finding that stopped it before any part was asked, such as
    ``build.version_unknown``, or the finished build. The build runs inside one admission of a host ``keys`` that
    serves it (``keys.Admitting``): no change to how a provider starts is adopted until it ends, and the admission's
    refusal is the build's finding."""
    with ExitStack() as stack:
        if isinstance(keys, Admitting):
            try:
                stack.enter_context(keys.admit())
            except ProviderFailure as failure:
                return failure_finding(failure, HOST_SUBJECT)
        return _build_admitted(opened, kernel, call, keys, solver)


def _build_admitted(
    opened: Opened,
    kernel: BuildKernel,
    call: BuildCall,
    keys: EnvironmentKeys | None,
    solver: Solver | None,
) -> BuildDone | Finding:
    """:func:`build_version`, inside the host's admission."""
    job = open_job(opened, call.version, job_id=call.job_id)
    if isinstance(job, Finding):
        return job
    inputs = {name: StagedFile(staged.path, staged.sha256) for name, staged in job.inputs.items()}
    recorded = _bound_record(job)  # every file the record holds is judged from the version's bytes
    if isinstance(recorded, Finding):
        return recorded
    pinned, sources = recorded
    planned = part_stages(
        job.source,
        inputs,
        lambda name: job.folder / KERNEL_OUT / name.value,
        parts=call.parts,
        make_folders=False,
        record=PlanRecord(pinned.settings, pinned.parts),
        saved=job.saved,
    )  # each stage as it is sent, from the record read once, its models' sources the version's by sha256
    record, flow, interfaces = _record(pinned)
    registry = _registry_of(call)
    materials = resolved_materials(registry, record.parts, _materials_of(pinned))
    # every output is planned before any stage is sent, the build guide among them for a project with steps
    plan = planned_outputs(registry, record.parts, guide=has_operations(record.assembly))
    made = frozenset(pn for pn, _ in made_parts(record.parts))
    launches = kernel if isinstance(kernel, Launches) else None
    built = _Rows(
        job, inputs, call.cancelled, made, sources, pinned, findings=list(job.findings), launches=launches
    )
    built.checks = registry.check_registry(materials)
    # each stage's findings, and whether the build recorded a failure, as the stage ends (bead bhn-8uino)
    call.stages.watch(partial(_found_so_far, built), partial(_failed_so_far, built))
    _machines(call, built)  # before any part runs, from the bytes the version's manifest lists
    _keyed_solver(solver, keys, built, record)
    _plan_images(built, solver)  # a picture of each load case is asked for when a solver is present
    built.reuse, unkeyed = part_reuse(_store_of(opened), job, keys, planned.stages.keys())
    unkeyed.extend(_keyed_plugins(built, registry.served(record.parts), plan, keys))
    built.findings.extend(unkeyed)
    if call.document is not None:
        _plan_document(call, built)
    plan = (*plan, *_document_plan(built), *_plan_sheets(call, built, record))
    _refused(planned, built)
    refused = _request_refused(planned, call, built)
    order = list(call.parts) if call.parts is not None else None
    if not built.rows and not planned.stages:
        return planned.findings[0] if planned.findings else _nothing_to_build(call.version)
    clock = call.stages  # each stage's start and end, in the job's log and its payload (bead bhn-u5t3d)
    with clock.stage("parts"):
        _run_stages(kernel, planned, refused, (call, built))
    expected, swept = _after_parts(
        (kernel, solver), (call, built), (record, flow, interfaces), (planned, materials, plan)
    )
    plan = _without_withdrawn_sheets(plan, built)
    _evict_stored(built)  # after every store
    with clock.stage("finish"):
        return _finish(call, built, (expected, plan, swept), (record, order))


def _after_parts(
    ports: tuple[BuildKernel, Solver | None],
    over: tuple[BuildCall, _Rows],
    recorded: tuple[Record, Any, Mapping[str, ProjectInterface]],
    planned_of: tuple[PartStages, Mapping[str, Any], tuple[PlannedOutput, ...]],
) -> tuple[ExpectedSet, Sequence[CheckResult]]:
    """Every stage after the parts, each timed on the call's clock: the process plugins, the plates, the assembly,
    the checks, the static analysis, the FreeCAD document and the sheets. Gives the expected set and the sweep's
    results."""
    kernel, solver = ports
    call, built = over
    record, flow, interfaces = recorded
    planned, materials, plan = planned_of
    clock = call.stages
    with clock.stage("process"):
        _processes(
            call,
            built,
            (record, DispatchPlan(expected_set(built.checks, record, flow), plan)),
            (planned, materials),
        )
        _launched_exporter(built)
        _store_printed(built)
    with clock.stage("plates") as timed:
        _ran(timed, _plates(call, built, record))
    with clock.stage("assemble") as timed:
        _ran(timed, _assemble(kernel, built, call))
    with clock.stage("checks"):
        expected, swept = _swept(kernel, built, call, (record, flow, interfaces))
        expected, swept = _moved(call.dynamics, built, call, record, (expected, swept))
        expected = _judged(kernel, built, call, (record, flow, interfaces), expected)
    with clock.stage("fea") as timed:
        solved = solver is not None and _analysed(solver, built, (record, call, plan))
        _ran(timed, _hinted(call, built, record) or solved)
    with clock.stage("export") as timed:
        _ran(timed, call.document is not None and _document(call.document, built, call))
    with clock.stage("drawings") as timed:
        _ran(timed, _draw_sheets(call, built))
    return expected, swept


def _ran(timed: Timed, worked: bool) -> None:
    """Leave a stage that did none of its work out of the build's times (bead bhn-b6npy)."""
    if not worked:
        timed.skip()


def _run_stages(
    kernel: PartsKernel, planned: PartStages, refused: bool, over: tuple[BuildCall, _Rows]
) -> None:
    """Send each kernel's ``parts`` stage in the kernels' order, or mark its parts ``not_run`` once the request was
    refused or the job cancelled."""
    call, built = over
    for name, stage in sorted(planned.stages.items(), key=lambda item: item[0].value):
        if refused or call.cancelled():
            built.stop((each.pn for each in stage.parts if each.pn not in built.rows), "not_run")
            continue
        _run_stage(kernel, name, stage, built, call.stages)


def _keyed_plugins(
    built: _Rows,
    served: Iterable[tuple[ProcessPlugin, Part]],
    plan: Sequence[PlannedOutput],
    keys: EnvironmentKeys | None,
) -> list[Finding]:
    """Key each part a process plugin of the build serves with that plugin and the roles the plan gives it, and the
    FDM parts' print files with the runtime of the provider that exports them (:func:`print_exporter`); the
    ``kernel.reuse_unkeyed`` of that provider when it has no key, which then keys no FDM part with print roles."""
    if built.reuse is None:
        return []
    plugins = {part.pn: plugin for plugin, part in served}
    built.reuse = replace(built.reuse, plugins=plugins, planned=plan)
    if not any(plugin.id == PRINT_PROCESS for plugin in plugins.values()):
        return []
    exporter, answer, unkeyed = print_exporter(built.reuse, keys)
    built.reuse = replace(built.reuse, exporter=exporter, exporter_answer=answer)
    return [] if unkeyed is None else [unkeyed]


def _registry_of(call: BuildCall) -> ProcessRegistry:
    """The process plugins the call runs, none when it gives none."""
    return call.processes.registry if call.processes is not None else ProcessRegistry()


def _materials_of(pinned: LoadedProject) -> Mapping[str, Any]:
    return pinned.materials.model.root if pinned.materials.model is not None else {}


def _machines(call: BuildCall, built: _Rows) -> None:
    """Read each process plugin's machine from the version's snapshot, once, before any part runs: only bytes the
    version's manifest lists count (:func:`~benchhand_core.kernel.process_stage.resolved_machines`)."""
    if call.processes is None:
        return
    job = built.job
    snapshots, unread = resolved_snapshots(call.processes.registry, job.source, job.machines)
    built.machines = {key: snapshot.machine for key, snapshot in snapshots.items()}
    built.machine_ids = {key: snapshot.id for key, snapshot in snapshots.items()}
    built.findings.extend(unread)


def _plates(call: BuildCall, built: _Rows, record: Record) -> bool:
    """Lay the build's made FDM parts out on print plates (:mod:`~benchhand_core.kernel.plate_stage`), in a build of
    every part whose call gives a plates kernel, each part from the geometry it is printed from, built or reused. A
    cancel first lays out none."""
    if call.plates is None or call.parts is not None or built.cancelled():
        return False
    pns = sorted(
        pn
        for pn, part in record.parts.items()
        if part.process == PRINT_PROCESS
        and pn in built.made
        and pn in built.geometry
        and built.rows.get(pn, {}).get("state") in DONE
    )
    machine = built.machines.get(PRINT_PROCESS)
    found = (
        (built.machine_ids[PRINT_PROCESS], machine)
        if isinstance(machine, FdmMachine) and PRINT_PROCESS in built.machine_ids
        else None
    )
    recorded = dict(built.process.published) | built.printed  # as published, never hashed again
    prints = {pn: recorded[role][0] for pn in pns if (role := f"print/{pn}.3mf") in recorded}
    inputs = PlateInputs(
        found,
        {pn: record.parts[pn] for pn in pns},
        {pn: _process_geometry(pn, built) for pn in pns},
        prints,
        _bom_quantities(built),
    )
    built.plates = run_plates(call.plates, built.job, inputs)
    built.findings.extend(built.plates.findings)
    for role in built.plates.published:
        built.producers[role] = provider_of(PRINT_KERNEL)
    return True


def _bom_quantities(built: _Rows) -> dict[str, int]:
    """How many of each part the pinned record's BOM counts, placed and kit spares, so the plates print them all
    (bead bhn-tbmso); none when its scene can't be read, whose finding the assembly stage gives."""
    pinned = built.pinned
    loaded = scene_of(pinned.assembly, lambda pn: pinned.parts.get(pn) or _no_part(pn), ASSEMBLY_MODEL)
    if isinstance(loaded, SceneRefused):
        return {}
    return {line.pn: line.qty for line in loaded.bom}


def _processes(
    call: BuildCall,
    built: _Rows,
    planned: tuple[Record, DispatchPlan],
    resolved: tuple[PartStages, Mapping[str, Any]],
) -> None:
    """Run the process plugins (:mod:`~benchhand_core.kernel.process_stage`) over each made part its kernel built in
    this build, and again over each one reused from the part cache, from the record the build pinned, the machines it
    read before any part ran and the resolved materials the expected set was made from, then publish
    ``print/hints.json`` for a build of every part. A call with no plugins runs none, and a cancel first runs no
    plugin."""
    processes = call.processes
    if processes is None:
        return
    record, plan = planned
    stages, materials = resolved
    kernels = {each.pn: name for name, stage in stages.stages.items() for each in stage.parts}
    ran = sorted(
        pn
        for pn, row in built.parts.items()
        if row["source"] == "built" and pn in built.geometry and pn in kernels and pn in built.made
    )
    given = StageInputs(
        {pn: (kernels[pn], _process_geometry(pn, built)) for pn in ran},
        _densities(record, _materials_of(built.pinned), [*ran, *built.rerun]),
        materials,
        built.machines,
        {
            pn: (built.job.folder / built.features[pn][0], built.features[pn][1])
            for pn in ran
            if pn in built.features
            and pn not in built.manufactured  # its witnesses are the installed state's
        },
    )
    if not built.cancelled() and ran:
        built.process = run_stage(processes, built.job, {pn: record.parts[pn] for pn in ran}, plan, given)
        built.producers.update(built.process.producers)
        built.findings.extend(built.process.findings)
    reused = sorted(pn for pn in built.rerun if pn in built.made)
    if not built.cancelled() and reused:  # no kernel sees them: their entries' measurements and print files
        parts = {pn: record.parts[pn] for pn in reused}
        again = rerun_stage(processes.registry, parts, plan, given, built.rerun)
        built.process = joined(built.process, again)
        built.findings.extend(again.findings)
    if call.parts is None:  # the hints describe the whole version's FDM parts, as the documents do
        built.hinting = (given, plan.outputs)  # published after the static analysis (:func:`_hinted`)


def _hinted(call: BuildCall, built: _Rows, record: Record) -> bool:
    """Publish ``print/hints.json`` once the static analysis ran, with each FDM part's infill suggestion from the
    FEA results of the parts whose outputs are still the verified ones. Nothing here reaches ``checks.json``. Whether it
    published them."""
    if call.processes is None or built.hinting is None:
        return False
    given, outputs = built.hinting
    kept = {
        pn: found for pn, found in (built.fea or {}).items() if built.rows.get(pn, {}).get("state") in DONE
    }
    requirements = built.pinned.requirements.model
    built.infill = infill_suggestions(record.parts, requirements, kept)
    hinted = publish_hints(call.processes.registry, built.job, outputs, given, record.parts, built.infill)
    if isinstance(hinted, Finding):
        built.findings.append(hinted)
    else:
        built.hints = hinted
    return True


def _process_geometry(pn: str, built: _Rows) -> PartFiles:
    """The geometry a process plugin measures and prints ``pn`` from: its verified manufacturing STEP when it is
    built in a distinct manufactured state, else its installed STEP. The GLB is the installed state's either way, as
    the contract's geometry carries one; ``kernel/inspect`` and ``kernel/export`` read the part's shape from the STEP
    alone."""
    files = built.geometry[pn]
    manufactured = built.manufactured.get(pn)
    if manufactured is None:
        return files
    step, sha256 = manufactured
    return replace(files, step=step, step_sha256=sha256)


def _densities(record: Record, materials: Mapping[str, Any], pns: Sequence[str]) -> dict[str, float]:
    """Each part's density from its record: its own ``density_g_cm3``, else its material entry's."""
    found: dict[str, float] = {}
    for pn in pns:
        part = record.parts[pn]
        entry = materials.get(part.material or "")
        density = (
            part.density_g_cm3 if part.density_g_cm3 is not None else getattr(entry, "density_g_cm3", None)
        )
        if density is not None:
            found[pn] = density
    return found


def _cross(point: str) -> None:
    fault_point(point)
    pause(point)


def _launched_exporter(built: _Rows) -> None:
    """Unkey each part waiting to be stored whose key holds a print exporter its print pair wasn't exported in: the
    host launched the exporter for it in another environment than the key names, a preflight's, or reported none.
    Its entry would hold one environment's print files under another's key, so it is neither stored, on this path
    or once its solves ran, nor named with a key in the receipt; the build reports ``kernel.reuse_unkeyed`` once."""
    unkeyed: list[str] = []
    for pn, (document, _) in sorted(built.pending.items()):
        exporter = document.exporter
        if exporter is None or built.process.launched.get(pn) == exporter.key:
            continue
        del built.pending[pn]
        row = built.parts.get(pn, {})
        row.pop("key", None)
        row.pop("key_document", None)
        unkeyed.append(pn)
    if unkeyed:
        built.findings.append(export_unkeyed(provider_of(PRINT_KERNEL), unkeyed))


def _store_printed(built: _Rows) -> None:
    """Store each part its kernel built with a key that holds a process plugin, once the plugin's run published its
    files: the entry holds every role the key lists, so a part with a planned file the run didn't publish is stored
    under none (:func:`~benchhand_core.kernel.reuse.stored`)."""
    if built.reuse is None:
        return
    for pn, (document, files) in sorted(built.pending.items()):
        if not document.processes:
            continue
        printed = dict(files)
        for role in plugin_roles(document):
            data = built.process.data.get(role)
            if data is not None:
                sha256 = hashlib.sha256(data).hexdigest()
                printed[role] = VerifiedArtifact(
                    role, "application/octet-stream", role, len(data), sha256, data
                )
        del built.pending[pn]
        _commit_stored(pn, (document, printed), StoredWith(process=built.process.measured.get(pn)), built)


def _evict_stored(built: _Rows) -> None:
    """Evict the part cache's entries of each part number this build built with a key, past the newest five, and
    prune the result cache."""
    if built.reuse is None:
        return
    pns = [pn for pn, row in built.parts.items() if row["source"] == "built" and "key" in row]
    failed = evicted(built.reuse.cache, pns)
    if failed is not None:
        built.findings.append(failed)
    pruned = evict_results(result_cache_of(built.reuse.cache))
    if pruned is not None:
        built.findings.append(pruned)


def _analyse(solver: Solver, built: _Rows, record: Record, call: BuildCall) -> None:
    """Solve the load cases of each made part the build has the outputs of (:func:`fea_stage.analyse`), from the
    record the build pinned and the bytes of the STEP and the features it verified. Each case with a key is looked up
    in the result cache first, unless the build is ``fresh``, and a hit is judged again with no solve
    (:mod:`~benchhand_core.kernel.fea_cache`); its results are marked reused. A probe after the solves that finds
    other tools than the one before them withdraws the credit of every case solved here, and nothing is stored: the
    levels may have come from two installations. Else each case solved here that converged is stored."""
    job = built.job
    parts = _fea_parts(built, record)
    if not parts:
        built.fea = {}
        return
    loaded = built.pinned.materials  # the record the build pinned, never a second read of the staged source
    materials = loaded.model.root if loaded.model is not None else {}

    def mechanical(part: PartFile) -> MaterialMechanical | None:
        entry = materials.get(part.material or "")
        return None if entry is None else entry.mechanical

    documents = _case_documents(built, parts, mechanical)
    _reuse_cases(built, call, documents)
    files = JobFiles(lambda relative: make_new_job_folder(job, relative), _publisher(job))
    done = analyse(
        solver,
        parts,
        mechanical,
        files=files,
        cancelled=call.cancelled,
        cached=built.fea_hits.reports(),
        images=built.images,
        requirements=built.pinned.requirements.model,
    )
    hits = built.fea_hits.hits
    built.fea = {pn: marked(results, hits) for pn, results in done.results.items()}
    _solver_ran(built, done.reports)
    _publish_images(built, done)
    live = [
        (each.pn, case.id)
        for each in parts
        for case in each.part.load_case or []
        if (each.pn, case.id) not in hits
    ]
    if not live:
        return
    folder = make_new_job_folder(job, f"{FEA_OUT}/probe-after")
    again = None if isinstance(folder, Finding) else solver.environment_key(folder)
    changed = built.solver_tools is not None and again is not None and again != built.solver_tools
    if changed:
        _tools_changed(built, record, live)
    keyed = {case: documents[case] for case in live if case in documents}
    _store_cases(built, call, keyed, (done, not changed and again == built.solver_tools))


def _tools_changed(built: _Rows, record: Record, live: Sequence[tuple[str, str]]) -> None:
    """Make each case of ``live``, solved here, unknown with ``fea.solver_failed``, as the solver's tools changed
    while it ran; a reused case keeps its results."""
    assert built.fea is not None  # the caller judged every case first
    subjects = {load_case_subject(pn, case) for pn, case in live}
    for pn in sorted({pn for pn, _ in live}):
        withdrawn = [each for each in tools_changed_results(pn, record.parts[pn]) if each.subject in subjects]
        kept = [each for each in built.fea.get(pn, []) if each.subject not in subjects]
        built.fea[pn] = [*kept, *withdrawn]


def _case_documents(
    built: _Rows, parts: Sequence[FeaPart], mechanical: Callable[[PartFile], MaterialMechanical | None]
) -> dict[tuple[str, str], FeaCaseKeyDocument]:
    """The result-cache key document of each load case of ``parts`` that has one: none without a reuse, or without
    the solver's runtime key, its tools' key or its launch digest."""
    if built.reuse is None:
        return {}
    identity = SolverIdentity(
        built.solver_runtime,
        built.solver_tools,
        built.reuse.launches.get(SOLVER),
        built.reuse.benchhand_version,
    )
    return case_documents(parts, mechanical, identity, built.images)


def _reuse_cases(
    built: _Rows, call: BuildCall, documents: Mapping[tuple[str, str], FeaCaseKeyDocument]
) -> None:
    """Look up each case of ``documents`` in the result cache, unless the build is ``fresh`` or the solver's lock
    no longer holds the bytes its runtime key was resolved from, and publish the picture of each hit that holds one.
    A hit whose picture can't be published is solved instead."""
    if built.reuse is None or call.fresh or not documents or _solver_lock_stale(built):
        return
    found = looked_up(result_cache_of(built.reuse.cache), documents)
    built.findings.extend(found.findings)
    for case, hit in list(found.hits.items()):
        if hit.image is not None and not _reused_image(built, case, hit):
            del found.hits[case]
    built.fea_hits = found
    if (
        found.hits and built.solver_runtime is not None
    ):  # the reused solves are bound to the solver's environment
        built.reused_keys.setdefault(SOLVER, set()).add(built.solver_runtime)


def _solver_lock_stale(built: _Rows) -> bool:
    """Whether the solver's lock no longer holds the bytes its runtime key was resolved from, read now, which it then
    reports once: no case is then looked up or stored."""
    assert built.reuse is not None  # the caller reuses only with a cache
    finding = built.reuse.stale_lock(SOLVER)
    if finding is not None and finding not in built.findings:
        built.findings.append(finding)
    return finding is not None


def _reused_image(built: _Rows, case: tuple[str, str], hit: ResultHit) -> bool:
    """Publish the verified picture of the reused ``case`` at its role, create-only, naming its entry as its
    producer; False when it reads as no picture or the job's folder refuses it."""
    image = hit.image
    said = None if image is None else caption_of(image)
    if image is None or said is None:
        return False
    role = image_role(*case)
    try:
        written = publish_in_job(built.job, role, image)
    except FileExistsError:
        return False
    if isinstance(written, Finding):
        return False
    built.field_images[role] = FieldImage(image, said)
    built.printed[role] = (hashlib.sha256(image).hexdigest(), len(image))
    built.producers[role] = fea_producer(hit.entry.key)
    return True


def _store_cases(
    built: _Rows,
    call: BuildCall,
    documents: Mapping[tuple[str, str], FeaCaseKeyDocument],
    solved: tuple[Analysed, bool],
) -> None:
    """Store each case of ``documents`` solved here that converged, with its picture when its key asks for one,
    when ``solved`` says the probe after the solves found the tools its key names, and once the host launched the
    solver in the environment its key names; a mismatch is reported and nothing stored."""
    done, same_tools = solved
    if built.reuse is None or not documents:
        return
    first = min(pn for pn, _ in documents)  # one solver environment serves every case
    mismatch = launch_mismatch(first, SOLVER, built.solver_runtime, _launch_record(built, SOLVER))
    if mismatch is not None:
        built.findings.append(mismatch)
        return
    if not same_tools or _solver_lock_stale(built):
        return
    images = {
        case: image.data for case, image in done.images.items() if image_role(*case) in built.field_images
    }
    produced = CheckResultReusedFrom(
        version=call.version, version_commit=str(built.job.version_commit), job=built.job.job_id
    )
    cache = result_cache_of(built.reuse.cache)
    built.findings.extend(store_solved(cache, documents, (done.reports, images), produced))


def _analysed(solver: Solver, built: _Rows, over: tuple[Record, BuildCall, Sequence[PlannedOutput]]) -> bool:
    """:func:`_analyse`, unless a stage before it failed in a way no later stage mends (:func:`_doomed`): the
    build then fails whatever the solves give, so none runs, the FEA checks read ``check.not_built``, and the
    warning ``build.fea_skipped`` says why (bead bhn-nzo1t). Whether the analysis ran."""
    record, call, plan = over
    doomed = _doomed(call, built, plan)
    if doomed is None:
        _analyse(solver, built, record, call)
        return True
    message = f"no load case was solved: {doomed}, so this build fails whatever the solves give; fix it and build again"
    built.findings.append(warning(FEA_SKIPPED, FEA_OUT, message[:_MESSAGE_MAX], subject=call.version))
    return False


def _doomed(call: BuildCall, built: _Rows, plan: Sequence[PlannedOutput]) -> str | None:
    """Why the build fails whatever its later stages give, or None: a part that didn't build, an assembly that
    failed (its error fails the build), or, for a build of every part, a process stage that failed and left a
    process output the plan needs unpublished, such as a print file whose export the provider never answered."""
    failed = sorted(pn for pn, row in built.rows.items() if row["state"] not in DONE)
    if failed:
        return f"the part {failed[0]} didn't build"
    if built.assembly_error is not None:
        return f"the assembly failed with {built.assembly_error.code}"
    if call.parts is not None or not any(each.severity is Severity.error for each in built.process.findings):
        return None
    published = dict(built.process.published) | built.printed
    missing = [each.role for each in plan if each.process is not None and each.role not in published]
    return None if not missing else f"the process stage failed and left {missing[0]} unmade"


def _solver_ran(built: _Rows, reports: Mapping[tuple[str, str], AnalysisReport]) -> None:
    """Record the solver among the providers that ran once it gave a level of a case solved here."""
    hits = built.fea_hits.hits
    if any(case not in hits and each.status.value in _SOLVED_STATUSES for case, each in reports.items()):
        built.served.add(SOLVER)


def _fea_parts(built: _Rows, record: Record) -> list[FeaPart]:
    """Each made part with load cases the build has the outputs of, with the bytes of the STEP it verified, None
    when the STEP it holds isn't the one it published, and of its features."""
    parts = []
    for pn, part in made_parts(record.parts):
        if not part.load_case or built.rows.get(pn, {}).get("state") not in DONE or pn not in built.steps:
            continue
        step, features, diagonal = built.analysis.get(pn, (None, None, None))
        verified = None if step is None or step.sha256 != built.steps[pn][1] else step.data
        parts.append(FeaPart(pn, part, verified, None if features is None else features.data, diagonal))
    return parts


def _keyed_solver(
    solver: Solver | None, keys: EnvironmentKeys | None, built: _Rows, record: Record
) -> str | None:
    """The solver's key of the build's parts with load cases (:func:`_solver_key`), with the solver's runtime and
    tools' keys kept on ``built``; None with no solver, or no such part."""
    keyed = None if solver is None else _solver_key(solver, keys, built.job, record)
    if keyed is None:
        return None
    built.solver_runtime, built.solver_tools, found, built.solver_answer = keyed
    return found


def _solver_key(
    solver: Solver, keys: EnvironmentKeys | None, job: Job, record: Record
) -> None | tuple[str | None, str | None, str | None, Preflight | None]:
    """The solver provider's runtime key, its tools' key, which its probe gives in ``fea/probe/``, the solver's
    key for the parts with load cases, made of both, and the accessor's answer the runtime key came from; None when
    the version has no such part, and each None when it can't be known."""
    if not any(part.load_case for _, part in made_parts(record.parts)):
        return None
    answer = None
    if keys is not None:
        try:
            answer = keys.preflight(SOLVER)
        except ProviderFailure:
            answer = None
    runtime = runtime_of(SOLVER, SOLVER_DISTRIBUTION, answer)
    folder = make_new_job_folder(job, f"{FEA_OUT}/probe")
    tools = None if isinstance(folder, Finding) else solver.environment_key(folder)
    return runtime.key, tools, solver_key(runtime.key, tools), answer


def _publisher(job: Job) -> Callable[[str, bytes], Path | Finding]:
    def publish(relative: str, data: bytes) -> Path | Finding:
        try:
            return publish_in_job(job, relative, data)
        except FileExistsError:
            return error("build.path_refused", relative, f"{relative} already holds a file", subject=PROJECT)

    return publish


def _plan_images(built: _Rows, solver: Solver | None) -> None:
    """Ask for a picture of each load case of each made part when a solver is present, which is when its probe gave
    the tools' key. Not one is planned here: the solver drawing is not the solver solving, so a picture is a
    planned output only once it is verified (:func:`_image_outputs`). With no solver, none is asked."""
    built.images = solver is not None and built.solver_tools is not None


def _image_outputs(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The planned output of each picture the build holds, drawn and published here or a reused part's from its
    entry, ``analysis/<PN>/<case>.png``: it stays in the plan through the measurement and the attach, so losing it
    is ``output.missing``. A picture the provider couldn't draw, or that failed its checks, is none, with its warning
    (``fea.image_failed``) in the findings."""
    return tuple(PlannedOutput(role, role.split("/")[1]) for role in sorted(built.field_images))


def _publish_images(built: _Rows, done: Any) -> None:
    """Publish the picture of each case solved here at its role, create-only, and keep it with its sha256 and size
    as published bytes there; a case whose picture wasn't drawn, or can't be published, is a warning
    (``fea.image_failed``) and its role is not planned: a build that solved attaches without it."""
    for (pn, case), image in sorted(done.images.items()):
        role = image_role(pn, case)
        try:
            written = publish_in_job(built.job, role, image.data)
        except FileExistsError:
            written = error("build.path_refused", role, f"{role} already holds a file", subject=pn)
        if isinstance(written, Finding):
            built.findings.append(
                warning(IMAGE_FAILED, role, f"{role} isn't published: {written.message}"[:2000], subject=pn)
            )
            continue
        built.field_images[role] = image
        built.printed[role] = (hashlib.sha256(image.data).hexdigest(), len(image.data))
    for (pn, case), why in sorted(done.image_errors.items()):
        role = image_role(pn, case)
        message = f"{role} has no picture: {why}"
        built.findings.append(warning(IMAGE_FAILED, role, message[:2000], subject=pn))


def _analysis_inputs(pn: str, files: Mapping[str, VerifiedArtifact], built: _Rows) -> None:
    """Keep what an analysis of ``pn`` reads, as the build verified it: its STEP and its features document, and
    the diagonal of the bounds its build record gives."""
    record = files.get(RECORD_ROLE)
    diagonal = None
    if record is not None:
        try:
            metrics = json.loads(record.data).get("metrics") or {}
            diagonal = diagonal_of(metrics.get("bounds_mm"))
            if diagonal is not None:
                built.bounds[pn] = metrics["bounds_mm"]
        except (ValueError, AttributeError, TypeError):
            diagonal = None
    built.analysis[pn] = (files.get(STEP_ROLE), files.get("features"), diagonal)


def _store_of(opened: Opened) -> Store | None:
    found = find_store(opened.folder)
    return found if isinstance(found, Store) else None


def _over_limit(pinned: LoadedProject) -> Finding | None:
    """The refusal of a record that holds an id, title or material or machine id past what the build's outputs hold,
    before any part is asked: the export tree, the FreeCAD document and the print plates would each refuse it later,
    after the parts were built. The finding names the first, and the count of the rest. The record was read with it,
    so the project opens; a part's own request fields are refused part by part (``part_stages``)."""
    found = [each for each, _ in record_overruns(pinned, requests=False)]
    if not found:
        return None
    rest = f", so nothing is built (and {len(found) - 1} more)" if len(found) > 1 else ", so nothing is built"
    return found[0].as_refusal(rest=rest)


def _nothing_to_build(version: str) -> Finding:
    message = f"the version {version} holds no part with a model or a STEP file to build"
    return error("build.request_invalid", "parts", message, subject=version)


def _refused(planned: PartStages, built: _Rows) -> None:
    """A row for each part refused before dispatch, failed with its first finding; every other finding is kept."""
    for finding in planned.findings:
        pn = finding.subject
        if pn is not None and pn not in built.rows and _is_part(pn):
            built.fail(pn, finding.code, finding.message)
        built.findings.append(finding)


def _is_part(subject: str) -> bool:
    return _PART_NUMBER.fullmatch(subject) is not None


def _request_refused(planned: PartStages, call: BuildCall, built: _Rows) -> bool:
    """Fail each part the request names that the version can't build, and each part whose kernel isn't the one
    the request names (FR-008), before anything is dispatched. True when the request is refused so: then no stage
    is sent."""
    staged = {each.pn: name for name, stage in planned.stages.items() for each in stage.parts}
    refused = False
    for pn in call.parts or ():
        if pn not in staged and pn not in built.rows:
            message = f"the version {call.version} holds no part {pn} with a model or a STEP file to build"
            built.fail(pn, PART_UNKNOWN, message)
            refused = True
    if call.kernel is not None:
        for pn, name in sorted(staged.items()):
            if name is not call.kernel:
                message = f"{pn}'s model builds on {name.value}, and the request names {call.kernel.value}"
                built.fail(pn, KERNEL_MISMATCH, message)
                refused = True
    return refused


def _run_stage(
    kernel: PartsKernel, name: KernelName, stage: KernelBuildPartsInput, built: _Rows, clock: StageClock
) -> None:
    """Ask ``name``'s provider for the planned ``stage``, sent as planned once its fresh output folder is made, and
    record each part, with the stage's time and each part's own on ``clock``."""
    pns = [each.pn for each in stage.parts]
    out_dir = _stage_folder(built.job, name, pns)
    if isinstance(out_dir, Finding):
        for pn in pns:
            built.fail(pn, out_dir.code, out_dir.message)
        return
    documents, hits = _reused(name, out_dir, stage, built)
    missed = [each for each in stage.parts if each.pn not in built.rows and each.pn not in hits]
    if missed:
        for each in missed:
            _cross(f"dispatched({each.pn})")
        asked = stage.model_copy(update={"parts": missed, "workers": min(stage.workers, len(missed))})
        _ask_stage(kernel, name, (out_dir, asked), (built, clock), documents)
    for (
        hit
    ) in hits.values():  # after the stage, whose outDir the host refuses to find any file in it didn't list
        _publish_hit((name, out_dir), hit, built)


@dataclass(frozen=True)
class _Staged:
    """A part sent to its kernel with a key document read from the staged source: its request, that document and
    whether the part is keyed by it. Its source is checked against it again once its kernel built it, keyed or
    not; only a keyed part's build is stored under it and names it in the receipt."""

    request: KernelPartRequest
    document: PartKeyDocument
    keyed: bool


@dataclass(frozen=True)
class _Hit:
    """A part whose part-cache entry verified, with the key document it was looked up by and where its files go.
    They are published once the part's kernel stage has run (M3.R, bead bhn-ni4ib.27): the provider host refuses a
    stage whose outDir holds a file its result doesn't list, so a reused part's files placed there before the stage
    failed every part built beside it."""

    pn: str
    document: PartKeyDocument
    placed: Placement


def _reused(
    name: KernelName, out_dir: Path, stage: KernelBuildPartsInput, built: _Rows
) -> tuple[dict[str, _Staged], dict[str, _Hit]]:
    """The parts of ``stage`` whose key's part-cache entry verifies, each with where its files go, published once
    the stage has run, and the request and key document of each other part with a key, which its build is stored
    under. A part whose inline header the provider's environment doesn't satisfy is refused, hit or miss, keyed or
    not; one whose staged ``part.toml`` selects another model than its request sends is built with no key, as
    pinned. The header is read once the staged source's snapshot is taken, so a save between the two refuses the
    replacement or fails the build's source check, never approves one model while another is built; it is read
    whether or not the part has a key document. One whose key doesn't hold the pinned inputs (:func:`_unpinned_key`)
    or names a stale lock (:func:`_stale_lock`) is built with no key, neither looked up nor stored, but its key
    document is kept, so its staged source is still checked again once it is built, as is that of a part a provider
    serves with no key, its kernel included (:class:`~benchhand_core.kernel.part_key.ProviderUnkeyed`): the header
    and source checks never depend on cache eligibility."""
    documents: dict[str, _Staged] = {}
    hits: dict[str, _Hit] = {}
    if built.reuse is None:
        return documents, hits
    if _inputs_changed(name, stage, built):
        return documents, hits
    for request in stage.parts:
        found = _staged_document(request, built)
        if found is not None and found[1]:
            _cross(f"staged({request.pn})")
        refused = header_refusal(request, built.reuse.environments.get(name))
        if refused is not None:
            built.fail(request.pn, refused.code, refused.message)
            continue
        if found is None:
            continue
        document, keyed = found
        keyed, placed = _keyed_hit(name, (request, document), keyed, built)
        if placed is None:
            documents[request.pn] = _Staged(request, document, keyed=keyed)
        else:
            hits[request.pn] = _Hit(request.pn, document, placed)
    return documents, hits


def _inputs_changed(name: KernelName, stage: KernelBuildPartsInput, built: _Rows) -> bool:
    """Whether an input was edited since the build began; the stage then reuses and sends nothing, and each of its
    parts fails with the finding. ``built.reuse`` is set."""
    assert built.reuse is not None  # the caller checks it
    changed = built.reuse.inputs_changed(name)
    if changed is None:
        return False
    built.findings.append(changed)
    for request in stage.parts:
        built.fail(request.pn, changed.code, changed.message, changed.action)
    return True


def _keyed_hit(
    name: KernelName, part: tuple[KernelPartRequest, PartKeyDocument], keyed: bool, built: _Rows
) -> tuple[bool, Placement | None]:
    """Whether the part of ``part``'s request stays keyed by its key document, which a stale lock
    (:func:`_stale_lock`) ends before any hit is credited, and where its files go from a verified entry, or None
    when it is unkeyed or missed."""
    request, document = part
    if not keyed or _stale_lock(name, document, built):
        return False, None
    return True, _hit_of(request, document, built)


def _stale_lock(name: KernelName, document: PartKeyDocument, built: _Rows) -> bool:
    """True when the lock of a provider ``document``'s key names, the kernel's, the print exporter's or the solver's,
    no longer holds the bytes that key was resolved from, read now, before the part is looked up: the part is then
    built with no key, neither reused nor stored under it, and the build reports that provider's
    ``kernel.reuse_unkeyed`` once (bead bhn-qmn20)."""
    assert built.reuse is not None  # the caller checks locks only with a reuse
    stale = False
    for provider in sorted(_key_providers(name, document)):
        finding = built.reuse.stale_lock(provider)
        if finding is not None:
            stale = True
            if finding not in built.findings:
                built.findings.append(finding)
    return stale


def _key_providers(name: KernelName, document: PartKeyDocument) -> set[str]:
    """The providers the key ``document`` of a part of ``name``'s stage names: its kernel's and its print
    exporter's."""
    providers = {provider_of(name)}
    if document.exporter is not None:
        providers.add(document.exporter.provider)
    return providers


def _store_refused(document: PartKeyDocument, built: _Rows) -> bool:
    """True when the lock of a provider a built part's key ``document`` names, a kernel of the build, its print
    exporter, no longer holds the bytes its key was resolved from (``PartReuse.stale_lock``), read
    as the entry commits: the part is then stored and bound under no key, and the build reports that provider's
    ``kernel.reuse_unkeyed`` once (bead bhn-krsec). Each kernel of the build is asked, as the entry doesn't name its
    own. The launches need no check here: the build is admitted work, so the host adopts no launch change before it
    ends (``ProviderHost.admit``)."""
    assert built.reuse is not None  # the caller stores only with a reuse
    providers = {provider_of(each) for each in built.reuse.runtimes}
    if document.exporter is not None:
        providers.add(document.exporter.provider)
    refused = False
    for provider in sorted(providers):
        finding = built.reuse.stale_lock(provider)
        if finding is not None:
            refused = True
            if finding not in built.findings:
                built.findings.append(finding)
    return refused


def _commit_stored(
    pn: str, keyed: tuple[PartKeyDocument, Mapping[str, VerifiedArtifact]], also: StoredWith, built: _Rows
) -> None:
    """Store the built part ``pn``'s staged files under its key: the entry is written aside, then committed only
    while its key's locks still hold (:func:`_store_refused`, checked under the store lock as the entry is placed).
    A refused commit stores nothing and unbinds the part's receipt row from the key."""
    assert built.reuse is not None  # the caller stores only with a reuse
    document, files = keyed
    refused = False

    def commit() -> bool:
        nonlocal refused
        refused = _store_refused(document, built)
        return not refused

    made_by = (str(built.job.version_commit), built.job.job_id)
    failed = stored(built.reuse.cache, document, files, made_by, also, commit=commit)
    if refused:
        row = built.parts.get(pn, {})
        row.pop("key", None)
        row.pop("key_document", None)
    elif failed is not None:
        built.findings.append(failed)


def _staged_document(request: KernelPartRequest, built: _Rows) -> tuple[PartKeyDocument, bool] | None:
    """The key document of the part ``request`` builds, read from the staged source, and whether the part is keyed
    by it; None when it has none. A part a provider besides its kernel serves with no key, or whose key doesn't hold
    the pinned inputs, is not keyed, but its document names the staged source its build is checked against."""
    assert built.reuse is not None  # the caller reads documents only with a reuse
    document = built.reuse.document(built.job.source, request)
    if isinstance(document, Finding):
        built.findings.append(document)
    keyed = isinstance(document, PartKeyDocument)
    if isinstance(document, ProviderUnkeyed):
        document = document.document
    if not isinstance(document, PartKeyDocument):
        return None
    unpinned = _unpinned_key(document, built) if keyed else None
    if unpinned is not None:
        built.findings.append(unpinned)
    return document, keyed and unpinned is None


def _unpinned_key(document: PartKeyDocument, built: _Rows) -> Finding | None:
    """None when the inputs ``document`` keys are the pinned record's, which the kernel builds the part from, its
    process plugin exports its print files from: the record's part, its hints among them, its material entry and,
    for a part a plugin serves, the machine the build read before any part ran
    (:func:`~benchhand_core.kernel.reuse.process_unpinned`). Their ``kernel.reuse_unkeyed`` otherwise, so a
    staged source edited after the record was pinned is neither looked up nor stored under a key it doesn't give."""
    pinned = built.pinned
    part = pinned.parts.get(document.pn)
    model = None if part is None else part.model
    materials = pinned.materials.model.root if pinned.materials.model is not None else {}
    plugin = None if built.reuse is None else built.reuse.plugins.get(document.pn)
    machine = None if plugin is None else built.machines.get(plugin.id)
    return process_unpinned(document, model, materials, (plugin, machine))


def _hit_of(request: KernelPartRequest, document: PartKeyDocument, built: _Rows) -> Placement | None:
    """Where the files of the part of ``request`` go from its verified entry, or None when it missed and is
    built."""
    assert built.reuse is not None  # the caller reuses only with a cache
    found = lookup(built.reuse.cache, document)
    if not isinstance(found, Hit):
        if found.finding is not None:
            built.findings.append(found.finding)
        return None
    return placement(built.job, request, found)


def _publish_hit(at: tuple[KernelName, Path], hit: _Hit, built: _Rows) -> None:
    """Publish the files of ``hit`` and record its part reused, or fail it with the finding of a write the job's
    folder refused. Its files are staged under private names first, and published only once the locks its key names
    are read again and still hold: a refused hit removes only its staged files, never a file at a destination, so
    another writer's save there stays where it is (ADR-0026)."""
    name, out_dir = at
    staged = stage_reused(built.job, out_dir, hit.placed)
    if isinstance(staged, Finding):
        built.fail(hit.pn, staged.code, staged.message)
        return
    if _stale_lock(name, hit.document, built):  # the commit: its key's locks still hold, read now
        built.findings.extend(discard_staged(built.job, staged))
        message = f"{hit.pn}'s part-cache entry isn't reused: a lock its key names changed as it was staged"
        built.fail(hit.pn, SOURCE_CHANGED, message)
        return
    published = publish(built.job, staged)
    if isinstance(published, Finding):
        built.fail(hit.pn, published.code, published.message)
        return
    _record_reused(hit.pn, (name, out_dir, published), hit.document, built)


def _record_reused(
    pn: str, placed: tuple[KernelName, Path, Reused], document: PartKeyDocument, built: _Rows
) -> None:
    """Record ``pn`` reused from its entry: its STEP published as a built part's is, its geometry kept for the
    ``assemble`` stage and its receipt row naming the entry."""
    name, out_dir, reused = placed
    producer = producer_of(reused.key)
    step, glb = reused.files[STEP_ROLE], reused.files[GLB_ROLE]
    _record_part(pn, (name, step), producer, built)
    if built.rows.get(pn, {}).get("state") != "built":
        return
    built.rows[pn] = {"pn": pn, "state": "reused"}
    built.geometry[pn] = PartFiles(out_dir / step.name, step.sha256, out_dir / glb.name, glb.sha256, "reused")
    built.kernels.add(name)
    built.reused_keys.setdefault(provider_of(name), set()).add(document.runtime_key)
    if document.exporter is not None:  # its print files are bound to the environment that exported them
        built.reused_keys.setdefault(document.exporter.provider, set()).add(document.exporter.key)
    _analysis_inputs(pn, reused.files, built)
    measured = built.steps[pn][0]
    printed = set(plugin_roles(document))
    for role, path in reused.paths.items():
        built.producers[path] = producer
        if role in printed:  # a planned output, measured with the plan: it counts as the bytes published here
            built.printed[path] = (reused.files[role].sha256, reused.files[role].size)
        elif path != measured:
            built.reused[path] = (pn, reused.files[role].sha256)
    if (record := reused.files.get(RECORD_ROLE)) is not None:
        built.records[pn] = record.data
    _reused_manufactured(pn, reused, out_dir, built)
    if document.processes:  # its plugin runs again over the entry's measurements and print files
        files = {reused.paths[role]: reused.files[role].data for role in plugin_roles(document)}
        built.rerun[pn] = ReusedProcess(producer, reused.process, files)
    built.parts[pn] = _reused_row(pn, reused, document, producer)


def _reused_manufactured(pn: str, reused: Reused, out_dir: Path, built: _Rows) -> None:
    """Record the manufacturing STEP of ``pn`` reused from its entry, as when it is built: its process plugin and the
    print plates print the manufactured state."""
    manufactured = reused.files.get(MANUFACTURE_ROLE)
    if manufactured is not None:
        built.manufactured[pn] = (out_dir / manufactured.name, manufactured.sha256)


def _reused_row(pn: str, reused: Reused, document: PartKeyDocument, producer: str) -> dict[str, Any]:
    """The receipt's row of ``pn`` reused from its entry, naming the ``process.json`` it verified when it has one."""
    row = {
        "pn": pn,
        "source": "reused",
        "key": reused.key,
        "key_document": _dumped(document),
        "entry": producer,
        "measurements_sha256": reused.files[RECORD_ROLE].sha256,
    }
    if reused.process_sha256 is not None:
        row["process_sha256"] = reused.process_sha256
    return row


def _dumped(document: PartKeyDocument) -> dict[str, Any]:
    return document.model_dump(mode="json", by_alias=True, exclude_none=True)


def _bind(row: dict[str, Any], document: PartKeyDocument) -> None:
    """Name ``document``'s key, and the document, in the receipt row ``row``."""
    row["key"] = part_key(document)
    row["key_document"] = _dumped(document)


def _record_built(pn: str, outcome: StageOutcome, staged: _Staged | None, built: _Rows) -> None:
    """The receipt row of ``pn``, built by its kernel, and its store in the part cache when it has a key and its
    staged inputs still give that key: one changed while the kernel built it is stored under none and fails with
    ``build.source_changed``, since its kernel may have built other source than the version's. A part built with
    no key because its key doesn't hold the pinned inputs is checked again the same way, so a model edited while
    its kernel built it is never the version's build; it is stored under no key and its row names none."""
    files = outcome.files.get(pn, {})
    record = files.get(RECORD_ROLE)
    row: dict[str, Any] = {"pn": pn, "source": "built"}
    if record is not None:
        row["measurements_sha256"] = record.sha256
        built.records[pn] = record.data
    if staged is not None and built.reuse is not None:
        keyed = staged.document
        changed = source_changed(built.reuse, built.job.source, staged.request, keyed)
        if changed is not None:
            built.findings.append(changed)
            built.fail(pn, SOURCE_CHANGED, f"{changed.message}, and it isn't the version's build")
            return
        if staged.keyed and not _launched_elsewhere(pn, staged, built):
            built.parts[pn] = row
            _keep_keyed(pn, (keyed, files), row, built)
    built.parts[pn] = row


def _keep_keyed(
    pn: str, keyed: tuple[PartKeyDocument, Mapping[str, VerifiedArtifact]], row: dict[str, Any], built: _Rows
) -> None:
    """Store the keyed part ``pn``'s files under its key, binding its receipt row ``row`` to it, or keep them to
    store once its plugin's run is done."""
    document, files = keyed
    _bind(row, document)
    if document.processes:  # its entry holds its plugin's files
        built.pending[pn] = keyed
        return
    _commit_stored(pn, keyed, StoredWith(), built)


def _launched_elsewhere(pn: str, staged: _Staged, built: _Rows) -> bool:
    """Whether the keyed part ``pn``'s key names another environment than the one its kernel was launched in for
    this build, which it then reports: such a part is neither stored nor keyed in the receipt."""
    provider = provider_of(staged.request.kernel)
    mismatch = launch_mismatch(pn, provider, staged.document.runtime_key, _launch_record(built, provider))
    if mismatch is not None:
        built.findings.append(mismatch)
    return mismatch is not None


def _launch_record(built: _Rows, provider: str) -> Sequence[LaunchedEnvironment | None] | None:
    """The environments this build launched ``provider`` in, none when it launched it in none yet, or None when
    the kernel keeps no launch record."""
    if built.launches is None:
        return None
    return built.launches.launched().get(provider, ())


def _stage_folder(job: Job, name: KernelName, pns: Sequence[str]) -> Path | Finding:
    """The stage's output folder ``kernel/<kernel>/`` and each part's folder in it, each new, with nothing at its
    name before, and made from the job directory with no link followed."""
    folder = make_new_job_folder(job, f"{KERNEL_OUT}/{name.value}")
    for each in ("parts", *(f"parts/{pn}" for pn in pns)):
        if isinstance(folder, Finding):
            break
        made = make_new_job_folder(job, f"{KERNEL_OUT}/{name.value}/{each}")
        if isinstance(made, Finding):
            return made
    return folder


def _ask_stage(
    kernel: PartsKernel,
    name: KernelName,
    asked: tuple[Path, KernelBuildPartsInput],
    timed: tuple[_Rows, StageClock],
    documents: Mapping[str, _Staged],
) -> None:
    out_dir, stage = asked
    built, clock = timed
    pns = [each.pn for each in stage.parts]
    begun = clock.since_start()
    with clock.stage("kernel", provider_of(name), provider=provider_of(name)):
        reply = kernel.build_parts(name, out_dir, stage)
    _part_times(reply, begun, clock)
    for pn, refused in reply.refused.items():
        built.fail(pn, refused.code, refused.message, refused.action)
    pns = [pn for pn in pns if pn not in reply.refused]
    if not pns:
        return
    if reply.output is None and built.cancelled():
        built.stop(pns, "cancelled")
        return
    if reply.output is None:
        finding = reply.finding or error(REPLY_INVALID, reply.provider, "the kernel gave no parts output")
        built.findings.append(finding)
        for pn in pns:
            built.fail(pn, finding.code, finding.message)
        return
    built.served.add(reply.provider)
    outcome = stage_outcome(out_dir, stage, reply)
    for pn in pns:
        failure = outcome.failed.get(pn)
        if failure is not None:
            _fail_part(pn, failure, built)
        else:
            _record_part(pn, (name, outcome.steps[pn]), reply.provider, built)
            _record_features(pn, (name, outcome.files.get(pn, {}).get(FEATURES_ROLE)), reply.provider, built)
            _record_geometry(pn, (name, out_dir, outcome), reply.provider, built)
            _analysis_inputs(pn, outcome.files.get(pn, {}), built)
            if built.rows.get(pn, {}).get("state") == "built":
                _record_built(pn, outcome, documents.get(pn), built)


def _part_times(reply: KernelParts, begun: float, clock: StageClock) -> None:
    """Keep each part's own build time, the seconds its kernel provider reports for it, as the stage ``part``,
    placed at the start of its kernel's request: the provider doesn't say when within it the part ran."""
    if reply.output is None:
        return
    for row in reply.output.parts:
        if row.seconds is not None:
            clock.add("part", row.pn, begun, row.seconds, provider=reply.provider)


def _fail_part(pn: str, failure: Finding, built: _Rows) -> None:
    """Fail ``pn``, which its kernel failed: with ``build.source_changed`` for a kernel that found its sources other
    than the version's, else with the kernel's own code."""
    if failure.code == KERNEL_SOURCE_CHANGED:
        built.fail(pn, SOURCE_CHANGED, failure.message)
    else:
        built.fail(pn, failure.code, failure.message)


def _record_geometry(
    pn: str, staged: tuple[KernelName, Path, StageOutcome], provider: str, built: _Rows
) -> None:
    """Keep the STEP and GLB of ``pn``, built, where its kernel wrote them, with their verified sha256, for the
    ``assemble`` stage, and its manufacturing STEP, when it has one, for its process plugin. A part with no verified
    GLB has no geometry, so an assembly that names it isn't sent. The GLB is the part's evidence too, since its
    ``readback`` credits that file's agreement: it is measured with the plan and listed in the receipt."""
    name, out_dir, outcome = staged
    step, glb = outcome.steps[pn], outcome.glbs.get(pn)
    if glb is None or built.rows.get(pn, {}).get("state") != "built":
        return
    built.geometry[pn] = PartFiles(out_dir / step.name, step.sha256, out_dir / glb.name, glb.sha256)
    role = f"{KERNEL_OUT}/{name.value}/{glb.name}"
    built.producers[role] = provider
    built.glbs.setdefault(pn, (role, glb.sha256))
    built.kernels.add(name)
    manufactured = outcome.files.get(pn, {}).get(MANUFACTURE_ROLE)
    if manufactured is not None:
        built.manufactured[pn] = (out_dir / manufactured.name, manufactured.sha256)
        made = f"{KERNEL_OUT}/{name.value}/{manufactured.name}"
        built.producers[made] = provider
        built.manufacture.setdefault(pn, (made, manufactured.sha256))


def _assemble(kernel: BuildKernel, built: _Rows, call: BuildCall) -> bool:
    """The ``assemble`` stage (:mod:`~benchhand_core.kernel.assemble_stage`) of a build of every part that built
    them all, for a version with an assembly. A build of some parts, or one where a part didn't build, sends none
    and its assembly is ``not_run``; so is a version with no assembly file at all, ``assembly.toml`` or any
    ``assembly/*.toml``, as the build read them with its record, before any part ran. Whether it sent the stage."""
    rows = built.rows.values()
    if call.parts is not None or not rows or any(row["state"] not in DONE for row in rows):
        return False
    if built.assembly_source == {}:
        return False
    built.assembly_error = _assembly(kernel, built, call)
    return True


def _assembly(kernel: BuildKernel, built: _Rows, call: BuildCall) -> Finding | None:
    """Send the stage and publish its product files: None once they are published, or the error that stopped it."""
    if call.cancelled():
        return _cancelled_before("its assembly")
    loaded = _staged_scene(built)
    if isinstance(loaded, Finding):
        return loaded
    built.scene = loaded
    for folder in (ASSEMBLE_OUT, f"{ASSEMBLE_OUT}/models", f"{ASSEMBLE_OUT}/models/{ASSEMBLY_MODEL}"):
        made = make_new_job_folder(built.job, folder)
        if isinstance(made, Finding):
            return made
    out_dir = built.job.folder / ASSEMBLE_OUT
    stage = assemble_request(loaded.tree, built.geometry, out_dir)
    if isinstance(stage, Finding):
        return stage
    occupied = empty_job_folder(built.job, f"{ASSEMBLE_OUT}/models/{ASSEMBLY_MODEL}")
    if occupied is not None:  # something wrote at a destination since the folder was made
        return occupied
    reply = kernel.build_assemble(assembling_kernel(built.kernels), out_dir, stage)
    return _assembly_reply(call, (out_dir, stage), reply, built)


def _staged_scene(built: _Rows) -> Built | Finding:
    """The assembly's trees over the record the build read before any part ran, when its staged assembly files are
    still the version's bytes the build read with it, before and after the trees are made; ``build.source_changed``
    when one is gone, new or other, or the loader's first refusal."""
    before = built.assembly_source
    if isinstance(before, Finding) and before.code == SOURCE_CHANGED:
        return before
    changed = _changed_since(before, built.job)
    if changed is not None:
        return changed
    pinned = built.pinned
    loaded = scene_of(pinned.assembly, lambda pn: pinned.parts.get(pn) or _no_part(pn), ASSEMBLY_MODEL)
    if isinstance(loaded, SceneRefused):
        return loaded.findings[0]
    return _changed_since(before, built.job) or loaded


def _changed_since(before: Mapping[str, bytes] | Finding, job: Job) -> Finding | None:
    """``build.source_changed`` when the assembly's files below the job's source aren't ``before`` now."""
    now = assembly_sources(job.source)
    if before == now:
        return None
    changed = _changed_sources(before, now)
    return _source_changed(
        changed[0] if changed else None, "is gone or changed since the build read its record"
    )


def _source_changed(relative: str | None, why: str) -> Finding:
    path = f"{SOURCE_DIR}/{relative}" if relative is not None else SOURCE_DIR
    message = f"{path} {why}, so the build sends no assemble stage"
    return error(SOURCE_CHANGED, path, message, subject=PROJECT)


def _no_part(pn: str) -> Loaded[Any]:
    """The loader's answer for a part the record the build read holds no file of."""
    path = f"parts/{pn}/part.toml"
    missing = error(RECORD_MISSING, path, f"{path} isn't in the record the build read", subject=pn)
    return Loaded(path, None, None, (missing,))


def _changed_sources(before: Mapping[str, bytes] | Finding, now: Mapping[str, bytes] | Finding) -> list[str]:
    """The paths whose bytes differ between two reads of the assembly's files, or none when either read failed."""
    if isinstance(before, Finding) or isinstance(now, Finding):
        return []
    return sorted(path for path in {*before, *now} if before.get(path) != now.get(path))


def _assembly_reply(
    call: BuildCall, asked: tuple[Path, Any], reply: KernelAssembly, built: _Rows
) -> Finding | None:
    """Account for the stage's ``reply``, publish each product file as its build-tree role and keep the verified
    sha256 of all four, the scene files' at their roles in the stage's folder."""
    out_dir, stage = asked
    if reply.output is None:
        if call.cancelled():
            return _cancelled_before("its assembly")
        return reply.finding or error(REPLY_INVALID, reply.provider, "the kernel gave no assemble output")
    files = assembled(out_dir, stage, reply)
    if isinstance(files, Finding):
        return files
    for key, role in PUBLISHED.items():
        published = publish_in_job(built.job, role, files[key].data)
        if isinstance(published, Finding):
            return published
        built.producers[role] = reply.provider
        built.assembled[role] = files[key].sha256
    built.product_glb = files["productGlb"].data
    built.scene_glb = files["sceneGlb"].data
    built.served.add(reply.provider)
    for key, role in KEPT.items():
        built.producers[role] = reply.provider
        built.assembled[role] = files[key].sha256
    return None


def _cancelled_before(what: str) -> Finding:
    message = f"the build was cancelled before {what}, so it has no receipt"
    return error(BUILD_CANCELLED, KERNEL_OUT, message, subject="project")


def _swept(
    kernel: BuildKernel,
    built: _Rows,
    call: BuildCall,
    recorded: tuple[Record, Any, Mapping[str, ProjectInterface]],
) -> tuple[ExpectedSet, list[CheckResult]]:
    """The build's expected set and the results of its ``kernel/inspect`` checks, the joint sweep and the mount
    distances: none, with the set as it is, for a check with nothing to run; else the set of a build that ran it and a
    result for each of its subjects."""
    record, flow, interfaces = recorded
    expected = expected_set(built.checks, record, flow)
    assembly = record.assembly
    if assembly is None:
        return expected, []
    joints = assembly.joint or {}
    results: list[CheckResult] = []
    ran = expected.built(sweeping.CHECK)
    sweep: Future[list[CheckResult]] | None = None
    if _to_run(ran, sweeping.CHECK):
        expected = ran
        if assembling_kernel(built.kernels) == SWEEP_KERNEL:
            results.extend(_sweep(kernel, built, call, (joints, interfaces)))
        else:
            sweep = _beside(lambda: _sweep(kernel, built, call, (joints, interfaces)))
    try:
        expected = _other_inspections(kernel, built, call, (joints, expected), results)
    finally:
        swept = [] if sweep is None else sweep.result()
    return expected, [*swept, *results]


def _beside[T](work: Callable[[], T]) -> Future[T]:
    """Run ``work`` on a thread of its own in the caller's context, the host's admission of the build included, beside
    what the caller does next: the joint sweep's request goes to its own provider while the other inspections' go to
    theirs (bead bhn-07scr). Only for a build whose other inspections go to another provider than the sweep's: a
    provider runs one request at a time and the host charges the wait for it to the request's deadline
    (``providers/residency.py``), so two requests of one provider side by side gain nothing and can cost the second
    its deadline."""
    done: Future[T] = Future()
    context = copy_context()

    def run() -> None:
        try:
            done.set_result(context.run(work))
        except BaseException as failure:  # noqa: BLE001 - the caller's result() raises it
            done.set_exception(failure)

    threading.Thread(target=run, name="build-sweep", daemon=True).start()
    return done


def _other_inspections(
    kernel: BuildKernel,
    built: _Rows,
    call: BuildCall,
    of: tuple[Mapping[str, ProjectJoint], ExpectedSet],
    results: list[CheckResult],
) -> ExpectedSet:
    """The mount distances, the tool reach and the insertion paths, each result appended to ``results``: the set of
    a build that ran each one that had something to run."""
    joints, expected = of
    ran = expected.built(mounting.CHECK)
    if _to_run(ran, mounting.CHECK):
        expected = ran
        results.extend(_mounts(kernel, built, call, joints))
    ran = expected.built(reaching.CHECK)
    if _to_run(ran, reaching.CHECK):
        expected = ran
        results.extend(_reaches(kernel, built, call, ran))
    ran = expected.built(inserting.CHECK)
    if _to_run(ran, inserting.CHECK):
        expected = ran
        results.extend(_insertions(kernel, built, call, ran))
    return expected


def _judged(
    kernel: InterferenceKernel,
    built: _Rows,
    call: BuildCall,
    recorded: tuple[Record, Any, Mapping[str, ProjectInterface]],
    expected: ExpectedSet,
) -> ExpectedSet:
    """The expected set of a build that judged ``readback``, ``mass_target``, ``features_present`` and
    ``no_interference``, with their results in ``built.judged`` until the final measurement credits them: each is
    judged from evidence the build already holds, but for the interference of each scene pair, which the kernel
    measures in one request."""
    record, flow, interfaces = recorded
    expected, interfered = _interfered(kernel, built, call, interfaces, expected.built(features.CHECK))
    held = built.analysis
    evidence = Evidence(
        record.parts,
        record.assembly,
        record.interfaces,
        flow,
        {pn for pn, row in built.rows.items() if row["state"] in DONE},
        built.records,
        {pn: sha256 for pn, (_, sha256) in built.steps.items()},
        {pn: files.glb_sha256 for pn, files in built.geometry.items()},
        _densities(record, _materials_of(built.pinned), sorted(record.parts)),
        {pn: held[pn][1] for pn in held},
        built.pinned.interfaces.findings,
    )
    built.judged = [*judge_parts(evidence, expected), *judge_features(evidence, expected), *interfered]
    return expected


def _interfered(
    kernel: InterferenceKernel,
    built: _Rows,
    call: BuildCall,
    interfaces: Mapping[str, ProjectInterface],
    expected: ExpectedSet,
) -> tuple[ExpectedSet, list[Judged]]:
    """The set of a build that ran ``no_interference``, and a result for each of its subjects, each judged from the
    scene's parts: none, with the set as it is, when the build dispatches no pair of it."""
    ran = expected.built(interfering.CHECK)
    subjects = [pair.subject for pair in ran.to_dispatch if pair.check == interfering.CHECK]
    if not subjects:
        return expected, []
    results = _interference(kernel, built, call, subjects, interfaces)
    scene = frozenset(each.pn for each in built.scene.instances) if built.scene is not None else frozenset()
    return ran, [Judged(each, scene) for each in results]


def _interference(
    kernel: InterferenceKernel,
    built: _Rows,
    call: BuildCall,
    subjects: Sequence[str],
    interfaces: Mapping[str, ProjectInterface],
) -> list[CheckResult]:
    """The ``interference`` of the scene the assembly was built from, and each pair of it judged
    (:func:`~benchhand_core.checks.interference.interference_results`): each pair whose key a verified result-cache
    entry holds is judged from that entry's row and marked reused (:mod:`~benchhand_core.kernel.pair_cache`), unless
    the build is ``fresh`` or the pair's receipt row would pass the receipt's budget for reused results
    (:data:`~benchhand_core.kernel.pair_cache.REUSED_RECEIPT_MAX_BYTES`), and one request asks the kernel for the
    others. Every pair is judged with the current record, reused or not. A pair the kernel is asked is
    ``interference.not_run`` when there is no built assembly, a cancel came first, the request breaks its contract or
    the call gives no usable reply, and ``interference.timeout`` when the host stopped the request at its hook
    deadline (bead bhn-yxku6)."""
    request = _interference_request(built, call, interfaces)
    if isinstance(request, str):
        return interfering.not_run(subjects, request)
    asked, value = request
    keys = _pair_keys(built, value)
    budget = pair_cache.REUSED_RECEIPT_MAX_BYTES - pair_cache.receipt_bytes(built.reused_results)
    looked = (
        pair_cache.Looked() if keys is None or call.fresh else pair_cache.reused_rows(keys, asked, budget)
    )
    built.findings.extend(looked.findings)
    built.reused_results.extend(looked.receipt)
    instances = (
        built.scene.instances if built.scene is not None else ()
    )  # the request was made from the scene
    reused = [pair for pair in asked if pair in looked.rows]
    origins = {f"{one}+{other}": looked.origins[(one, other)] for one, other in reused}
    found = {
        each.subject: each.model_copy(update={"source": "reused", "reused_from": origins[each.subject]})
        for each in interfering.interference_results(
            reused, list(looked.rows.values()), instances, interfaces
        )
    }
    _stage_reused(call.stages, looked)
    remaining = [pair for pair in asked if pair not in looked.rows]
    if remaining:
        for each in _measured_pairs(kernel, built, call, (remaining, value, keys), interfaces):
            found[each.subject] = each
    return [found[f"{one}+{other}"] for one, other in asked]


def _stage_reused(clock: StageClock, looked: pair_cache.Looked) -> None:
    """One reused ``interference`` stage row of the pairs each earlier build gave, with 0 seconds."""
    by_origin: dict[tuple[str, str, str], int] = {}
    for origin in looked.origins.values():
        named = (origin.version, origin.version_commit, origin.job)
        by_origin[named] = by_origin.get(named, 0) + 1
    for (version, commit, job), count in by_origin.items():
        origin = {"version": version, "version_commit": commit, "job": job}
        clock.reused("interference", f"{count} pairs from the result cache", origin)


def _measured_pairs(
    kernel: InterferenceKernel,
    built: _Rows,
    call: BuildCall,
    asking: tuple[Sequence[tuple[str, str]], Mapping[str, Any], pair_cache.PairKeys | None],
    interfaces: Mapping[str, ProjectInterface],
) -> list[CheckResult]:
    """Send the one ``interference`` request of ``value``'s pairs among ``remaining``, judge each, and store the
    rows of a passing reply under ``keys``."""
    remaining, value, keys = asking
    subjects = [f"{one}+{other}" for one, other in remaining]
    folder = make_new_job_folder(built.job, INTERFERENCE_OUT)
    if isinstance(folder, Finding):
        return interfering.not_run(subjects, folder.message)
    wanted = {pair_cache.sorted_pair(pair) for pair in remaining}  # the request names each pair sorted
    subset = {**value, "pairs": [each for each in value["pairs"] if (each["a"], each["b"]) in wanted]}
    body = _with_features(
        built, subset, _inspect_input(INTERFERENCE_OUT, "features.json"), KernelInterferenceInput
    )
    if isinstance(body, str):
        return interfering.not_run(subjects, body)
    _inspection(built, interfering.CHECK, (each.pn for each in body.geometry), _press_parts(value))
    name = assembling_kernel(built.kernels)
    with call.stages.stage(
        "interference", f"{provider_of(name)} {len(remaining)} pairs", provider=provider_of(name)
    ):
        reply = kernel.interference(name, built.job.folder / INTERFERENCE_OUT, body)
    if reply.output is None and reply.finding is not None and reply.deadline_s is not None:
        passed = (reply.provider, reply.deadline_s, INTERFERENCE_OPERATION)
        return interfering.timed_out(subjects, *_deadline_passed(passed, reply.finding, "interference"))
    if reply.output is None:
        why = f"{reply.provider} gave no interference" + (
            f": {reply.finding.message}" if reply.finding else ""
        )
        return interfering.not_run(subjects, why)
    if keys is not None and reply.reply is not None:
        _store_pairs(built, keys, reply.reply, remaining)
    instances = built.scene.instances if built.scene is not None else ()
    return interfering.interference_results(remaining, reply.output.values.pairs, instances, interfaces)


def _pair_keys(built: _Rows, value: Mapping[str, Any]) -> pair_cache.PairKeys | None:
    """The key of each pair of the ``interference`` request ``value``, projected from it
    (:func:`~benchhand_core.kernel.pair_cache.pair_documents`), or None when the build reuses and stores no pair: no
    result cache, or an assembling kernel with no environment key or launch digest, whose lock changed or that the
    host launched in another environment than its key names."""
    reuse = built.reuse
    if reuse is None:
        return None
    name = assembling_kernel(built.kernels)
    runtime, provider = reuse.runtimes.get(name), provider_of(name)
    launch = reuse.launches.get(provider)
    if (
        runtime is None
        or runtime.key is None
        or launch is None
        or _pair_key_refused(built, provider, runtime.key)
    ):
        return None
    assembly = built.pinned.assembly.model
    joints = (assembly.joint or {}) if assembly is not None else {}
    chains = pair_cache.chains(joints, [each["occurrence"] for each in value["occurrences"]])
    documents = pair_cache.pair_documents(
        value,
        chains,
        _features_entries(built, _press_parts(value)),
        {"name": provider, "runtime_key": runtime.key, "launch": launch},
        reuse.benchhand_version,
    )
    return pair_cache.PairKeys(result_cache_of(reuse.cache), provider, runtime.key, documents)


def _pair_key_refused(built: _Rows, provider: str, runtime_key: str, *, storing: bool = False) -> bool:
    """Whether ``provider``'s lock no longer holds the bytes its key was resolved from, which the build then reports
    once, or the host launched it in another environment than ``runtime_key``: its pairs then key nothing. A lookup
    takes a provider this build hasn't launched yet, whose launch its admission holds (``ProviderHost.admit``), as
    a part lookup does; a store needs the one launch, of that environment, as a part store does
    (:func:`~benchhand_core.kernel.reuse.launch_mismatch`)."""
    assert built.reuse is not None  # the caller keys pairs only with a reuse
    stale = built.reuse.stale_lock(provider)
    if stale is not None:
        if stale not in built.findings:
            built.findings.append(stale)
        return True
    launched = _launch_record(built, provider)
    if launched is None or (not launched and not storing):
        return False
    return sorted(each.key.digest if each is not None else "" for each in launched) != [runtime_key]


def _store_pairs(
    built: _Rows, keys: pair_cache.PairKeys, reply: HookOutcome, remaining: Sequence[tuple[str, str]]
) -> None:
    """Store each row of ``reply`` of a pair among ``remaining`` under its key, once the reply's coverage is
    ``pass`` (:func:`~benchhand_core.kernel.result_cache.store_pairs`), and only while the assembling kernel's key
    still holds (:func:`_pair_key_refused`)."""
    if _pair_key_refused(built, keys.provider, keys.runtime_key, storing=True):
        return
    sorted_pairs = (pair_cache.sorted_pair(pair) for pair in remaining)
    documents = {pair: keys.documents[pair] for pair in sorted_pairs if pair in keys.documents}
    job = built.job
    try:
        produced = CheckResultReusedFrom(
            version=job.version, version_commit=str(job.version_commit), job=job.job_id
        )
    except ValidationError:  # a version or job no entry can name
        return
    stored = store_pairs(keys.cache, reply, documents, produced)
    built.findings.extend(pair_cache.store_findings(stored))


def _interference_request(
    built: _Rows, call: BuildCall, interfaces: Mapping[str, ProjectInterface]
) -> tuple[list[tuple[str, str]], dict[str, Any]] | str:
    """The pairs the scene holds and the interference request that names them, with each pair's press fits
    (:func:`~benchhand_core.checks.interference.surface_fits`) and no features file yet, or why there is none."""
    if built.assembly != "built" or built.scene is None:
        return "the build has no assembly built from every part, so it has no scene to check"
    if call.cancelled():
        return "the build was cancelled before its interference was measured"
    geometry = _geometry(built, built.scene)
    if isinstance(geometry, str):
        return geometry
    pairs = interfering.scene_pairs(built.scene.instances)
    if not pairs:
        return "the scene has no pair, or more pairs than one request holds"
    fits = interfering.surface_fits(built.scene.instances, interfaces, pairs)
    return pairs, interfering.interference_input(built.scene.instances, geometry, pairs, fits)


FEATURES_FORMAT = get_args(FeaturesDocument.model_fields["format"].annotation)[0]
"""The ``format`` of a ``store/features`` document, as the generated contract states it."""
INSPECT_INPUTS = "inspect-inputs"
"""The folder in the job directory where an inspection's input files are published, beside its ``outDir`` and never
in it: the host refuses a reply whose ``outDir`` holds a file the reply doesn't list (provider protocol §6), so a
features file there made every press fit's interference and sweep ``not_run`` (bead bhn-wbvdk)."""


def _inspect_input(stage: str, name: str) -> str:
    """The role in the job directory of the input file ``name`` of the inspection whose ``outDir`` is ``stage``."""
    return f"{INSPECT_INPUTS}/{stage}/{name}"


def _with_features[Request: (KernelInterferenceInput, KernelJointSweepInput)](
    built: _Rows, value: dict[str, Any], relative: str, model: type[Request]
) -> Request | str:
    """``value``, a request whose press fits name parts, validated against ``model`` with a features file that holds
    each named part's verified entry, published at ``relative`` in the job; or why it breaks its contract or can't
    be published. A part with no verified features document has no entry, so its fits don't resolve. A request that
    names no press fit gets no file."""
    document = _press_features(built, _press_parts(value))
    if document is not None:
        path = publish_in_job(built.job, relative, document)
        if isinstance(path, Finding):
            return path.message
        value = {**value, "features": {"path": str(path), "sha256": hashlib.sha256(document).hexdigest()}}
    try:
        return model.model_validate(value)
    except ValidationError as refusal:
        first = refusal.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"its request breaks the kernel's contract at {where}: {first['msg']}"


def _press_parts(value: Mapping[str, Any]) -> set[str]:
    """The part numbers of the occurrences a request's press fits name: an interference pair's ``fits`` or a sweep
    fit's ``surfaces``."""
    pn = {each["occurrence"]: each["pn"] for each in value["occurrences"]}
    named: set[str] = set()
    for pair in value.get("pairs") or []:
        if pair.get("fits"):
            named.update((pn[pair["a"]], pn[pair["b"]]))
    for fit in value.get("fits") or []:
        if "surfaces" in fit:
            named.update((pn[fit["a"]], pn[fit["b"]]))
    return named


def _press_features(built: _Rows, pns: Collection[str]) -> bytes | None:
    """One ``store/features`` document of each of ``pns``' verified entries, as sorted JSON, or None when ``pns`` is
    empty. A part whose document is missing or doesn't parse has no entry."""
    if not pns:
        return None
    document = {"format": FEATURES_FORMAT, "parts": _features_entries(built, pns)}
    return (json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def _features_entries(built: _Rows, pns: Collection[str]) -> dict[str, Any]:
    """The verified features entry of each of ``pns``, as JSON, by part number: what :func:`_press_features` sends
    and a pair's key holds. A part whose document is missing or doesn't parse has none."""
    parts: dict[str, Any] = {}
    for pn in sorted(pns):
        data = _features_of(built, pn)
        if data is None:
            continue
        try:
            entry = FeaturesDocument.model_validate_json(data, strict=True).parts.get(pn)
        except ValidationError:
            continue
        if entry is not None:
            parts[pn] = entry.model_dump(mode="json", exclude_none=True, by_alias=True)
    return parts


def _to_run(ran: ExpectedSet, check: str) -> bool:
    """Whether the set of a build that ran ``check`` has a pair of it to dispatch."""
    return any(pair.check == check for pair in ran.to_dispatch)


def _moved(
    port: Requests | None,
    built: _Rows,
    call: BuildCall,
    record: Record,
    checked: tuple[ExpectedSet, list[CheckResult]],
) -> tuple[ExpectedSet, list[CheckResult]]:
    """The expected set and the results of the sweep, with each motion case run and its ``motion.hold`` results kept
    in ``built.motion``, apart from the sweep's, until the final measurement credits them: as they are, with nothing
    asked of any provider, when the version has no case to run."""
    expected, swept = checked
    cases = (record.assembly.motion_case or []) if record.assembly is not None else []
    ran = expected.built(motion.CHECK)
    if not cases or not any(pair.check == motion.CHECK for pair in ran.to_dispatch):
        return expected, swept
    scene = _motion_scene(built, call, record)
    if isinstance(scene, MotionScene):
        built.declared = {
            each.pn: scene.declared[each.pn] for each in scene.instances if each.pn in scene.declared
        }
    built.motion = motion_results(
        cases,
        scene,
        port,
        lambda relative: make_new_job_folder(built.job, relative),
    )
    return ran, swept


def _motion_scene(built: _Rows, call: BuildCall, record: Record) -> MotionScene | str:
    """What the motion cases run over, from the record the build pinned and the geometry it verified, or why they
    can't run."""
    if built.assembly != "built" or built.scene is None:
        return "the build has no assembly built from every part, so it has no scene to run"
    if call.cancelled():
        return "the build was cancelled before its motion cases"
    density, estimated, declared = _part_masses(built, record.parts)
    geometry = {
        pn: {
            "pn": pn,
            "step": {"path": str(files.step), "sha256": files.step_sha256},
            "glb": {"path": str(files.glb), "sha256": files.glb_sha256},
            "source": files.source,
        }
        for pn, files in built.geometry.items()
    }
    joints = (record.assembly.joint or {}) if record.assembly is not None else {}
    requirements = built.pinned.requirements.model
    return MotionScene(joints, requirements, built.scene.instances, geometry, density, estimated, declared)


def _part_masses(
    built: _Rows, parts: Mapping[str, PartFile]
) -> tuple[dict[str, float], dict[str, float], dict[str, PartDeclaredMass]]:
    """Each part's density in g/cm^3, its own ``density_g_cm3`` where it states one, as the part contract and the
    FreeCAD document read it, else its material's; for each part whose solid mass is only an upper bound (an FDM
    part whose infill isn't stated as 100 %) and that declares no ``mass``, the fraction of it the part weighs at
    least; and each part's declared ``mass``, which the run uses as known (M6.9c)."""
    materials = built.pinned.materials.model
    densities = materials.root if materials is not None else {}
    density: dict[str, float] = {}
    estimated: dict[str, float] = {}
    declared: dict[str, PartDeclaredMass] = {}
    for pn, part in parts.items():
        entry = densities.get(part.material or "")
        if part.density_g_cm3 is not None:
            density[pn] = part.density_g_cm3
        elif entry is not None:
            density[pn] = entry.density_g_cm3
        if part.mass is not None:
            declared[pn] = part.mass
        elif mass_is_upper_bound(part):
            fdm = part.hints.fdm if part.hints is not None else None
            estimated[pn] = low_fraction(fdm.infill_pct if fdm is not None else None)
    return density, estimated, declared


def _sweep(
    kernel: SweepKernel,
    built: _Rows,
    call: BuildCall,
    table: tuple[Mapping[str, ProjectJoint], Mapping[str, ProjectInterface]],
) -> list[CheckResult]:
    """Send the one ``joint_sweep`` request over the scene the assembly was built from, and read its subjects; each
    side is ``sweep.not_run`` when there is no built assembly, a cancel came first, the request breaks its contract
    or the call gives no usable reply, and ``sweep.timeout`` when the host stopped the sweep at its hook deadline."""
    joints, interfaces = table
    if built.assembly != "built" or built.scene is None:
        why = "the build has no assembly built from every part, so it has no scene to pose"
        return sweeping.not_run(joints, why)
    if call.cancelled():
        return sweeping.not_run(joints, "the build was cancelled before its sweep")
    value = _sweep_request(built, built.scene, joints, interfaces)
    if isinstance(value, str):
        return sweeping.not_run(joints, value)
    folder = make_new_job_folder(built.job, SWEEP_OUT)
    if isinstance(folder, Finding):
        return sweeping.not_run(joints, folder.message, {"code": folder.code})
    request = _with_features(built, value, _inspect_input(SWEEP_OUT, "features.json"), KernelJointSweepInput)
    if isinstance(request, str):
        return sweeping.not_run(joints, request)
    _inspection(built, sweeping.CHECK, (each.pn for each in request.geometry), _press_parts(value))
    reply = kernel.sweep(built.job.folder / SWEEP_OUT, request)
    if reply.output is None:
        finding = reply.finding
        if finding is None:
            return sweeping.not_run(joints, f"{reply.provider} gave no sweep")
        if (
            reply.deadline_s is not None
        ):  # the host stopped it at its deadline: a timeout, not a sweep not run
            built.served.add(reply.provider)
            return _past_deadline(joints, reply.provider, reply.deadline_s, finding)
        why = f"{reply.provider} gave no sweep: {finding.message}"
        return sweeping.not_run(joints, why, {"code": finding.code})
    built.served.add(reply.provider)
    return sweeping.sweep_results(joints, reply.output.values.subjects, request.fits or ())


def _past_deadline(
    joints: Mapping[str, ProjectJoint], provider: str, seconds: float, finding: Finding
) -> list[CheckResult]:
    """Each side ``sweep.timeout`` because the host stopped the sweep at its hook deadline of ``seconds`` (bead
    bhn-kfh1w), as the call's ``finding`` says (:func:`_deadline_passed`)."""
    passed = (provider, seconds, SWEEP_OPERATION)
    return sweeping.timed_out(joints, *_deadline_passed(passed, finding, "sweep, so the side isn't judged"))


def _deadline_passed(
    passed: tuple[str, float, str], finding: Finding, gave: str
) -> tuple[str, dict[str, Any]]:
    """Why a ``kernel/inspect`` request the host stopped at its hook deadline gave no ``gave``, and the report of it
    (beads bhn-kfh1w, bhn-yxku6). ``passed`` is the provider, the deadline's seconds and the operation asked, and
    ``finding`` the call's. The message opens with the operation, the provider, the hook, the deadline and the
    ``benchhand.toml`` key that raises it, and ends with the tail of the provider's standard error the finding kept;
    the report holds them, but the tail."""
    provider, seconds, operation = passed
    advice = deadline_advice(provider, SWEEP_HOOK, seconds, operation)
    report = {
        "code": finding.code,
        "provider": provider,
        "hook": SWEEP_HOOK,
        "operation": operation,
        "deadline_s": seconds,
        "setting": f"{provider}:{SWEEP_HOOK}",
    }
    return f"{advice}. {provider} gave no {gave}{stderr_note_of(finding.message)}", report


def _geometry(built: _Rows, scene: Built) -> list[dict[str, Any]] | str:
    """The verified geometry of each part the scene places, as the ``kernel/inspect`` requests carry it, or why
    there is none."""
    geometry = []
    for pn in sorted({each.pn for each in scene.instances}):
        files = built.geometry.get(pn)
        if files is None:
            return f"the scene places {pn}, which has no verified geometry in this build"
        geometry.append(_geometry_row(pn, files))
    return geometry


def _geometry_row(pn: str, files: PartFiles) -> dict[str, Any]:
    """One part's verified geometry as the ``kernel/inspect`` requests carry it."""
    return {
        "pn": pn,
        "step": {"path": str(files.step), "sha256": files.step_sha256},
        "glb": {"path": str(files.glb), "sha256": files.glb_sha256},
        "source": files.source,
    }


def _mounts(
    kernel: MountKernel, built: _Rows, call: BuildCall, joints: Mapping[str, ProjectJoint]
) -> list[CheckResult]:
    """Send the one ``mount_distance`` request over the scene the assembly was built from, and judge each mount
    the record declares (:func:`~benchhand_core.checks.mount.mount_results`); each is ``mount.unmeasured`` when
    there is no built assembly, a cancel came first, the request breaks its contract or the call gives no usable
    reply, and ``mount.timeout`` when the host stopped the request at its hook deadline (bead bhn-yxku6). A joint
    that declares no mount is no mount here."""
    declared = mounting.mounts_of(joints)
    if not declared:
        return []
    request = _mount_request(built, call, declared)
    if isinstance(request, str):
        return mounting.not_measured(declared, request)
    folder = make_new_job_folder(built.job, MOUNT_OUT)
    if isinstance(folder, Finding):
        return mounting.not_measured(declared, folder.message, {"code": folder.code})
    _inspection(built, mounting.CHECK, (each.pn for each in request.geometry))
    reply = kernel.mount(assembling_kernel(built.kernels), built.job.folder / MOUNT_OUT, request)
    if reply.output is None:
        finding = reply.finding
        if finding is None:
            return mounting.not_measured(declared, f"{reply.provider} gave no mount distance")
        if reply.deadline_s is not None:
            passed = (reply.provider, reply.deadline_s, MOUNT_OPERATION)
            return mounting.timed_out(declared, *_deadline_passed(passed, finding, "mount distance"))
        why = f"{reply.provider} gave no mount distance: {finding.message}"
        return mounting.not_measured(declared, why, {"code": finding.code})
    instances = (
        built.scene.instances if built.scene is not None else ()
    )  # the request was made from the scene
    return mounting.mount_results(declared, reply.output.values.mounts, instances)


def _mount_request(
    built: _Rows, call: BuildCall, declared: Sequence[mounting.Mount]
) -> KernelMountDistanceInput | str:
    """The mount distance's request over the scene the assembly was built from, or why there is none."""
    if built.assembly != "built" or built.scene is None:
        return "the build has no assembly built from every part, so it has no scene to measure"
    if call.cancelled():
        return "the build was cancelled before its mounts were measured"
    geometry = _geometry(built, built.scene)
    if isinstance(geometry, str):
        return geometry
    asked = mounting.mount_input(declared, built.scene.instances, geometry)
    if asked is None:
        return "no mount has both of its sides in the scene, so none is measured"
    try:
        return KernelMountDistanceInput.model_validate(asked)
    except ValidationError as refusal:
        first = refusal.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"its request breaks the kernel's contract at {where}: {first['msg']}"


def _reaches(kernel: ReachKernel, built: _Rows, call: BuildCall, expected: ExpectedSet) -> list[CheckResult]:
    """One ``assembly.tool_reach`` result for each step the set expects it of, in its order (:mod:`benchhand_core.checks.
    reach`): the one ``tool_reach`` request over the scene the assembly was built from, with each step's state from the
    record the build pinned. A step the plan doesn't give is ``reach.not_run``, as every step is while there is no built
    assembly, a cancel came first, the request breaks its contract or the call gives no usable reply; it is
    ``reach.timeout`` when the host stopped the request at its hook deadline (bead bhn-yxku6)."""
    plan = reach_plan(built.pinned)
    given = {} if isinstance(plan, str) else {each.step: each for each in plan}
    gap = plan if isinstance(plan, str) else "the project's steps give it no tool access to ask"
    declared = set(reach_subjects(built.pinned.assembly.model))
    steps = [
        given.get(pair.subject)
        or reaching.StepReach(pair.subject, (reaching.Doubt("its tools", reaching.NOT_RUN, gap),))
        for pair in expected.to_dispatch
        if pair.check == reaching.CHECK and pair.subject in declared
    ]
    if not steps:
        return []
    if built.assembly != "built" or built.scene is None:
        return reaching.not_run(
            steps, "the build has no assembly built from every part, so it has no scene to reach in"
        )
    if call.cancelled():
        return reaching.not_run(steps, "the build was cancelled before its tool reaches")
    instances = built.scene.instances
    geometry = {pn: _geometry_row(pn, files) for pn, files in built.geometry.items()}
    asked = reaching.ask(steps, instances, geometry)
    if asked.request is None:
        return reaching.reach_results(asked, (None, "no tool access of it can be asked"), instances)
    output, why, deadline = _reach_sent(kernel, built, asked)
    return reaching.reach_results(asked, (output, why), instances, deadline=deadline)


def _insertions(
    kernel: ReachKernel, built: _Rows, call: BuildCall, expected: ExpectedSet
) -> list[CheckResult]:
    """One ``assembly.insertion_access`` result for each step the set expects it of, in its order
    (:mod:`benchhand_core.checks.insertion`): one ``tool_reach`` request, in its own ``insertion/`` folder, that sweeps
    each inserted part along its step's direction over the scene the assembly was built from, with each step's state
    from the record the build pinned. A step the plan doesn't give is ``insertion.not_run``, as every step is while
    there is no built assembly, a cancel came first, the request breaks its contract or the call gives no usable
    reply, and ``insertion.timeout`` when the host stopped the request at its hook deadline (bead bhn-yxku6)."""
    plan = insertion_plan(built.pinned)
    given = {} if isinstance(plan, str) else {each.step: each for each in plan}
    gap = plan if isinstance(plan, str) else "the project's steps give it no insertion to sweep"
    declared = set(installing_subjects(built.pinned.assembly))
    steps = [
        given.get(pair.subject)
        or reaching.StepReach(pair.subject, (reaching.Doubt("its part", inserting.NOT_RUN, gap),))
        for pair in expected.to_dispatch
        if pair.check == inserting.CHECK and pair.subject in declared
    ]
    if not steps:
        return []
    if built.assembly != "built" or built.scene is None:
        return reaching.not_run(
            steps,
            "the build has no assembly built from every part, so it has no scene to sweep in",
            insertion=True,
        )
    if call.cancelled():
        return reaching.not_run(steps, "the build was cancelled before its insertion paths", insertion=True)
    instances = built.scene.instances
    steps = inserting.with_travel(steps, instances, built.bounds)
    geometry = {pn: _geometry_row(pn, files) for pn, files in built.geometry.items()}
    asked = reaching.ask(steps, instances, geometry, insertion=True)
    if asked.request is None:
        return reaching.reach_results(
            asked, (None, "no insertion of it can be swept"), instances, insertion=True
        )
    output, why, deadline = _reach_sent(
        kernel, built, asked, (INSERTION_OUT, inserting.CHECK, "insertion path")
    )
    return reaching.reach_results(asked, (output, why), instances, insertion=True, deadline=deadline)


def _reach_sent(
    kernel: ReachKernel,
    built: _Rows,
    asked: reaching.Asked,
    where: tuple[str, str, str] = (REACH_OUT, reaching.CHECK, "tool reach"),
) -> tuple[KernelToolReachOutput | None, str, dict[str, Any] | None]:
    """The kernel's output for ``asked``'s request, or None and why there is none, with the report of the hook
    deadline the host stopped it at when that is why (:func:`_deadline_passed`), else None. ``where`` is the
    request's folder in the job directory, the check it answers and what the reply gives."""
    out, check, noun = where
    try:
        request = KernelToolReachInput.model_validate(asked.request)
    except ValidationError as refusal:
        first = refusal.errors()[0]
        at = ".".join(str(part) for part in first["loc"])
        return None, f"its request breaks the kernel's contract at {at}: {first['msg']}", None
    folder = make_new_job_folder(built.job, out)
    if isinstance(folder, Finding):
        return None, folder.message, None
    _inspection(built, check, (each.pn for each in request.geometry))
    reply = kernel.reach(assembling_kernel(built.kernels), built.job.folder / out, request)
    if reply.output is None and reply.finding is not None and reply.deadline_s is not None:
        built.served.add(reply.provider)  # it ran, as a swept joint's timeout does
        return None, *_deadline_passed(
            (reply.provider, reply.deadline_s, REACH_OPERATION), reply.finding, noun
        )
    if reply.output is None:
        found = reply.finding.message if reply.finding is not None else "no output"
        return None, f"{reply.provider} gave no {noun}: {found}", None
    built.served.add(reply.provider)
    return reply.output, "", None


def _sweep_request(
    built: _Rows,
    scene: Built,
    joints: Mapping[str, ProjectJoint],
    interfaces: Mapping[str, ProjectInterface],
) -> dict[str, Any] | str:
    """The sweep's request with the verified geometry of each part the scene places and no features file yet, or why
    there is none."""
    geometry = _geometry(built, scene)
    if isinstance(geometry, str):
        return geometry
    return sweeping.sweep_input(joints, scene.instances, interfaces, geometry)


def _plan_sheets(call: BuildCall, built: _Rows, record: Record) -> tuple[PlannedOutput, ...]:
    """Plan the part sheets before any stage is sent, from the record the build read once and its pinned
    ``interfaces.toml``, judged as it is, when the call draws sheets
    (:func:`~benchhand_core.kernel.sheet_stage.plan_sheets`)."""
    if call.sheets is None:
        return ()
    job, pinned = built.job, built.pinned
    product = (pinned.settings.model, _materials_of(pinned))
    built.sheets = plan_sheets(record, pinned.interfaces, product, (job.version, job.committed))
    return built.sheets.outputs


def _draw_sheets(call: BuildCall, built: _Rows) -> bool:
    """Draw, paint and publish each planned sheet from its part's published STEP and verified features, built or
    reused; the providers that answered count as served, and each refusal's findings are the build's. Whether it had a sheet to draw."""
    if call.sheets is None or not built.sheets.planned:
        return False
    sources = {
        pn: SheetPart((built.job.folder / built.steps[pn][0], built.steps[pn][1]), _features_of(built, pn))
        for pn in built.sheets.planned
        if built.rows.get(pn, {}).get("state") in DONE and pn in built.steps
    }
    draw_sheets(call.sheets, built.sheets, built.job, (sources, call.cancelled))
    built.served |= built.sheets.served
    built.findings.extend(built.sheets.findings)
    return bool(sources)


def _without_withdrawn_sheets(plan: tuple[PlannedOutput, ...], built: _Rows) -> tuple[PlannedOutput, ...]:
    """The plan without the PDF of each sheet the kernel can't draw (``drawing.unsupported``), which no build of
    this table writes."""
    withdrawn = {sheet_role(pn) for pn in built.sheets.withdrawn}
    return tuple(each for each in plan if each.role not in withdrawn) if withdrawn else plan


def _features_of(built: _Rows, pn: str) -> bytes | None:
    features = built.analysis.get(pn, (None, None, None))[1]
    return None if features is None else features.data


def _plan_document(call: BuildCall, built: _Rows) -> None:
    """Plan the project's FreeCAD document, before any stage is sent, for a build of every part of a version with
    an assembly, as the build read its files: its role is named after the project path the version's manifest
    recorded (C-45), or at its repository's root its id or title (D12, bead bhn-mwgjv). One with neither has none,
    and a warning says why; so does a host where no supported FreeCAD serves the hook (``fcstd.freecad_missing``)."""
    if call.parts is not None or not isinstance(built.assembly_source, dict) or not built.assembly_source:
        return
    assert call.document is not None  # the caller plans only with an exporter
    project = document_name(built.job.project_path, built.pinned.settings.model)
    if project is None:
        why = (
            "the project was saved at its repository's root, and its benchhand.toml has no [project] id or title "
            "to name its document"
        )
        message = f"the build has no FreeCAD document: {why}"
        built.document_gap = warning(DOCUMENT_REFUSED, KERNEL_OUT, message, subject=PROJECT)
        built.findings.append(built.document_gap)
        return
    too_long = document_name_refusal(project)
    if too_long is not None:
        built.document_gap = warning(
            DOCUMENT_REFUSED, KERNEL_OUT, f"the build has no FreeCAD document: {too_long}", subject=PROJECT
        )
        built.findings.append(built.document_gap)
        return
    unserved = call.document.unserved()
    if unserved is not None:
        built.document_gap = freecad_missing(unserved)
        built.findings.append(built.document_gap)
        return
    built.document_role = document_role(project)


def _document_plan(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The project's FreeCAD document, when the build plans one: one output of the project."""
    return () if built.document_role is None else (PlannedOutput(built.document_role, PROJECT),)


def _document(document: DocumentExport, built: _Rows, call: BuildCall) -> bool:
    """The planned FreeCAD document (:mod:`~benchhand_core.kernel.document_stage`) of a build whose assembly is
    built: published at its role only when its reply is credited. A scene the record can't give, or a request the
    host couldn't send, is a warning; a reply to a request that was sent that isn't credited fails the build. Whether a request
    was made."""
    role = built.document_role
    if role is None or built.assembly != "built" or call.cancelled():
        return False
    found = _exported_document(document, built, role)
    if isinstance(found, Finding):
        if found.severity.value == "error":
            built.document_error = found
        else:
            built.document_gap = found
            built.findings.append(found)
        return True
    published = _publish_document(built.job, role, found.data)
    if isinstance(published, Finding):
        built.document_error = published
        return True
    built.producers[role] = DOCUMENT_PROVIDER
    built.served.add(DOCUMENT_PROVIDER)
    built.fcstd = (found.sha256, found.size)
    return True


def _exported_document(document: DocumentExport, built: _Rows, role: str) -> VerifiedArtifact | Finding:
    """The scene and the expected tree from the record the build read once and each part's verified record and
    STEP, the request in a new ``document/`` folder, and the credited document of its reply, or the finding that
    says why there is none."""
    job = built.job
    project = document_name(job.project_path, built.pinned.settings.model)
    assert project is not None  # the role is planned only for a project with a name
    steps = {pn: job.folder / step_role for pn, (step_role, _) in built.steps.items()}
    scene = document_input(built.pinned, project, (job.version, str(job.version_commit)), steps)
    if isinstance(scene, Finding):
        return scene
    digests = {pn: sha256 for pn, (_, sha256) in built.steps.items()}
    expected = expected_tree(scene, built.records, digests)
    if isinstance(expected, Finding):
        return expected
    out_dir = make_new_job_folder(job, DOCUMENT_OUT)
    if isinstance(out_dir, Finding):
        return out_dir
    return exported(DocumentRequest(role, out_dir, expected), document.export_document(out_dir, scene))


def _publish_document(job: Job, role: str, data: bytes) -> Path | Finding:
    """Publish the credited document at ``role``, create-only; an entry already there, such as a link or another
    writer's file, is ``build.path_refused`` and stays as it was."""
    try:
        return publish_in_job(job, role, data)
    except FileExistsError:
        message = f"{role} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, role, message, subject=PROJECT)


def _record_part(pn: str, step: tuple[KernelName, VerifiedArtifact], provider: str, built: _Rows) -> None:
    """Record ``pn`` built from its verified STEP, published as its role when it is a made part; a part of the
    scene keeps its STEP in the kernel's folder, since the plan has a role only for a made part. Either way that
    STEP is the part's evidence: it is measured with the plan and listed in the receipt."""
    name, artifact = step
    role = f"{STEP_ROLE}/{pn}.step" if pn in built.made else f"{KERNEL_OUT}/{name.value}/{artifact.name}"
    if pn in built.made:
        published = publish_in_job(built.job, role, artifact.data)
        if isinstance(published, Finding):
            built.fail(pn, published.code, published.message)
            return
    built.producers[role] = provider
    built.steps.setdefault(pn, (role, artifact.sha256))
    built.rows[pn] = {"pn": pn, "state": "built"}


def _record_features(
    pn: str, features: tuple[KernelName, VerifiedArtifact | None], provider: str, built: _Rows
) -> None:
    """Keep the role and verified sha256 of the features document of ``pn``, built, where its kernel wrote it: no
    release output, but what a later reader of the part's features, such as a topology run, is held to. It is
    measured with the plan and listed in the receipt."""
    name, artifact = features
    if artifact is None or built.rows.get(pn, {}).get("state") != "built":
        return
    role = f"{KERNEL_OUT}/{name.value}/{artifact.name}"
    built.producers[role] = provider
    built.features.setdefault(pn, (role, artifact.sha256))


def _finish(
    call: BuildCall,
    built: _Rows,
    checked: tuple[ExpectedSet, Sequence[PlannedOutput], Sequence[CheckResult]],
    recorded: tuple[Record, Sequence[str] | None],
) -> BuildDone | Finding:
    """The checks and the receipt of the parts ``built``: one measurement of the outputs planned before dispatch,
    ``checks.json`` from it and the sweep's results, then ``receipt.json`` last, from the same measurement.
    ``checked`` holds the expected set, the planned outputs and the sweep's results; ``recorded`` the record and the
    order of the parts asked."""
    job = built.job
    expected, plan, swept = checked
    plan = (*plan, *_image_outputs(built), *built.plates.planned)
    record, order = recorded
    if built.fea is not None:
        expected = expected.built(STRENGTH).built(STIFFNESS)
    if built.sheets.ran:
        expected = expected.built(SHEET_CHECK).built(LIMIT_CHECK)
    _documents(call, built, expected, swept)
    _lock(built)
    extra = (
        *_scene_steps(built),
        *_features(built),
        *_fresh_glbs(built),
        *_manufacture_steps(built),
        *_reused_files(built),
        *_assembly_scene(built),
    )
    taken = _measured(job, (*plan, *extra))
    if isinstance(taken, Finding):
        return taken
    _changed_steps(taken, built)
    _changed_reused(taken, built)
    _changed_assembly(taken, built)
    _changed_documents(taken, built)
    _changed_fcstd(taken, built)
    measured = _verified(taken, built)
    _lose(built, _first_lost(taken, built))
    drifted = drift_check(
        call.drift,
        expected,
        BuiltParts(job, built.rows, built.parts, built.steps, built.geometry, built.lock),
    )
    expected = drifted.expected
    built.findings.extend(drifted.findings)
    present = outputs_present(plan, None, built.process.unplanned, measured=measured[: len(plan)])
    matched = match(
        expected,
        [
            present,
            *swept,
            *_credited_process(built, measured),
            *_credited_core(built),
            *_credited_fea(built, record),
            *_credited_motion(built),
            *drifted.results,
            *credited(built.sheets, measured, _kept(built)),
            *_document_check(built),
        ],
    )
    present = _presenting(built, expected, plan)
    first = _first_checks(job, built, (matched.results, measured, present))
    if isinstance(first, Finding):
        return first
    published, measured, data = first
    before = built.assembly_error
    stopped = _settled(call, built, (expected, measured, data))
    if isinstance(stopped, Finding) and stopped.code == "build.path_refused":
        return stopped
    late = (published, present(measured))
    results = _late_withdrawn(job, built, late, _late_change(stopped, before, built))
    if isinstance(results, Finding):
        return results
    findings = [*built.findings, *_missing(results), *_readback_unavailable(results)]
    rows = tuple(built.rows[pn] for pn in _ordered(built.rows, order))
    errors = _errors(built, order, stopped)
    failed = (
        stopped is not None
        or built.assembly_error is not None
        or built.documents.error is not None
        or built.document_error is not None
    )
    planned = tuple(each.role for each in plan)
    return BuildDone(
        job, call.job_id, rows, results, tuple(findings), errors, failed, built.assembly, planned=planned
    )


def _first_checks(
    job: Job,
    built: _Rows,
    checked: tuple[tuple[CheckResult, ...], tuple[Measured, ...], Callable[[Sequence[Measured]], _Present]],
) -> tuple[tuple[CheckResult, ...], tuple[Measured, ...], bytes] | Finding:
    """Publish ``checks.json`` of the ``checked`` results as the measurement leaves them, and give them with its bytes
    (bead bhn-lv50v): each result judged from a file the measurement found missing or other than its verified bytes
    is withdrawn first, and the report rendered again when it holds one (:func:`_corrected`), so no surface credits a
    row the build can't vouch for. ``checked`` holds the results, the measurement and ``outputs_present`` of a
    measurement; each file of the report put again is measured again in its place, so the receipt names the bytes
    put. The refusal of either write, or of a report that can't be rendered again, after ``checks.json`` says so."""
    results, measured, present = checked
    found, outcome = _corrected(
        built, (results, present(measured)), None, (_MEASURED_LOST, (), _first_documents)
    )
    if outcome is not None and outcome.published:
        again = _remeasured(job, measured, outcome.published, built)
        if isinstance(again, Finding):
            return again
        measured = again
    data = _checks_bytes(job, found, built.declared)
    if isinstance(data, Finding):
        return data
    written = publish_in_job(job, CHECKS_FILE, data)
    if isinstance(written, Finding):
        return written
    if outcome is not None and outcome.error is not None:
        return outcome.error
    return found, measured, data


def _presenting(
    built: _Rows, expected: ExpectedSet, plan: Sequence[PlannedOutput]
) -> Callable[[Sequence[Measured]], _Present]:
    """``outputs_present`` as a recheck leaves it (:func:`_late_present`), over a measurement of ``plan``."""
    return lambda measured: partial(_late_present, built, expected, plan, measured)


def _remeasured(
    job: Job, measured: tuple[Measured, ...], roles: Collection[str], built: _Rows
) -> tuple[Measured, ...] | Finding:
    """``measured`` with each output at one of ``roles`` measured again, as :func:`_verified` counts it."""
    again = _measure_now(job, [each.output for each in measured if each.output.role in roles])
    if isinstance(again, Finding):
        return again
    found = {each.output.role: each for each in _verified(again, built)}
    return tuple(found.get(each.output.role, each) for each in measured)


def _checks_bytes(
    job: Job, results: Sequence[CheckResult], declared: Mapping[str, PartDeclaredMass]
) -> bytes | Finding:
    """The ``checks.json`` bytes of ``results``, with each declared mass a ``motion.hold`` result names listed once
    (bead bhn-vxfcy), or ``build.checks_too_large`` when they are past the bytes the evidence reader reads: nothing
    of a source or a result is cut to fit, so the build fails instead (PR #1367 review r1, P2). The document is
    checked against the published ``store/checks`` schema, which the generated model leaves the ``if`` and
    ``dependentRequired`` of out of, so a ``limit`` with no ``measured`` never reaches disk: it is
    ``build.checks_invalid`` instead (bead bhn-fl8jn)."""
    document: dict[str, Any] = {
        "format": CHECKS_FORMAT,
        "version_commit": str(job.version_commit),
        "checks": list(results),
    }
    rows = motion.declared_rows(results, declared)
    if rows:
        document["declared_mass"] = rows
    checks = BuildChecks.model_validate(document)
    wire = checks.model_dump(mode="json", by_alias=True, exclude_none=True)
    found = violations(CHECKS_SCHEMA, wire)
    if found:
        first = found[0]
        message = f"the build's checks break their contract at {first.pointer or '/'}: {breach_reason(first)}"
        return error(CHECKS_INVALID, CHECKS_FILE, message, pointer=first.pointer or None, subject=PROJECT)
    data = canonical_json(wire)
    return checks_too_large(CHECKS_FILE, data) or data


def _late_change(stopped: Finding | None, before: Finding | None, built: _Rows) -> Finding | None:
    """What the recheck after ``checks.json`` found changed: the ``build.output_changed`` that withheld the
    receipt, or the assembly's error it set where there was ``before`` none. None when it found nothing."""
    if isinstance(stopped, Finding) and stopped.code == OUTPUT_CHANGED:
        return stopped
    if before is None and built.assembly_error is not None:
        return built.assembly_error
    return None


def _late_withdrawn(
    job: Job,
    built: _Rows,
    checked: tuple[tuple[CheckResult, ...], _Present],
    changed: Finding | None,
) -> tuple[CheckResult, ...] | Finding:
    """The ``checked`` results, or, when the recheck after ``checks.json`` found an output removed or replaced, or
    ``changed`` names one (PR #1271 delta review, P0), each result judged from a file it found so, but a failure or a
    declared exemption (:func:`_late_result`), unknown with
    ``build.output_changed`` and no ``measured`` (:func:`_judged_from`, bead bhn-802iz), ``outputs_present`` as
    ``present`` gives it again with each planned role found so counted as missing (PR #1406 delta review, P0), and
    ``checks.json`` rewritten to match, so none of them holds a pass from files the build no longer vouches for. The
    build has withheld its receipt by then, so no receipt names the first bytes. The report the build published
    (bead bhn-vuawl) is retired first, whole, then rendered again, and only then is the corrected ``checks.json``
    written, with ``outputs_present`` following what is on disk: a report file that wasn't put again counts as
    missing and a file that was carries its new digest (PR #1489 delta review, P0). A kill before the rewrite leaves
    the first ``checks.json`` and no report. ``build.path_refused`` when a rewrite can't be made, or the refusal of
    a report that can't be rendered again, after ``checks.json`` says so."""
    results = checked[0]
    found, outcome = _corrected(built, checked, changed, (_LATE_LOST, results, _late_documents))
    if found == results:
        return results
    data = _checks_bytes(job, found, built.declared)
    if isinstance(data, Finding):
        return data
    written = replace_in_job(job, CHECKS_FILE, data)
    if isinstance(written, Finding):
        return written
    return outcome.error if outcome is not None and outcome.error is not None else found


def _corrected(
    built: _Rows,
    checked: tuple[tuple[CheckResult, ...], _Present],
    changed: Finding | None,
    how: _How,
) -> tuple[tuple[CheckResult, ...], Documents | None]:
    """The ``checked`` results with each judged from a file of the build's one loss map (``_Rows.late_changed``)
    withdrawn, ``how`` saying when it was lost, ``outputs_present`` as ``present`` gives it again, and, when anything
    was lost, the report rendered again with each result that isn't as in the results ``how`` gives too: none at the
    measurement, since the report was rendered before it, and the ones published after it. The results, and what
    the rewrite put, or None."""
    results, present = checked
    when, before, documents = how
    lost = _late_lost(built, changed)
    found = results
    if lost:
        judged = _judged_from(built, results, frozenset(lost))
        found = tuple(
            _late_result(each, judged.get((each.check, each.subject), frozenset()), lost, when)
            for each in results
        )
    rewrite = _late_rewrite(built, before, found)
    outcome = None if rewrite is None else documents(built, rewrite)
    gone = () if outcome is None else sorted(set(outcome.roles).difference(outcome.published))
    fresh = outcome.published if outcome is not None else {}
    return _with_present(found, present((gone, fresh))), outcome


_How = tuple[str, Sequence[CheckResult], Callable[[_Rows, tuple[DocumentInputs, list[str]]], Documents]]
"""How :func:`_corrected` corrects: what a withdrawn result says of its file, the results a result of the report is
compared to, none at the measurement and the ones ``checks.json`` holds after it, and what puts the report again."""
_MEASURED_LOST = "isn't the verified file the build measured"
_LATE_LOST = "was removed or replaced after the build measured it"
"""How a withdrawn result's file was lost: at the measurement, or after it (:func:`_late_result`)."""


def _lose(built: _Rows, outputs: Iterable[PlannedOutput]) -> None:
    """Add each of ``outputs`` to the build's one map of files lost since they were verified or measured
    (``_Rows.late_changed``, bead bhn-lv50v): the measurement's, each recheck's and the one after the commit gate
    all add to it, and none replaces another's."""
    found = {each.role: each for each in built.late_changed}
    for each in outputs:
        found.setdefault(each.role, each)
    built.late_changed = tuple(found.values())


def _first_lost(measured: Sequence[Measured], built: _Rows) -> list[PlannedOutput]:
    """Each part's or assembly's file the measurement found missing or other than the bytes its kernel or its
    part-cache entry gave."""
    verified = _verified_files(built) | {role: sha256 for role, (_, sha256) in built.reused.items()}
    return [
        each.output
        for each in measured
        if each.output.role in verified
        and (each.found is None or each.found.get("sha256") != verified[each.output.role])
    ]


_Rewritten = tuple[Sequence[str], Mapping[str, tuple[str, int]]]
_Present = Callable[[_Rewritten], CheckResult | None]
"""``outputs_present`` as the late recheck leaves it, given the report roles the rewrite took away and didn't put
again, and the sha256 and size of each it put: None when it is as measured."""


def _with_present(results: tuple[CheckResult, ...], present: CheckResult | None) -> tuple[CheckResult, ...]:
    """``results`` with ``present`` in place of the ``outputs_present`` they hold, when there is one."""
    if present is None:
        return results
    key = (present.check, present.subject)
    return tuple(present if (each.check, each.subject) == key else each for each in results)


def _late_present(
    built: _Rows,
    expected: ExpectedSet,
    plan: Sequence[PlannedOutput],
    measured: Sequence[Measured],
    rewritten: _Rewritten = ((), {}),
) -> CheckResult | None:
    """``outputs_present`` from ``measured`` with each planned role the late recheck found removed or replaced, and
    each of the ``gone`` report roles the rewrite took away and didn't put again, counted as missing, as ``expected``
    settles it, each role in ``fresh`` with the sha256 and size it was put again with, or None when none of them
    changes it."""
    gone, new = rewritten
    changed = _lost_roles(built).union(gone)
    taken = measured[: len(plan)]
    roles = {each.output.role for each in taken}
    if not changed.intersection(roles) and not set(new).intersection(roles):
        return None
    lost = [_late_measured(each, changed, new) for each in taken]
    present = outputs_present(plan, None, built.process.unplanned, measured=lost)
    key = (present.check, present.subject)
    return next(
        (each for each in match(expected, [present]).results if (each.check, each.subject) == key), None
    )


def _late_measured(each: Measured, changed: frozenset[str], fresh: Mapping[str, tuple[str, int]]) -> Measured:
    """``each`` as the late recheck leaves it: not found when its role is in ``changed``, with the digest and size
    it was put again with when it is in ``fresh``."""
    role = each.output.role
    if role in changed:
        return Measured(each.output, None)
    if role in fresh and each.found is not None:
        digest, size = fresh[role]
        return replace(each, found={**each.found, "sha256": digest, "size": size})
    return each


def _late_lost(built: _Rows, changed: Finding | None) -> tuple[str, ...]:
    """The role of each file the late recheck found removed or replaced, the one ``changed`` names first, such as a
    file of the assembly a build due no receipt rechecked on its own: what a withdrawal names."""
    first = () if changed is None or changed.path is None else (changed.path,)
    return (*first, *sorted(_lost_roles(built).difference(first)))


def _judged_from(
    built: _Rows, results: Sequence[CheckResult], lost: frozenset[str]
) -> dict[tuple[str, str], frozenset[str]]:
    """The files among ``lost`` each result was judged from, by its check and subject (bead bhn-802iz), the one map
    every late withdrawal reads. A core result's are every file of each part it was judged from (PR #1440 review
    r1, P0); each ``motion.hold`` result's every one, since its cases ran over the whole scene; a result any process
    plugin gave, or an FEA result, its part's STEP, manufacturing STEP, features document and reused files
    (:func:`_part_inputs`), with a print file for ``fdm.print_readback`` (PR #1429 review r1, P0) and a cut file for
    ``sheet.unfold`` (PR #1466 review r1, P0), so a new plugin's results are withdrawn with its part's; a drawn
    sheet's and its limits' its PDF and its part's inputs (PR #1406 review r1, P0); ``cad.document``'s the FreeCAD
    document (PR #1470 review r1, P0); a result of the joint sweep, the mount distances or the tool reach the STEP
    and GLB of each part its request carried, the features documents it resolved press fits from and the assembly's
    files (:func:`_inspected_files`, PR #1489 review r1, P0; bead bhn-lv50v), the interference's too; a part's
    ``fdm.print_readback`` on a print plate its plate's 3MF and STEP and its own print files (:func:`_plate_files`,
    PR #1472 review r1, P0)."""
    found: dict[tuple[str, str], set[str]] = {}
    families = (
        _core_files(built),
        (((each.check, each.subject), lost) for each in built.motion or ()),
        _process_files(built),
        _sheet_files(built, results),
        _document_files(built, results),
        _inspected_files(built, results),
        _plate_files(built, results),
    )
    for family in families:
        for key, roles in family:
            found.setdefault(key, set()).update(roles)
    return {key: frozenset(roles & lost) for key, roles in found.items()}


def _core_files(built: _Rows) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """Each core result with the changed files of each part it was judged from."""
    owned: dict[str, set[str]] = {}
    for each in _late_owned(built):
        owned.setdefault(each.subject, set()).add(each.role)
    for each in built.judged:
        roles = frozenset(role for pn in each.parts for role in owned.get(pn, ()))
        yield (each.result.check, each.result.subject), roles


def _process_files(built: _Rows) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """Each result of a process plugin and of the FEA, with its part's inputs and the files it vouches for."""
    inputs = _part_inputs(built)
    for each in built.process.results:
        own = _VOUCHED.get(each.check)
        roles = inputs.get(each.subject, frozenset())
        yield (each.check, each.subject), roles | frozenset(own(each.subject) if own is not None else ())
    for pn, results in (built.fea or {}).items():
        for each in results:
            yield (each.check, each.subject), inputs.get(pn, frozenset())


_VOUCHED: Mapping[str, Callable[[str], Iterable[str]]] = {
    PRINT_READBACK: print_roles,
    SHEET_UNFOLD: cut_roles,
}
"""The files a process check vouches for beside its part's inputs, by check: the print files a readback read and
the cut files an unfold wrote."""


def _sheet_files(
    built: _Rows, results: Sequence[CheckResult]
) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """Each drawn sheet's result and each of its limits', with its PDF and its part's inputs."""
    inputs = _part_inputs(built)
    drawn = {pn for pn in built.sheets.planned if sheet_role(pn) in built.sheets.published}
    for each in results:
        pn = _sheet_part(each)
        if pn in drawn:
            yield (each.check, each.subject), inputs.get(pn, frozenset()) | {sheet_role(pn)}


def _sheet_part(result: CheckResult) -> str | None:
    """The part a sheet's result or its limits' is of, or None for any other result."""
    if result.check == LIMIT_CHECK:
        return result.subject.partition("/")[0]
    return result.subject if result.check == SHEET_CHECK else None


def _document_files(
    built: _Rows, results: Sequence[CheckResult]
) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """The ``cad.document`` result with the FreeCAD document."""
    role = built.document_role
    for each in results:
        if role is not None and each.check == CAD_DOCUMENT:
            yield (each.check, each.subject), frozenset({role})


def _inspected_files(
    built: _Rows, results: Sequence[CheckResult]
) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """Each result of a check a ``kernel/inspect`` request answered, with the files that request was judged from,
    as its producer registered them (:func:`_inspection`)."""
    for each in results:
        roles = built.inspected.get(each.check)
        if roles is not None:
            yield (each.check, each.subject), roles


def _inspection(built: _Rows, check: str, pns: Iterable[str], pressed: Collection[str] = ()) -> None:
    """Register the files the ``kernel/inspect`` request that answers ``check`` is judged from (bead bhn-lv50v): the
    STEP and GLB of each part whose verified geometry it carries, each file a reused one's part-cache entry gave, the
    features document of each part of ``pressed`` whose press fits it resolves, and each file of the assembly its
    scene was built from. The interference, whose results are also the core's, registers its own too."""
    carried = frozenset(pns)
    roles = set(built.assembled)
    for files in (built.steps, built.glbs):
        roles.update(role for pn, (role, _) in files.items() if pn in carried)
    roles.update(role for pn, (role, _) in built.features.items() if pn in pressed)
    roles.update(role for role, (pn, _) in built.reused.items() if pn in carried)
    built.inspected[check] = frozenset(roles)


def _plate_files(
    built: _Rows, results: Sequence[CheckResult]
) -> Iterator[tuple[tuple[str, str], frozenset[str]]]:
    """Each ``fdm.print_readback`` of a part on a print plate, a reused part's too, with its plate's 3MF and STEP and
    its own print files, since its plate is read back against them."""
    for each in results:
        plates = built.plates.plate_of.get(each.subject, ())
        if each.check == PRINT_READBACK and plates:
            roles = (role for plate in plates for role in plate_roles(plate))
            yield (each.check, each.subject), frozenset((*roles, *print_roles(each.subject)))


def _part_inputs(built: _Rows) -> dict[str, frozenset[str]]:
    """The files each part's checks are judged from, by part number: its STEP, its manufacturing STEP, its features
    document and each file its part-cache entry gave."""
    found: dict[str, set[str]] = {}
    for files in (built.steps, built.manufacture, built.features):
        for pn, (role, _) in files.items():
            found.setdefault(pn, set()).add(role)
    for role, (pn, _) in built.reused.items():
        found.setdefault(pn, set()).add(role)
    return {pn: frozenset(roles) for pn, roles in found.items()}


def _late_result(result: CheckResult, judged: frozenset[str], lost: Sequence[str], when: str) -> CheckResult:
    """``result`` withdrawn, naming the first of the ``lost`` files it was ``judged`` from and ``when`` it was lost,
    else as it is; a sheet and its limits read as the sheet stage withdraws them. A failure stays the one it is, with
    its reason and evidence, and so does a declared exemption: a known failure never becomes a waivable unknown (C-09,
    PR #1489 review r1, P0), and the build's error names the file lost. A result already withdrawn keeps its reason."""
    role = next((each for each in lost if each in judged), None)
    result = _late_plate_report(result, judged)
    if role is None or result.status in _KEPT or _was_withdrawn(result):
        return result
    why = f"{role} {when}"
    pn = _sheet_part(result)
    if result.check == SHEET_CHECK:
        return uncredited(result.subject, f"{pn}: {why}, so its sheet isn't credited")
    if pn is not None:
        return uncredited_limit(result.subject, f"{pn}: {why}")
    return _withdrawn(result, f"{why}, so nothing judged from it is credited"[:_MESSAGE_MAX])


def _late_plate_report(result: CheckResult, judged: frozenset[str]) -> CheckResult:
    """``result`` with the digests of its print plate's files dropped from its report when it was ``judged`` from one
    the late recheck lost, a failure's too: no report names bytes the build no longer vouches for."""
    plate = (result.report or {}).get("plate")
    if not isinstance(plate, Mapping) or not judged.intersection(plate_roles(str(plate.get("name")))):
        return result
    report = {**(result.report or {}), "plate": {**plate, "files": {}}}
    return result.model_copy(update={"report": report})


def _late_rewrite(
    built: _Rows, before: Sequence[CheckResult], results: Sequence[CheckResult]
) -> tuple[DocumentInputs, list[str]] | None:
    """The inputs the report this build published is rendered again from, with each of ``results`` that isn't as in
    ``before`` in place of the one it holds, and the roles it is put again at (bead bhn-vuawl): every file the build
    published but those the recheck or the measurement found another writer's. None when nothing they hold
    changed."""
    inputs = built.document_inputs
    if inputs is None or not built.documents.published:
        return None
    held = {(each.check, each.subject): each for each in before}
    final = {key: each for each in results if held.get(key := (each.check, each.subject)) != each}
    checks = [final.get((each.check, each.subject), each) for each in inputs.checks]
    if checks == list(inputs.checks):
        return None
    stopped = built.documents.error
    foreign = _lost_roles(built) | ({stopped.path} if stopped is not None else set())
    return replace(inputs, checks=checks), [role for role in built.documents.published if role not in foreign]


def _late_documents(built: _Rows, rewrite: tuple[DocumentInputs, list[str]]) -> Documents:
    """Retire the files at the roles of ``rewrite``, whole, then render the report and the viewer again from its
    checks and put each file in place of the one published: what was put, and the first refusal, which leaves no
    file of the old report (:func:`retire_documents`), as :func:`_put_again` puts them."""
    return _put_again(built, rewrite, None)


def _first_documents(built: _Rows, rewrite: tuple[DocumentInputs, list[str]]) -> Documents:
    """Render the report and the viewer again from the checks of ``rewrite``, the results the measurement leaves,
    before ``checks.json``, and put each file whose bytes differ from the one published in its place
    (:func:`_put_again`), so the report agrees with ``checks.json`` and the receipt (bhn-vuawl, bead bhn-lv50v). The
    refusal of the render puts none; a report that renders the same puts none either."""
    inputs, planned = rewrite
    rendered = render_documents(built.job, inputs)
    if isinstance(rendered, Finding):
        return Documents(error=rendered, roles=())
    held = built.documents.published
    changed = [
        role
        for role in planned
        if role in rendered
        and (hashlib.sha256(rendered[role]).hexdigest(), len(rendered[role])) != held.get(role)
    ]
    if not changed:
        built.document_inputs = inputs
        return Documents(roles=())
    return _put_again(built, (inputs, changed), rendered)


def _put_again(
    built: _Rows, rewrite: tuple[DocumentInputs, list[str]], rendered: Mapping[str, bytes] | None
) -> Documents:
    """Retire the files at the roles of ``rewrite``, whole, then put the ``rendered`` files, or render them again
    first when there are none, in their place: what was put, and the first refusal. A role the retirement couldn't
    remove is not put, and neither is one that no longer holds the bytes this build published there: retired by its
    identity, another writer's file is never removed or written over (beads bhn-lv50v, bhn-tt5n3), and it goes in
    the build's loss map."""
    inputs, planned = rewrite
    retired = retire_documents(built.job, built.documents.published, planned)
    foreign = retired.foreign
    _lose(built, (PlannedOutput(role, PROJECT) for role in sorted(foreign)))
    roles = [role for role in planned if role not in foreign]
    if retired.error is not None:
        rewritten = Documents(error=retired.error, roles=tuple(roles))
    elif rendered is None:
        rewritten = republish_documents(built.job, inputs, roles)
    else:
        rewritten = put_documents(built.job, rendered, roles)
    kept = {role: held for role, held in built.documents.published.items() if role not in {*roles, *foreign}}
    built.documents = Documents({**kept, **rewritten.published}, built.documents.error, built.documents.roles)
    if rewritten.error is None:
        built.document_inputs = inputs
    return rewritten


def _kept(built: _Rows) -> frozenset[str]:
    """The part numbers still built or reused after the measurement."""
    return frozenset(pn for pn, row in built.rows.items() if row.get("state") in DONE)


def _lost_roles(built: _Rows) -> frozenset[str]:
    """The role of each output the late recheck found removed or replaced."""
    return frozenset(each.role for each in built.late_changed)


def _late_owned(built: _Rows, outputs: Sequence[PlannedOutput] | None = None) -> list[PlannedOutput]:
    """Each output of ``outputs``, by default of the build's loss map, that a part owns, but for a sheet's PDF, which
    is drawn from its part and no evidence of it."""
    sheets = built.sheets.roles
    found = built.late_changed if outputs is None else outputs
    return [each for each in found if each.subject in built.rows and each.role not in sheets]


def _withdrawn(result: CheckResult, why: str) -> CheckResult:
    """``result`` withdrawn as unknown, with neither its measured value nor the limit it was judged by."""
    update = {
        "status": CheckResultStatus.unknown,
        "reason": OUTPUT_CHANGED,
        "message": why,
        "measured": None,
        "limit": None,
    }
    return result.model_copy(update=update)


_KEPT = frozenset({CheckResultStatus.fail, CheckResultStatus.not_applicable})
"""The statuses the late recheck never withdraws: a failure, and a declared exemption, neither of them a credit."""


def _was_withdrawn(result: CheckResult) -> bool:
    """Whether ``result`` is already unknown with ``build.output_changed``, as a withdrawal leaves it."""
    return result.status == CheckResultStatus.unknown and result.reason == OUTPUT_CHANGED


def _used(built: _Rows) -> frozenset[str]:
    """The providers the build's own evidence shows ran for it (``_Rows.served``), each process plugin's, and the
    solver's when its probe answered."""
    used = built.served | set(built.process.producers.values())
    if built.solver_tools is not None:
        used.add(SOLVER)
    return frozenset(used)


def _lock_sources(built: _Rows) -> LockSources | None:
    """What ``env/lock.txt`` is made from (:class:`~benchhand_core.kernel.build_lock.LockSources`): the kernel's
    launch record, the providers the build used, and each provider's reused results with the environment their key
    was computed from before any stage was sent, the print exporter's preflight answer among them; None when the
    kernel keeps no launch record."""
    if built.launches is None:
        return None
    bound = {}
    if built.reuse is not None:
        bound = {
            provider_of(kernel): environment_of(each) for kernel, each in built.reuse.environments.items()
        }
        if built.reuse.exporter_answer is not None:
            bound.setdefault(provider_of(PRINT_KERNEL), environment_of(built.reuse.exporter_answer))
    if built.solver_answer is not None:
        bound[SOLVER] = environment_of(built.solver_answer)
    reused = {name: frozenset(keys) for name, keys in built.reused_keys.items()}
    return LockSources(built.launches.launched(), _used(built), reused, bound)


def _lock(built: _Rows) -> None:
    """Publish ``env/lock.txt`` of the providers that ran for the build, in every build, never from a cache and
    never from a lookup made now; the finding of a lock that can't be made is kept, and its role stays
    ``output.missing``."""
    published = publish_lock(built.job, _lock_sources(built))
    if isinstance(published, Finding):
        built.findings.append(published)
    else:
        built.lock = published


def _credited_process(built: _Rows, measured: Sequence[Measured] | None = None) -> list[CheckResult]:
    """The process plugins' results of each part still built, so a part the final measurement failed, such as one
    whose STEP isn't the verified bytes any more, keeps none: its pairs read ``check.not_run``. Given the final
    ``measured`` outputs, a ``fdm.print_readback`` pass counts only while both of its part's print roles hold the
    bytes this build published (:func:`~benchhand_core.process.fdm.readback.held`), and a ``sheet.unfold`` pass
    only while both of its cut roles do (:func:`~benchhand_core.process.sheet.plugin.held`)."""
    kept = [each for each in built.process.results if built.rows.get(each.subject, {}).get("state") in DONE]
    done = _kept(built)  # a reused part keeps any failure its plate found on it
    if measured is None:
        return list(folded(kept, built.plates, parts=done))
    present = {str(each.found["role"]) for each in measured if each.found is not None}
    return list(
        folded([cut_held(held(each, present), present) for each in kept], built.plates, present, done)
    )


def _credited_core(built: _Rows) -> list[CheckResult]:
    """The core checks' results, but those judged from a part the final measurement failed, such as one whose STEP
    isn't the verified bytes any more (``build.output_changed``): each is unknown with that code and no ``measured``."""
    done = {pn for pn, row in built.rows.items() if row.get("state") in DONE}
    why = "an output of a part it was judged from isn't the verified file any more, so nothing is credited"
    return [each.result if each.parts <= done else _withdrawn(each.result, why) for each in built.judged]


def _credited_fea(built: _Rows, record: Record) -> list[CheckResult]:
    """The FEA results of each part, but those of a part the final measurement failed, such as one whose STEP isn't
    the verified bytes any more (``build.output_changed``): both checks of each of its cases are unknown with that
    code and no ``measured``."""
    found: list[CheckResult] = []
    for pn, results in sorted((built.fea or {}).items()):
        row = built.rows.get(pn, {})
        if row.get("state") in DONE:
            found.extend(results)
        else:
            found.extend(_output_changed_results(pn, record.parts[pn]))
    return found


def _credited_motion(built: _Rows) -> list[CheckResult]:
    """The ``motion.hold`` results, unless the final measurement failed a part of the scene the cases ran over, such
    as one whose STEP isn't the verified bytes its mass came from any more, or stopped the assembly
    (``build.output_changed``): then each is unknown with that code and no ``measured``."""
    if built.motion is None:
        return []
    pns = sorted({each.pn for each in built.scene.instances}) if built.scene is not None else []
    changed = [pn for pn in pns if built.rows.get(pn, {}).get("state") not in DONE]
    if not changed and built.assembly_error is None:
        return list(built.motion)
    what = f"the part {', '.join(changed)}" if changed else "the assembly"
    why = f"an output of {what} isn't the verified file the motion cases ran over any more, so nothing is credited"
    return [_withdrawn(each, why) for each in built.motion]


def _output_changed_results(pn: str, part: PartFile) -> list[CheckResult]:
    why = "an output of the part isn't the verified file the analysis solved any more"
    return [
        each for case in part.load_case or [] for each in unknown_results(pn, case.id, OUTPUT_CHANGED, why)
    ]


def _settled(
    call: BuildCall, built: _Rows, measured: tuple[ExpectedSet, Sequence[Measured], bytes]
) -> Finding | None:
    """The receipt of a whole build, or the recheck of the assembly's files and the parts' files of a build that gets
    none: the error that stopped the receipt or names a part's file changed since it was measured, or None. A file
    of the assembly changed since it was measured withdraws the assembly's credit instead."""
    whole = (
        built.assembly_error is None
        and built.documents.error is None
        and built.document_error is None
        and all(row["state"] in DONE for row in built.rows.values())
    )
    if not whole:
        if (
            built.assembly_error is None
        ):  # no receipt is due, so no recheck ran: the assembly's credit needs its own
            built.assembly_error = _assembly_rechecked(built.job, measured[1], built)
        return _late_rechecked(built.job, measured[1], built)
    stopped = _receipt(call, built.job, measured, built)
    if isinstance(stopped, Finding) and stopped.code == OUTPUT_CHANGED and stopped.path in built.assembled:
        built.assembly_error = stopped  # a file of the assembly changed before the receipt: no credit
        return None
    return stopped


def _document_check(built: _Rows) -> list[CheckResult]:
    """The ``cad.document`` result (:func:`~benchhand_core.kernel.document_stage.document_result`) of a build that
    planned a document or says why it has none; none for a build that asked nothing of it, such as one of some
    parts, whose pair then reads ``check.not_run``."""
    if built.document_credited:
        return [document_result(built.document_role, None)]
    found = built.document_error or built.document_gap
    return [] if found is None else [document_result(built.document_role, found)]


def _documents(call: BuildCall, built: _Rows, expected: ExpectedSet, swept: Sequence[CheckResult]) -> None:
    """Publish the viewer and the report of a build whose assembly is credited, once its files are still the
    verified bytes, before the outputs are measured; the report's checks hold the joint sweep's results. A build
    that sent no assemble stage, of some parts or of a version with no assembly, has neither, and a warning says
    why."""
    if built.assembly != "built" or built.scene is None or built.scene_glb is None:
        skipped = _skipped(call, built)
        if skipped is not None:
            built.findings.append(skipped)
        return
    held = _assembly_held(built)
    if held is not None:
        built.assembly_error = held
        return
    fea = _made_fea(built)
    checks = match(
        expected,
        [
            *swept,
            *_credited_process(built),
            *_credited_core(built),
            *fea,
            *built.sheets.results.values(),
            *built.sheets.limit_results.values(),
            *_document_check(built),
        ],
    ).results
    source = _report_source(built)
    inputs = DocumentInputs(
        built.scene, built.scene_glb, checks, source, built.infill, _solves(fea), built.field_images
    )
    built.document_inputs = inputs
    built.documents = publish_documents(built.job, inputs)


def _made_fea(built: _Rows) -> list[CheckResult]:
    """The FEA results of each part the build made or reused, for the report."""
    return [
        each
        for pn, results in sorted((built.fea or {}).items())
        if built.rows.get(pn, {}).get("state") in DONE
        for each in results
    ]


def _solves(fea: Sequence[CheckResult]) -> list[AnalysisReport]:
    """The solver report each load case's ``fea.strength`` result holds, once per case."""
    return [
        AnalysisReport.model_validate(each.report) for each in fea if each.check == STRENGTH and each.report
    ]


def _report_source(built: _Rows) -> ReportSource:
    pinned = built.pinned
    return ReportSource(pinned.settings, pinned.parts, pinned.assembly)


def _skipped(call: BuildCall, built: _Rows) -> Finding | None:
    """Why a build has no viewer or report when it sent no assemble stage, for a reason other than an error."""
    if call.parts is not None:
        path, why = (
            "parts",
            "it builds some parts, so it sends no assemble stage; build every part to get them",
        )
    elif built.assembly_source == {}:
        path, why = ASSEMBLY_FILE, _no_assembly(built.pinned.parts)
    else:
        return None
    message = f"the build has no viewer page or report: {why}"
    return warning(DOCUMENTS_SKIPPED, path, message, subject=PROJECT)


def _no_assembly(parts: Mapping[str, object]) -> str:
    """Why a version with no assembly has no viewer or report, and what to add: an ``assembly.toml`` that places each
    part once, so the build sends an assemble stage and makes the product STEP, the viewer page and the report that
    every build plans (design-v8.7 §2, Required outputs; bead bhn-uapln). The example id is the part number in lower
    case with ``-1``: the part number itself in lower case is the id of the part's implicit occurrence, which the
    kernel refuses as an explicit one."""
    first = min(parts, default="<PN>")
    occurrence = f"{first.lower()}-1" if _OCCURRENCE_ID.fullmatch(first.lower()) else "part-1"
    return (
        "the version has no assembly, so there is no product STEP, GLB or BOM; add assembly.toml that places each "
        f'part once, such as [occurrence.{occurrence}] with pn = "{first}", save and build again'
    )


_OCCURRENCE_ID = re.compile(r"[a-z][a-z0-9_-]*")


def _assembly_held(built: _Rows) -> Finding | None:
    """``build.output_changed`` when a file of the assembly isn't its verified bytes any more, so no document is
    made from an assembly that lost its credit; the refusal of the job's folder; else None."""
    fd = open_job_folder(built.job)
    if isinstance(fd, Finding):
        return fd
    try:
        taken = measure([PlannedOutput(role, PROJECT) for role in sorted(built.assembled)], fd)
    finally:
        os.close(fd)
    for each in taken:
        if each.found is None or each.found.get("sha256") != built.assembled[each.output.role]:
            message = f"{each.output.role} isn't the verified file the assemble stage gave any more"
            return error(OUTPUT_CHANGED, each.output.role, message, subject=PROJECT)
    return None


def _changed_documents(measured: Sequence[Measured], built: _Rows) -> None:
    """Stop the build when a document file the measurement found missing or other than the bytes this build
    published there: no build is credited with a document it didn't write. Each such file leaves the files this
    build published, so nothing it does later puts a file in its place (PR #1489 review r1, P0)."""
    found = {each.output.role: each.found for each in measured}
    documents = built.documents
    changed = [
        role
        for role, held in documents.published.items()
        if (row := found.get(role)) is None or (row.get("sha256"), row.get("size")) != held
    ]
    if not changed:
        return
    stopped = documents.error
    if stopped is None:
        message = f"{changed[0]} isn't the file the build published any more, so the build has no receipt"
        stopped = error(OUTPUT_CHANGED, changed[0], message, subject=PROJECT)
    kept = {role: held for role, held in documents.published.items() if role not in changed}
    built.documents = Documents(kept, stopped, documents.roles)


def _changed_fcstd(measured: Sequence[Measured], built: _Rows) -> None:
    """Stop the build when the FreeCAD document the measurement found missing or other than the bytes this build
    published there: no build is credited with a document it didn't write."""
    role = built.document_role
    if role is None or not built.document_credited:
        return
    row = next((each.found for each in measured if each.output.role == role), None)
    if row is None or (row.get("sha256"), row.get("size")) != built.fcstd:
        message = f"{role} isn't the file the build published any more, so the build has no receipt"
        built.document_error = error(OUTPUT_CHANGED, role, message, subject=PROJECT)


def _found_so_far(built: _Rows) -> list[Finding]:
    """Every finding the build holds so far: its findings, each part's error, then the assembly's, the documents' and
    the FreeCAD document's, each as the build's final result will list it (bead bhn-8uino)."""
    stops = (built.assembly_error, built.documents.error, built.document_error)
    return [*built.findings, *built.errors.values(), *(each for each in stops if each is not None)]


def _failed_so_far(built: _Rows) -> bool:
    """Whether the build recorded a condition that fails it: a part that didn't build, or a stop of the assembly,
    the documents or the FreeCAD document, each of which the build's final result fails on (bead bhn-8uino). An
    error finding alone is none: a build can hold one and succeed."""
    stops = (built.assembly_error, built.documents.error, built.document_error)
    unbuilt = any(row["state"] not in DONE for row in built.rows.values())
    return unbuilt or any(each is not None for each in stops)


def _errors(built: _Rows, order: Sequence[str] | None, stopped: Finding | None) -> tuple[Finding, ...]:
    """An error for each part that didn't build, in the rows' order, then the assembly's, the documents', the
    FreeCAD document's, then the receipt's."""
    errors = [built.errors[pn] for pn in _ordered(built.rows, order) if pn in built.errors]
    stops = (built.assembly_error, built.documents.error, built.document_error, stopped)
    return tuple(each for each in (*errors, *stops) if each is not None)


def _ordered(rows: Mapping[str, Any], order: Sequence[str] | None) -> list[str]:
    """The part numbers of ``rows`` in the request's ``order``, or in part-number order for a build of every part;
    a row the request didn't name, such as none, goes last."""
    if order is None:
        return sorted(rows)
    return [pn for pn in order if pn in rows] + sorted(pn for pn in rows if pn not in order)


def _measured(job: Job, plan: Sequence[PlannedOutput]) -> tuple[Measured, ...] | Finding:
    """The one measurement of the build's planned outputs, below the job directory opened again."""
    return _measure_now(job, plan)


def _measure_now(job: Job, plan: Sequence[PlannedOutput]) -> tuple[Measured, ...] | Finding:
    """A measurement of ``plan`` below the job directory opened again, or its refusal."""
    fd = open_job_folder(job)
    if isinstance(fd, Finding):
        return fd
    try:
        return measure(plan, fd)
    finally:
        os.close(fd)


def _scene_steps(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The STEP in its kernel's folder of each built part that isn't made: no release output, but the part's
    evidence, so it is measured with the plan and its receipt lists it."""
    return tuple(
        PlannedOutput(role, pn) for pn, (role, _) in sorted(built.steps.items()) if pn not in built.made
    )


def _reused_files(built: _Rows) -> tuple[PlannedOutput, ...]:
    """Each file a reused part's entry gave that no other row measures: its GLB, features document, manufacturing
    STEP and build record, and a made part's STEP in its kernel's folder. No release output, but the part's
    evidence, so it is measured with the plan and its receipt lists it with the entry as its producer."""
    return tuple(PlannedOutput(role, pn) for role, (pn, _) in sorted(built.reused.items()))


def _changed_reused(measured: Sequence[Measured], built: _Rows) -> None:
    """Fail each reused part a file of which the measurement found missing or other than the bytes the lookup
    verified: a part is never reused from bytes its entry didn't give."""
    found = {each.output.role: each.found for each in measured}
    for role, (pn, sha256) in sorted(built.reused.items()):
        if built.rows.get(pn, {}).get("state") != "reused":
            continue
        row = found.get(role)
        if row is None or row.get("sha256") != sha256:
            built.fail(
                pn, OUTPUT_CHANGED, f"{role} isn't the verified file its part-cache entry gave any more"
            )


def _features(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The features document of each built part, in its kernel's folder, measured with the plan."""
    return tuple(PlannedOutput(role, pn) for pn, (role, _) in sorted(built.features.items()))


def _fresh_glbs(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The GLB of each built part, in its kernel's folder, measured with the plan: the part's ``readback`` credits
    its agreement, so losing it before the receipt withdraws that credit (PR #1440 delta review, P0). A reused
    part's GLB is one of its entry's files (:func:`_reused_files`)."""
    return tuple(PlannedOutput(role, pn) for pn, (role, _) in sorted(built.glbs.items()))


def _manufacture_steps(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The manufacturing STEP of each part built in a distinct manufactured state, in its kernel's folder, measured
    with the plan: its process checks are judged from it, so losing it fails the part, and losing it before the
    receipt withdraws them."""
    return tuple(PlannedOutput(role, pn) for pn, (role, _) in sorted(built.manufacture.items()))


def _changed_steps(measured: Sequence[Measured], built: _Rows) -> None:
    """Fail each built part whose STEP, manufacturing STEP, features document or GLB the measurement found missing
    or other than its kernel's verified bytes: a part is never built from a STEP that isn't the one its kernel gave."""
    found = {each.output.role: each.found for each in measured}
    for files, what in (
        (built.steps, "STEP"),
        (built.manufacture, "manufacturing STEP"),
        (built.features, "features document"),
        (built.glbs, "GLB"),
    ):
        for pn, (role, sha256) in sorted(files.items()):
            if built.rows.get(pn, {}).get("state") not in DONE:
                continue
            row = found.get(role)
            if row is None or row.get("sha256") != sha256:
                built.fail(pn, OUTPUT_CHANGED, f"{role} isn't the verified {what} its kernel gave any more")


def _assembly_scene(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The scene STEP and GLB the ``assemble`` stage wrote and verified, in its folder: no release output, but the
    evidence of the stage, so they are measured with the plan and the receipt lists them."""
    return tuple(PlannedOutput(role, PROJECT) for role in KEPT.values() if role in built.assembled)


def _changed_assembly(measured: Sequence[Measured], built: _Rows) -> None:
    """Stop the build when a file of the ``assemble`` stage the measurement found missing or other than the bytes
    the stage verified: no build is credited with an assembly its kernel didn't give."""
    found = {each.output.role: each.found for each in measured}
    for role, sha256 in sorted(built.assembled.items()):
        row = found.get(role)
        if built.assembly_error is None and (row is None or row.get("sha256") != sha256):
            message = f"{role} isn't the verified file the assemble stage gave any more"
            built.assembly_error = error(OUTPUT_CHANGED, role, message, subject=PROJECT)


def _verified(measured: Sequence[Measured], built: _Rows) -> tuple[Measured, ...]:
    """The measurement with each built part's STEP, features document and GLB and each file of the assembly that
    isn't its verified bytes counted as missing, so ``outputs_present`` never counts a file the kernel didn't give, and
    each document role, the FreeCAD document's among them, counted as missing unless its document is credited and
    it holds the very bytes this build published. So is each process plugin's role and ``print/hints.json``: only
    the bytes this build's run published there count, never a file that was there first, one a refused write left,
    one replaced since, or one at the role of a part that wasn't run."""
    verified = _verified_files(built)
    published = dict(built.documents.published) if built.documents_credited else {}
    documents: set[str] = {*DOCUMENT_ROLES, GUIDE_ROLE, ENV_LOCK_ROLE}
    if built.document_role is not None:
        documents.add(built.document_role)
        if built.document_credited and built.fcstd is not None:
            published[built.document_role] = built.fcstd
    documents |= {each.output.role for each in measured if _plugin_role(each.output)}
    published |= _process_published(built)
    documents |= built.sheets.roles  # a sheet counts only as the PDF this build painted there
    published |= built.sheets.published
    # a plate counts only as the files this build published there
    documents |= {each.role for each in built.plates.planned}
    published |= built.plates.published
    if built.lock is not None:
        published[ENV_LOCK_ROLE] = built.lock
    return tuple(
        Measured(each.output, None)
        if each.found is not None and not _holds(each.found, verified, (documents, published))
        else each
        for each in measured
    )


def _verified_files(built: _Rows) -> dict[str, str]:
    """The verified sha256 of each built part's STEP, manufacturing STEP, features document and GLB, and of each file
    of the assembly, by its role."""
    files = (
        *built.steps.values(),
        *built.manufacture.values(),
        *built.features.values(),
        *built.glbs.values(),
    )
    return {role: sha256 for role, sha256 in files} | built.assembled


def _plugin_role(output: PlannedOutput) -> bool:
    """Whether ``output`` is a role the process plugins' run publishes: a plugin's own, or a shared one."""
    return output.process is not None or output.role in SHARED_ROLES.values() or is_image_role(output.role)


def _process_published(built: _Rows) -> dict[str, tuple[str, int]]:
    """The sha256 and size of each print file and of ``print/hints.json`` this build published: the run's, and
    those a reused part's entry gave."""
    published = dict(built.process.published) | built.printed
    if built.hints is not None:
        published[SHARED_ROLES["fdm"]] = built.hints
    return published


def _holds(
    found: Mapping[str, object],
    verified: Mapping[str, str],
    documents: tuple[set[str], Mapping[str, tuple[str, int]]],
) -> bool:
    role = str(found["role"])
    roles, published = documents
    if role in roles:
        return published.get(role) == (found.get("sha256"), found.get("size"))
    return role not in verified or found.get("sha256") == verified[role]


def _receipt(
    call: BuildCall,
    job: Job,
    measured: tuple[ExpectedSet, Sequence[Measured], bytes],
    built: _Rows,
) -> Finding | None:
    """Publish the receipt from the one measurement, after the commit gate: None once it is published, the
    error of a build stopped first, or ``build.path_refused`` when the job's folder isn't its own any more. An
    output changed since it was measured is named by the error, a file of the assembly first, when one changed: the
    outputs are read again after the commit gate too, since a file can be replaced while it waits (bead bhn-lv50v)."""
    expected, outputs, checks = measured
    stopped = _still_measured(job, outputs, built)
    if stopped is not None:
        return stopped
    if not call.settle():
        message = "the build was cancelled before its receipt was published, so it has none"
        return error(BUILD_CANCELLED, KERNEL_OUT, message, subject="project")
    stopped = _still_measured(job, outputs, built)
    if stopped is not None:
        return stopped
    receipt = write_receipt(
        job,
        checks_sha256=hashlib.sha256(checks).hexdigest(),
        expected=_pairs(expected),
        outputs=_outputs(outputs, built.producers),
        parts=[built.parts[pn] for pn in sorted(built.parts) if built.rows.get(pn, {}).get("state") in DONE],
        reused_results=[*built.reused_results, *receipt_rows(built.fea_hits.hits)],
    )
    return receipt if isinstance(receipt, Finding) else None


def _still_measured(job: Job, outputs: Sequence[Measured], built: _Rows) -> Finding | None:
    """``build.output_changed`` naming a file of the assembly first when any of ``outputs`` is no longer the file
    measured, each such file added to the build's loss map (:func:`_lose`); the refusal of the job's folder; else
    None."""
    changed = _changed_late(job, outputs)
    if isinstance(changed, Finding):
        return changed
    if not changed:
        return None
    _lose(built, (each.output for each in outputs if each.output.role in changed))
    first = next((role for role in changed if role in built.assembled), changed[0])
    message = f"{first} was removed or replaced after the build measured it, so it has no receipt"
    return error(OUTPUT_CHANGED, first, message[:_MESSAGE_MAX], subject=PROJECT)


def _assembly_rechecked(job: Job, measured: Sequence[Measured], built: _Rows) -> Finding | None:
    """``build.output_changed`` when a file of the ``assemble`` stage is no longer the file measured, removed or
    replaced since, or the job's folder can't be opened again; None when each is, or when there is none. Each file
    found so goes in the build's loss map, so ``outputs_present`` counts it missing (bead bhn-lv50v)."""
    files = [each for each in measured if each.output.role in built.assembled]
    changed = _changed_late(job, files)
    if isinstance(changed, Finding):
        return changed
    if not changed:
        return None
    _lose(built, (each.output for each in files if each.output.role in changed))
    message = (
        f"{changed[0]} was removed or replaced after the build measured it, so the assembly has no credit"
    )
    return error(OUTPUT_CHANGED, changed[0], message[:_MESSAGE_MAX], subject=PROJECT)


def _late_rechecked(job: Job, measured: Sequence[Measured], built: _Rows) -> Finding | None:
    """The recheck of a build that gets no receipt, of every measured file when it published a sheet, whose credit
    needs its own (PR #1406 review r1, P0), else of each a part owns (PR #1440 delta review, P0) and of each print
    plate's, whose parts' readback needs its own (PR #1472 review r1, P0). Each file no
    longer the one measured goes in ``built.late_changed``, so the sheets, ``outputs_present`` and core results
    credited from it are withdrawn, and with them the ``cad.document`` pass of an FCStd found so (PR #1470 review r1,
    P0), whose role is rechecked though no part owns it. ``build.output_changed`` names the first a part owns, so nothing judged from
    its part is credited; the refusal of the job's folder is returned; else None."""
    plates = {
        each.role for each in built.plates.planned
    }  # project-owned, so no part's: their credit needs this
    files = [
        each
        for each in measured
        if built.sheets.published
        or each.output.subject in built.rows
        or each.output.role == built.document_role
        or each.output.role in plates
    ]
    changed = _changed_late(job, files)
    if isinstance(changed, Finding):
        return changed
    found = [each.output for each in files if each.output.role in changed]
    _lose(built, found)
    owned = [each.role for each in _late_owned(built, found)]
    if not owned:
        return None
    message = (
        f"{owned[0]} was removed or replaced after the build measured it, so nothing judged from its part is "
        "credited"
    )
    return error(OUTPUT_CHANGED, owned[0], message[:_MESSAGE_MAX], subject=PROJECT)


def _changed_late(job: Job, files: Sequence[Measured]) -> list[str] | Finding:
    """The role of each of ``files`` no longer the file measured, removed or replaced since, below the job's folder
    opened again, or its refusal. None of them is read again."""
    if not files:
        return []
    root = open_job_folder(job)
    if isinstance(root, Finding):
        return root
    try:
        return changed_since(files, root)
    finally:
        os.close(root)


def _record(loaded: LoadedProject) -> tuple[Record, Any, Mapping[str, ProjectInterface]]:
    """The record the build plans from, its flow and its interfaces. A refused interfaces file is None in the record,
    so ``features_present`` is expected and never declared inapplicable, and no interface in what the joint and
    interference requests read."""
    parts = {pn: each.model for pn, each in loaded.parts.items() if each.model is not None}
    model = loaded.interfaces.model
    record = Record(
        parts,
        loaded.assembly.model,
        model.root if model is not None else None,
        tuple(installing_subjects(loaded.assembly)),
    )
    return record, loaded.flow.model, model.root if model is not None else {}


def _bound_record(job: Job) -> tuple[LoadedProject, dict[str, bytes] | Finding] | Finding:
    """The record of the job's source, read once, with its ``benchhand.toml``, ``materials.toml``,
    ``requirements.toml``, ``flow.toml``, each part's ``part.toml``, the assembly's files and ``interfaces.toml``
    judged from the very bytes the version's manifest lists (:func:`_saved_files`, :func:`_saved_parts`,
    :func:`_saved_assembly`), and the assembly's bytes, or the refusal of their read. The parts are those of the
    version's manifest as well as those the staged folders hold, so a part folder removed or renamed away is
    missed, not dropped. ``build.source_changed`` when a staged file isn't those bytes, before any part is asked
    (bead bhn-zr467). A record that holds a value past what a build output holds is the refusal of
    :func:`_over_limit`, before any part is asked."""
    pinned = load_project(job.source)
    files = _saved_files(job)
    if isinstance(files, Finding):
        return files
    parts = _saved_parts(job, _part_numbers(job, pinned.parts))
    if isinstance(parts, Finding):
        return parts
    swept = _saved_assembly(job)
    if isinstance(swept, Finding):
        return swept
    interfaces = _saved_toml(job, INTERFACES_FILE, INTERFACES)
    if isinstance(interfaces, Finding):
        return interfaces
    settings, materials, requirements, flow = files
    assembly, sources = swept
    bound = replace(
        pinned,
        settings=settings,
        materials=materials,
        requirements=requirements,
        flow=flow,
        parts=parts,
        assembly=assembly,
        interfaces=interfaces,
    )
    return _over_limit(bound) or (bound, sources)


def _part_numbers(job: Job, staged: Iterable[str]) -> list[str]:
    """The part numbers of the folders ``staged`` below ``parts/`` and of each ``parts/<pn>/part.toml`` the
    version's manifest lists, in order."""
    saved = (_SAVED_PART.fullmatch(path) for path in job.saved)
    return sorted({*staged, *(found.group(1) for found in saved if found is not None)})


def _saved_assembly(job: Job) -> tuple[Loaded[AssemblyFile], dict[str, bytes] | Finding] | Finding:
    """The assembly parsed from the bytes of its staged files, read once, when they are exactly the files and bytes
    the version's manifest lists, with those bytes. The loader's refusal of a read that failed, such as an oversized
    file, stops the build before any part is asked, a build of some parts too; ``build.source_changed`` names the
    first file that is gone, new or other."""
    found = assembly_sources(job.source)
    if isinstance(found, Finding):
        return found
    listed = {path for path in job.saved if is_assembly_file(path)}
    unsaved = sorted(
        path
        for path in listed | found.keys()
        if path not in found or job.saved.get(path) != hashlib.sha256(found[path]).hexdigest()
    )
    if unsaved:
        return _not_saved(unsaved[0])
    return (assembly_of_files(found) if found else absent_file(ASSEMBLY_FILE, AssemblyFile)), found


def _saved_files(
    job: Job,
) -> (
    tuple[Loaded[BenchhandConfig], Loaded[MaterialsFile], Loaded[RequirementsFile], Loaded[FlowFile]]
    | Finding
):
    """The job's ``benchhand.toml``, ``materials.toml``, ``requirements.toml`` and ``flow.toml``, each judged from
    the bytes the version's manifest lists: the kernel and inputs the parts are planned with, the materials, the
    requirements' limits the motion cases and the infill suggestions are judged by, and the flow's lists and check
    arguments the expected set is made from are only ever the version's (bead bhn-3990o). The first
    ``build.source_changed`` otherwise."""
    settings = _saved_settings(job)
    if isinstance(settings, Finding):
        return settings
    materials = _saved_toml(job, MATERIALS_FILE, MATERIALS)
    if isinstance(materials, Finding):
        return materials
    requirements = _saved_toml(job, REQUIREMENTS_FILE, REQUIREMENTS)
    if isinstance(requirements, Finding):
        return requirements
    flow = _saved_toml(job, FLOW_FILE, FLOW)
    if isinstance(flow, Finding):
        return flow
    return settings, materials, requirements, flow


def _saved_parts(job: Job, listed: Iterable[str]) -> dict[str, Loaded[PartFile]] | Finding:
    """Each listed part's ``part.toml``, read once below the job's source, bounded, and judged from those bytes
    when they are the ones the version's manifest lists, or the loader's missing file when the version has none and
    the source holds none. The record the parts are planned from and the motion cases' masses are both this one
    (PR #1324 review r2, P0): a staged file an editor changed and then restored can't build one geometry and credit
    another. ``build.source_changed`` otherwise."""
    found: dict[str, Loaded[PartFile]] = {}
    for pn in listed:
        path = part_file(pn)
        data = read_bytes(job.source, path)
        saved = job.saved.get(path)
        if isinstance(data, ReadRefused):
            if data.finding.code == RECORD_MISSING and saved is None:
                found[pn] = Loaded(path, None, None, (data.finding,))
                continue
        elif saved is not None and hashlib.sha256(data).hexdigest() == saved:
            text = decode(path, data)
            found[pn] = (
                Loaded(path, None, None, (text,)) if isinstance(text, Finding) else judge(path, text, PART)
            )
            continue
        message = (
            f"{SOURCE_DIR}/{path} isn't the version's file since the job staged it, so the build asks no part"
        )
        return error(SOURCE_CHANGED, f"{SOURCE_DIR}/{path}", message, subject=PROJECT)
    return found


def _saved_settings(job: Job) -> Loaded[BenchhandConfig] | Finding:
    """The job's ``benchhand.toml``, judged from bytes read once, when they are the ones the version's manifest
    lists, or the defaults when the version has none and the source holds none. ``build.source_changed``
    otherwise."""
    loaded, sha256 = read_project_settings(job.source)
    if sha256 == job.saved.get(CONFIG_FILE):
        return loaded
    return _not_saved(CONFIG_FILE)


def _saved_toml[T: BaseModel](job: Job, path: str, kind: FileKind[T]) -> Loaded[T] | Finding:
    """The job's optional project file ``path``, read once and judged as ``kind`` from those bytes when they are the
    ones the version's manifest lists, or an empty file when the version has none and the source holds none.
    ``build.source_changed`` otherwise."""
    data = read_bytes(job.source, path)
    saved = job.saved.get(path)
    if isinstance(data, ReadRefused):
        if data.finding.code == RECORD_MISSING and saved is None:
            return absent_file(path, kind.model)
    elif saved is not None and hashlib.sha256(data).hexdigest() == saved:
        text = decode(path, data)
        return Loaded(path, None, None, (text,)) if isinstance(text, Finding) else judge(path, text, kind)
    return _not_saved(path)


def _not_saved(path: str) -> Finding:
    staged = f"{SOURCE_DIR}/{path}"
    message = f"{staged} isn't the version's file since the job staged it, so the build asks no part"
    return error(SOURCE_CHANGED, staged, message, subject=PROJECT)


def _pairs(expected: ExpectedSet) -> list[tuple[str, str]]:
    return [pair.key for pair in expected.pairs]


def _outputs(measured: Sequence[Measured], producers: Mapping[str, str]) -> list[dict[str, object]]:
    """Each planned output with bytes as a receipt row, with the provider that wrote it or the core."""
    return [
        {**each.found, "producer": producers.get(each.output.role, CORE_PRODUCER)}
        for each in measured
        if each.found is not None
    ]


def _missing(results: Sequence[CheckResult]) -> list[Finding]:
    """A warning for the ``outputs_present`` result that names planned outputs without bytes."""
    found: list[Finding] = []
    for each in results:
        report = each.report or {}
        missing = report.get("missing") if isinstance(report, Mapping) else None
        if each.check == "outputs_present" and missing:
            message = f"the build has no {', '.join(str(role) for role in missing)}"[:_MESSAGE_MAX]
            found.append(warning(OUTPUT_MISSING, CHECKS_FILE, message, subject="project"))
    return found


def _readback_unavailable(results: Sequence[CheckResult]) -> list[Finding]:
    """One warning naming each part and plate whose readback couldn't run, because the kernel environment lacks the
    libraries that read print files back (bead bhn-pc07o): the results stay ``unknown`` with
    ``readback.oracle_missing``, and the build says so beside them, never ``succeeded`` with no finding."""
    subjects = sorted({each.subject for each in results if each.reason == READBACK_ORACLE_MISSING})
    if not subjects:
        return []
    message = (
        "the kernel environment has no lib3mf (py-lib3mf on Linux arm64) or trimesh, or lib3mf doesn't load, so "
        f"the print files of {', '.join(subjects)} weren't read back and their readback is unknown"
    )[:_MESSAGE_MAX]
    return [warning(READBACK_UNAVAILABLE, CHECKS_FILE, message, subject="project", action=_READBACK_ACTION)]

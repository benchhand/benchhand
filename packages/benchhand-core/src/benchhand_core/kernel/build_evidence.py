# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence a finished build is credited from (design-v8.7 §5 Build, §3 Build tree; M3.7, bead bhn-ni4ib.8).

A ``model/build`` job's journal row and kept result say what the job reported. They are no proof that its job
directory holds the build: the directory may have been removed, or hold another job's files. So ``jobs.status``,
``jobs.cancel`` and ``jobs.result`` credit a succeeded build only once :func:`build_evidence` finds, below the
project folder, with no link followed and every read bounded:

- the job directory ``.benchhand/tmp/job-<job_id>/``, named by the very id the journal and the payload name;
- its ``receipt.json``, a regular file the ``store/receipt`` schema accepts, that names this job, this project and
  the version commit the kept payload names;
- its ``checks.json``, whose bytes hash to the receipt's ``checks_sha256`` and which names the same version commit;
- each output the receipt lists, a regular file at its role that hashes to its ``sha256`` and ``size``; once all
  are read, the receipt, its checks and each output are still the files read, so a receipt withdrawn or a checks
  document replaced while the outputs were read gives no credit;
- exactly one part row for each part the kept payload reports ``built`` or ``reused``, with that state as its
  ``source`` (design-v8.7 §9 Part cache, Binding; M3.9). A reused row names its own entry, ``part-cache/<key>``, and
  every file that entry gave is an output the receipt lists with the entry as its producer
  (:func:`~benchhand_core.kernel.reuse.reused_paths`), its build record hashing to the row's
  ``measurements_sha256``; no output of another part, and no output of a built part, names an entry. A reused part's
  sheet ``drawings/<pn>.pdf`` is never its entry's (a sheet is never cached): it names no entry, whatever its row
  claims, and is the bytes the build's own ``drawing.sheet`` result says it published. A reused part
  the version commit's ``part.toml`` makes has its published STEP ``step/<pn>.step`` listed too, with its entry as
  its producer and the sha256 and size of the kernel STEP that entry gave;
- each ``reused_results`` row, once each, naming its own key's entry, ``result-cache/<kind>/<key>``, with its key
  its key document's, and each output whose producer is a result-cache entry the picture of a reused load case a
  row names, at that case's role (result cache design §5.4, slice 4). A load case's picture is never a part-cache
  entry's: a reused part's picture names the build or the load case's result-cache entry;
- each part row, keyed or not, bound to the version, through a ``source`` folder that is no link and the
  ``[build.inputs]`` the version commit's manifest lists with the sha256 it and the receipt both record. A row with a
  key has its key be its key document's, and :func:`~benchhand_core.kernel.reuse.bound_key` recomputes it from the
  job's staged source and the environment keys the row holds. Each staged file that document reads, the part's files
  and ``lib/``, its ``part.toml``, ``benchhand.toml``, ``materials.toml`` and its process's machine snapshot, must be
  the version commit's, by the commit's manifest or its tree, so a job directory holding another version's source
  binds nothing. A row with no key, a part whose provider's code no key covers, holds the same files to the same
  manifest, its part's files and ``lib/`` exactly the manifest's there, so a model edited in the staged copy is the
  version's no more because the part has no key (bead bhn-vtrqj). No part-cache entry and no provider is read, so an
  evicted entry or a host with no provider installed changes nothing; one pass hashes each staged file once.
- for a build with an assembly, as its kept payload or its receipt's ``viewer/product.glb`` says, a row for every
  document the core renders: the viewer's page and each file of the report (``checks.outputs.DOCUMENT_ROLES``), so
  a receipt written before the build made them is no document build. A reused part's outputs and the documents
  are both listed: neither rule stands in for the other.

Anything else is ``build.evidence_missing``, which names what is missing, or ``build.reuse_unbound`` for a part row
whose key the version commit no longer gives, and the build gets no credit. This is a
build's own check: spec 004's kept-result read of any other kind still doesn't hash anything again (spec 004).
:func:`credited_checks` is the same check, giving the ``checks.json`` results it read once it holds: the advisory
flow engine's ``build`` facts (M3.8, :mod:`benchhand_core.tools.build_facts`).

:func:`copy_built_part` makes the same check of a build, by its job and version commit, with no kept payload: every
rule above but the payload's part states, with the documents required by the receipt's ``viewer/product.glb`` alone,
and the part asked must have a built or reused row. Then it copies that
part's STEP and features document out of the job directory: the receipt's one row of each for the part, each file
read once, with no link followed, within a cap the caller sets, into a new file, and held to the row's sha256 and
size. It gives the part's ``part.toml`` too, as the version commit holds it in git, never the job's staged copy, so
a reader holds what it was asked to the saved part, such as a topology run's load cases. A topology run reads a
part's design space so (design-v8.7 §6 Topology optimisation; M3.21), and never from a path it was handed.

:func:`built_version` makes the same check of a build with its kept result, as ``jobs.result`` does, and gives each
part's STEP and GLB in the job directory and the saved version as git holds it, which a ``model.*`` tool reads the
version's own files from, never the job's staged ``source`` (M3.1b). :func:`receipts_of` lists the job directories
whose receipt names a version commit, newest first, with the parts each receipt has a row for.

:func:`held_build` makes the same check as :func:`copy_built_part`, by a job id and version commit with no kept
payload, and holds its ``outputs_present`` to the receipt as attach does (:func:`outputs_present_refusal`, the one
rule of both). :func:`read_held_output` reads one output of such a build again, held to its receipt row, while the
receipt is still the one judged, and :func:`receipts_by_commit` reads the newest receipts once for several version
commits: ``benchhand serve`` shows a build of a job directory so (spec 009, FR-003; bead bhn-dvcjf.10)."""

from __future__ import annotations

import contextlib
import enum
import errno
import hashlib
import json
import os
import re
import stat
import tomllib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.project.part_schema import PartSupply
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from benchhand_contracts.models.store.result_key_schema import (
    FeaCaseKeyDocument,
    PairKeyDocument,
    SweepSideKeyDocument,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.checks.credit import credited_rows
from benchhand_core.checks.outputs import (
    DOCUMENT_ROLES,
    ENV_LOCK_ROLE,
    Measured,
    PlannedOutput,
    changed_since,
    identity,
    measure,
)
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS, RECEIPT_FILE, RECEIPT_MAX_BYTES
from benchhand_core.kernel.build_stage import STEP_ROLE
from benchhand_core.kernel.field_image import image_role, is_image_role
from benchhand_core.kernel.part_key import KeptDocument, kept_document, staged_paths_or_none
from benchhand_core.kernel.part_plan import StagedFile
from benchhand_core.kernel.result_cache import result_key
from benchhand_core.kernel.reuse import bound_key, legacy_image_roles, producer_of, reused_paths
from benchhand_core.kernel.sheet_stage import TEXTURE_OPEN, sheet_role
from benchhand_core.machines.snapshot import SNAPSHOT_DIR
from benchhand_core.project.committed import CommittedVersion, committed_parts, committed_version
from benchhand_core.project.job import SOURCE_DIR
from benchhand_core.project.manifest import MANIFEST_FILE
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import is_ulid
from benchhand_core.project.versions import read_manifest, tree_prefix
from benchhand_core.record.finding import error

__all__ = [
    "EVIDENCE_MISSING",
    "GLB_MAX_BYTES",
    "REUSE_UNBOUND",
    "SCAN_LIMIT",
    "BuiltFile",
    "BuiltPart",
    "BuiltPartFiles",
    "BuiltVersion",
    "HeldBuild",
    "ReceiptScan",
    "build_evidence",
    "built_version",
    "copy_built_part",
    "credited_checks",
    "credited_receipt",
    "held_build",
    "no_credit",
    "outputs_present_refusal",
    "read_held_output",
    "receipts_by_commit",
    "receipts_of",
    "unbound_part",
    "unbound_rows",
]

EVIDENCE_MISSING = "build.evidence_missing"
REUSE_UNBOUND = "build.reuse_unbound"
CHECKS_FILE = "checks.json"
DOCUMENT_MAX_BYTES = RECEIPT_MAX_BYTES
"""The most bytes of a receipt or ``checks.json`` read: 64 MiB, the most a build's receipt writer publishes."""
DONE = frozenset({"built", "reused"})
"""The part states a kept payload reports a part's outputs with, each of which the receipt has a row for."""
GLB_MAX_BYTES = 1 << 28
"""The most bytes of a part's GLB :func:`built_version` hashes: 256 MiB."""
STAGED_MAX_BYTES = GLB_MAX_BYTES
"""The most bytes of one staged source file a build's credit hashes: a file over it is not the manifest's."""
SCAN_LIMIT = 64
"""The most job directories :func:`receipts_of` looks at, newest first."""
READ_FILES = ("benchhand.toml", "materials.toml")
"""The project files a part's binding reads besides its own: the settings its request is planned from, and the
material its key holds."""
_ENTRY = "part-cache/"
_RESULT_ENTRY = "result-cache/"
_RESULT_KEYS: dict[str, type[FeaCaseKeyDocument | PairKeyDocument | SweepSideKeyDocument]] = {
    "fea": FeaCaseKeyDocument,
    "pair": PairKeyDocument,
    "sweep": SweepSideKeyDocument,
}
_RECEIPT = contract_id("store/receipt.schema.json")
_CHECKS = contract_id("store/checks.schema.json")
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_ACTION = "Build the version again with model.build."
_PRODUCT_GLB = "viewer/product.glb"
_CHUNK = 1 << 20
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
"""A job id, as ``jobs/job``'s ``JobId`` has it: one name of a folder, never a path."""
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class BuiltFile:
    """A file of a build the core copied: the ``path`` of the copy, and the ``role``, ``sha256`` and ``size`` the
    receipt names, which the copy's bytes have."""

    path: Path
    role: str
    sha256: str
    size: int


@dataclass(frozen=True)
class BuiltPart:
    """A built part's ``step`` and ``features`` document, as :func:`copy_built_part` copied them, and the text of
    its ``part.toml`` at the build's version commit, ``part_file``, and of the project's ``materials.toml`` there,
    ``materials_file``, None when the version holds none."""

    step: BuiltFile
    features: BuiltFile
    part_file: str
    materials_file: str | None = None


@dataclass(frozen=True)
class _Held:
    """A job directory whose build holds: its open descriptor, which the caller closes, its receipt, its checks
    document, the project's id and the sha256 of the receipt's bytes that were parsed."""

    folder: int
    receipt: dict[str, Any]
    checks: dict[str, Any]
    project_id: str
    receipt_sha256: str


class _Missing(Exception):
    """The evidence doesn't hold: ``why`` says what is missing."""

    def __init__(self, why: str, code: str = EVIDENCE_MISSING) -> None:
        super().__init__(why)
        self.why = why
        self.code = code


@dataclass(frozen=True)
class _Version:
    """The version commit a receipt names, as git holds it: its manifest of the project and its tree of the
    project's folder."""

    manifest: VersionManifest
    tree: pygit2.Tree


def build_evidence(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> Finding | None:
    """None when the job directory of the build ``job_id`` below the project folder ``root`` holds the whole build
    its kept result ``kept`` reports (the module's rules); else ``build.evidence_missing``."""
    found = credited_checks(root, job_id, kept)
    return found if isinstance(found, Finding) else None


def credited_checks(
    root: Path | None, job_id: str, kept: Mapping[str, Any] | None
) -> list[dict[str, Any]] | Finding:
    """The check results of the ``checks.json`` of the build ``job_id``, as read once, when its job directory below
    ``root`` holds the whole build its kept result ``kept`` reports (the module's rules); else
    ``build.evidence_missing`` or ``build.reuse_unbound``, and no check of it counts. A ``pass`` an older build
    published that the current checks don't give reads as ``unknown``, judged against the ``part.toml`` files of the
    version commit it built (:func:`~benchhand_core.checks.credit.credited_rows`)."""
    held = _held(root, job_id, kept)
    if isinstance(held, Finding):
        return held
    assert root is not None  # _held refuses no root
    version = committed_version(root, _reported_commit(_payload(kept, job_id)))
    parts = {} if version is None else committed_parts(version.tree, version.manifest.parts)
    return credited_rows(held.checks["checks"], parts)


def credited_receipt(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> str | Finding:
    """The sha256 of the very ``receipt.json`` bytes the credit check parsed, when the job directory of the build
    ``job_id`` below ``root`` holds the whole build its kept result ``kept`` reports (the module's rules); else
    ``build.evidence_missing`` or ``build.reuse_unbound``. A caller that reads the receipt again holds those bytes
    to this digest, so it uses only the receipt that was checked."""
    held = _held(root, job_id, kept)
    return held if isinstance(held, Finding) else held.receipt_sha256


def _held(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> _Held | Finding:
    """The held build ``job_id``, its descriptor closed, or the finding that says why it doesn't hold."""
    try:
        payload = _payload(kept, job_id)
        held = _verified_folder(root, (job_id, _reported_commit(payload)), payload)
        os.close(held.folder)
    except _Missing as missing:
        return _missing_finding(job_id, missing)
    return held


def copy_built_part(
    root: Path | None, build: tuple[str, str], pn: str, into: Path, caps: tuple[int, int]
) -> BuiltPart | Finding:
    """The STEP and the features document of the part ``pn`` of the build ``build``, its job id and version commit,
    below the project folder ``root``, copied into the existing folder ``into`` as ``part.step`` and
    ``features.json``, once the whole build holds (the module's rules). ``caps`` is the most bytes of the STEP and
    of the features document copied. Else ``build.evidence_missing``, which says what is missing, such as a receipt
    that lists no STEP or no features document of ``pn``, or ``build.reuse_unbound``."""
    job_id, commit = build
    try:
        held = _verified_folder(root, (job_id, commit), None)
        try:
            if pn not in {row["pn"] for row in held.receipt["parts"]}:
                raise _Missing(f"its receipt has no part row of {pn}, built or reused")
            step, features = _part_rows(held.receipt["outputs"], pn)
            _source_folder(held.folder)
            assert root is not None  # _verified_folder refuses no root
            source = root / JOB_DIRS / f"{JOB_DIR_PREFIX}{job_id}" / SOURCE_DIR
            version = _version(root, source, commit, held.project_id, EVIDENCE_MISSING)
            return BuiltPart(
                _copy_row(held.folder, step, into / "part.step", caps[0]),
                _copy_row(held.folder, features, into / "features.json", caps[1]),
                _part_text(version.tree, pn),
                _materials_text(version.tree),
            )
        finally:
            os.close(held.folder)
    except _Missing as missing:
        return _missing_finding(job_id, missing)


@dataclass(frozen=True)
class BuiltPartFiles:
    """One credited part's geometry in a job directory: its STEP, the receipt's row of it (the published
    ``step/<pn>.step`` of a made part, else the one in its kernel's folder), and its GLB, ``part.glb`` beside the
    kernel's ``features.json``, hashed as it is now. Each ``path`` is absolute, below the job directory."""

    step: Path
    step_sha256: str
    glb: Path
    glb_sha256: str
    glb_size: int


@dataclass(frozen=True)
class BuiltVersion:
    """A build the job directory ``folder`` credits: the saved ``version`` it built, as git holds it, each part with
    a row in its receipt, and the ``receipt`` file, which a call that read the build reports as read, with the sha256
    of the very bytes the credit check parsed."""

    job_id: str
    version: CommittedVersion
    folder: Path
    parts: Mapping[str, BuiltPartFiles]
    receipt: tuple[str, str]


def built_version(root: Path | None, job_id: str, kept: Mapping[str, Any] | None) -> BuiltVersion | Finding:
    """The build ``job_id`` of the project at ``root``, once its job directory holds the whole build its kept result
    ``kept`` reports (the module's rules, as ``jobs.result`` credits a build), with the saved version at the version
    commit its payload names, as git holds it (:func:`~benchhand_core.project.committed.committed_version`). It
    gives each part the receipt has a row for, with its STEP as the receipt lists it and its GLB, and a part whose
    files can't be read is ``build.evidence_missing``, not left out. Else ``build.evidence_missing`` or
    ``build.reuse_unbound``. The caller checks that the job succeeded: a kept result is one only a finished job has."""
    try:
        payload = _payload(kept, job_id)
        commit = _reported_commit(payload)
        held = _verified_folder(root, (job_id, commit), payload)
        try:
            assert root is not None  # _verified_folder refuses no root
            folder = root / JOB_DIRS / f"{JOB_DIR_PREFIX}{job_id}"
            parts = {row["pn"]: _built_part(held, folder, row["pn"]) for row in held.receipt["parts"]}
        finally:
            os.close(held.folder)
        version = committed_version(root, commit)
        if version is None:
            raise _Missing(f"the repository holds no saved version of this project at {commit}")
    except _Missing as missing:
        return _missing_finding(job_id, missing)
    return BuiltVersion(job_id, version, folder, parts, (RECEIPT_FILE, held.receipt_sha256))


def receipts_of(root: Path | None, commit: str) -> list[tuple[str, frozenset[str]]]:
    """The job id of each of the at most :data:`SCAN_LIMIT` newest job directories below ``root`` whose receipt is a
    regular file of its contract that names the version commit ``commit``, newest first, with the parts its receipt
    has a row for. Nothing else of a build is judged: :func:`built_version` judges the one a reader takes."""
    return list(receipts_by_commit(root, {commit}).found.get(commit, ()))


@dataclass(frozen=True)
class ReceiptScan:
    """One look at the receipts of the newest job directories: ``found`` gives, for each version commit asked for
    that one of them names, the job ids newest first with the parts each receipt has a row for. ``complete`` is
    False when there are more job directories than :data:`SCAN_LIMIT`, so the older ones weren't looked at and a
    commit with none found may still have one."""

    found: Mapping[str, Sequence[tuple[str, frozenset[str]]]]
    complete: bool


def receipts_by_commit(root: Path | None, commits: Collection[str]) -> ReceiptScan:
    """:func:`receipts_of` for each version commit of ``commits`` at once: the :data:`SCAN_LIMIT` newest job
    directories are read once for all of them, so job directories of one commit never use up another's look (PR
    #1407 review r1, P1). Nothing else of a build is judged."""
    found: dict[str, list[tuple[str, frozenset[str]]]] = {}
    job_ids = _job_ids(root)
    for job_id in job_ids[:SCAN_LIMIT]:
        try:
            named, rows = _receipt_named(root, job_id)
        except _Missing:
            continue
        if named in commits:
            found.setdefault(named, []).append((job_id, rows))
    return ReceiptScan(found, len(job_ids) <= SCAN_LIMIT)


def outputs_present_refusal(
    checks: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], planned: Collection[str] = ()
) -> str | None:
    """Why the one ``outputs_present`` of the checks document ``checks`` is no evidence of the whole build whose
    receipt lists ``rows``, else None: it must pass, each output its report found must be a row of the receipt, by
    role, sha256 and size, each of the right type, and it must find ``env/lock.txt``, which every build of every part
    plans, and each role of ``planned``. A pass that finds fewer outputs than the plan holds, none included, is no
    evidence of a whole build (PR #1381 delta review, P0; PR #1407 review r1, P0). Attach's reader and
    :func:`held_build` both judge by it."""
    present = [each for each in checks["checks"] if each["check"] == "outputs_present"]
    if len(present) != 1 or present[0]["status"] != CheckResultStatus.pass_.value:
        return "its outputs_present isn't pass"
    report = present[0].get("report")
    found = report.get("outputs") if isinstance(report, Mapping) else None
    listed = {(row["role"], row["sha256"], row["size"]) for row in rows}
    typed = [_found_row(each) for each in found] if isinstance(found, list) else [None]
    if not all(each is not None and each in listed for each in typed):
        return "its outputs_present found outputs its receipt doesn't list"
    missing = sorted({ENV_LOCK_ROLE, *planned} - {each[0] for each in typed if each is not None})
    if missing:
        return f"its outputs_present doesn't find the planned output {missing[0]}"
    return None


def _found_row(each: object) -> tuple[str, str, int] | None:
    """An output ``outputs_present`` reports found, as its role, sha256 and size, or None unless each is of its type."""
    if not isinstance(each, Mapping):
        return None
    role, sha256, size = each.get("role"), each.get("sha256"), each.get("size")
    if isinstance(role, str) and isinstance(sha256, str) and type(size) is int:
        return role, sha256, size
    return None


def no_credit(job_id: str, why: str) -> Finding:
    """``build.evidence_missing`` for the build job ``job_id``: ``why`` says why it is credited with no build."""
    return _missing_finding(job_id, _Missing(why))


@dataclass(frozen=True)
class HeldBuild:
    """A job directory's build that holds by :func:`held_build`: its job id, the version commit, its receipt and
    checks document, and the sha256 of the very receipt bytes that were parsed."""

    job_id: str
    version_commit: str
    receipt: Mapping[str, Any]
    checks: Mapping[str, Any]
    receipt_sha256: str


def held_build(root: Path, build: tuple[str, str]) -> HeldBuild | Finding:
    """The build ``build``, its job id and version commit, once its job directory below ``root`` holds the whole
    build its receipt lists: every rule of this module but the kept payload's part states, as
    :func:`copy_built_part` judges a build, and its one ``outputs_present`` evidence of a whole build, as attach
    requires (:func:`outputs_present_refusal`). No journal is read, so this says nothing of the job's status. Else
    ``build.evidence_missing`` or ``build.reuse_unbound``. Nothing is written."""
    job_id, commit = build
    try:
        held = _verified_folder(root, (job_id, commit), None)
        os.close(held.folder)
        why = outputs_present_refusal(held.checks, held.receipt["outputs"])
        if why is not None:
            raise _Missing(f"it isn't a whole build: {why}")
    except _Missing as missing:
        return _missing_finding(job_id, missing)
    return HeldBuild(job_id, commit, held.receipt, held.checks, held.receipt_sha256)


def read_held_output(root: Path, held: HeldBuild, role: str, cap: int) -> bytes | Finding:
    """The bytes of the output ``role`` of ``held``, read once from its job directory below ``root`` with no link
    followed, within its receipt row's size, and held to that row's sha256 and size, while the job directory's
    receipt is still the bytes ``held`` was judged from. A role its receipt lists no row of, a row of over ``cap``
    bytes, a receipt replaced or withdrawn since, and a file that isn't the row's are ``build.evidence_missing``.
    Nothing is written."""
    rows = [row for row in held.receipt["outputs"] if row["role"] == role]
    try:
        if len(rows) != 1:
            raise _Missing(f"its receipt lists no output {role}")
        if rows[0]["size"] > cap:
            raise _Missing(f"its {role} holds {rows[0]['size']} bytes, over the {cap} this reader takes")
        folder = _job_folder(root, held.job_id)
        try:
            if hashlib.sha256(_read(folder, RECEIPT_FILE)).hexdigest() != held.receipt_sha256:
                raise _Missing("its receipt isn't the one its build was judged from any more")
            return _read_row(folder, rows[0])
        finally:
            os.close(folder)
    except _Missing as missing:
        return _missing_finding(held.job_id, missing)


def _read_row(folder: int, row: Mapping[str, Any]) -> bytes:
    """The bytes of the output ``row`` names below ``folder``, at most its size plus one read, held to the row."""
    role, size = row["role"], row["size"]
    try:
        source = _open_role(folder, role)
    except OSError:
        raise _Missing(f"its output {role} is gone, a link or can't be opened") from None
    chunks: list[bytes] = []
    read = 0
    try:
        while read <= size and (chunk := os.read(source, min(_CHUNK, size + 1 - read))):
            chunks.append(chunk)
            read += len(chunk)
    except OSError as failure:
        raise _Missing(f"its output {role} can't be read: {failure.strerror}") from None
    finally:
        os.close(source)
    data = b"".join(chunks)
    if (hashlib.sha256(data).hexdigest(), len(data)) != (row["sha256"], size):
        raise _Missing(f"its output {role} isn't the file its receipt names")
    return data


def _job_ids(root: Path | None) -> list[str]:
    """The ids of the ``job-<ulid>`` folders of ``.benchhand/tmp``, newest first (a ULID sorts by its time); none
    when the folder can't be opened without following a link."""
    if root is None:
        return []
    try:
        fd = os.open(root, _ROOT)
    except OSError:
        return []
    try:
        for name in JOB_DIRS.split("/"):
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        names = os.listdir(fd)
    except OSError:
        return []
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)
    ids = (name.removeprefix(JOB_DIR_PREFIX) for name in names if name.startswith(JOB_DIR_PREFIX))
    return sorted((each for each in ids if is_ulid(each)), reverse=True)


def _receipt_named(root: Path | None, job_id: str) -> tuple[str, frozenset[str]]:
    """The version commit the receipt of the job directory of ``job_id`` names and the parts it has a row for, once
    the receipt is a regular file of its contract; ``_Missing`` otherwise. Nothing else of the build is judged."""
    if root is None:
        raise _Missing("the call names no open project to read its job directory in")
    folder = _job_folder(root, job_id)
    try:
        receipt = _document(_read(folder, RECEIPT_FILE), _RECEIPT, RECEIPT_FILE)
    finally:
        os.close(folder)
    return str(receipt["recipe"]["version_commit"]), frozenset(row["pn"] for row in receipt["parts"])


def _built_part(held: _Held, folder: Path, pn: str) -> BuiltPartFiles:
    """The files of the part ``pn``: its STEP row, and the GLB beside its kernel's ``features.json``, read once,
    within :data:`GLB_MAX_BYTES`, with no link followed."""
    step, features = _part_rows(held.receipt["outputs"], pn)
    role = features["role"].removesuffix("features.json") + "part.glb"
    try:
        fd = _open_role(held.folder, role)
    except OSError:
        raise _Missing(f"its output {role} is gone, a link or can't be opened") from None
    try:
        digest, size = _hash_into(fd, GLB_MAX_BYTES)
    except OSError as failure:
        raise _Missing(f"its output {role} can't be read: {failure.strerror}") from None
    finally:
        os.close(fd)
    if size > GLB_MAX_BYTES:
        raise _Missing(f"its output {role} is over {GLB_MAX_BYTES} bytes")
    return BuiltPartFiles(folder / step["role"], step["sha256"], folder / role, digest, size)


def _hash_into(source: int, cap: int) -> tuple[str, int]:
    """The sha256 of ``source`` and the count of its bytes, at most ``cap`` plus one are read."""
    digest, count = hashlib.sha256(), 0
    while count <= cap and (chunk := os.read(source, min(_CHUNK, cap + 1 - count))):
        digest.update(chunk)
        count += len(chunk)
    return digest.hexdigest(), count


def _missing_finding(job_id: str, missing: _Missing) -> Finding:
    named = _JOB_ID.fullmatch(job_id) is not None
    shown = f"{JOB_DIRS}/{JOB_DIR_PREFIX}{job_id}" if named else JOB_DIRS
    message = (
        f"the build job {job_id if named else repr(job_id[:64])} is credited with no build: {missing.why}"
    )
    return error(missing.code, shown, message[:4000], subject=job_id if named else "job", action=_ACTION)


def _verified_folder(root: Path | None, build: tuple[str, str], payload: Mapping[str, Any] | None) -> _Held:
    """A descriptor of the job directory of the build ``build``, its job id and version commit, below ``root``, with
    its receipt and checks document, once the whole build holds (the module's rules), its part rows held to the kept
    ``payload``'s part states when there is one, and its documents to an assembly the payload or the receipt's
    product GLB reports; the caller closes the descriptor."""
    job_id, commit = build
    project_id = _project_id(root)
    assert root is not None  # _project_id refuses no root
    folder = _job_folder(root, job_id)
    try:
        assembled = payload is not None and payload.get("assembly") == "built"
        receipt, checks, digest = _check_folder(folder, (job_id, project_id, commit), assembled=assembled)
        if payload is not None:
            _check_states(receipt["parts"], payload)
        _check_rows(receipt, _drawn_sheets(checks))
        if receipt["parts"]:
            _source_folder(folder)
            source = root / JOB_DIRS / f"{JOB_DIR_PREFIX}{job_id}" / SOURCE_DIR
            _check_parts(root, (source, project_id), receipt, receipt["parts"])
    except BaseException:
        os.close(folder)
        raise
    return _Held(folder, receipt, checks, project_id, digest)


def _payload(kept: Mapping[str, Any] | None, job_id: str) -> Mapping[str, Any]:
    payload = kept.get("payload") if isinstance(kept, Mapping) else None
    if not isinstance(payload, Mapping) or payload.get("job_id") != job_id:
        raise _Missing("its kept result holds no build payload of this job")
    return payload


def _reported_commit(payload: Mapping[str, Any]) -> str:
    commit = payload.get("version_commit")
    if not isinstance(commit, str):
        raise _Missing("its kept result names no version commit")
    return commit


def _project_id(root: Path | None) -> str:
    opened = None if root is None else inspect_project(root)
    if not isinstance(opened, Opened):
        raise _Missing("the call names no open project to read its job directory in")
    return opened.project_id


def _job_folder(root: Path, job_id: str) -> int:
    """A descriptor of ``.benchhand/tmp/job-<job_id>/`` below ``root``, each folder opened with no link followed. A
    root gone since the project was inspected is missing evidence too."""
    if not _JOB_ID.fullmatch(job_id):
        raise _Missing("its job id isn't a job id, one folder name")
    try:
        fd = os.open(root, _ROOT)
    except OSError:
        raise _Missing("its project folder can't be opened") from None
    try:
        for name in (*JOB_DIRS.split("/"), f"{JOB_DIR_PREFIX}{job_id}"):
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
    except OSError:
        os.close(fd)
        raise _Missing("its job directory is gone, a link or no folder") from None
    return fd


def _source_folder(folder: int) -> None:
    """``_Missing`` unless the job directory's ``source`` is a folder, not a link: binding reads it by its path."""
    try:
        os.close(os.open(SOURCE_DIR, _FOLDER, dir_fd=folder))
    except OSError:
        raise _Missing(f"its {SOURCE_DIR} is gone, a link or no folder") from None


def _read(folder: int, name: str) -> bytes:
    """The bytes of the regular file ``name`` in ``folder``, read once with no link followed, within the bound."""
    return _read_seen(folder, name)[0]


def _read_seen(folder: int, name: str) -> tuple[bytes, Measured]:
    """:func:`_read`, with the file as it was read, so the shared recheck (:func:`_check_outputs`) finds it
    unchanged once the outputs are read too."""
    try:
        fd = os.open(name, _FILE, dir_fd=folder)
    except OSError as failure:
        why = "is missing" if failure.errno == errno.ENOENT else "is a link or can't be opened"
        raise _Missing(f"its {name} {why}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > DOCUMENT_MAX_BYTES:
            raise _Missing(f"its {name} isn't a regular file within {DOCUMENT_MAX_BYTES} bytes")
        chunks: list[bytes] = []
        left = DOCUMENT_MAX_BYTES + 1
        while left > 0 and (chunk := os.read(fd, left)):
            chunks.append(chunk)
            left -= len(chunk)
    except OSError:
        raise _Missing(f"its {name} can't be read") from None
    finally:
        os.close(fd)
    if left <= 0:
        raise _Missing(f"its {name} is over {DOCUMENT_MAX_BYTES} bytes")
    data = b"".join(chunks)
    found: dict[str, object] = {
        "role": name,
        "subject": name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }
    return data, Measured(PlannedOutput(name, name), found, identity(info))


def _document(data: bytes, schema: str, name: str) -> dict[str, Any]:
    try:
        found = json.loads(data)
    except (ValueError, RecursionError):
        raise _Missing(f"its {name} isn't JSON") from None
    if not isinstance(found, dict) or violations(schema, found):
        raise _Missing(f"its {name} breaks its contract")
    return found


def _check_folder(
    folder: int, expected: tuple[str, str, str], *, assembled: bool
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """The receipt and the checks document of the open job directory ``folder``, with the sha256 of the receipt's
    bytes read once, once its receipt, its checks and its outputs hold against the job's id, the project's and the
    reported version commit; a build ``assembled`` needs a row for each document too."""
    job_id, project_id, commit = expected
    data, receipt_seen = _read_seen(folder, RECEIPT_FILE)
    receipt = _document(data, _RECEIPT, RECEIPT_FILE)
    named = (receipt["job_id"], receipt["project_id"], receipt["recipe"]["version_commit"])
    if named != expected:
        raise _Missing(
            f"its receipt names the job {named[0]} of the project {named[1]} at {named[2]}, not the job "
            f"{job_id} of {project_id} at {commit}"
        )
    checks, checks_seen = _read_seen(folder, CHECKS_FILE)
    if hashlib.sha256(checks).hexdigest() != receipt["checks_sha256"]:
        raise _Missing(f"its {CHECKS_FILE} isn't the one its receipt names")
    document = _document(checks, _CHECKS, CHECKS_FILE)
    if document.get("version_commit") != commit:
        raise _Missing(f"its {CHECKS_FILE} names another version commit")
    _check_documents(receipt["outputs"], assembled=assembled)
    _check_outputs(folder, receipt["outputs"], (receipt_seen, checks_seen))
    return receipt, document, hashlib.sha256(data).hexdigest()


def _drawn_sheets(checks: Mapping[str, Any]) -> dict[str, str]:
    """The sheets a build's ``checks.json`` says it drew and published itself: the sha256 of each ``drawings/<PN>.pdf``
    by its role, from each ``drawing.sheet`` result that reads ``pass``, or ``unknown`` with
    ``drawing.texture_open``, and whose report names that part's sheet role and its bytes (``sheet_stage``)."""
    drawn: dict[str, str] = {}
    for result in checks.get("checks") or ():
        if not isinstance(result, Mapping) or result.get("check") != "drawing.sheet":
            continue
        if (result.get("status"), result.get("reason")) not in (("pass", None), ("unknown", TEXTURE_OPEN)):
            continue
        report = result.get("report")
        subject = result.get("subject")
        if (
            isinstance(report, Mapping)
            and isinstance(subject, str)
            and report.get("role") == sheet_role(subject)
        ):
            sha256 = report.get("sha256")
            if isinstance(sha256, str):
                drawn[sheet_role(subject)] = sha256
    return drawn


def _check_rows(receipt: Mapping[str, Any], drawn: Mapping[str, str]) -> None:
    """The receipt's part rows against its outputs (the module's rules). ``drawn`` names the sheets the build drew
    itself (:func:`_drawn_sheets`), which a reused part's outputs may hold beside its entry's."""
    rows: Sequence[Mapping[str, Any]] = receipt["parts"]
    pns = [row["pn"] for row in rows]
    if len(set(pns)) != len(pns):
        raise _Missing("its receipt lists a part twice")
    entries = _entries(rows)
    documents = _documents(entries)
    _check_producers(receipt["outputs"], entries, drawn, documents)
    _check_results(receipt)
    for entry, row in entries.items():
        _check_reused(row, documents[entry], receipt["outputs"])


def _check_states(rows: Sequence[Mapping[str, Any]], payload: Mapping[str, Any]) -> None:
    """One row for each part the payload reports built or reused, with that state as its source."""
    done = {
        row.get("pn"): row.get("state")
        for row in payload.get("parts") or ()
        if isinstance(row, Mapping) and row.get("state") in DONE
    }
    if {row["pn"]: row["source"] for row in rows} != done:
        raise _Missing("its receipt's part rows aren't the parts its kept result reports built or reused")


def _entries(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """Each reused row by the entry it names, which must be its own key's; a key always comes with its document."""
    entries: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        if ("key" in row) != ("key_document" in row):
            raise _Missing(
                f"its part row {row['pn']} names a key without its key document, or one without it"
            )
        if row["source"] != "reused":
            continue
        if row["entry"] != producer_of(row["key"]):
            raise _Missing(f"its part row {row['pn']} names an entry other than its key's")
        entries[row["entry"]] = row
    return entries


def _documents(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, KeptDocument]:
    """The key document of each reused row, by its entry, of either schema (:func:`kept_document`)."""
    found: dict[str, KeptDocument] = {}
    for entry, row in entries.items():
        try:
            found[entry] = kept_document(row["key_document"])
        except ValidationError:
            raise _Missing(f"its part row {row['pn']} holds no key document") from None
    return found


def _check_producers(
    outputs: Sequence[Mapping[str, Any]],
    entries: Mapping[str, Mapping[str, Any]],
    drawn: Mapping[str, str],
    documents: Mapping[str, KeptDocument],
) -> None:
    """No output names an entry but its own reused part's, and every output of a reused part names its entry, but
    the part's sheet: a sheet is never cached (M4.12), so a reused part's sheet is drawn again, and its
    ``drawings/<PN>.pdf`` names no entry, whatever producer its row claims. It is held to the bytes this build's
    ``drawing.sheet`` says it published (``drawn``), so a sheet left over or planted beside a reused part gets no
    credit, its row naming the build or the part's own entry. A load case's picture names no part entry, but one a
    ``benchhand.part-key/1`` row's key lists, which that part's entry gave (``documents``)."""
    by_part = {row["pn"]: entry for entry, row in entries.items()}
    legacy = {role for document in documents.values() for role in legacy_image_roles(document)}
    for output in outputs:
        producer, subject, role = output["producer"], output["subject"], output["role"]
        owner = entries.get(producer)
        foreign = producer.startswith(_ENTRY) and (owner is None or owner["pn"] != subject)
        if subject not in by_part:
            bound = not foreign
        elif is_image_role(role) and role not in legacy:  # a load case's picture is its result-cache entry's
            bound = not producer.startswith(_ENTRY)
        elif role == sheet_role(subject):
            bound = not producer.startswith(_ENTRY) and drawn.get(role) == output["sha256"]
        else:
            bound = producer == by_part[subject]
        if not bound:
            raise _Missing(f"its output {role} names a producer its part row doesn't give it")


def _check_results(receipt: Mapping[str, Any]) -> None:
    """Each reused result row names its own key's entry, once, with its key its key document's, and each output
    whose producer is a result-cache entry is the picture of a reused load case a row names, at its role."""
    documents: dict[str, FeaCaseKeyDocument | None] = {}
    for row in receipt.get("reused_results") or ():
        kind = row["kind"]
        try:
            document = _RESULT_KEYS[kind].model_validate(row["key_document"])
            key = result_key(document)
        except (KeyError, ValidationError, ValueError):
            raise _Missing(f"its reused result {row['entry']} holds no key document of its kind") from None
        if key != row["key"] or row["entry"] != f"{_RESULT_ENTRY}{kind}/{key}" or row["entry"] in documents:
            raise _Missing(f"its reused result {row['entry']} isn't its key document's, or is listed twice")
        documents[row["entry"]] = document if isinstance(document, FeaCaseKeyDocument) else None
    for output in receipt["outputs"]:
        producer, role = output["producer"], output["role"]
        if not producer.startswith(_RESULT_ENTRY):
            continue
        document = documents.get(producer)
        if document is None or (output["subject"], role) != (
            document.pn,
            image_role(document.pn, document.load_case.id),
        ):
            raise _Missing(f"its output {role} names a result-cache entry no reused load case of it gives")


def _check_reused(
    row: Mapping[str, Any], document: KeptDocument, outputs: Sequence[Mapping[str, Any]]
) -> None:
    """Every file the reused part's entry gave, its key ``document`` says, listed at its path with the entry as its
    producer, its build record the one ``measurements_sha256`` names."""
    paths = reused_paths(document)
    if paths is None:
        raise _Missing(f"its part row {row['pn']}'s key document names no file of its entry")
    listed = {output["role"]: output for output in outputs}
    for path in paths.values():
        output = listed.get(path)
        if output is None or output["producer"] != row["entry"] or output["subject"] != row["pn"]:
            raise _Missing(f"its receipt doesn't list {path}, a file {row['pn']}'s entry gave")
    if listed[paths["part-build"]]["sha256"] != row["measurements_sha256"]:
        raise _Missing(f"its {paths['part-build']} isn't the build record {row['pn']}'s row names")


def unbound_rows(receipt: Mapping[str, Any], checks: Mapping[str, Any]) -> str | None:
    """Why the part rows of ``receipt`` don't bind to its outputs, or None: no part twice, each key with its key
    document, each reused row naming its key's entry, and each output named by a part-cache entry owned by its part's
    reused row, but a reused part's sheet, which ``checks``, the build's validated ``checks.json``, says it drew
    (the module's rules, the job reader's). A receipt whose rows were dropped, its outputs left naming entries, is
    so."""
    try:
        _check_rows(receipt, _drawn_sheets(checks))
    except _Missing as missing:
        return missing.why
    return None


def unbound_part(
    root: Path, source: Path, receipt: Mapping[str, Any], checks: Mapping[str, Any]
) -> str | None:
    """Why a part row of ``receipt``, keyed or not, isn't bound to its version commit through ``source``, a folder
    holding the version's source as a job stages it, or None when every one is (the module's rules). A release
    reads a kept build's receipt so (design-v8.7 §2 Required outputs, O19), with the job directory long gone. The
    rows are held to the receipt's outputs first, with the build's validated ``checks`` (:func:`unbound_rows`)."""
    rows = unbound_rows(receipt, checks)
    if rows is not None:
        return rows
    if not receipt["parts"]:
        return None
    try:
        _check_parts(root, (source, receipt["project_id"]), receipt, receipt["parts"])
    except _Missing as missing:
        return missing.why
    return None


def _check_parts(
    root: Path, staged: tuple[Path, str], receipt: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
) -> None:
    """Each part row, keyed or not, bound to the version commit through the staged ``source`` (the module's rules)."""
    source, project_id = staged
    version = _version(root, source, receipt["recipe"]["version_commit"], project_id)
    inputs = _staged_inputs(source, receipt["recipe"]["inputs"], version.manifest)
    digests: dict[Path, str] = {}
    for row in rows:
        if "key" not in row:
            if not _unkeyed_held(source, row["pn"], version, digests):
                why = f"its part row {row['pn']}'s staged files aren't the version commit's"
                raise _Missing(why, REUSE_UNBOUND)
            continue
        document = bound_key(source, row, inputs, digests)
        if document is None or not _committed(source, document, version, digests):
            why = f"its part row {row['pn']} names a key the version commit's source and the row don't give"
            raise _Missing(why, REUSE_UNBOUND)
        if row["source"] == "reused" and _made(version.tree, row["pn"]):
            _check_published(row, document, receipt["outputs"])


def _made(tree: pygit2.Tree, pn: str) -> bool:
    """Whether the version commit's ``parts/<pn>/part.toml`` makes the part, which the build publishes the STEP
    of as ``step/<pn>.step``; ``_Missing`` when that file can't be read."""
    try:
        supply = tomllib.loads(_part_text(tree, pn)).get("supply")
    except tomllib.TOMLDecodeError:
        raise _Missing(f"the version commit's parts/{pn}/part.toml can't be read") from None
    return supply == PartSupply.make.value


def _part_text(tree: pygit2.Tree, pn: str) -> str:
    """The text of the version commit's ``parts/<pn>/part.toml``, read bounded; ``_Missing`` when it can't be."""
    path = f"parts/{pn}/part.toml"
    try:
        entry = tree[path]
        if not isinstance(entry, pygit2.Blob) or entry.size > DOCUMENT_MAX_BYTES:
            raise KeyError(path)
        return entry.data.decode()
    except (KeyError, UnicodeDecodeError):
        raise _Missing(f"the version commit's {path} can't be read") from None


def _materials_text(tree: pygit2.Tree) -> str | None:
    """The text of the version commit's ``materials.toml``, read bounded, or None when it holds none; ``_Missing``
    when it can't be read."""
    try:
        entry = tree["materials.toml"]
    except KeyError:
        return None
    try:
        if not isinstance(entry, pygit2.Blob) or entry.size > DOCUMENT_MAX_BYTES:
            raise KeyError("materials.toml")
        return entry.data.decode()
    except (KeyError, UnicodeDecodeError):
        raise _Missing("the version commit's materials.toml can't be read") from None


def _check_published(
    row: Mapping[str, Any], document: KeptDocument, outputs: Sequence[Mapping[str, Any]]
) -> None:
    """The published STEP of the reused made part ``row`` is listed with its entry as its producer, and is the
    kernel STEP that entry gave, by sha256 and size."""
    pn = row["pn"]
    role = f"{STEP_ROLE}/{pn}.step"
    listed = {output["role"]: output for output in outputs}
    kernel = listed.get((reused_paths(document) or {}).get(STEP_ROLE, ""))
    published = listed.get(role)
    if kernel is None or published is None:
        raise _Missing(f"its receipt doesn't list {role}, the STEP {pn}'s entry gave")
    fields = ("producer", "subject", "sha256", "size")
    if tuple(published[field] for field in fields) != (row["entry"], pn, kernel["sha256"], kernel["size"]):
        raise _Missing(f"its {role} isn't the STEP {pn}'s entry gave")


def _version(root: Path, source: Path, commit: str, project_id: str, code: str = REUSE_UNBOUND) -> _Version:
    """The version commit's manifest of the project, read in the folder the staged manifest names, and its tree
    of that folder; ``_Missing`` with ``code`` when git holds no such version of this project."""
    store = find_store(root)
    try:
        staged = VersionManifest.model_validate_json(_bounded(source / MANIFEST_FILE))
    except (OSError, ValidationError):
        raise _Missing(f"its staged {MANIFEST_FILE} can't be read") from None
    if not isinstance(store, Store):
        raise _Missing("the project's repository can't be opened", code)
    try:
        oid = pygit2.Oid(hex=commit)
        manifest = read_manifest(store.repo, oid, staged.project)
        tree = store.repo[oid].peel(pygit2.Tree)
        prefix = tree_prefix(staged.project).rstrip("/")
        if prefix:
            tree = store.repo[tree[prefix].id].peel(pygit2.Tree)
    except (KeyError, ValueError, pygit2.GitError):
        raise _Missing(f"the repository holds no version commit {commit} of the project", code) from None
    if manifest is None or manifest.project_id != project_id:
        raise _Missing(f"the version commit {commit} holds no manifest of this project", code)
    return _Version(manifest, tree)


def _staged_inputs(
    source: Path, recorded: Mapping[str, str], manifest: VersionManifest
) -> dict[str, StagedFile]:
    """Each ``[build.inputs]`` file the version commit's manifest lists, at its staged path, with the sha256 the
    manifest records; ``_Missing`` when the receipt records other inputs or other sha256."""
    if {name: entry.sha256 for name, entry in manifest.inputs.items()} != dict(recorded):
        raise _Missing("its receipt records other inputs than its version commit's manifest", REUSE_UNBOUND)
    return {name: StagedFile(source / entry.path, entry.sha256) for name, entry in manifest.inputs.items()}


def _listed(version: _Version, pn: str) -> dict[str, str]:
    """The version manifest's files under ``parts/<pn>/`` and ``lib/``, except ``parts/<pn>/part.toml``, by path."""
    own = f"parts/{pn}/part.toml"
    return {
        path: sha256
        for path, sha256 in version.manifest.source.items()
        if path.startswith((f"parts/{pn}/", "lib/")) and path != own
    }


def _read_held(source: Path, pn: str, version: _Version, digests: dict[Path, str]) -> bool:
    """Whether the staged ``parts/<pn>/part.toml``, which the manifest must list, and :data:`READ_FILES` are the
    manifest's, by sha256."""
    own = f"parts/{pn}/part.toml"
    if own not in version.manifest.source:
        return False
    return all(
        _matches(_staged_sha256(source / path, digests), version.manifest.source.get(path))
        for path in (own, *READ_FILES)
    )


def _unkeyed_held(source: Path, pn: str, version: _Version, digests: dict[Path, str]) -> bool:
    """Whether every staged file a part with no key is built from, its ``part.toml``, its files and ``lib/``, is
    the version commit's: exactly the manifest's files there, by sha256. A part the build credits has no key when
    its provider's code isn't keyed, and its model is no less the version's for that. The names are compared to the
    manifest's before any file is read, so a file the manifest doesn't list is never hashed."""
    listed = _listed(version, pn)
    staged = staged_paths_or_none(source, pn)
    if staged is None or staged.keys() != listed.keys():
        return False
    return all(
        _matches(_staged_sha256(path, digests), listed[name]) for name, path in staged.items()
    ) and _read_held(source, pn, version, digests)


def _committed(source: Path, document: KeptDocument, version: _Version, digests: dict[Path, str]) -> bool:
    """Whether each staged file the binding of ``document``'s part read is the version commit's: its files under
    ``parts/<pn>/`` and ``lib/``, exactly the manifest's there, its ``part.toml`` and :data:`READ_FILES`, by the
    manifest's sha256, and its process's machine snapshot by the commit's blob."""
    pn = document.pn
    if document.files != _listed(version, pn) or not _read_held(source, pn, version, digests):
        return False
    process = document.part.get("process")
    if not isinstance(process, str):
        return True
    snapshot = f"{SNAPSHOT_DIR}/{process}.json"
    return _matches(_staged_sha256(source / snapshot, digests), _blob_sha256(version.tree, snapshot))


class Staged(enum.Enum):
    """What a staged path holds when it isn't a regular file read whole: nothing at all, or something not read."""

    ABSENT = "nothing exists at the path"
    UNREADABLE = "a link, a directory, a file over the bound, or a file that can't be read"


def _matches(staged: str | Staged, expected: str | None) -> bool:
    """Whether a staged path is the manifest's: its sha256 is the one listed, or, where the manifest lists none,
    nothing exists there. A path that holds something not read is never the manifest's, listed or not."""
    if isinstance(staged, Staged):
        return staged is Staged.ABSENT and expected is None
    return staged == expected


def _staged_sha256(path: Path, digests: dict[Path, str]) -> str | Staged:
    """The sha256 of the staged regular file ``path``, kept in ``digests``, read within :data:`STAGED_MAX_BYTES`
    with no link followed; :attr:`Staged.ABSENT` when nothing exists there, and :attr:`Staged.UNREADABLE` when
    something does that is a link, not a regular file, over the bound or can't be read."""
    if path in digests:
        return digests[path]
    try:
        fd = os.open(path, _FILE)
    except (FileNotFoundError, NotADirectoryError):
        return Staged.ABSENT
    except OSError:
        return Staged.UNREADABLE
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return Staged.UNREADABLE
        digest, size = _hash_into(fd, STAGED_MAX_BYTES)
    except OSError:
        return Staged.UNREADABLE
    finally:
        os.close(fd)
    if size > STAGED_MAX_BYTES:
        return Staged.UNREADABLE
    digests[path] = digest
    return digest


def _blob_sha256(tree: pygit2.Tree, path: str) -> str | None:
    """The sha256 of the blob at ``path`` in ``tree``, within the reader's bound; None when there is none."""
    try:
        entry = tree[path]
    except KeyError:
        return None
    if not isinstance(entry, pygit2.Blob) or entry.size > DOCUMENT_MAX_BYTES:
        return None
    return hashlib.sha256(entry.data).hexdigest()


def _bounded(path: Path) -> bytes:
    """The bytes of the regular file ``path``, its last component opened with no link followed, within the bound."""
    with os.fdopen(os.open(path, _FILE), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > DOCUMENT_MAX_BYTES:
            raise OSError(errno.EINVAL, "not a regular file within the bound")
        return file.read(DOCUMENT_MAX_BYTES + 1)


def _check_documents(rows: list[dict[str, Any]], *, assembled: bool) -> None:
    """A build with an assembly, as its payload or its receipt's product GLB says, lists every document the core
    renders; a receipt with no row of one isn't the receipt of a whole build with an assembly."""
    roles = {row["role"] for row in rows}
    if not assembled and _PRODUCT_GLB not in roles:
        return
    missing = [role for role in DOCUMENT_ROLES if role not in roles]
    if missing:
        raise _Missing(f"its receipt lists no {missing[0]}, which a build with an assembly holds")


def _check_outputs(folder: int, rows: list[dict[str, Any]], read: Sequence[Measured]) -> None:
    """Each output the receipt lists is the file it names, and every one of them, the receipt and the checks
    document ``read`` included, is still the file read once all are measured, so outputs that never stood together,
    as a concurrent restore can leave, and a receipt or checks withdrawn or replaced while the outputs were read, as
    a build's own rollback can do, get no credit."""
    plan = [PlannedOutput(row["role"], row["subject"]) for row in rows]
    measured = measure(plan, folder)
    for row, found in zip(rows, measured, strict=True):
        if found.found is None or (found.found["sha256"], found.found["size"]) != (
            row["sha256"],
            row["size"],
        ):
            raise _Missing(f"its output {row['role']} isn't the file its receipt names")
    try:
        changed = changed_since((*read, *measured), folder)
    except OSError:
        raise _Missing("its outputs can't be read again") from None
    if changed:
        raise _Missing(f"its {changed[0]} changed while its outputs were read")


def _part_rows(rows: list[dict[str, Any]], pn: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The receipt's one row of the STEP of ``pn`` and its one row of the features document, in its kernel's folder.
    The STEP is a made part's published ``step/<pn>.step`` when the receipt lists one, else the one in its kernel's
    folder: a reused made part lists both, the published one held to the kernel STEP its entry gave."""
    mine = [row for row in rows if row["subject"] == pn]
    published = [row for row in mine if row["role"] == f"{STEP_ROLE}/{pn}.step"]
    steps = published or [row for row in mine if _in_kernel(row["role"], pn, "part.step")]
    features = [row for row in mine if _in_kernel(row["role"], pn, "features.json")]
    for found, what in ((steps, "STEP"), (features, "features document")):
        if len(found) != 1:
            raise _Missing(f"its receipt lists {len(found)} {what} rows of {pn}, not one")
    return steps[0], features[0]


def _in_kernel(role: str, pn: str, name: str) -> bool:
    """Whether ``role`` is the file ``name`` of ``pn`` in a kernel's folder, ``kernel/<kernel>/parts/<pn>/<name>``."""
    return role.startswith("kernel/") and role.endswith(f"/parts/{pn}/{name}") and role.count("/") == 4


def _copy_row(folder: int, row: dict[str, Any], target: Path, cap: int) -> BuiltFile:
    """Copy the output ``row`` names, below the open job directory ``folder``, to the new file ``target``: read once
    with no link followed, at most ``cap`` bytes, and held to the row's sha256 and size."""
    role, size = row["role"], row["size"]
    if size > cap:
        raise _Missing(f"its {role} holds {size} bytes, over the {cap} this reader takes")
    try:
        source = _open_role(folder, role)
    except OSError:
        raise _Missing(f"its output {role} is gone, a link or can't be opened") from None
    try:
        digest, copied = _copy_into(source, target, size)
    except OSError as failure:
        raise _Missing(f"its output {role} can't be copied: {failure.strerror}") from None
    finally:
        os.close(source)
    if (digest, copied) != (row["sha256"], size):
        raise _Missing(f"its output {role} isn't the file its receipt names")
    return BuiltFile(target, role, digest, size)


def _open_role(folder: int, role: str) -> int:
    """A descriptor of the regular file at ``role`` below ``folder``, each part opened with no link followed."""
    *folders, name = role.split("/")
    fd = os.dup(folder)
    try:
        for each in folders:
            child = os.open(each, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        found = os.open(name, _FILE, dir_fd=fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(found).st_mode):
        os.close(found)
        raise OSError(errno.EINVAL, "not a regular file")
    return found


def _copy_into(source: int, target: Path, size: int) -> tuple[str, int]:
    """The sha256 and the count of the bytes read from ``source``, at most ``size`` plus one, each written to the new
    file ``target``."""
    digest, copied = hashlib.sha256(), 0
    out = os.open(target, _NEW, 0o600)
    try:
        while copied <= size and (chunk := os.read(source, min(_CHUNK, size + 1 - copied))):
            digest.update(chunk)
            copied += len(chunk)
            view = memoryview(chunk)
            while view:
                view = view[os.write(out, view) :]
    finally:
        os.close(out)
    return digest.hexdigest(), copied

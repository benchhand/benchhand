# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outputs a build plans before dispatch, and the ``outputs_present`` check over them (design-v8.7 §2 Required
outputs, §14 M3.2).

The plan holds the core's roles: the STEP of each made part, the product STEP, the viewer and its GLB, the report in
JSON, HTML and PDF with its BOM CSV, the build guide ``report/assembly.html`` when the project has assembly
operations (O13, M4.10), the environment lock, and ``print/hints.json`` once for a build with an FDM part, with one
row per FDM part (C-43). A role is a path in the build tree. Each process plugin adds the roles its
``required_outputs`` returns (:mod:`benchhand_core.process.run`); sheets and the document add theirs in their beads.

``outputs_present`` passes only when every planned role holds bytes, with their sha256 and size, both taken from one
read of one open file. A planned role with none is ``fail`` with ``output.missing``, and an output a plugin returned
for a role it didn't plan is ``fail`` with ``output.unplanned``.

:func:`measure` reads each role once, contained: every folder of the role is opened from the one above it, starting
at the build tree, and the file itself, with no link followed, and a file past :data:`OUTPUT_MAX_BYTES` is read no
further. So a link at a role, or at a folder on its way, to a file outside the tree, such as a sibling worktree's
build, is missing, never credited. A build that writes a document of its outputs, such as a receipt, passes the
same measurement to ``outputs_present``, so the check and the document describe the same bytes, and asks
:func:`changed_since` just before it publishes, so a role replaced or removed since is never recorded."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.checks.expected import OUTPUTS_PRESENT, PROJECT, ExpectedPair, Parts, made_parts
from benchhand_core.checks.matching import passed, result

__all__ = [
    "DOCUMENT_ROLES",
    "ENV_LOCK_ROLE",
    "GUIDE_ROLE",
    "OUTPUT_MAX_BYTES",
    "OUTPUT_MISSING",
    "OUTPUT_UNPLANNED",
    "SHARED_ROLES",
    "Measured",
    "PlannedOutput",
    "changed_since",
    "core_outputs",
    "has_operations",
    "identity",
    "measure",
    "measured_outputs",
    "outputs_present",
]

OUTPUT_MISSING = "output.missing"
OUTPUT_UNPLANNED = "output.unplanned"

DOCUMENT_ROLES = (
    "viewer/index.html",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
)
"""The roles the core renders itself for a build with an assembly: the viewer's page and the report's files, the
BOM CSV among them (design-v8.7 §3 Build tree, [C-30])."""
GUIDE_ROLE = "report/assembly.html"
"""The role of the build guide, which the core renders beside the report, planned only for a project with assembly
operations (design-v8.7 §2 Required outputs, O13)."""
ENV_LOCK_ROLE = "env/lock.txt"
"""The role of the environment lock: the locked requirements of each provider environment the build ran in, which the
core writes in every build (design-v8.7 §2 Required outputs, §9)."""
_PRODUCT_ROLES = (
    "step/product.step",
    DOCUMENT_ROLES[0],
    "viewer/product.glb",
    *DOCUMENT_ROLES[1:],
    ENV_LOCK_ROLE,
)

# The roles the build plans once for every made part of a process, each such part giving one row (design-v8.7 §6
# Boundary, C-43).
SHARED_ROLES = {"fdm": "print/hints.json"}


@dataclass(frozen=True)
class PlannedOutput:
    """One file the build must produce: ``role``, its path in the build tree, and the ``subject`` it belongs to. A
    role the build holds for several parts names them in ``rows``, one row each. ``process`` is the id of the plugin
    that planned the role, None for the core's own: only that plugin's outputs are written there."""

    role: str
    subject: str
    rows: tuple[str, ...] = ()
    process: str | None = None


def has_operations(assembly: AssemblyFile | None) -> bool:
    """True when ``assembly`` holds an assembly operation, so the build plans the build guide."""
    return assembly is not None and bool(assembly.operation)


def core_outputs(parts: Parts, *, guide: bool = False) -> tuple[PlannedOutput, ...]:
    """The core's planned outputs for ``parts``: a STEP per made part, the product's files, the build guide when
    ``guide`` says the project has assembly operations, then each shared role once, with a row per made part of its
    process, when the build has such a part."""
    made = made_parts(parts)
    guides = (PlannedOutput(GUIDE_ROLE, PROJECT),) if guide else ()
    steps = [PlannedOutput(f"step/{pn}.step", pn) for pn, _ in made]
    shared = [
        PlannedOutput(role, PROJECT, rows)
        for process, role in SHARED_ROLES.items()
        if (rows := tuple(pn for pn, part in made if part.process == process))
    ]
    return (*steps, *(PlannedOutput(role, PROJECT) for role in _PRODUCT_ROLES), *guides, *shared)


_CHUNK = 1 << 20
OUTPUT_MAX_BYTES = 1 << 30
"""The most bytes of one output read: 1 GiB, the kernel's bound of a file it writes. A file past it isn't
measured, so it reads as missing."""
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC


@dataclass(frozen=True)
class Measured:
    """One planned output as one read found it: its ``{role, subject, sha256, size}``, or None when no regular file
    with bytes within the bound stands at its role, and the file's identity (device, inode, size, change time) for
    :func:`changed_since`."""

    output: PlannedOutput
    found: dict[str, object] | None
    identity: tuple[int, int, int, int] | None = None


def _digest(fd: int, limit: int) -> tuple[str, int]:
    """The sha256 and the count of the bytes one read of ``fd`` gives, at most ``limit`` plus one, so both describe
    the same bytes."""
    digest = hashlib.sha256()
    size = 0
    while size <= limit and (chunk := os.read(fd, min(_CHUNK, limit + 1 - size))):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _open_root(root: Path | int) -> int:
    return os.dup(root) if isinstance(root, int) else os.open(root, _ROOT)


def _open_role(root: int, role: str) -> int:
    """A descriptor of the file at ``role`` below the open folder ``root``, each folder on the way and the file
    opened with no link followed. Raises OSError for a link, a missing entry or a name that leaves its folder."""
    *folders, name = role.split("/")
    fd = os.dup(root)
    try:
        for each in folders:
            if each in ("", ".", ".."):
                raise OSError(errno.EINVAL, "a role names no file of its folder")
            child = os.open(each, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        if name in ("", ".", ".."):
            raise OSError(errno.EINVAL, "a role names no file of its folder")
        found = os.open(name, _FILE, dir_fd=fd)
    finally:
        os.close(fd)
    return found


def identity(info: os.stat_result) -> tuple[int, int, int, int]:
    """The identity :func:`changed_since` compares a file by: its device, inode, size and change time."""
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns


def _measure_at(root: int, output: PlannedOutput, limit: int) -> Measured:
    """The role's sha256 and size from one bounded read of one open file, or nothing when no regular file stands
    there, it is past ``limit`` or the read gives no bytes. The open doesn't block, so a FIFO at the role can't
    hang the check."""
    try:
        fd = _open_role(root, output.role)
    except OSError:
        return Measured(output, None)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return Measured(output, None)
        digest, size = _digest(fd, limit)
    except OSError:
        return Measured(output, None)
    finally:
        os.close(fd)
    if size == 0 or size > limit:
        return Measured(output, None)
    found: dict[str, object] = {
        "role": output.role,
        "subject": output.subject,
        "sha256": digest,
        "size": size,
    }
    return Measured(output, found, identity(info))


def measure(
    plan: Iterable[PlannedOutput], root: Path | int, *, limit: int = OUTPUT_MAX_BYTES
) -> tuple[Measured, ...]:
    """Each planned output of ``plan`` as one contained, bounded read finds it below the build tree ``root``, its
    path or an open descriptor of it."""
    fd = _open_root(root)
    try:
        return tuple(_measure_at(fd, output, limit) for output in plan)
    finally:
        os.close(fd)


def changed_since(measured: Iterable[Measured], root: Path | int) -> list[str]:
    """The role of each output ``measured`` found with bytes whose file at that role is no longer the one it read:
    removed, replaced, or changed in size or change time. Nothing is read again."""
    fd = _open_root(root)
    changed: list[str] = []
    try:
        for each in measured:
            if each.identity is None:
                continue
            try:
                found = _open_role(fd, each.output.role)
            except OSError:
                changed.append(each.output.role)
                continue
            try:
                if identity(os.fstat(found)) != each.identity:
                    changed.append(each.output.role)
            finally:
                os.close(found)
    finally:
        os.close(fd)
    return changed


def measured_outputs(
    plan: Iterable[PlannedOutput], root: Path
) -> list[tuple[PlannedOutput, dict[str, object] | None]]:
    """Each planned output of ``plan`` with its ``{role, subject, sha256, size}`` in the build tree ``root``, from
    one contained, bounded read of one open file, or None when no regular file with bytes stands at its role."""
    return [(each.output, each.found) for each in measure(plan, root)]


def outputs_present(
    plan: Iterable[PlannedOutput],
    root: Path | None,
    unplanned: Sequence[PlannedOutput] = (),
    *,
    measured: Sequence[Measured] | None = None,
) -> CheckResult:
    """The ``outputs_present`` result over the build tree ``root``, or over ``measured``, a measurement of ``plan``
    the caller took: pass when every planned role holds bytes and no plugin returned an output for a role it didn't
    plan, else fail. ``output.unplanned`` names each such role in ``report``, and ``output.missing`` each planned
    role without bytes."""
    pair = ExpectedPair(OUTPUTS_PRESENT, PROJECT, milestone=CheckResultMilestone.release)
    planned = list(plan)
    if measured is None:
        if root is None:
            raise ValueError("outputs_present needs the build tree or its measurement")
        measured = measure(planned, root)
    pairs = [(each.output, each.found) for each in measured]
    missing = [output.role for output, found in pairs if found is None]
    if unplanned:
        roles = [output.role for output in unplanned]
        message = f"the build returned {len(roles)} files it didn't plan, such as {roles[0]}, so it doesn't keep them"
        report = {"unplanned": roles, "missing": missing}
        return result(pair, CheckResultStatus.fail, OUTPUT_UNPLANNED, message, report)
    if missing:
        first = missing[0]
        message = f"{len(missing)} of the {len(planned)} files the build planned are missing, such as {first}. Build again"
        return result(pair, CheckResultStatus.fail, OUTPUT_MISSING, message, {"missing": missing})
    message = f"all {len(planned)} files the build planned were written"
    return passed(pair, message, {"outputs": [found for _, found in pairs]})

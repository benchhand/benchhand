# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outputs a build plans before dispatch, and the ``outputs_present`` check over them (design-v8.7 §2 Required
outputs, §14 M3.2).

The plan holds the core's roles: the STEP of each made part, the product STEP, the viewer and its GLB, the report in
JSON, HTML and PDF, the environment lock, and ``print/hints.json`` once for a build with an FDM part, with one row per
FDM part (C-43). A role is a path in the build tree. Each process plugin adds the roles its ``required_outputs``
returns (:mod:`benchhand_core.process.run`); sheets and the document add theirs in their beads.

``outputs_present`` passes only when every planned role holds bytes, with their sha256 and size, both taken from one
read of one open file. A planned role with none is ``fail`` with ``output.missing``, and an output a plugin returned
for a role it didn't plan is ``fail`` with ``output.unplanned``."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)

from benchhand_core.checks.expected import OUTPUTS_PRESENT, PROJECT, ExpectedPair, Parts, made_parts
from benchhand_core.checks.matching import passed, result

__all__ = [
    "OUTPUT_MISSING",
    "OUTPUT_UNPLANNED",
    "PlannedOutput",
    "core_outputs",
    "measured_outputs",
    "outputs_present",
]

OUTPUT_MISSING = "output.missing"
OUTPUT_UNPLANNED = "output.unplanned"

_PRODUCT_ROLES = (
    "step/product.step",
    "viewer/index.html",
    "viewer/product.glb",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "env/lock.txt",
)

# The roles the build plans once for every made part of a process, each such part giving one row (design-v8.7 §6
# Boundary, C-43).
_SHARED_ROLES = {"fdm": "print/hints.json"}


@dataclass(frozen=True)
class PlannedOutput:
    """One file the build must produce: ``role``, its path in the build tree, and the ``subject`` it belongs to. A
    role the build holds for several parts names them in ``rows``, one row each. ``process`` is the id of the plugin
    that planned the role, None for the core's own: only that plugin's outputs are written there."""

    role: str
    subject: str
    rows: tuple[str, ...] = ()
    process: str | None = None


def core_outputs(parts: Parts) -> tuple[PlannedOutput, ...]:
    """The core's planned outputs for ``parts``: a STEP per made part, the product's files, then each shared role
    once, with a row per made part of its process, when the build has such a part."""
    made = made_parts(parts)
    steps = [PlannedOutput(f"step/{pn}.step", pn) for pn, _ in made]
    shared = [
        PlannedOutput(role, PROJECT, rows)
        for process, role in _SHARED_ROLES.items()
        if (rows := tuple(pn for pn, part in made if part.process == process))
    ]
    return (*steps, *(PlannedOutput(role, PROJECT) for role in _PRODUCT_ROLES), *shared)


_CHUNK = 1 << 20


def _digest(handle: BinaryIO) -> tuple[str, int]:
    """The sha256 and the count of the bytes one read of ``handle`` gives, so both describe the same bytes."""
    digest = hashlib.sha256()
    size = 0
    while chunk := handle.read(_CHUNK):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _measure(root: Path, output: PlannedOutput) -> dict[str, object] | None:
    """The role's sha256 and size from one streaming read of one open file, or None when no regular file stands
    there or the read gives no bytes. The open doesn't block, so a FIFO at the role can't hang the check."""
    try:
        with os.fdopen(os.open(root / output.role, os.O_RDONLY | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            digest, size = _digest(handle)
    except OSError:
        return None
    if size == 0:
        return None
    return {"role": output.role, "subject": output.subject, "sha256": digest, "size": size}


def measured_outputs(
    plan: Iterable[PlannedOutput], root: Path
) -> list[tuple[PlannedOutput, dict[str, object] | None]]:
    """Each planned output of ``plan`` with its ``{role, subject, sha256, size}`` in the build tree ``root``, from
    one read of one open file, or None when no regular file with bytes stands at its role."""
    return [(output, _measure(root, output)) for output in plan]


def outputs_present(
    plan: Iterable[PlannedOutput], root: Path, unplanned: Sequence[PlannedOutput] = ()
) -> CheckResult:
    """The ``outputs_present`` result over the build tree ``root``: pass when every planned role holds bytes and no
    plugin returned an output for a role it didn't plan, else fail. ``output.unplanned`` names each such role in
    ``report``, and ``output.missing`` each planned role without bytes."""
    pair = ExpectedPair(OUTPUTS_PRESENT, PROJECT, milestone=CheckResultMilestone.release)
    planned = list(plan)
    measured = measured_outputs(planned, root)
    missing = [output.role for output, found in measured if found is None]
    if unplanned:
        roles = [output.role for output in unplanned]
        message = f"{len(roles)} outputs were returned for roles no plugin planned, such as {roles[0]}"
        report = {"unplanned": roles, "missing": missing}
        return result(pair, CheckResultStatus.fail, OUTPUT_UNPLANNED, message, report)
    if missing:
        first = missing[0]
        message = f"{len(missing)} of {len(planned)} planned outputs have no bytes, such as {first}"
        return result(pair, CheckResultStatus.fail, OUTPUT_MISSING, message, {"missing": missing})
    message = f"all {len(planned)} planned outputs have bytes"
    return passed(pair, message, {"outputs": [found for _, found in measured]})

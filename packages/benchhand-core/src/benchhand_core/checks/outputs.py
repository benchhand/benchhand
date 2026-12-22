# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outputs a build plans before dispatch, and the ``outputs_present`` check over them (design-v8.7 §2 Required
outputs, §14 M3.2).

The plan holds the core's roles: the STEP of each made part, the product STEP, the viewer and its GLB, the report in
JSON, HTML and PDF, and the environment lock. A role is a path in the build tree. ``outputs_present`` passes only
when every planned role holds bytes, with their sha256 and size, both taken from one read of one open file; a planned
role with none is ``fail`` with ``output.missing``. Plugins, sheets and the document add their own roles in their beads."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable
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

__all__ = ["OUTPUT_MISSING", "PlannedOutput", "core_outputs", "outputs_present"]

OUTPUT_MISSING = "output.missing"

_PRODUCT_ROLES = (
    "step/product.step",
    "viewer/index.html",
    "viewer/product.glb",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "env/lock.txt",
)


@dataclass(frozen=True)
class PlannedOutput:
    """One file the build must produce: ``role``, its path in the build tree, and the ``subject`` it belongs to."""

    role: str
    subject: str


def core_outputs(parts: Parts) -> tuple[PlannedOutput, ...]:
    """The core's planned outputs for ``parts``: a STEP per made part, then the product's files."""
    steps = [PlannedOutput(f"step/{pn}.step", pn) for pn, _ in made_parts(parts)]
    return (*steps, *(PlannedOutput(role, PROJECT) for role in _PRODUCT_ROLES))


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


def outputs_present(plan: Iterable[PlannedOutput], root: Path) -> CheckResult:
    """The ``outputs_present`` result over the build tree ``root``: pass when every planned role holds bytes, else
    fail with ``output.missing``, naming each role without any in ``report``."""
    pair = ExpectedPair(OUTPUTS_PRESENT, PROJECT, milestone=CheckResultMilestone.release)
    planned = list(plan)
    measured = [(output, _measure(root, output)) for output in planned]
    missing = [output.role for output, found in measured if found is None]
    if missing:
        first = missing[0]
        message = f"{len(missing)} of {len(planned)} planned outputs have no bytes, such as {first}"
        return result(pair, CheckResultStatus.fail, OUTPUT_MISSING, message, {"missing": missing})
    message = f"all {len(planned)} planned outputs have bytes"
    return passed(pair, message, {"outputs": [found for _, found in measured]})

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook and its two FreeCAD jobs share (design-v8.7 §22, O26).

The document of a scene is ``outDir/cad/<project>.FCStd``, a destination by rule. The hook has the jobs write and
read a staged file of its own beside it, which ``STAGED_KEY`` of the jobs' input names, and publishes it there. A
part's App::Part is labelled ``<PN> <title>``, and each solid of its STEP ``<PN> solid``, or ``<PN> solid <n>`` when
the STEP holds more than one. This module imports nothing of FreeCAD and nothing of the provider's runtime, so a
job imports it under ``freecadcmd``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

HOOK = "cad-app/document-export"
DOCUMENT_FOLDER = "cad"
DOCUMENT_SUFFIX = ".FCStd"
STAGED_KEY = "benchhandStagedDocument"
"""The key the hook adds to the jobs' input: the per-call staged file both jobs use, never the destination."""
DOCUMENT_NAME = "benchhand"
"""The document's internal name in FreeCAD; its Label is the project's name."""
ORIGIN_TYPE = "App::Origin"
"""The type of the origin FreeCAD makes with every App::Part: it and its features aren't in the read-back tree."""


def document_path(out_dir: str | Path, project: str) -> Path:
    """Where the document of ``project`` goes under ``out_dir``."""
    return Path(out_dir) / DOCUMENT_FOLDER / f"{project}{DOCUMENT_SUFFIX}"


def staged_path(input_: dict[str, Any]) -> Path:
    """The staged file the hook named in a job's ``input``."""
    return Path(input_[STAGED_KEY])


def part_label(pn: str, title: str) -> str:
    return f"{pn} {title}"


def solid_labels(pn: str, count: int) -> list[str]:
    """The Labels of the ``count`` solids of part ``pn``'s STEP, in the STEP's order."""
    if count == 1:
        return [f"{pn} solid"]
    return [f"{pn} solid {number}" for number in range(1, count + 1)]


def unknown(reason: str) -> HookResultBase:
    """A result that assesses nothing, with ``reason``; no artifact and no output."""
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])

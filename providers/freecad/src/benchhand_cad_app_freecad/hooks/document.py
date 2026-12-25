# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook and its two FreeCAD jobs share (design-v8.7 §22, O26).

The document of a scene is ``outDir/cad/<project>.FCStd``, a destination by rule. The hook has the jobs write and
read a staged file of its own beside it, which ``STAGED_KEY`` of the jobs' input names, and publishes it there. The
export job reports the sha256 of the bytes it saved (``saved_sha256``), which ``SAVED_KEY`` of the readback job's input
names, so the readback reads only those bytes. A
part's App::Part is labelled ``<PN> <title>``, and each solid of its STEP ``<PN> solid``, or ``<PN> solid <n>`` when
the STEP holds more than one. The one Assembly is labelled ``Assembly``, a subassembly's ``<id> <title>``, and an
occurrence's App::Link its id. ``Meta`` holds the version's name and commit and the status DRAFT. Each App::Part sits in
the group of its ``supply``, ``Make``, ``Buy`` or ``Existing``, and the hidden ``Construction`` group holds a hidden
``<joint id> frame`` for each joint (M4.20). This module imports nothing of FreeCAD and nothing of the provider's runtime, so a
job imports it under ``freecadcmd``.
"""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import Coverage, HookResultBase, Status

HOOK = "cad-app/document-export"
DOCUMENT_FOLDER = "cad"
DOCUMENT_SUFFIX = ".FCStd"
STAGED_KEY = "benchhandStagedDocument"
"""The key the hook adds to the jobs' input: the per-call staged file both jobs use, never the destination."""
SAVED_KEY = "benchhandSavedSha256"
"""The key the hook adds to the readback job's input: the sha256 of the bytes the export job saved."""
DOCUMENT_MAX_BYTES = 1 << 30
"""The most bytes of a saved document the jobs and the hook read: 1 GiB, the host's bound of one artifact."""
CHUNK_BYTES = 1 << 20
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0)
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


def saved_sha256(path: Path) -> str | None:
    """The sha256 of the regular file ``path``, opened with no link followed and read once in chunks, or None for
    one that can't be opened, isn't a regular file, or holds more than ``DOCUMENT_MAX_BYTES``."""
    try:
        fd = os.open(path, READ_FLAGS)
    except OSError:
        return None
    digest = hashlib.sha256()
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        left = DOCUMENT_MAX_BYTES + 1
        while left > 0 and (chunk := file.read(min(CHUNK_BYTES, left))):
            digest.update(chunk)
            left -= len(chunk)
    return digest.hexdigest() if left > 0 else None


def is_sha256(value: Any) -> bool:
    """Whether ``value`` is a sha256 as the contract writes one: 64 lowercase hexadecimal digits."""
    return isinstance(value, str) and len(value) == 64 and all(each in "0123456789abcdef" for each in value)


ASSEMBLY_LABEL = "Assembly"
ASSEMBLY_TYPE = "Assembly::AssemblyObject"
META_VERSION = "benchhand.version"
META_COMMIT = "benchhand.version_commit"
META_STATUS = "benchhand.status"
STATUS = "DRAFT"
CREATED_BY = "benchhand"
COMMENT = "DRAFT, NOT APPROVED"
"""The comment of a document that no release has approved: the disclaimer, not a claim of approval (C-59)."""
MATERIAL_NAME_PROPERTY = "MaterialName"
MATERIAL_DENSITY_PROPERTY = "MaterialDensity"
"""The properties of a solid that hold its material. FreeCAD's ``ShapeMaterial`` stores only the uuid of a card of
a material library, so a material that no library holds reads back as ``Default``; these two keep the record's own."""
DENSITY_UNIT = "g/cm^3"


def part_label(pn: str, title: str) -> str:
    return f"{pn} {title}"


def subassembly_label(sub_id: str, title: str) -> str:
    return f"{sub_id} {title}"


def solid_labels(pn: str, count: int) -> list[str]:
    """The Labels of the ``count`` solids of part ``pn``'s STEP, in the STEP's order."""
    if count == 1:
        return [f"{pn} solid"]
    return [f"{pn} solid {number}" for number in range(1, count + 1)]


GROUP_TYPE = "App::DocumentObjectGroup"
SOURCING_GROUPS = {"make": "Make", "buy": "Buy", "existing": "Existing"}
"""The group at the document's root that holds the App::Part of a part of each ``supply`` (M4.20)."""
CONSTRUCTION_LABEL = "Construction"
"""The hidden group at the document's root that holds a hidden frame for each joint, and nothing else."""
FRAME_TYPE = "App::Placement"
"""A construction frame: a placement that holds no shape and no origin of its own."""


def frame_label(joint: str) -> str:
    """The Label of the construction frame of the joint ``joint``."""
    return f"{joint} frame"


def unknown(reason: str) -> HookResultBase:
    """A result that assesses nothing, with ``reason``; no artifact and no output."""
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])

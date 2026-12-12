# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fidelity basis of a bought part, derived from its facts and never stored (005 FR-012 to FR-017, FR-085).

The facts are the part's `bought_geometry` (its dimension source and its STEP) and its envelope, the `model.py`
in its part folder. The core sees model.py as a file: its presence as a regular file is the envelope, and it is
never run, imported, opened or parsed. `basis` gives one of three values: `F3-as-bought`, `F3-envelope` or not
cleared. No contract holds this set, as the basis is derived and has no wire shape, so `Basis` is a local enum.
It qualifies an F3 reading and is no value of the stage fidelity domain `F0` to `F3` (FR-017).

`check` gives, for every bought part, the findings of spec 005's decision table (after FR-017), and `assess`
gives each part's basis with them. A consumer reads the findings with the basis: `counts_as_pass` is true only
for a cleared basis with no error finding. The check isn't part of `validate()`: its consumers, spec 001's F3 rule
list and the detail gate, decide from the stage when its errors block.

A STEP counts when it names no `artifact`, which is never checked for bytes (FR-015), or when its artifact is in
the record and its bytes match `step.sha256`. A named artifact that is missing, or is no regular file, gives
`part.step_missing`; one whose bytes differ gives `part.step_changed`; one whose path resolves outside the
record gives `record.path_refused`. That STEP doesn't count, and the part falls to the row it has without one.
The check settles the STEP first and looks at model.py only when no STEP counts, so a counting STEP gives no
finding whatever model.py is.

The parts are the ones `store.read_record` reads from the record's `design/`; a part.yaml that doesn't read has
no basis and never counts as a pass, and `validate()` gives its detail. A STEP is hashed by `sha256_regular`
and located by `inside`, as storage's evidence reader does (ADR-0026). A model.py that is a FIFO, a device, a
folder or can't be examined is not available as evidence: the part has no envelope, with no crash and no hang.

A finding names the part by its part number as its subject. A STEP finding of the artifact's own path is located
at it; a refused STEP is located at its part's part.yaml and the `artifact` field.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.record.part_schema import MakeBuy

from benchhand_core.record import documents, store
from benchhand_core.record.finding import Finding, Severity, error, pointer, warning
from benchhand_core.record.model import Part
from benchhand_core.storage.inside import PathOutsideRootError, inside, sha256_regular

FIDELITY_ENVELOPE = "part.fidelity_envelope"
DIMENSION_SOURCE_MISSING = "part.dimension_source_missing"
ENVELOPE_MISSING = "part.envelope_missing"
STEP_MISSING = "part.step_missing"
STEP_CHANGED = "part.step_changed"
PATH_REFUSED = "record.path_refused"

ENVELOPE_NAME = "model.py"
_ARTIFACT = pointer("bought_geometry", "step", "artifact")


class Basis(enum.Enum):
    """The fidelity basis of a bought part: derived, never stored, and no wire shape (FR-016)."""

    as_bought = "F3-as-bought"
    envelope = "F3-envelope"
    not_cleared = "not cleared"


@dataclass(frozen=True)
class PartFidelity:
    """One bought part's basis and the findings of its check, in the order the check meets them."""

    basis: Basis
    findings: tuple[Finding, ...]


def basis(part: Part, envelope: bool, *, artifact_matched: bool = False) -> Basis:
    """The basis of the decision table: `F3-as-bought` when the part's STEP counts, whatever the rest;
    `F3-envelope` with an envelope and a dimension source; not cleared otherwise. A STEP counts when it names no
    artifact, or when it names one and `artifact_matched`: its bytes matched `step.sha256` (FR-085). A part with
    no STEP never reads as `F3-as-bought`, whatever `artifact_matched` says. `envelope` is whether the part
    folder's model.py is a regular file."""
    if _step_counts(part, artifact_matched):
        return Basis.as_bought
    geometry = part.bought_geometry
    sourced = geometry is not None and geometry.dimension_source is not None
    return Basis.envelope if envelope and sourced else Basis.not_cleared


def _step_counts(part: Part, artifact_matched: bool) -> bool:
    step = part.bought_geometry.step if part.bought_geometry is not None else None
    return step is not None and (step.artifact is None or artifact_matched)


def counts_as_pass(basis: Basis, findings: tuple[Finding, ...] | list[Finding]) -> bool:
    """Whether a part counts as a pass: its basis is cleared and it has no finding of severity error."""
    blocking = any(finding.severity is Severity.error for finding in findings)
    return basis is not Basis.not_cleared and not blocking


def check(root: Path) -> list[Finding]:
    """The findings of every bought part of the record at `root`, by part number."""
    return [finding for reading in assess(root).values() for finding in reading.findings]


def assess(root: Path) -> dict[str, PartFidelity]:
    """Each bought part's basis and findings in the record at `root`, by part number. A record with no parts, or
    a part.yaml that doesn't read, gives no entry: `validate()` reports it."""
    parts = store.read_record(root).parts
    return {pn: assess_part(root, pn, part) for pn, part in parts.items() if part.make_buy is MakeBuy.buy}


def assess_part(root: Path, pn: str, part: Part) -> PartFidelity:
    """The basis and findings of the bought part `pn` of the record at `root`: its STEP settled first, model.py
    looked at only when no STEP counts."""
    matched, findings = _settle_step(root, pn, part)
    if _step_counts(part, matched):
        return PartFidelity(Basis.as_bought, ())
    envelope = _is_envelope(root / documents.PARTS_DIR / pn / ENVELOPE_NAME)
    reading = basis(part, envelope, artifact_matched=matched)
    return PartFidelity(reading, (*findings, *_row(part, pn, reading, envelope)))


def _is_envelope(path: Path) -> bool:
    """Whether `path` is a regular file; a FIFO, a folder or a path that can't be examined is no envelope."""
    try:
        return path.is_file()
    except OSError:
        return False


def _settle_step(root: Path, pn: str, part: Part) -> tuple[bool, list[Finding]]:
    """Whether the part's named STEP artifact matched its sha256, and its error when it doesn't."""
    step = part.bought_geometry.step if part.bought_geometry is not None else None
    if step is None or step.artifact is None:
        return False, []
    path = f"{documents.DESIGN}/{step.artifact}"
    try:
        digest = sha256_regular(inside(root / documents.DESIGN, step.artifact))
    except PathOutsideRootError:
        message = f"the STEP artifact of {pn} resolves outside the record, so its STEP doesn't count"
        return False, [error(PATH_REFUSED, documents.part(pn).path, message, pointer=_ARTIFACT, subject=pn)]
    except OSError:  # absent, no regular file, or unreadable
        message = f"the STEP artifact of {pn} is missing or isn't a readable file, so its STEP doesn't count"
        return False, [error(STEP_MISSING, path, message, subject=pn)]
    if digest != step.sha256:
        message = f"the bytes of the STEP artifact of {pn} differ from its recorded sha256, so its STEP doesn't count"
        return False, [error(STEP_CHANGED, path, message, subject=pn)]
    return True, []


def _row(part: Part, pn: str, reading: Basis, envelope: bool) -> list[Finding]:
    """The findings of the part's decision-table row, with no STEP that counts."""
    yaml_path = documents.part(pn).path
    source = part.bought_geometry.dimension_source if part.bought_geometry is not None else None
    if reading is Basis.envelope and source is not None:
        message = f"{pn} is modelled by its envelope, with dimensions from its {source.kind.value}, and no STEP counts"
        where = pointer("bought_geometry", "dimension_source")
        return [warning(FIDELITY_ENVELOPE, yaml_path, message, pointer=where, subject=pn)]
    findings: list[Finding] = []
    if source is None:
        message = f"{pn} is bought and records no dimension source, so it doesn't clear F3"
        findings.append(error(DIMENSION_SOURCE_MISSING, yaml_path, message, subject=pn))
    if not envelope:
        message = f"{pn} is bought and its folder has no {ENVELOPE_NAME} that is a regular file, so it doesn't clear F3"
        envelope_path = f"{documents.PARTS_DIR}/{pn}/{ENVELOPE_NAME}"
        findings.append(error(ENVELOPE_MISSING, envelope_path, message, subject=pn))
    return findings

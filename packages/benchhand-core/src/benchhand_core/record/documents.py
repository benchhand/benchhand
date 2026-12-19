# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each record document lives under the project root, which contract shapes it and in which format."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from benchhand_contracts.base import ContractModel

from benchhand_core.record.model import (
    MANUFACTURING_DOCUMENTS,
    MANUFACTURING_MODELS,
    AnnotationEdits,
    Assembly,
    BomRow,
    Guideline,
    Interfaces,
    Part,
    Policy,
    Product,
    Requirements,
    Trials,
    VerificationRow,
)
from benchhand_core.storage.layout import ProjectLayout

# The authored record folder, `design/` (FR-001), relative to the project root.
DESIGN = ProjectLayout(Path()).design.as_posix()


def _legacy_folder() -> str:
    folder = ProjectLayout(Path(), legacy_record=True).legacy_root
    if folder is None:  # pragma: no cover - legacy_record=True always names the folder
        raise AssertionError("the layout names no legacy record folder")
    return folder.as_posix()


# The prototype record folder, `hw/`: read by migrate's dry run and the legacy read only, never written (FR-002).
LEGACY = _legacy_folder()


def legacy(path: str) -> str:
    """`path`, a document path under design/, at its prototype place under hw/."""
    return f"{LEGACY}/{path.removeprefix(f'{DESIGN}/')}" if path.startswith(f"{DESIGN}/") else path


@dataclass(frozen=True)
class DocumentSpec:
    path: str  # relative to the project root, with / separators
    contract: str  # contracts/record/<contract>.schema.json; for a CSV file, the row contract
    format: Literal["yaml", "csv"]
    model: type[ContractModel]  # the generated model of the contract: of the document, or of one CSV row


PRODUCT = DocumentSpec(f"{DESIGN}/product.yaml", "product", "yaml", Product)
REQUIREMENTS = DocumentSpec(f"{DESIGN}/requirements.yaml", "requirements", "yaml", Requirements)
INTERFACES = DocumentSpec(f"{DESIGN}/interfaces.yaml", "interfaces", "yaml", Interfaces)
ASSEMBLY = DocumentSpec(f"{DESIGN}/assembly.yaml", "assembly", "yaml", Assembly)
BOM = DocumentSpec(f"{DESIGN}/bom.csv", "bom-row", "csv", BomRow)
VERIFICATION = DocumentSpec(f"{DESIGN}/verification.csv", "verification-row", "csv", VerificationRow)
POLICY = DocumentSpec(f"{DESIGN}/policy.yaml", "policy", "yaml", Policy)
TRIALS = DocumentSpec(f"{DESIGN}/trials.yaml", "trial", "yaml", Trials)
# Optional: the user's annotation edits (spec 005, FR-034, FR-041, FR-042); the derived set is never stored
ANNOTATIONS = DocumentSpec(f"{DESIGN}/annotations.yaml", "annotations", "yaml", AnnotationEdits)

PARTS_DIR = f"{DESIGN}/parts"
DECISIONS_DIR = f"{DESIGN}/decisions"
MANUFACTURING_DIR = f"{DESIGN}/manufacturing"
GUIDELINES_DIR = f"{MANUFACTURING_DIR}/guidelines"
DECISION_CONTRACT = "decision"


def part(pn: str) -> DocumentSpec:
    return DocumentSpec(f"{PARTS_DIR}/{pn}/part.yaml", "part", "yaml", Part)


def manufacturing(name: str) -> DocumentSpec:
    if name not in MANUFACTURING_DOCUMENTS:
        raise ValueError(
            f"{name!r} is not a manufacturing document; expected one of {MANUFACTURING_DOCUMENTS}"
        )
    return DocumentSpec(
        f"{MANUFACTURING_DIR}/{name}.yaml", f"manufacturing-{name}", "yaml", MANUFACTURING_MODELS[name]
    )


def guideline(stem: str) -> DocumentSpec:
    """The guideline set in guidelines/<stem>.yaml; `stem` is one file name, as the loader's scan finds."""
    if not stem or stem in (".", "..") or any(char in stem for char in "/\\\0"):
        raise ValueError(f"{stem!r} is not a guideline file stem; expected one file name without a directory")
    return DocumentSpec(f"{GUIDELINES_DIR}/{stem}.yaml", "manufacturing-guideline", "yaml", Guideline)


def decision_path(file_name: str) -> str:
    return f"{DECISIONS_DIR}/{file_name}"


_DOCUMENT_NAMES = "|".join(
    re.escape(Path(spec.path).name)
    for spec in (PRODUCT, REQUIREMENTS, INTERFACES, ASSEMBLY, POLICY, TRIALS, ANNOTATIONS)
)
_PARSED_YAML = re.compile(
    rf"(?:{_DOCUMENT_NAMES}|parts/[^/]+/part\.yaml"
    rf"|manufacturing/(?:{'|'.join(MANUFACTURING_DOCUMENTS)})\.yaml"
    r"|manufacturing/guidelines/[^/]+\.yaml)"
)


def is_parsed_yaml(path: str) -> bool:
    """Whether the project path `path`, under design/ or at its prototype place under hw/, is a YAML file the record
    loader parses: a record document or the policy (`documents`), a part's, a manufacturing document or a guideline
    set. Any other `.yaml` file, a supporting file under a `sources/` folder for one, is hashed and never parsed, so
    the record YAML bound doesn't apply to it."""
    for folder in (DESIGN, LEGACY):
        if path.startswith(f"{folder}/"):
            return _PARSED_YAML.fullmatch(path.removeprefix(f"{folder}/")) is not None
    return False


_FIXED_NAMES = "|".join(
    re.escape(Path(spec.path).name)
    for spec in (PRODUCT, REQUIREMENTS, INTERFACES, ASSEMBLY, BOM, VERIFICATION, POLICY, TRIALS, ANNOTATIONS)
)
_RECORD_DOCUMENT = re.compile(
    rf"(?:{_FIXED_NAMES}|parts/[^/]+/part\.yaml"
    rf"|manufacturing/(?:{'|'.join(MANUFACTURING_DOCUMENTS)})\.yaml"
    r"|manufacturing/guidelines/[^/]+\.yaml|decisions/DR-[^/]*\.md)".casefold()
)


def is_record_document(path: str) -> bool:
    """Whether the project path `path`, under design/, is a file the record reader opens as a record document: a
    document of a fixed name, the BOM and the matrix included, a part's `part.yaml`, a manufacturing document, a
    guideline set or a decision. Any other record file is a supporting file the reader never opens. The names are
    compared casefolded, as a case-insensitive volume finds `Requirements.yaml` as `requirements.yaml`; on a
    case-sensitive one that counts a supporting file as a document, which only refuses more."""
    folded = path.casefold()
    return (
        folded.startswith(f"{DESIGN}/")
        and _RECORD_DOCUMENT.fullmatch(folded.removeprefix(f"{DESIGN}/")) is not None
    )

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ISO 7200 title block of a part sheet in a build (design-v8.7 §10 Part sheets, Title block and The four fatal
checks; ADR-0029 as amended [C-59]; ported from ``research/drawing-layer/drawing_layer/titleblock.py``).

Title, identification number (the PN), material and finish come from the part, the revision is the version's semver and
the date of issue the version commit's committer date. The creator is ``benchhand``, the program that drew the sheet.
A build comes before the release approval, so every sheet reads DRAFT with NOT APPROVED as its approval person, and
the legal owner stays blank until a contract field exists.

The check reads the painted values. It refuses a blank value or a placeholder (``title.placeholder``), except the
blank legal owner. It refuses a field that claims approval (``title.unbacked``): a status other than DRAFT, an
approval person other than NOT APPROVED, another date, a legal owner, and an approval word in any other field. The
required NOT APPROVED is a disclaimer, not such a claim, wherever it is painted [C-59]."""

from __future__ import annotations

import re
from dataclasses import dataclass

from benchhand_kernel.drawing.findings import Finding

DRAFT, NOT_APPROVED = "DRAFT", "NOT APPROVED"
CREATOR = "benchhand"
DOCUMENT_TYPES = {
    "detail": "Detail drawing",
    "vendor_specification": "Vendor specification",
    "source_control": "Source control drawing",
}
# ISO 7200 title block, 180 mm wide: (key, x, y, width, height) from its top-left corner
TITLE_CELLS = [
    ("legal_owner", 0, 0, 70, 9),
    ("creator", 70, 0, 45, 9),
    ("approval_person", 115, 0, 65, 9),
    ("document_type", 0, 9, 70, 9),
    ("document_status", 70, 9, 45, 9),
    ("date_of_issue", 115, 9, 65, 9),
    ("material", 0, 18, 70, 9),
    ("finish", 70, 18, 110, 9),
    ("title", 0, 27, 120, 11),
    ("identification_number", 120, 27, 60, 11),
    ("revision", 0, 38, 20, 9),
    ("sheet", 20, 38, 20, 9),
    ("language", 40, 38, 20, 9),
    ("scale", 60, 38, 25, 9),
    ("general_tolerances", 85, 38, 55, 9),
    ("projection", 140, 38, 40, 9),
]
TITLE_WIDTH, TITLE_HEIGHT = 180.0, 47.0
BIG_FIELDS = {"title", "identification_number"}
BIG_MM = 5.0  # the size of the BIG_FIELDS; the rest are layout.TEXT_MM, 3.5 mm
LEGAL_OWNER = ""  # no contract field holds the ISO 7200 legal owner yet
PLACEHOLDER = re.compile(
    r"^\s*$|^(tbd|tba|todo|xxx+|n/?a|\?+|-+|\u2014|none|null|unknown|review|placeholder|sample|"
    r"mechanical project|your company|company name|drawn by|title)$|\b(tbd|todo|lorem ipsum)\b|^review:",
    re.IGNORECASE,
)
APPROVAL_WORDS = re.compile(r"(?<!not )\bapproved\b|\breleased\b|\bchecked by\b", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    value: str


@dataclass(frozen=True)
class Title:
    """What the version and the part give the title block."""

    pn: str
    title: str
    material: str
    finish: str
    revision: str
    date: str  # the version commit's committer date in UTC, YYYY-MM-DD


def title_block_fields(
    title: Title, document_type: str, general_tolerance: str, scale: str, sheet: tuple[int, int] = (1, 1)
) -> list[Field]:
    """The fields in their order on the sheet; ``sheet`` is its number and the drawing's count of sheets, which the
    Sheet field reads as ``n/m`` (ISO 7200)."""
    return [
        Field("legal_owner", "Legal owner", LEGAL_OWNER),
        Field("creator", "Created by", CREATOR),
        Field("approval_person", "Approved by", NOT_APPROVED),
        Field("document_type", "Document type", DOCUMENT_TYPES.get(document_type, "")),
        Field("document_status", "Document status", DRAFT),
        Field("date_of_issue", "Date of issue", title.date),
        Field("title", "Title", title.title),
        Field("identification_number", "Identification number", title.pn),
        Field("revision", "Rev.", title.revision),
        Field("material", "Material", title.material),
        Field("finish", "Finish", title.finish),
        Field("general_tolerances", "General tolerances", general_tolerance),
        Field("language", "Lang.", "en"),
        Field("sheet", "Sheet", f"{sheet[0]}/{sheet[1]}"),
        Field("scale", "Scale", scale),
    ]


def _backed(date: str) -> dict[str, str]:
    return {
        "legal_owner": LEGAL_OWNER,
        "document_status": DRAFT,
        "approval_person": NOT_APPROVED,
        "date_of_issue": date,
    }


def _field_findings(key: str, value: str) -> list[Finding]:
    if key == "legal_owner":
        return []
    if PLACEHOLDER.search(value):
        return [Finding("title.placeholder", f"{key} reads {value!r}, a placeholder")]
    if key not in {"document_status", "approval_person"} and APPROVAL_WORDS.search(value):
        return [Finding("title.unbacked", f"{key} reads {value!r}: a sheet in a build claims no approval")]
    return []


def check_title_block(values: dict[str, str], keys: list[str], date: str) -> list[Finding]:
    """The findings of the painted values by key; ``keys`` is every field the sheet has."""
    found = [f for key in keys for f in _field_findings(key, values.get(key, ""))]
    for key, value in _backed(date).items():
        if values.get(key, "") != value:
            message = f"{key} reads {values.get(key, '')!r}; a sheet in a build reads {value!r}"
            found.append(Finding("title.unbacked", message))
    return found

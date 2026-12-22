# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a bought part's ``designation`` names a commodity item (design-v8.7 §2, The bought-part rule, INV-3).

The rules are today's eligibility rules of ``record/rules/bom.py``, read over the designation's text: a designation
names a part standard and its size (``DIN 471 5x0.6``, ``ISO 4762 M4x20``); a feature standard alone (``ISO 965``,
a thread or a fit) names no part; a threaded fastener's size is a thread designation; and a length is part of the
designation, except for the nuts and washers that have none, and every dimension after an ``x`` is positive."""

from __future__ import annotations

import re

# Standards that define a feature (a thread, a fit, a tolerance), not a part.
_FEATURE = tuple(
    tuple(entry.split(" ", 1))
    for entry in (
        "ISO 965",
        "ISO 261",
        "ISO 262",
        "ISO 68",
        "ISO 286",
        "ISO 2768",
        "ISO 1101",
        "ASME Y14.5",
        "ASME B1.1",
    )
)
# Part standards of items without a length: nuts and washers.
_NO_LENGTH = tuple(
    tuple(entry.split(" ", 1))
    for entry in (
        *("ISO 4032", "ISO 4033", "ISO 4034", "ISO 4035", "ISO 8673", "ISO 8674", "ISO 8675", "ISO 7040"),
        *("ISO 7041", "ISO 7089", "ISO 7090", "ISO 7091", "ISO 7092", "ISO 7093-1", "ISO 7094"),
        *("DIN 934", "DIN 985", "DIN 125", "DIN 9021", "DIN 127"),
    )
)
# Screw, bolt and nut standards whose size is a thread designation (M6, #10-24, 1/4-20): a bare number such as 8.8
# reads as a property class there, not a size.
_THREADED = tuple(
    tuple(entry.split(" ", 1))
    for entry in (
        "ISO 4762",
        "ISO 4014",
        "ISO 4017",
        "ISO 7380",
        "ISO 10642",
        "ISO 4032",
        "DIN 912",
        "DIN 933",
        "DIN 934",
    )
)
_SUFFIX = re.compile(r"(?:-\d+)+$")
_THREAD_SIZE = re.compile(r"(?:M\d|#\d+-\d|\d+/\d+-\d)")
_BODY = "DIN|ISO|EN|ASME|ANSI"
_NUMBER = r"[A-Z]?\d+(?:\.\d+)*(?:-\d+)*"
_TIMES = r"\s*[x\u00d7]\s*\d+(?:\.\d+)?"
_FIT = r"(?:\s*[a-zA-Z]{1,2}\d{1,2})?"
_SIZE = rf"(?:[M#]\d+(?:\.\d+)?(?:-\d+)?(?:{_TIMES})?|\d+(?:[./]\d+)*(?:-\d+)?{_FIT}{_TIMES})(?!\d)"
_HARDNESS_UNIT = r"HV|HB[WS]?|HR[ABC]"
_BARE = (
    r"\d{1,4}(?:\.\d+)?(?:/\d{1,3})?(?:-\d{1,3})?(?:UNEF|UNC|UNF)?(?=\s|$|[,;)\"])"
    rf"(?!\s*(?:{_HARDNESS_UNIT})\b)"
)
_DESIGNATION = re.compile(
    rf"(?<![A-Za-z])(?P<bodies>(?:{_BODY})(?:[ /]+(?:{_BODY}))*)\s+(?P<number>{_NUMBER})"
    rf"(?:(?:\s*[-\u2013\u2014]\s*|\s+)(?P<size>{_SIZE})|\s+(?:[-\u2013\u2014]\s+)?(?P<bare>{_BARE}))"
)
_LENGTH = re.compile(r"[x\u00d7]\s*(\d+(?:\.\d+)?)")


def _listed(bodies: str, number: str, entries: tuple[tuple[str, ...], ...]) -> bool:
    """Whether the standard (bodies such as DIN EN ISO, a number such as 965-1) is one of ``entries`` by body and
    number: ISO 965 covers ISO 965-1 and DIN EN ISO 965-1, not DIN 965 (a screw)."""
    named = set(re.split(r"[ /]+", bodies))
    root = _SUFFIX.sub("", number)
    return any(body in named and root == entry for body, entry in entries)


def designation_problem(designation: str) -> str | None:
    """Why ``designation`` doesn't name a commodity item, or ``None`` when it does."""
    match = _DESIGNATION.match(designation.strip())
    if match is None:
        return "it names no part standard with a size, such as DIN 471 5x0.6"
    bodies, number = match["bodies"], match["number"]
    standard = f"{bodies} {number}"
    if _listed(bodies, number, _FEATURE):
        return f"{standard} is a feature standard, which names no part"
    size = match["size"] or match["bare"]
    if _listed(bodies, number, _THREADED) and _THREAD_SIZE.match(size) is None:
        return f"size {size!r} is not a thread designation for {standard}"
    lengths = _LENGTH.findall(size)
    if not _listed(bodies, number, _NO_LENGTH) and not lengths:
        return f"{standard} needs a length, and only nuts and washers have none"
    if any(float(each) <= 0 for each in lengths):
        return f"size {size!r} has a dimension that isn't positive"
    return None

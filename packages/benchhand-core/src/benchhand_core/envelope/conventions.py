# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a finding is worded so that a unit can act on it without opening another result file (spec 008 B2).

A finding about a measured quantity names its subject, the measured value with its unit and the limit it was
judged against, in its message (FR-012; prototype bead benchhand-u9o7), and in the structured ``measured`` and
``limit`` quantities of ``common/finding`` (B8), which hold the same value, limit and unit.

An interference finding sets its subject to the first part number and names both part numbers and the overlap
volume in mm³. A build-error finding sets its subject to the part number and, when the kernel reports them, its
path to the model file and its line to the failing line (FR-010, FR-011, FR-036; IR-200; bead bhn-9mh). The caller
names the code, since the rule that found the fault is the caller's; these only word the result."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.envelope.builder import QUOTE_MAX_CHARS
from benchhand_core.record.finding import Finding

type Bound = Literal["minimum", "maximum"]
"""Which side of the limit is allowed: a ``minimum`` limit is violated by a value below it, a ``maximum`` limit by a
value above it."""

_CUT = "…"


def _number(value: float) -> str:
    """``value`` as people write it: ``0.8``, ``3`` and ``1200``, never ``3.0`` or ``1.2e+03``. The digits are the
    shortest that round-trip, so a value just below its limit never reads as the limit itself."""
    text = format(Decimal(repr(float(value))), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def measurement_finding(  # noqa: PLR0913 - one measured quantity has this many parts, all of them required
    *,
    code: str,
    severity: Severity,
    path: str,
    subject: str,
    what: str,
    value: float,
    limit: float,
    unit: str,
    bound: Bound,
) -> Finding:
    """A finding that the measured ``what`` of ``subject`` broke its ``limit``. The message reads
    ``LMP-0001 wall thickness 0.8 mm is below the 1.2 mm minimum``: the subject, the value with its unit and the
    limit with its unit; ``measured`` and ``limit`` carry the same numbers as spec 005 quantities in ``unit``, which must
    be one of the units of ``common/quantity``. The caller judged the value, this only words the result; ``bound`` says which side of the
    limit the value is on."""
    side = "below" if bound == "minimum" else "above"
    message = f"{subject} {what} {_number(value)} {unit} is {side} the {_number(limit)} {unit} {bound}"
    return Finding.model_validate(
        {
            "code": code,
            "severity": severity,
            "path": path,
            "message": message,
            "subject": subject,
            "measured": {"value": value, "units": unit},
            "limit": {"value": limit, "units": unit},
        }
    )


def interference_finding(
    *, code: str, first: str, second: str, overlap_mm3: float, path: str | None = None
) -> Finding:
    """An error finding that part ``first`` interferes with part ``second`` by ``overlap_mm3``. The message reads
    ``LMP-0002 interferes with LMP-0003 by 4.5 mm³``; ``measured`` holds the volume as a quantity. ``path`` is the
    file the check read, when there is one."""
    fields: dict[str, object] = {
        "code": code,
        "severity": Severity.error,
        "message": f"{first} interferes with {second} by {_number(overlap_mm3)} mm³",
        "subject": first,
        "measured": {"value": overlap_mm3, "units": "mm3"},
    }
    if path is not None:
        fields["path"] = path
    return Finding.model_validate(fields)


def build_error_finding(
    *, code: str, part: str, error_text: str, model_file: str | None = None, line: int | None = None
) -> Finding:
    """An error finding that ``part`` failed to build. ``error_text`` is the kernel's, as one line cut to the
    quote bound. ``model_file`` and ``line`` (1-based) are what the kernel reports of the failing place; a line
    needs its file, as the finding contract requires."""
    reported = " ".join(error_text.split())
    if len(reported) > QUOTE_MAX_CHARS:
        reported = reported[: QUOTE_MAX_CHARS - len(_CUT)] + _CUT
    message = f"{part} failed to build: {reported}" if reported else f"{part} failed to build"
    place = {"path": model_file, "line": line}
    fields = {"code": code, "severity": Severity.error, "message": message, "subject": part}
    return Finding.model_validate(
        fields | {name: value for name, value in place.items() if value is not None}
    )

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stage documents: the errors reading the record met, with no missing document judged against a stage (FR-014).

A missing record document was a finding only from the stage that produces it, by the stage-output map of the old
layout's packaged flow. That flow went with the gate machinery (M5.7 slice (e)), so no stage is known to produce
anything. A missing document, or a record with no part record, is never reported as missing, which could be a false
failure, and never passes: one `record.check_skipped` names what wasn't judged, so the verdict is `not_assessed`.
Every other error reading met is a finding, and so is a missing product.yaml, which every stage needs.
"""

from __future__ import annotations

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError
from benchhand_core.record.finding import Finding, info
from benchhand_core.record.store import RecordRead

CHECK_SKIPPED = "record.check_skipped"
NAMED = 5
"""The most unjudged documents the skipped finding names."""


def _unjudged(read: RecordRead) -> list[str]:
    """The documents whose absence only a stage could judge: each missing one but product.yaml, then parts/ when it
    reads but holds no part record."""
    missing = [
        found.path
        for found in read.errors
        if isinstance(found, RecordMissingError) and found.path != documents.PRODUCT.path
    ]
    parts_unread = any(found.path.startswith(documents.PARTS_DIR) for found in read.errors)
    if not read.parts and not parts_unread:
        missing.append(documents.PARTS_DIR)
    return list(dict.fromkeys(missing))


def _skipped(unjudged: list[str]) -> Finding:
    shown = ", ".join(unjudged[:NAMED]) + (
        f" and {len(unjudged) - NAMED} more" if len(unjudged) > NAMED else ""
    )
    message = (
        f"stage-document check not assessed: the old layout's flow is no longer read (M5.7), so whether {shown} "
        "is due at the record's stage is unknown"
    )
    return info(CHECK_SKIPPED, unjudged[0], message)


def check(read: RecordRead) -> list[Finding]:
    """The findings of every error `read` met but a missing document other than product.yaml, then one
    `record.check_skipped` when a document is missing or parts/ holds no part record (FR-014, FR-015)."""
    reported = [
        found
        for found in read.errors
        if not isinstance(found, RecordMissingError) or found.path == documents.PRODUCT.path
    ]
    findings = [finding for found in reported for finding in found.findings()]
    unjudged = _unjudged(read)
    return [*findings, _skipped(unjudged)] if unjudged else findings

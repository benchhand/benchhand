# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate's warning on a downgrade of the product's service class (spec 007 FR-048).

On a frozen record, the sealed version the freeze names is the baseline (`flow.frozen`, `storage/baseline.py`). A
product service class lower than that version's gives one `record.service_class_downgrade` warning naming both
classes. Changing the class needs no approval, so the finding is a warning and never blocks. With no freeze there is
no baseline, and nothing is reported. A frozen version that doesn't read is no baseline either, so the rule stays silent
(FR-026): the anchor check and `version.verify` report why it doesn't read.

The version is read through change impact's sealed side, imported when the check runs, not with this module: that
reader imports the migrate package, whose service imports validate, which imports this module.
"""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding, pointer, warning
from benchhand_core.record.rules.frozen_folder import FrozenFolder
from benchhand_core.record.store import RecordRead

SERVICE_CLASS_DOWNGRADE = "record.service_class_downgrade"
SERVICE_CLASS_POINTER = pointer("use_case", "service_class")
__all__ = ["SERVICE_CLASS_DOWNGRADE", "check"]


def check(
    root: Path, read: RecordRead, *, legacy_record: bool = False, folder: FrozenFolder | None = None
) -> list[Finding]:
    """The downgrade warning of the project at `root`, whose record `read` holds: none without a freeze. `folder`
    is the frozen version's folder as `validate()` hashes it once for every rule; without it the version is read
    here."""
    from benchhand_core.record.evidence.reader import BuiltVersionError
    from benchhand_core.record.evidence.service_downgrade import service_class_downgrade
    from benchhand_core.record.evidence.view import view
    from benchhand_core.record.impact.sides import NoSide, version_side

    frozen = read.product.flow.frozen if read.product is not None else None
    if frozen is None:
        return []
    try:
        record = read.record()
    except RecordError:
        return []  # a document that didn't read has its own finding (FR-026)
    try:
        version = frozen.version if folder is None else folder.get()
    except (BuiltVersionError, OSError, ValueError, RecursionError):
        return []  # no baseline: the anchor check reports why the version doesn't read
    baseline = version_side(root, record, version, legacy_record=legacy_record)
    if isinstance(baseline, NoSide):
        return []
    downgrade = service_class_downgrade(view(baseline.record), view(record))
    if downgrade is None:
        return []
    message = (
        f"the product's service class is {downgrade.after}, lower than {downgrade.before} in the frozen version "
        f"{frozen.version}"
    )
    return [
        warning(
            SERVICE_CLASS_DOWNGRADE,
            documents.PRODUCT.path,
            message,
            pointer=SERVICE_CLASS_POINTER,
            action="Confirm the lower class is intended; an obligation waived under it needs no approval of the class.",
        )
    ]

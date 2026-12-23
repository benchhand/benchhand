# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.record_approve_decision import record_approve_decision_body
from benchhand_core.tools.record_edit import record_edit_body
from benchhand_core.tools.record_read import record_read_body
from benchhand_core.tools.record_validate import record_validate_body
from benchhand_core.tools.record_write_decision import record_write_decision_body
from benchhand_core.tools.wiring.shared import built_factory

_record_read = built_factory(record_read_body)
"""The ``record.read`` body, the baseline tool of spec 014's record resources (bhn-1co8s)."""

_record_edit = built_factory(record_edit_body)
"""``record.edit``, the one-path write of one project file (design-v8.7 §5; bead bhn-gp6tx.17)."""

_record_write_decision = built_factory(record_write_decision_body)
"""``record.write_decision`` on the v8 layout (design-v8.7 §5 Decisions)."""

_record_approve_decision = built_factory(record_approve_decision_body)
"""``record.approve_decision``, the user's approval of a decision (design-v8.7 §5 Decisions, O18)."""

_record_validate = built_factory(record_validate_body)
"""Spec 007's ``record.validate`` body, which reads the packaged flow the record pins."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "record.edit": _record_edit,
        "record.read": _record_read,
        "record.validate": _record_validate,
        "record.write_decision": _record_write_decision,
        "record.approve_decision": _record_approve_decision,
    }
)

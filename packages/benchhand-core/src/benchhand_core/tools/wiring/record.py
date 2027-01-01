# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.project.approver import configured_name
from benchhand_core.tools.op_ids import minting
from benchhand_core.tools.record_approve_decision import record_approve_decision_body
from benchhand_core.tools.record_edit import record_edit_body
from benchhand_core.tools.record_list import record_list_body
from benchhand_core.tools.record_read import record_read_body
from benchhand_core.tools.record_write_decision import record_write_decision_body
from benchhand_core.tools.record_write_exploration import record_write_exploration_body
from benchhand_core.tools.wiring.shared import built_factory, placeholder


def _record_read(inputs: RunInputs) -> ToolBody:
    """``record.read``, the baseline tool of spec 014's record resources (bhn-1co8s), telling the run's
    ``served_digests``, when it has them, which decision digests it returned (bead bhn-dkzc5)."""
    served = getattr(inputs, "served_digests", None)
    return built_factory(lambda: record_read_body(served))(inputs)


_record_list = built_factory(record_list_body)
"""``record.list``: the files of the record with their sha256, for a host with only MCP tools (bhn-gwdn1)."""

_record_edit = built_factory(record_edit_body)
"""``record.edit``, the one-path write of one project file (design-v8.7 §5; bead bhn-gp6tx.17)."""


def _record_write_decision(inputs: RunInputs) -> ToolBody:
    """``record.write_decision`` on the v8 layout (design-v8.7 §5 Decisions), on the project the session bound."""
    return built_factory(lambda: record_write_decision_body(inputs.session))(inputs)


def _record_approve_decision(inputs: RunInputs) -> ToolBody:
    """``record.approve_decision``, the user's approval of a decision (design-v8.7 §5 Decisions, O18), on the
    project the session bound."""
    return built_factory(
        lambda: record_approve_decision_body(
            inputs.session, configured_name(inputs.config()), getattr(inputs, "served_digests", None)
        )
    )(inputs)


def _record_write_exploration(inputs: RunInputs) -> ToolBody:
    """``record.write_exploration``, an exploration and its rounds (bead bhn-bn3w.9.28), on the project the session
    bound."""
    return built_factory(lambda: record_write_exploration_body(inputs.session))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "record.edit": _record_edit,
        "record.list": _record_list,
        "record.read": _record_read,
        "record.validate": placeholder(
            "record.validate"
        ),  # M5.7 slice (f2): the old layout's; slice (h) drops it
        "record.write_decision": minting(_record_write_decision),
        "record.approve_decision": minting(_record_approve_decision),
        "record.write_exploration": minting(_record_write_exploration),
    }
)

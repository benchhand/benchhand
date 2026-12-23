# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The envelope of a tool whose call runs no provider."""

from __future__ import annotations

from typing import Any

from benchhand_contracts import Finding

from benchhand_core.middleware import Envelope
from benchhand_core.middleware.step import NO_PROVIDER_RAN

__all__ = ["no_provider_envelope"]


def no_provider_envelope(status: str, findings: tuple[Finding, ...], **fields: Any) -> Envelope:
    """An envelope of ``status`` that holds ``findings``, with no next action unless ``fields`` gives them, warm
    because no provider ran."""
    wire = {
        "status": status,
        "warm": True,
        "warm_reason": NO_PROVIDER_RAN,
        "findings": [finding.to_wire() for finding in findings],
        "next_actions": [],
        **fields,
    }
    return Envelope.model_validate(wire)

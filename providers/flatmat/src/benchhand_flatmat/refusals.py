# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one refusal every part of the provider raises for a request it can't take."""

from __future__ import annotations

from benchhand_provider import ProtocolError


def invalid(message: str) -> ProtocolError:
    """``invalid-params`` with ``message``."""
    return ProtocolError("invalid-params", message)

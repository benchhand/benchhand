# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 008's limits (research R19; ADR-0024): the entries it declares for spec 009's limit registry.

Each entry is a field of the ``envelope`` table (``EnvelopeSettings``) in ``benchhand.toml``. Its default and minimum
come from the generated field in ``envelope/envelope``, and its ceiling is derived (ADR-0024, decision 7): 16 times
the default, so 320,000 bytes, 256 MiB, 1 GiB and 4,096. Each layer overrides the ones below it within that range (ADR-0026). The
registry loads ``LIMITS``; this module registers nothing."""

from __future__ import annotations

from typing import Final

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeSettings

from benchhand_core.config.limits import LimitEntry

OWNER = "008"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("envelope.result_bound_bytes", OWNER, EnvelopeSettings, LimitUnit.bytes),
    LimitEntry("envelope.store_max_result_bytes", OWNER, EnvelopeSettings, LimitUnit.bytes),
    LimitEntry("envelope.store_max_session_bytes", OWNER, EnvelopeSettings, LimitUnit.bytes),
    LimitEntry("envelope.store_max_session_results", OWNER, EnvelopeSettings, LimitUnit.entries),
    LimitEntry("envelope.handle_retention_days", OWNER, EnvelopeSettings, LimitUnit.days),
    LimitEntry("envelope.handle_max_rows", OWNER, EnvelopeSettings, LimitUnit.entries),
)
"""The result bound (FR-037), the result store's three entries (FR-048) and the two of the ``result_handles`` rows
(FR-040), in research R19's order."""

RESULT_BOUND_BYTES: Final = EnvelopeSettings().result_bound_bytes
"""The bound on a result on the MCP surface until a caller passes ``envelope.result_bound_bytes``: the contract's
default, 20,000 bytes (minimum 16,384, ceiling 320,000)."""

STORE_RESULT_MAX_BYTES: Final = EnvelopeSettings().store_max_result_bytes
"""The most bytes of one saved result until a caller passes ``envelope.store_max_result_bytes`` to the store: the
contract's default, 16 MiB."""

STORE_SESSION_MAX_BYTES: Final = EnvelopeSettings().store_max_session_bytes
"""The most bytes one session's saved results and markers hold until a caller passes
``envelope.store_max_session_bytes``: the contract's default, 64 MiB."""

STORE_SESSION_MAX_RESULTS: Final = EnvelopeSettings().store_max_session_results
"""The most results and markers one session holds until a caller passes ``envelope.store_max_session_results``:
the contract's default, 256."""

HANDLE_RETENTION_DAYS: Final = EnvelopeSettings().handle_retention_days
"""The days a ``result_handles`` row is kept until a caller passes ``envelope.handle_retention_days``: the contract's
default, 14 (ceiling 224)."""

HANDLE_MAX_ROWS: Final = EnvelopeSettings().handle_max_rows
"""The newest ``result_handles`` rows kept until a caller passes ``envelope.handle_max_rows``: the contract's
default, 1,000 (ceiling 16,000)."""

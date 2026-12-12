# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 013's fixed bounds of ``recheck.stamp`` and ``recheck.verify`` (FR-041, FR-048, FR-052, FR-061, FR-072;
ADR-0024, amendment). Each is a constant, not a setting. The values are estimates that the spec's review gate
measures. Stamp holds the project lock, which keeps its own bounded wait (ADR-0026); verify takes no lock."""

from __future__ import annotations

RECHECK_MAX_CHANGED_INPUTS = 100
"""The most changed paths verify's stale finding lists; ``changed_inputs_omitted`` counts the rest (FR-052)."""
RECHECK_MAX_MANIFEST_ENTRIES = 20_000
"""The most record files one stamped snapshot may hold; a larger tree is refused (FR-048)."""
RECHECK_MAX_FILE_BYTES = 67_108_864
"""The most bytes stamp or verify reads of one record file: 64 MiB."""
RECHECK_MAX_READ_BYTES = 1_073_741_824
"""The most bytes stamp or verify reads over every file of one snapshot: 1 GiB."""
RECHECK_DEADLINE_S = 30
"""The time limit for all Git calls of one stamp or verify, in seconds."""

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment doctor (spec 009, FR-019 to FR-030): ``DoctorService`` runs ``CheckSource`` objects and folds
their checks into a ``DoctorReport``. The setup planner lives in ``benchhand_core.env.setup``."""

from __future__ import annotations

from .checks import (
    CHROMIUM_PLACEHOLDER,
    FREECAD_PLACEHOLDER,
    UV_PROBE,
    VIEWER_PLACEHOLDER,
    CheckSource,
    ConfigCheck,
    FeaSolverCheck,
    OwnerMissingCheck,
    ProviderNameError,
    UvCheck,
    check_from_finding,
    check_from_findings,
    phase3_sources,
    provider_id_segment,
    provider_id_segments,
    provider_placeholders,
)
from .doctor import PROVIDER_NAMES_CHECK_ID, DoctorService, fold_status
from .probe import (
    DEFAULT_PROBE_LIMITS,
    PROBE_MAX_OUTPUT_BYTES,
    PROBE_TIMEOUT_S,
    Probe,
    ProbeLimits,
    ProbeOutcome,
    ProbeResult,
    run_probe,
)

__all__ = [
    "CHROMIUM_PLACEHOLDER",
    "DEFAULT_PROBE_LIMITS",
    "FREECAD_PLACEHOLDER",
    "PROBE_MAX_OUTPUT_BYTES",
    "PROBE_TIMEOUT_S",
    "PROVIDER_NAMES_CHECK_ID",
    "UV_PROBE",
    "VIEWER_PLACEHOLDER",
    "CheckSource",
    "ConfigCheck",
    "DoctorService",
    "FeaSolverCheck",
    "OwnerMissingCheck",
    "Probe",
    "ProbeLimits",
    "ProbeOutcome",
    "ProbeResult",
    "ProviderNameError",
    "UvCheck",
    "check_from_finding",
    "check_from_findings",
    "fold_status",
    "phase3_sources",
    "provider_id_segment",
    "provider_id_segments",
    "provider_placeholders",
    "run_probe",
]

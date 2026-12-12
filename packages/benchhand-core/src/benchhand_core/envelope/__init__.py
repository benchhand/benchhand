# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result envelope's rules (spec 008): the finding order and the first actionable finding, the verdict
rule, the warm report, the envelope builder and the wording of a measurement, an interference and a build-error
finding."""

from benchhand_core.envelope import builder, warm
from benchhand_core.envelope.builder import LeftOut, ResultParts, build, refresh_guidance
from benchhand_core.envelope.conventions import (
    Bound,
    build_error_finding,
    interference_finding,
    measurement_finding,
)
from benchhand_core.envelope.order import SEVERITY_ORDER, first_actionable_finding, order_findings
from benchhand_core.envelope.verdict import WEAKEST_FIRST, weakest
from benchhand_core.envelope.warm import NO_PROVIDER_RAN, ProviderUse, WarmReport, warm_report

__all__ = [
    "NO_PROVIDER_RAN",
    "Bound",
    "SEVERITY_ORDER",
    "WEAKEST_FIRST",
    "LeftOut",
    "ProviderUse",
    "ResultParts",
    "WarmReport",
    "build",
    "build_error_finding",
    "builder",
    "first_actionable_finding",
    "interference_finding",
    "measurement_finding",
    "order_findings",
    "refresh_guidance",
    "warm",
    "warm_report",
    "weakest",
]

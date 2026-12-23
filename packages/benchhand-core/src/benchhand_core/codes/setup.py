# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of setup: project setup.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "setup.consent_missing": "setup changes nothing without consent to the plan",
    "setup.freecad_declined": "the FreeCAD download was declined, so what needs FreeCAD stays unavailable",
    "setup.no_main_line": "no main line is recorded, because the project isn't on a git branch",
    "setup.plan_changed": "the plan changed after it was reviewed, so no step ran",
    "setup.solver_unverified": "gmsh and CalculiX only reported their versions, so each is found and unverified, and FEA stays unavailable",
    "setup.source_failed": "a step source, or the project folder, can't be resolved, so setup made no complete plan",
    "setup.step_failed": "a step of setup failed",
}

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The notice the provider gives with its reports: which GPL programs it starts, and where upstream publishes them.

benchhand is MPL-2.0. gmsh and CalculiX are GPL programs that the provider runs as separate processes and never
links or imports. They come in the FreeCAD that benchhand downloads from upstream at the user's request, or from
``PATH``, and benchhand never bundles or rehosts them (design-v8.7 §17 Licence notes). Their obligations stay with
upstream.
"""

from __future__ import annotations

from benchhand_solver_calculix.catalogue import TOOLS

NOTICE = (
    "solver-calculix runs gmsh and CalculiX (ccx) as separate programs. "
    + " ".join(
        f"{tool.title} is licensed {tool.licence}; upstream publishes its source at {tool.source}."
        for tool in TOOLS
    )
    + " benchhand neither bundles nor rehosts them: they come in the FreeCAD download from upstream, which the user "
    "asks for, or from PATH."
)

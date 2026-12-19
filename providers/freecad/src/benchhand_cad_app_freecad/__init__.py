# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-freecad: the FreeCAD provider (spec 015, FR-026, FR-060).

``main()`` serves the provider on standard input and output, as the manifest's command starts it:
``freecadcmd -c "import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main()"``. Importing this package
imports neither FreeCAD nor the provider runtime: both load when ``main()`` runs.
"""

from __future__ import annotations

from typing import NoReturn


def main() -> NoReturn:
    """Serve the provider until the host closes standard input."""
    from benchhand_provider import claim_stdout

    claim_stdout()  # first: FreeCAD writes to descriptor 1 when it loads

    from benchhand_cad_app_freecad.provider import make_provider

    make_provider().run()


__all__ = ["main"]

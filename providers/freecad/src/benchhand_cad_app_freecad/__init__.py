# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-freecad: the FreeCAD provider (spec 015, FR-026, FR-060).

``main()`` serves the provider on standard input and output, as the manifest's command starts it:
``freecadcmd -c "import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main()"``. Importing this package
imports neither FreeCAD nor the provider runtime: both load when ``main()`` runs.

``main()`` builds the process's runtime report once, before it serves: FreeCAD's version and each of ``addons``, the
addons the provider's environment holds (FR-033). A FreeCAD whose version can't be read starts no provider: the
process exits with ``EXIT_NO_RUNTIME`` and the reason on standard error, so no hook runs, and no stamp is made,
without the version.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from benchhand_contracts.models.common.runtime_schema import RuntimeAddon

EXIT_NO_RUNTIME = 3


def main(addons: Sequence[RuntimeAddon] = ()) -> NoReturn:
    """Serve the provider until the host closes standard input."""
    from benchhand_provider import claim_stdout

    claim_stdout()  # first: FreeCAD writes to descriptor 1 when it loads

    from benchhand_cad_app_freecad.provider import make_provider
    from benchhand_cad_app_freecad.runtime_report import RuntimeReporter

    try:
        report = RuntimeReporter(addons).report()
    except (ImportError, ValueError) as error:
        print(
            f"benchhand-freecad: no runtime report, so the provider doesn't start: {error}", file=sys.stderr
        )
        raise SystemExit(EXIT_NO_RUNTIME) from None
    make_provider(report).run()


__all__ = ["main"]

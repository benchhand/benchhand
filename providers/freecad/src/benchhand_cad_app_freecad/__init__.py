# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-freecad: the FreeCAD provider (spec 015, FR-026, FR-060).

``main()`` serves the provider on standard input and output, as the manifest's command starts it:
``freecadcmd -c "<code>"``, whose code puts the ``site/`` of the folder in ``BENCHHAND_FREECAD_ENVIRONMENT`` on the
Python path (FreeCAD 1.1.4 ignores ``PYTHONPATH``), imports this package and calls ``main()`` with that folder, the
environment the host built. Importing this package imports neither FreeCAD nor the provider runtime: both load when
``main()`` runs.

``main(environment)`` builds the process's runtime report once, before it serves: FreeCAD's version and the addons the
selected ``freecad`` environment holds, read from that environment's own record (FR-033). With no ``environment``
the provider runs under no built environment and reports no addons. A FreeCAD whose version can't be read, or an
environment whose addon record can't be read or was written for another environment, starts no provider: the process exits with ``EXIT_NO_RUNTIME`` and the
reason on standard error, so no hook runs, and no stamp is made, without them.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NoReturn

EXIT_NO_RUNTIME = 3


def main(environment: str | Path | None = None) -> NoReturn:
    """Serve the provider until the host closes standard input, under the selected ``freecad`` environment
    ``environment`` when there is one."""
    from benchhand_provider import claim_stdout

    claim_stdout()  # first: FreeCAD writes to descriptor 1 when it loads

    from benchhand_cad_app_freecad.provider import make_provider
    from benchhand_cad_app_freecad.runtime_report import RuntimeReporter, environment_addons

    try:
        addons = () if environment is None else environment_addons(Path(environment))
        report = RuntimeReporter(addons).report()
    except (ImportError, ValueError) as error:
        print(
            f"benchhand-freecad: no runtime report, so the provider doesn't start: {error}", file=sys.stderr
        )
        raise SystemExit(EXIT_NO_RUNTIME) from None
    make_provider(report, None if environment is None else Path(environment)).run()


__all__ = ["main"]

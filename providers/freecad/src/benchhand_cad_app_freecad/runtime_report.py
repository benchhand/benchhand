# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report: FreeCAD's version and each addon's url and commit, built once per process (spec 015, FR-033,
FR-058; research R13; lead ruling D2).

The report is a ``Common.Runtime.RuntimeReport``. ``RuntimeReporter.report()`` reads FreeCAD's version on its first
call and gives the same report to every call after it, so a second hook call doesn't read the version again. The
addons are the ones the provider's environment holds; the report lists them sorted by url.

The report stays in this process: nothing sends it yet (the stub in provider.py).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence

from benchhand_contracts.models.common.runtime_schema import RuntimeAddon, RuntimeReport

NAME = "freecad"
VERSION_PARTS = 3
"""``FreeCAD.Version()`` starts with the major, minor and patch numbers."""


def freecad_version() -> str:
    """The version FreeCAD reports, such as ``1.1.4``. It imports FreeCAD, so it runs under ``freecadcmd`` only."""
    import FreeCAD  # only FreeCAD's own Python has it

    parts = [str(part) for part in FreeCAD.Version()[:VERSION_PARTS]]
    if len(parts) < VERSION_PARTS or not all(parts):
        raise ValueError(f"FreeCAD.Version() has no major, minor and patch parts: {parts}")
    return ".".join(parts)


class RuntimeReporter:
    """Builds the runtime report on the first ``report()`` call and keeps it for the life of the process."""

    def __init__(
        self, addons: Sequence[RuntimeAddon] = (), read_version: Callable[[], str] = freecad_version
    ) -> None:
        self._addons = tuple(addons)
        self._read_version = read_version
        self._report: RuntimeReport | None = None
        self._lock = threading.Lock()  # hooks run on threads of their own

    def report(self) -> RuntimeReport:
        """The report. A failed version read builds nothing, so the next call reads again."""
        with self._lock:
            if self._report is None:
                addons = sorted(self._addons, key=lambda addon: addon.url)
                self._report = RuntimeReport(name=NAME, version=self._read_version(), addons=addons)
            return self._report

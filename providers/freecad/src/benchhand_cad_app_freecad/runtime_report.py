# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report: FreeCAD's version and each addon's url and commit, built once per process (spec 015, FR-033,
FR-058; research R13; lead ruling D2).

The report is a ``Common.Runtime.RuntimeReport``. ``RuntimeReporter.report()`` reads FreeCAD's version on its first
call and gives the same report to every call after it, so a second hook call doesn't read the version again. The
addons are the ones the provider's environment holds; the report lists them sorted by url.

``environment_addons(environment)`` reads the addons from the selected ``freecad`` environment's ``addons.json``, the
record its build wrote (``benchhand_core.freecad.environment``), so the report names what that environment holds and
nothing a caller supplies. ``main()`` builds the report once for the process, before it serves, and ``initialize``
sends it (``provider.py``).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.models.common.runtime_schema import RuntimeAddon, RuntimeReport

NAME = "freecad"
REPORT_ID = "https://benchhand.github.io/benchhand/contracts/common/runtime.schema.json#/$defs/RuntimeReport"
"""The published schema of the report. The generated model's patterns don't carry every rule of the contract, such
as a URL's ban on control characters, so the report is checked against the schema itself."""
ADDONS_FILE = "addons.json"
"""The record of an environment's addons at its root: a JSON list of ``RuntimeAddon`` entries."""
VERSION_PARTS = 3
"""``FreeCAD.Version()`` starts with the major, minor and patch numbers."""


def freecad_version() -> str:
    """The version FreeCAD reports, such as ``1.1.4``. It imports FreeCAD, so it runs under ``freecadcmd`` only."""
    import FreeCAD  # only FreeCAD's own Python has it

    parts = [str(part) for part in FreeCAD.Version()[:VERSION_PARTS]]
    if len(parts) < VERSION_PARTS or not all(parts):
        raise ValueError(f"FreeCAD.Version() has no major, minor and patch parts: {parts}")
    return ".".join(parts)


def environment_addons(environment: Path) -> tuple[RuntimeAddon, ...]:
    """The addons the selected ``freecad`` environment ``environment`` holds, from its ``addons.json``. A missing,
    unreadable or invalid record raises ``ValueError``: an environment that names no addons isn't taken to hold
    none."""
    path = environment / ADDONS_FILE
    try:
        entries = json.loads(path.read_text())
        if not isinstance(entries, list):
            raise ValueError("it isn't a list")
        return tuple(RuntimeAddon.model_validate(entry) for entry in entries)
    except (OSError, ValueError) as error:  # a pydantic ValidationError is a ValueError
        raise ValueError(f"the environment's addon record {path} can't be read: {error}") from None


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
        """The report. A failed version read, or a report that breaks ``common/runtime``, raises ``ValueError`` and
        keeps nothing, so the next call reads again."""
        with self._lock:
            if self._report is None:
                addons = sorted(self._addons, key=lambda addon: addon.url)
                built = RuntimeReport(name=NAME, version=self._read_version(), addons=addons)
                found = violations(REPORT_ID, built.model_dump(mode="json", by_alias=True, exclude_none=True))
                if found:
                    raise ValueError(f"the runtime report breaks common/runtime: {found[0]}")
                self._report = built
            return self._report

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD locator for spec 010's seam (spec 015, FR-010, FR-052, FR-057; plan X1; data-model.md, Lookup).

``FreeCADLocator`` implements ``FreeCADPython`` (``benchhand_core.providers.environments.freecad``) over the lookup
of ``benchhand_core.freecad.lookup``. A ``Selected`` gives the interpreter, the FreeCAD executable, with the status
of the selection (``supported``, ``deprecated`` or ``unlisted``), the place that found it and the version read. A
``Refused`` and an ``Absent`` give ``FreeCADNotFound`` with the lookup's reason, the message of its first finding,
and its fix.

The locator only reports the status. Spec 010's host turns every verdict of an ``unlisted`` process into UNKNOWN
(FR-052). It runs the lookup at each ``find()``, so a FreeCAD installed since the last call is found. Wiring the
host's default to this class is spec 010's swap ``bhn-k9ib``, not this module's."""

from __future__ import annotations

from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import Selected, lookup, present
from benchhand_core.freecad.versions import VersionList
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound


class FreeCADLocator:
    """Finds the FreeCAD benchhand runs under. ``host`` is the machine, ``Host.current()`` when None; ``versions`` is
    the shipped list unless a test gives one; ``allow_unsupported`` is the development flag of FR-009."""

    def __init__(
        self,
        host: Host | None = None,
        *,
        versions: VersionList | None = None,
        allow_unsupported: bool = False,
    ) -> None:
        self.host = host
        self.versions = versions
        self.allow_unsupported = allow_unsupported

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        host = Host.current() if self.host is None else self.host
        result = lookup(host, versions=self.versions, allow_unsupported=self.allow_unsupported)
        if isinstance(result, Selected):
            return FreeCADInterpreter(
                result.executable,
                status=result.status.value,
                place=result.source.value,
                version=result.version,
            )
        reason = result.findings[0].message if result.findings else result.fix
        return FreeCADNotFound(reason=reason, fix=result.fix)

    def present(self) -> bool:
        """Whether a FreeCAD executable is there at all, without running it (``lookup.present``): a listing's
        passive answer, which can say only that ``find`` would find none."""
        return present(Host.current() if self.host is None else self.host)

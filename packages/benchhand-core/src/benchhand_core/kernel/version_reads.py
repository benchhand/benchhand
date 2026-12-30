# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kernel's readers share (spec 003, FR-051): the report of each project file a reader read with the
sha256 of its bytes. It sits below ``benchhand_core.tools``, so a reader the command line reaches, such as
``benchhand serve``'s, reaches no tool body through it (spec 011, FR-022; bead bhn-dvcjf.10). The storage choice of
``design/product.yaml`` went with the old layout (M5.7 slice (f2))."""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_core.middleware import InputOutsideRoots, ToolReport

__all__ = ["REMOVED", "report_reads"]

REMOVED = "a file the call read was removed before it was reported"
"""Why a call whose read file is gone at its report has no stamp."""
NOT_REOPENED = "a file the call read couldn't be opened again to report it"
"""Why a call whose read file can't be opened at its report, for another reason than its absence, has no stamp."""


def report_reads(report: ToolReport, reads: Mapping[str, str]) -> None:
    """Report each project file read, by its project-relative path, with the sha256 of the bytes read. A refused
    one is kept as the report's refusal; one gone since its read, or that can't be opened again, leaves the call
    unstamped. The report is best-effort: it never raises an `OSError`, so a fault of its own reopen never replaces
    the outcome of the service that read the file, a refusal included (FR-051)."""
    for path, sha256 in sorted(reads.items()):
        try:
            report.pre_read_input(None, path, sha256=sha256)
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            report.unstampable = REMOVED
        except OSError:
            report.unstampable = NOT_REOPENED

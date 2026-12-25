# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What stops a topology run: a finding, and the provider's own reason when a provider refused (M3.21)."""

from __future__ import annotations

from benchhand_contracts import Finding

from benchhand_core.record.finding import error

__all__ = ["Stopped"]

SUBJECT = "topopt"


class Stopped(Exception):
    """The run stops here, with ``finding``. ``reason`` is the provider's coverage reason, which starts with its code
    (``topopt.no_support: ...``), when a provider refused the request."""

    def __init__(self, finding: Finding, reason: str | None = None) -> None:
        super().__init__(finding.message)
        self.finding = finding
        self.reason = reason

    @classmethod
    def source_invalid(cls, message: str) -> Stopped:
        """A built part whose features document isn't the part's alone, or a case the saved part doesn't hold."""
        return cls(error("topopt.source_invalid", SUBJECT, message, subject=SUBJECT))

    @classmethod
    def material_missing(cls, message: str) -> Stopped:
        """A saved part whose material states no elastic data the density run accepts."""
        return cls(error("topopt.material_missing", SUBJECT, message, subject=SUBJECT))

    @classmethod
    def mesh_invalid(cls, message: str) -> Stopped:
        """A ``solver/mesh`` reply the core can't use."""
        return cls(error("topopt.mesh_invalid", SUBJECT, message, subject=SUBJECT))

    @classmethod
    def mesh_refused(cls, reason: str) -> Stopped:
        """A mesh the provider refused to make, with its coverage ``reason``."""
        return cls(error("topopt.mesh_refused", SUBJECT, reason, subject=SUBJECT), reason)

    @classmethod
    def density_refused(cls, reason: str) -> Stopped:
        """A run the provider refused or couldn't finish, with its coverage ``reason``."""
        return cls(error("topopt.density_refused", SUBJECT, reason, subject=SUBJECT), reason)

    @classmethod
    def field_invalid(cls, message: str) -> Stopped:
        """A density result or field the core can't keep."""
        return cls(error("topopt.field_invalid", SUBJECT, message, subject=SUBJECT))

    @classmethod
    def write_failed(cls, message: str) -> Stopped:
        """A field or record that couldn't be written to its destination."""
        return cls(error("topopt.write_failed", SUBJECT, message, subject=SUBJECT))

    @classmethod
    def cancelled(cls, message: str) -> Stopped:
        """A run whose job accepted a cancel before the run published its field."""
        return cls(error("topopt.cancelled", SUBJECT, message, subject=SUBJECT))

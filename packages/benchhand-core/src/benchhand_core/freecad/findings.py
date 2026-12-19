# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of the FreeCAD lookup, with their stable codes (spec 015, data-model.md, Finding codes). The
message says what is wrong, the action what fixes it, and the code is what a caller matches on.

Host diagnostics such as timeouts stay spec 010's ``provider.*`` codes. ``freecad.cache_unsafe`` and
``freecad.cache_untrusted`` are gone with FR-012 (ADR-0026): the lookup raises none."""

from __future__ import annotations

from typing import Literal

from benchhand_contracts import Finding

ABSENT = "freecad.absent"
INSTALL_CONFLICT = "freecad.install_conflict"
"""A managed version folder without a valid record (FR-065); the lookup raises it, as a warning, for a record
whose executable leads out of its install."""
UNSUPPORTED_VERSION = "freecad.unsupported_version"
UNUSABLE_OVERRIDE = "freecad.unusable_override"
VERSION_DEPRECATED = "freecad.version_deprecated"
"""A deprecated FreeCAD is selected with this warning (FR-003)."""

SETUP_FIX = "run `benchhand setup` to install FreeCAD, or set FREECADCMD to a supported FreeCAD"
"""The fix of an absent FreeCAD (FR-008)."""


def _finding(
    severity: Literal["error", "warning"], code: str, host_path: str | None, message: str, action: str
) -> Finding:
    """A finding about FreeCAD (its ``subject``) and, when it has one, the executable outside the project."""
    where = {"host_path": host_path} if host_path is not None else {}
    return Finding.model_validate(
        {
            "code": code,
            "severity": severity,
            "message": message,
            "action": action,
            "subject": "freecad",
            **where,
        }
    )


def error(code: str, host_path: str | None, message: str, *, action: str) -> Finding:
    return _finding("error", code, host_path, message, action)


def warning(code: str, host_path: str | None, message: str, *, action: str) -> Finding:
    return _finding("warning", code, host_path, message, action)


_ALLOWED = (
    " Going on because --allow-unsupported was given: results that depend on FreeCAD are UNKNOWN, never PASS."
)


def refusal_fix(supported: list[str]) -> str:
    """The fix of a FreeCAD that is present and refused: the supported versions and the managed download."""
    named = ", ".join(supported) if supported else "none yet"
    return (
        f"use a supported FreeCAD (supported: {named}): run `benchhand setup` to download the managed FreeCAD, "
        "or set FREECADCMD to one"
    )


def absent() -> Finding:
    return error(
        ABSENT,
        None,
        "No FreeCAD was found: FREECADCMD is not set, and neither benchhand's managed install, PATH nor the "
        "usual install places have one.",
        action=SETUP_FIX,
    )


def unusable_override(executable: str, reason: str, fix: str) -> Finding:
    """``FREECADCMD`` names something that can't run. It is refused by name, with no fallback (FR-006)."""
    return error(
        UNUSABLE_OVERRIDE,
        executable,
        f"FREECADCMD points to {executable}, which {reason}. No other FreeCAD is tried.",
        action=fix,
    )


def not_accepted(executable: str, version: str | None, why: str, fix: str) -> Finding:
    """A FreeCAD that is removed, not on the list, unreadable or can't be started, and was not selected."""
    named = f"FreeCAD {version}" if version else "FreeCAD"
    return error(UNSUPPORTED_VERSION, executable, f"{named} at {executable} {why}.", action=fix)


def unlisted_allowed(executable: str, version: str | None, why: str, fix: str) -> Finding:
    """A FreeCAD that is not on the list, selected because ``--allow-unsupported`` was given (FR-009)."""
    named = f"FreeCAD {version}" if version else "FreeCAD"
    return warning(UNSUPPORTED_VERSION, executable, f"{named} at {executable} {why}.{_ALLOWED}", action=fix)


def install_outside(folder: str, freecadcmd: str) -> Finding:
    """A managed install whose record names an executable that resolves outside the install folder. The install
    is skipped and the lookup goes on."""
    return warning(
        INSTALL_CONFLICT,
        folder,
        f"The managed install at {folder} names {freecadcmd}, which leads out of the install. It is skipped.",
        action="remove the folder and run `benchhand setup` to install FreeCAD again",
    )


def deprecated(executable: str, version: str, supported: list[str]) -> Finding:
    named = ", ".join(supported) if supported else "none yet"
    return warning(
        VERSION_DEPRECATED,
        executable,
        f"FreeCAD {version} at {executable} still works but is deprecated (supported: {named}).",
        action="run `benchhand setup` to install a supported FreeCAD",
    )

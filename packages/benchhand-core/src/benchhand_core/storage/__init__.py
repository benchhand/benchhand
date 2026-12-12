# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Project storage: the zones on disk, sealed bundles, the object store and the state database (spec 003)."""

from typing import TYPE_CHECKING, Any

from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind

from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.state import (
    STORAGE_TABLES,
    StateDatabase,
    StateLimits,
    StateOpening,
    StateUnavailable,
    StateUnavailableReason,
    TableRegistry,
    TableSchema,
    UserFolders,
    storage_registry,
    user_folders,
)

if TYPE_CHECKING:
    from benchhand_core.storage.project_setup import SetupRefused, SetupResult, setup

__all__ = [
    "STORAGE_TABLES",
    "BundleKind",
    "ProjectLayout",
    "SetupRefused",
    "SetupResult",
    "StateDatabase",
    "StateLimits",
    "StateOpening",
    "StateUnavailable",
    "StateUnavailableReason",
    "TableRegistry",
    "TableSchema",
    "UserFolders",
    "setup",
    "storage_registry",
    "user_folders",
]


_SETUP_NAMES = frozenset({"SetupRefused", "SetupResult", "setup"})


def __getattr__(name: str) -> Any:
    """`setup`, `SetupResult` and `SetupRefused`, loaded on first use: the setup reads and writes the record, and
    `benchhand_core.record` imports this package, so an import at the top would be circular."""
    if name in _SETUP_NAMES:
        from benchhand_core.storage import project_setup

        return getattr(project_setup, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

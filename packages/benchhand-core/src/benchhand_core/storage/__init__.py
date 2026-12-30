# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Project storage: the zones on disk, sealed bundles, the object store and the state database (spec 003)."""

import importlib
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
    from benchhand_core.storage.collection import CollectionResult, collect

__all__ = [
    "STORAGE_TABLES",
    "BundleKind",
    "CollectionResult",
    "ProjectLayout",
    "StateDatabase",
    "StateLimits",
    "StateOpening",
    "StateUnavailable",
    "StateUnavailableReason",
    "TableRegistry",
    "TableSchema",
    "UserFolders",
    "collect",
    "storage_registry",
    "user_folders",
]


_LAZY_NAMES = {
    "CollectionResult": "collection",
    "collect": "collection",
}


def __getattr__(name: str) -> Any:
    """`collect` and `CollectionResult`, loaded on first use: `benchhand_core.record` imports this package, so an
    import at the top would be circular."""
    if module := _LAZY_NAMES.get(name):
        return getattr(importlib.import_module(f"{__name__}.{module}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand.toml``, the configuration file (spec 009, FR-061 to FR-063): ``load_config`` reads the user's and
the project's file, which ``ConfigPaths`` names, and returns their merge, each file as a layer and a finding for
each refused part. ``resolve_limits`` gives each registered limit's value from those layers (FR-071 to FR-073), and
``limit_refusals`` the findings a command that reads a limit refuses on (FR-073)."""

from __future__ import annotations

from .limits import (
    DEFAULT_CEILING_FACTOR,
    DEPTH_CEILING,
    REGISTRY,
    SETTINGS_LIMIT_OUT_OF_RANGE,
    SETTINGS_LIMIT_UNKNOWN,
    DuplicateLimitError,
    LimitEntry,
    LimitRegistry,
    LimitRegistryError,
    LimitSource,
    LimitUnit,
    LimitValue,
    ResolvedLimits,
    limit_refusals,
    resolve_limits,
)
from .load import (
    BENCHHAND_CONFIG_SCHEMA_ID,
    SETTINGS_INVALID_VALUE,
    SETTINGS_OUTSIDE_ROOTS,
    SETTINGS_PARSE_ERROR,
    SETTINGS_RETIRED_KEY,
    SETTINGS_UNKNOWN_KEY,
    SETTINGS_UNREADABLE,
    SETTINGS_USER_ONLY,
    ConfigLayer,
    ConfigPaths,
    ConfigRead,
    LoadedConfig,
    load_config,
)
from .providers import (
    SETTINGS_PROVIDER_OUTSIDE_ROOT,
    SETTINGS_PROVIDER_PIN_IGNORED,
    SETTINGS_PROVIDER_UNAUTHORIZED,
    SETTINGS_PROVIDER_UNRESOLVED,
    AuthorizedLocation,
    ProviderLocations,
    UnauthorizedLocation,
    UnauthorizedReason,
)

__all__ = [
    "BENCHHAND_CONFIG_SCHEMA_ID",
    "DEFAULT_CEILING_FACTOR",
    "DEPTH_CEILING",
    "REGISTRY",
    "SETTINGS_INVALID_VALUE",
    "SETTINGS_LIMIT_OUT_OF_RANGE",
    "SETTINGS_LIMIT_UNKNOWN",
    "SETTINGS_PARSE_ERROR",
    "SETTINGS_PROVIDER_OUTSIDE_ROOT",
    "SETTINGS_PROVIDER_PIN_IGNORED",
    "SETTINGS_PROVIDER_UNAUTHORIZED",
    "SETTINGS_PROVIDER_UNRESOLVED",
    "SETTINGS_RETIRED_KEY",
    "SETTINGS_USER_ONLY",
    "SETTINGS_UNKNOWN_KEY",
    "SETTINGS_OUTSIDE_ROOTS",
    "SETTINGS_UNREADABLE",
    "AuthorizedLocation",
    "ConfigLayer",
    "ConfigPaths",
    "ConfigRead",
    "DuplicateLimitError",
    "LimitEntry",
    "LimitRegistry",
    "LimitRegistryError",
    "LimitSource",
    "LimitUnit",
    "LimitValue",
    "LoadedConfig",
    "ProviderLocations",
    "ResolvedLimits",
    "UnauthorizedLocation",
    "UnauthorizedReason",
    "load_config",
    "limit_refusals",
    "resolve_limits",
]

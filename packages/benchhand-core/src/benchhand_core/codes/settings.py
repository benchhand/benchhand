# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of settings: benchhand.toml and the settings layers.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "settings.invalid_value": "a settings value is invalid, or too large or too deep to check",
    "settings.limit_out_of_range": "a limit is out of its range, or a bound project's value fails the server's cross-check and is ignored",
    "settings.limit_unknown": "a limit given on the command line isn't a limit",
    "settings.no_project": "a config command names a project, or targets its file, where there is no project with a benchhand.toml",
    "settings.outside_roots": "a settings file leads outside the roots it may be read from, so it isn't read",
    "settings.parse_error": "a settings file isn't valid TOML",
    "settings.provider_not_selectable": "providers.select names a provider that no authorized provider has",
    "settings.provider_outside_root": "a provider manifest leaves its root through .., so the provider stays unstarted",
    "settings.provider_pin_ignored": "a provider manifest names a pin that is no longer checked",
    "settings.provider_unauthorized": "a provider manifest of the project isn't one the user's settings authorize",
    "settings.provider_unresolved": "a provider manifest's path can't be resolved, so the provider stays unstarted",
    "settings.retired_key": "a settings key is retired and has no effect",
    "settings.unknown_key": "a settings key is unknown",
    "settings.unreadable": "a settings file can't be read",
    "settings.user_only": "a project's benchhand.toml has a [user] table, which only the user's own file may set, so it is ignored",
}

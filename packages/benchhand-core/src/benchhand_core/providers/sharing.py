# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether an ``admin`` subcommand may run on a provider's environment (spec 010, FR-039; security review S4).

A shared or prebuilt environment takes no ``admin`` subcommand: the subcommand would change an environment that
another provider, or the image, depends on, and the host never runs it on a private copy instead. An environment is

- *shared* when another runnable provider's environment has the same key, and
- *prebuilt* when ``BENCHHAND_PREBUILT_ENVS`` holds a folder of that key.

A ``system`` provider builds no environment, so it has none to share. For any other kind the key must be known: the
warm-up state holds it once the environment was resolved, else the lock gives it (``ProviderHost.preflight``). A key
that isn't known can't be shown private, so the subcommand isn't run (fail closed).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from benchhand_core.providers.diagnostics import CLI_ADMIN_SHARED_ENV, ProviderFailure, provider_failure
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.environments.store import prebuilt_root

if TYPE_CHECKING:
    from benchhand_core.providers.discovery import DiscoveredProvider
    from benchhand_core.providers.host import ProviderHost


def admin_refusal(host: ProviderHost, provider: DiscoveredProvider) -> ProviderFailure | None:
    """``provider.cli_admin_shared_env`` when ``provider``'s environment is shared or prebuilt, or its key isn't
    known, else None. Starts, builds and downloads nothing."""
    if provider.manifest.environment.kind == "system":
        return None
    name = provider.name
    keys = {
        each.name: each.environment.key
        for each in host.inspect().providers
        if each.authorization == "runnable"
    }
    key = keys.get(name) or _resolved_key(host, name)
    if key is None:
        return _refusal(name, "its environment key isn't known yet, so it can't be shown to be private")
    if _prebuilt(key):
        return _refusal(name, "its environment is prebuilt, and an admin subcommand never changes one")
    sharing = sorted(other for other, theirs in keys.items() if other != name and theirs == key)
    if sharing:
        return _refusal(
            name,
            f"its environment is shared with {', '.join(sharing)}, and an admin subcommand never changes a shared one",
        )
    return None


def _resolved_key(host: ProviderHost, name: str) -> EnvironmentKey | None:
    try:
        return host.preflight(name).key
    except ProviderFailure:
        return None


def _prebuilt(key: EnvironmentKey) -> bool:
    root = prebuilt_root()
    return root is not None and (root / key.digest).is_dir()


def _refusal(name: str, why: str) -> ProviderFailure:
    return provider_failure(
        CLI_ADMIN_SHARED_ENV,
        f"an admin subcommand of {name} isn't run: {why}",
    )

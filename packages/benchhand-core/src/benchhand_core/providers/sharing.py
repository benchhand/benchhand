# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether an ``admin`` subcommand may run on a provider's environment (spec 010, FR-039; security review S4).

A shared or prebuilt environment takes no ``admin`` subcommand: the subcommand would change an environment that
another provider, or the image, depends on, and the host never runs it on a private copy instead. An environment is

- *shared* when another runnable provider's environment has the same key, and
- *prebuilt* when ``BENCHHAND_PREBUILT_ENVS`` holds a folder of that key.

A ``system`` provider builds no environment, so it has none to share. For any other kind the key must be the one its
launch uses: ``ProviderHost.launch_key`` resolves it from the lock bytes the call opened, through the host's builder,
as the start does. Each runnable peer's key is resolved the same way, from the call's opened bytes, so a peer whose
environment was never warmed is compared too; the key a warm-up reported, for the provider or a peer, is compared as
well, since a process started earlier may run in it. When a key can't be known before a build, a provider with no
lock or a kind that builds no environment, sharing can't be ruled out and the subcommand isn't run (fail closed;
``provider.cli_admin_shared_env``). A peer whose kind builds no environment has none to share. A resolution that
fails, such as an interpreter lookup, isn't a refusal: its own ``infra.provider.*`` failure is raised (FR-065).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from benchhand_core.providers.diagnostics import CLI_ADMIN_SHARED_ENV, ProviderFailure, provider_failure
from benchhand_core.providers.environments.key import EnvironmentKey, pinned_files
from benchhand_core.providers.environments.store import prebuilt_root

if TYPE_CHECKING:
    from benchhand_core.providers.discovery import DiscoveredProvider
    from benchhand_core.providers.host import ProviderHost
    from benchhand_core.providers.inputs import OpenedInputs


def admin_refusal(
    host: ProviderHost, provider: DiscoveredProvider, inputs: OpenedInputs
) -> ProviderFailure | None:
    """``provider.cli_admin_shared_env`` when ``provider``'s environment is shared or prebuilt, or its key, or a
    peer's that could equal it, isn't known before a build, else None. ``inputs`` are the bytes the call opened, the
    locks of every runnable provider among them. Starts, builds and downloads nothing. Raises the ``ProviderFailure``
    of a key resolution that fails."""
    if provider.manifest.environment.kind == "system":
        return None
    name = provider.name
    warm = {each.name: each.environment.key for each in host.inspect().providers if each.environment.key}
    if _unknowable(provider) is not None:
        return _refusal(
            name, "its environment key isn't known before its build, so it can't be shown to be private"
        )
    ours = _keys(host, provider, inputs, warm)
    if any(_prebuilt(key) for key in ours):
        return _refusal(name, "its environment is prebuilt, and an admin subcommand never changes one")
    sharing: list[str] = []
    for peer in (each for each in host.discover().providers if each.name != name):
        why = _unknowable(peer)
        if why == "unlocked":
            return _refusal(
                name,
                f"the environment key of {peer.name} isn't known before its build, "
                "so it can't be shown that the two don't share one",
            )
        if why is None and ours & _keys(host, peer, inputs, warm):
            sharing.append(peer.name)
    if sharing:
        return _refusal(
            name,
            f"its environment is shared with {', '.join(sorted(sharing))}, "
            "and an admin subcommand never changes a shared one",
        )
    return None


def _unknowable(provider: DiscoveredProvider) -> str | None:
    """Why ``provider``'s environment key can't be resolved before its build: ``"none"`` for a kind that builds no
    keyed environment, ``"unlocked"`` for a ``uv`` provider with no lock, whose key only its build resolves; None
    when the lock or the pinned files give it."""
    environment = provider.manifest.environment
    if environment.kind == "uv":
        return None if getattr(environment, "lock", None) is not None else "unlocked"
    if environment.kind == "freecad" and pinned_files(provider.manifest):
        return None
    return "none"


def _keys(
    host: ProviderHost, provider: DiscoveredProvider, inputs: OpenedInputs, warm: dict[str, EnvironmentKey]
) -> set[EnvironmentKey]:
    """The key ``provider``'s launch resolves now, with the one its warm-up reported when that differs."""
    keys = {host.launch_key(provider.name, inputs)}
    if (reported := warm.get(provider.name)) is not None:
        keys.add(reported)
    return keys


def _prebuilt(key: EnvironmentKey) -> bool:
    root = prebuilt_root()
    return root is not None and (root / key.digest).is_dir()


def _refusal(name: str, why: str) -> ProviderFailure:
    return provider_failure(
        CLI_ADMIN_SHARED_ENV,
        f"an admin subcommand of {name} isn't run: {why}",
    )

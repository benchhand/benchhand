# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether an ``admin`` subcommand may run on a provider's environment (spec 010, FR-039; security review S4).

An ``admin`` subcommand can change the environment it runs in, so it runs only on an environment the host knows is
private to its provider. Anything the host can't know refuses it with ``provider.cli_admin_shared_env`` (fail
closed), and the host never runs it on a private copy instead. The environment is private when all of these hold:

- its key is known without a write or a build: the provider is a ``uv`` one with a lock, or a ``freecad`` one that
  lists pinned files, and ``ProviderHost.launch_key`` resolves the key its launch builds from the lock bytes the call
  opened, writing nothing. A resolution that fails, such as an interpreter lookup, keeps its own
  ``infra.provider.*`` failure (FR-065);
- no ``BENCHHAND_PREBUILT_ENVS`` folder holds that key, since the image depends on one;
- no process of the provider is up, or each process up has the key recorded at its launch and it is that key: the
  subcommand runs in the process the lease finds, and a process launched before a change, such as a newer Python,
  may run in another environment;
- no other installed provider, selected in this project or not, since another project may select it and the cache
  is the user's (A-3), has that key: as its lock resolves it, as its warm-up reported it, or as the launch of a
  process of it that is up recorded it. A provider whose kind builds no environment has none to share. One whose key
  can't be known without a write or a build, a ``uv`` provider with no lock, a lock or a resolution that fails, or a
  process up with no key recorded, refuses the subcommand, since the two can't be shown not to share one.

A ``system`` provider builds no environment, so its ``admin`` subcommands change none and aren't refused here.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Literal

from benchhand_core.providers.diagnostics import CLI_ADMIN_SHARED_ENV, ProviderFailure, provider_failure
from benchhand_core.providers.environments.key import EnvironmentKey, pinned_files
from benchhand_core.providers.environments.store import prebuilt_root

if TYPE_CHECKING:
    from benchhand_core.providers.discovery import DiscoveredProvider
    from benchhand_core.providers.host import ProviderHost
    from benchhand_core.providers.inputs import OpenedInputs

PeerState = Literal["private", "shared", "unknown"]


def admin_refusal(
    host: ProviderHost, provider: DiscoveredProvider, inputs: OpenedInputs
) -> ProviderFailure | None:
    """``provider.cli_admin_shared_env`` when ``provider``'s environment isn't known to be private to it, else None.
    ``inputs`` are the bytes the call opened, the locks of every installed provider among them. Starts, builds,
    downloads and writes nothing. Raises the ``ProviderFailure`` of a resolution of ``provider``'s key that fails."""
    if provider.manifest.environment.kind == "system":
        return None
    name = provider.name
    if _keyless(provider) is not None:
        return _refusal(
            name, "its environment key isn't known before its build, so it can't be shown to be private"
        )
    ours = host.launch_key(name, inputs)
    if _prebuilt(ours):
        return _refusal(name, "its environment is prebuilt, and an admin subcommand never changes one")
    if any(key != ours for key in host.running_keys(name)):
        return _refusal(
            name,
            "a process of it is up whose environment key wasn't recorded at its launch or isn't the one it "
            "resolves now, so the subcommand could change another environment",
        )
    return _peer_refusal(host, provider, ours, inputs)


def _peer_refusal(
    host: ProviderHost, provider: DiscoveredProvider, ours: EnvironmentKey, inputs: OpenedInputs
) -> ProviderFailure | None:
    """The refusal when another installed provider shares ``ours``, or may, else None."""
    warm = {each.name: each.environment.key for each in host.inspect().providers if each.environment.key}
    sharing: list[str] = []
    for peer in _installed_peers(host, provider):
        state = _peer_state(host, peer, ours, inputs, warm.get(peer.name))
        if state == "unknown":
            return _refusal(
                provider.name,
                f"the environment key of {peer.name} can't be known without a build, "
                "so it can't be shown that the two don't share one",
            )
        if state == "shared":
            sharing.append(peer.name)
    if sharing:
        return _refusal(
            provider.name,
            f"its environment is shared with {', '.join(sorted(sharing))}, "
            "and an admin subcommand never changes a shared one",
        )
    return None


def _installed_peers(host: ProviderHost, provider: DiscoveredProvider) -> Iterator[DiscoveredProvider]:
    """Every installed provider but ``provider``: the runnable ones and the unselected ones."""
    discovery = host.discover()
    for peer in (*discovery.providers, *discovery.unselected):
        if peer.name != provider.name:
            yield peer


def _peer_state(
    host: ProviderHost,
    peer: DiscoveredProvider,
    ours: EnvironmentKey,
    inputs: OpenedInputs,
    warm: EnvironmentKey | None,
) -> PeerState:
    """Whether ``peer`` has the key ``ours``: ``shared`` when its lock, its warm-up or a process of it that is up
    gives it, ``unknown`` when its key can't be known without a write or a build, else ``private``."""
    why = _keyless(peer)
    if why == "none":
        return "private"
    running = host.running_keys(peer.name)
    if why == "unlocked" or None in running:
        return "unknown"
    try:
        locked = host.launch_key(peer.name, inputs)
    except ProviderFailure:
        return "unknown"
    return "shared" if ours in {locked, warm, *running} else "private"


def _keyless(provider: DiscoveredProvider) -> str | None:
    """Why ``provider``'s environment key can't be resolved before its build: ``"none"`` for a kind that builds no
    keyed environment, ``"unlocked"`` for a ``uv`` provider with no lock, whose key only its build resolves; None
    when the lock or the pinned files give it."""
    environment = provider.manifest.environment
    if environment.kind == "uv":
        return None if getattr(environment, "lock", None) is not None else "unlocked"
    if environment.kind == "freecad" and pinned_files(provider.manifest):
        return None
    return "none"


def _prebuilt(key: EnvironmentKey) -> bool:
    root = prebuilt_root()
    return root is not None and (root / key.digest).is_dir()


def _refusal(name: str, why: str) -> ProviderFailure:
    return provider_failure(
        CLI_ADMIN_SHARED_ENV,
        f"an admin subcommand of {name} isn't run: {why}",
    )

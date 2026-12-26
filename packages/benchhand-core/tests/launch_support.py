# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's launch of a fixture provider, faked to an environment the host built (design-v8.7 §2 Required outputs,
§5 Attach; M4.3, bead bhn-hdcaj.3).

The fixture providers are ``system`` providers, which the host launches in no environment it built, so a build on
them writes no ``env/lock.txt``. Its ``outputs_present`` fails, attach records it under ``build-failed/`` and the
job fails. :func:`launch_in` makes the host record each provider's launch in the environment ``environments`` names
for it, as a ``uv`` provider's launch carries the one the host built, so a build on them is whole. It changes
nothing else of the launch: the process is the same command, in the same variables."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from benchhand_core.providers import host
from benchhand_core.providers.environments.key import EnvironmentKey, LaunchedEnvironment
from kernel.test_build_reuse import KEYS, LINUX

LOCKED: Mapping[str, LaunchedEnvironment] = {
    name: LaunchedEnvironment(EnvironmentKey(key), (), LINUX) for name, key in KEYS.items()
}
"""An environment of each fixture kernel provider's ``KEYS`` key, with an empty resolved set."""


def launch_in(monkeypatch: pytest.MonkeyPatch, environments: Mapping[str, LaunchedEnvironment]) -> None:
    """Record each provider the host starts as launched in its environment of ``environments``, read at each start,
    so a test that changes the map changes the next start; one it doesn't name is launched in none."""
    start = host.start_provider

    def started(manifest: Any, command: list[str], **rest: Any) -> Any:
        if rest.get("environment") is None:
            rest["environment"] = environments.get(manifest.name)
        return start(manifest, command, **rest)

    monkeypatch.setattr(host, "start_provider", started)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kernel provider for ``test_server_lifecycle.py``: ``python lifecycle_provider.py <mode> <signals folder>``.

Before it serves, it installs its SIGTERM handler: with mode ``quiet`` the handler writes ``<pid>.term`` in the
signals folder and ends the process; with mode ``deaf`` it writes the file and the process goes on. Its
``kernel/build`` starts a helper process in the provider's own process group, writes ``<pid>.json`` in the signals
folder, naming the provider's pid and the helper's, and then never answers, so the build is a pending kernel request
for as long as the provider runs. The file appears by a rename, so a reader never sees half of it. ``inspect`` and
``export`` are declared, as the manifest lists them, and never called."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from benchhand_provider import Context, HookParamsBase, HookResultBase, Needs, Provider, ProviderOptions

MODE = sys.argv[1]
SIGNALS = Path(sys.argv[2])
HELPER = "import time; time.sleep(600)"
"""A helper that answers nothing and ends on SIGTERM, as a child a real kernel starts does."""

provider = Provider(
    "kernel-cadquery",
    "1.0.0",
    ProviderOptions(needs=Needs(freecad=False, chromium=False, network=False), max_in_flight=1),
)


def _publish(name: str, data: dict[str, object]) -> None:
    partial = SIGNALS / f".{name}.partial"
    partial.write_text(json.dumps(data))
    partial.rename(SIGNALS / name)


def _terminated(_signum: int, _frame: object) -> None:
    _publish(f"{os.getpid()}.term", {"mode": MODE})
    if MODE == "quiet":
        os._exit(0)


@provider.hook("kernel", "build")
def build(_params: HookParamsBase, _ctx: Context) -> HookResultBase:
    helper = subprocess.Popen([sys.executable, "-c", HELPER])  # noqa: S603 - the test's own fixed command
    _publish(f"{os.getpid()}.json", {"provider": os.getpid(), "helper": helper.pid})
    threading.Event().wait()
    raise AssertionError("the build never answers")


@provider.hook("kernel", "inspect")
def inspect(_params: HookParamsBase, _ctx: Context) -> HookResultBase:
    raise AssertionError("the lifecycle tests call no inspect")


@provider.hook("kernel", "export")
def export(_params: HookParamsBase, _ctx: Context) -> HookResultBase:
    raise AssertionError("the lifecycle tests call no export")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _terminated)
    provider.run()

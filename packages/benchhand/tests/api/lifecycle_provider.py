# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kernel provider for ``test_server_lifecycle.py``: ``python lifecycle_provider.py <mode> <signals folder>``.

Before it serves, it installs its SIGTERM handler: with mode ``quiet`` the handler writes ``<pid>.term`` in the
signals folder and ends the process; with mode ``deaf`` it writes the file and the process goes on. Either way the
provider ends at the end of its input, as the SDK's ``run`` does. Its ``kernel/build`` starts a helper process in
the provider's own process group, writes ``<pid>.json`` in the signals folder, naming the provider's pid and the
helper's, and then never answers, so the build is a pending kernel request for as long as the provider runs. The
helper ends on SIGTERM with mode ``quiet``; with mode ``deaf`` it writes ``<helper pid>.term`` and goes on, so only
the supervisor's KILL after its grace ends it. ``<pid>.json`` appears only once a ``deaf`` helper has installed its
handler, so no SIGTERM can end it first. With mode ``release`` the provider and its helper behave as with
``quiet``, but the build ends once the file ``release`` appears in the signals folder: it raises, so the build job
fails and keeps its result (``test_jobs_tools.py``). Each file appears by a rename, so a reader never sees half of it.
``inspect`` and ``export`` are declared, as the manifest lists them, and never called."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from benchhand_provider import Context, HookParamsBase, HookResultBase, Needs, Provider, ProviderOptions

MODE = sys.argv[1]
SIGNALS = Path(sys.argv[2])
HELPER = "import time; time.sleep(600)"
"""A helper that answers nothing and ends on SIGTERM, as a child a real kernel starts does."""
DEAF_HELPER = """
import os, signal, sys, time
from pathlib import Path

def terminated(_signum, _frame):
    partial = Path(sys.argv[1]) / f".{os.getpid()}.term.partial"
    partial.write_text('{"mode": "deaf"}')
    partial.rename(partial.with_name(f"{os.getpid()}.term"))

signal.signal(signal.SIGTERM, terminated)
print("ready", flush=True)
time.sleep(600)
"""
"""A helper that takes SIGTERM, writes ``<pid>.term`` in the signals folder ``argv[1]`` and goes on. It prints
``ready`` once its handler is installed: a SIGTERM before that would end it with no file."""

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
    if MODE != "deaf":
        os._exit(0)


def _helper() -> subprocess.Popen[bytes]:
    """The build's helper, once it can take a SIGTERM as its mode says: a ``deaf`` helper has said ``ready``."""
    if MODE != "deaf":
        return subprocess.Popen([sys.executable, "-c", HELPER])  # noqa: S603 - the test's own fixed command
    command = [sys.executable, "-c", DEAF_HELPER, str(SIGNALS)]
    helper = subprocess.Popen(command, stdout=subprocess.PIPE)  # noqa: S603 - the test's own fixed command
    assert helper.stdout is not None
    if helper.stdout.readline() != b"ready\n":
        raise AssertionError("the deaf helper never installed its SIGTERM handler")
    return helper


@provider.hook("kernel", "build")
def build(_params: HookParamsBase, _ctx: Context) -> HookResultBase:
    helper = _helper()
    _publish(f"{os.getpid()}.json", {"provider": os.getpid(), "helper": helper.pid})
    if MODE == "release":
        while not (SIGNALS / "release").exists():
            time.sleep(0.02)
        helper.terminate()
        raise RuntimeError("the build was released to fail")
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

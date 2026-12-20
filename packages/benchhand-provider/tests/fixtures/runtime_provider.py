# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider process for the runtime's process-level tests: ``python runtime_provider.py <mode>``.

- ``probe``: a ``cli/run`` entry ``probe`` that reports its command and args in ``coverage.reason``, as JSON;
- ``stray``: claims standard output first, then writes to it at import time and from the hook;
- ``floods``: the hook queues far more ``$/log`` frames than a pipe holds, then says so on stderr;
- ``blocks``: the hook says ``entered`` on stderr, then blocks for good, ignoring cancels;
- ``huge-init``: a provider version so long that the ``initialize`` reply exceeds the pre-initialize limit;
- ``windows``: patches ``sys.platform`` to ``win32`` before :meth:`Provider.run`;
- ``at-exit``: two at-exit functions, one that raises the builtin exception ``AT_EXIT_RAISES`` names
  (``RuntimeError`` without it) and then one that writes ``exited`` to the file ``AT_EXIT_FILE`` names;
- ``at-exit-late``: the same, but the first function sleeps far past the at-exit deadline instead.
"""

from __future__ import annotations

import builtins
import json
import os
import sys
import threading
import time

MODE = sys.argv[1]

if MODE == "stray":
    from benchhand_provider import claim_stdout

    claim_stdout()
    print("stray output at import time", flush=True)

from benchhand_provider import (  # noqa: E402 - the stray mode claims stdout before these imports
    CliRunParams,
    Context,
    Coverage,
    HookResultBase,
    Provider,
    framing,
)

LATE_SECONDS = 60.0
"""How long the first at-exit function of ``at-exit-late`` sleeps: far past the at-exit deadline."""
FLOOD_FRAMES = 2000
"""Each ``$/log`` frame is about 4 KB, so this is far more than a pipe's buffer."""

VERSION = "0" * (framing.PRE_INITIALIZE_LIMIT + 1) if MODE == "huge-init" else "0"
provider = Provider("runtime-fixture", VERSION)


@provider.cli("probe")
def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
    if MODE == "stray":
        print("stray output from a hook", flush=True)
    if MODE == "floods":
        for _ in range(FLOOD_FRAMES):
            ctx.log("info", "x" * 3900)
        print("flooding", file=sys.stderr, flush=True)
    if MODE == "blocks":
        print("entered", file=sys.stderr, flush=True)
        threading.Event().wait()
    said = json.dumps({"command": params.input.command, "args": params.input.args})
    return HookResultBase(coverage=Coverage.model_validate({"status": "pass", "reason": said}), artifacts=[])


if MODE in ("at-exit", "at-exit-late"):

    @provider.at_exit
    def fails() -> None:
        if MODE == "at-exit-late":
            time.sleep(LATE_SECONDS)
        raise getattr(builtins, os.environ.get("AT_EXIT_RAISES", "RuntimeError"))(
            "an at-exit function that fails"
        )

    @provider.at_exit
    def notes() -> None:
        with open(os.environ["AT_EXIT_FILE"], "w") as handle:
            handle.write("exited")


if __name__ == "__main__":
    if MODE == "windows":
        sys.platform = "win32"
    provider.run()

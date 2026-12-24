# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run ``benchhand mcp`` through ``benchhand.cli.main``, its production entry, with the flags file ``argv[1]`` in
place of the shipped one, and the rest of ``argv`` after ``mcp``. With ``BLOCK_TOOL`` and ``BLOCK_MARK`` in the
environment, that tool's body is a fixture that writes the file ``BLOCK_MARK`` and then blocks on an event it never
gets (``test_server_lifecycle.py``). With ``BLOCK_CLEANUP``, each shutdown cleanup step, the job service's close and
the provider hosts', appends its name to the file ``BLOCK_CLEANUP`` and then blocks the same way, so cleanup holds
through the exit."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from types import MappingProxyType

import benchhand.cli.edge as edge
import benchhand.flags as flags
import benchhand.server.jobs_port as jobs_port
from benchhand_core.tools import wiring


def _blocking(mark: Path):  # noqa: ANN202 - a body factory of the wiring's shape
    def factory(_inputs: object):  # noqa: ANN202
        def body(_call: object) -> None:
            mark.write_text("blocked")
            threading.Event().wait()

        return body

    return factory


def _held(mark: Path, step: str):  # noqa: ANN202 - a close method of the server's shape
    def close(_self: object) -> None:
        with mark.open("a") as entered:
            entered.write(f"{step}\n")
        threading.Event().wait()

    return close


def main() -> None:
    path = Path(sys.argv[1])
    edge.file_provider = lambda: flags.file_provider(path)
    tool, mark = os.environ.get("BLOCK_TOOL"), os.environ.get("BLOCK_MARK")
    if tool and mark:
        wiring.BODIES = MappingProxyType({**wiring.BODIES, tool: _blocking(Path(mark))})
    cleanup = os.environ.get("BLOCK_CLEANUP")
    if cleanup:
        jobs_port.SessionJobs.close = _held(Path(cleanup), "job service")  # type: ignore[method-assign]
        jobs_port.SessionHosts.close = _held(Path(cleanup), "provider")  # type: ignore[method-assign]
    from benchhand.cli import main as cli  # noqa: PLC0415 - after the flags file is in place

    cli(["mcp", *sys.argv[2:]])


if __name__ == "__main__":
    main()

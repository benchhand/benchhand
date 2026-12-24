# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run ``benchhand mcp`` through ``benchhand.cli.main``, its production entry, with the flags file ``argv[1]`` in
place of the shipped one, and the rest of ``argv`` after ``mcp``. With ``BLOCK_TOOL`` and ``BLOCK_MARK`` in the
environment, that tool's body is a fixture that writes the file ``BLOCK_MARK`` and then blocks on an event it never
gets (``test_server_lifecycle.py``)."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from types import MappingProxyType

import benchhand.cli.edge as edge
import benchhand.flags as flags
from benchhand_core.tools import wiring


def _blocking(mark: Path):  # noqa: ANN202 - a body factory of the wiring's shape
    def factory(_inputs: object):  # noqa: ANN202
        def body(_call: object) -> None:
            mark.write_text("blocked")
            threading.Event().wait()

        return body

    return factory


def main() -> None:
    path = Path(sys.argv[1])
    edge.file_provider = lambda: flags.file_provider(path)
    tool, mark = os.environ.get("BLOCK_TOOL"), os.environ.get("BLOCK_MARK")
    if tool and mark:
        wiring.BODIES = MappingProxyType({**wiring.BODIES, tool: _blocking(Path(mark))})
    from benchhand.cli import main as cli  # noqa: PLC0415 - after the flags file is in place

    cli(["mcp", *sys.argv[2:]])


if __name__ == "__main__":
    main()

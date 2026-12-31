# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in for ``benchhand mcp`` in ``tests/test_journeys.py``: usage ``_journey_server.py <exit-7|marker>
<server argv>``. It runs the real server behind it, carrying each line both ways, and breaks it the way a test needs:

- ``exit-7``: it exits 7 after the real server ended, with no traceback, so every reply the host got was a valid one.
- ``marker``: it creates ``.benchhand/journey-marker`` in the project folder just before it carries a ``project.open``
  that holds ``init`` true, so that call's refusal leaves a trace in the state folder, where the tree digests don't
  look."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO


def _marker(line: bytes) -> None:
    try:
        message = json.loads(line)
        params = message["params"]
        arguments = params["arguments"]
    except (ValueError, KeyError, TypeError):
        return
    if params.get("name") == "project.open" and arguments.get("init") is True:
        state = Path(arguments["folder"]) / ".benchhand"
        state.mkdir(exist_ok=True)
        (state / "journey-marker").write_text("made by the stand-in server\n", encoding="utf-8")


def _carry(source: IO[bytes], target: IO[bytes], mode: str) -> None:
    for line in source:
        if mode == "marker":
            _marker(line)
        target.write(line)
        target.flush()
    target.close()


def main() -> int:
    mode, argv = sys.argv[1], sys.argv[2:]
    server = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=sys.stdout.buffer)  # noqa: S603 - the test's own argv
    assert server.stdin is not None
    feeder = threading.Thread(target=_carry, args=(sys.stdin.buffer, server.stdin, mode), daemon=True)
    feeder.start()
    code = server.wait()
    feeder.join(5)
    return 7 if mode == "exit-7" else code


if __name__ == "__main__":
    sys.exit(main())

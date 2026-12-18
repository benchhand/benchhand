# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider that runs under a built environment's Python and uses only the standard library and the environment's
own packages: ``python built_provider.py <distribution module>``.

It answers ``solver/solve`` with the version of the module it imports from its environment and the interpreter's
prefix, so a test sees which environment answered. It speaks the protocol's framing by hand, because the host's
runtime package isn't installed in a synthetic environment.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from typing import Any

INPUT = sys.stdin.buffer
OUTPUT = sys.stdout.buffer


def read() -> dict[str, Any] | None:
    length = None
    while line := INPUT.readline():
        if line in (b"\r\n", b"\n"):
            break
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            length = int(value)
    if length is None:
        return None
    return json.loads(INPUT.read(length))


def send(message: dict[str, Any]) -> None:
    body = json.dumps(message).encode()
    OUTPUT.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    OUTPUT.flush()


def initialized() -> dict[str, Any]:
    return {
        "protocolVersion": 1,
        "provider": {"name": "synthetic", "version": "1.0.0"},
        "hooks": [{"kind": "solver", "id": "solve"}],
        "features": {"required": [], "optional": []},
        "limits": {"maxMessageBytes": 1048576, "maxInFlight": 4},
        "needs": {"freecad": False, "chromium": False, "network": False},
    }


def solved() -> dict[str, Any]:
    module = importlib.import_module(sys.argv[1])
    output = {
        "version": module.__version__,
        "prefix": sys.prefix,
        "files": os.environ.get("BENCHHAND_PROVIDER_FILES"),
        "freecadcmd": os.environ.get("FREECADCMD"),
        "env_key": os.environ.get("BENCHHAND_ENV_KEY"),
    }
    return {"coverage": {"status": "pass"}, "artifacts": [], "output": output}


def main() -> None:
    while (message := read()) is not None:
        method = message.get("method")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": message["id"], "result": initialized()})
        elif method == "solver/solve":
            send({"jsonrpc": "2.0", "id": message["id"], "result": solved()})
        elif method == "shutdown":
            send({"jsonrpc": "2.0", "id": message["id"], "result": None})
        elif method == "exit":
            return


if __name__ == "__main__":
    main()

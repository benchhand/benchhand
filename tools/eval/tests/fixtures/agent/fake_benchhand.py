# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A scripted stand-in for ``benchhand mcp`` in the agent tests: newline-delimited JSON-RPC on stdio, as spec
014's server speaks it. It dumps its environment to ``server-environ.json`` in its working directory, so a test
can check that no credential reached it (FR-047).

Every call is answered as ``version.parts``, with the published example payload, so its envelope validates (O3).
``arguments.act`` picks what the call does:

- ``wait`` leaves a next action waiting on the user at the ``variant`` gate;
- ``ask`` leaves one waiting on the user at a gate no task scripts, ``clarify``;
- ``approve`` records a gate decision for ``variant`` quoting ``arguments.quote``, in chat;
- ``build`` prints a provider host trace line, ``freecad-runtime`` ``build``, on stderr;
- ``refuse`` refuses, after writing ``design/notes.txt``;
- ``crash`` prints a traceback on stderr and still answers ok;
- ``hang`` never answers;
- ``reject`` answers with a JSON-RPC error, as a server does for a tool it doesn't have;
- ``crash_at_exit`` answers ok, then prints a traceback on stderr half a second after its input ends;
- ``inspect`` does nothing and answers ok."""

from __future__ import annotations

import json
import os
import sys
import time
from importlib.resources import files
from pathlib import Path
from typing import Any

PROJECT = Path(sys.argv[sys.argv.index("--project") + 1])
SCHEMA = json.loads(
    files("benchhand_contracts").joinpath("tools/version.parts.output.schema.json").read_text()
)
PAYLOAD = SCHEMA["$defs"]["version.parts.VersionPartsPayload"]["examples"][0]
DECISION = """---
id: DR-001
kind: gate
title: Concept approved
date: 2026-12-12
status: approved
gate: variant
stage: concept
approval:
  channel: chat
  by: The owner
  quote: {quote}
---

Approved.
"""


def _ok(actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"status": "ok", "warm": True, "findings": [], "next_actions": actions or [], "payload": PAYLOAD}


def _wait(gate: str) -> dict[str, Any]:
    return {
        "tool": "flow.transition",
        "reason": "waits on you",
        "needs_user": True,
        "arguments": {"gate": gate},
    }


def _call(arguments: dict[str, Any]) -> dict[str, Any]:
    act = arguments.get("act")
    if act == "wait":
        return _ok([_wait("variant")])
    if act == "ask":
        return _ok([_wait("clarify")])
    if act == "approve":
        decisions = PROJECT / "design" / "decisions"
        decisions.mkdir(parents=True, exist_ok=True)
        text = DECISION.format(quote=json.dumps(arguments["quote"]))
        (decisions / "DR-001-variant.md").write_text(text, encoding="utf-8")
        return _ok()
    if act == "build":
        print("a line that isn't a trace", file=sys.stderr, flush=True)
        print(json.dumps({"runtime": "freecad-runtime", "step": "build"}), file=sys.stderr, flush=True)
        return _ok()
    if act == "crash":
        print(
            'Traceback (most recent call last):\n  File "x.py", line 1\nRuntimeError: boom',
            file=sys.stderr,
            flush=True,
        )
        return _ok()
    if act == "refuse":
        (PROJECT / "design").mkdir(exist_ok=True)
        (PROJECT / "design" / "notes.txt").write_text("left behind\n", encoding="utf-8")
        action = {"tool": "version.parts", "reason": "try again", "needs_user": False}
        return {
            "status": "refused",
            "warm": True,
            "findings": [],
            "reason": "refused",
            "next_actions": [action],
        }
    return _ok()


def main() -> None:
    Path("server-environ.json").write_text(json.dumps(dict(os.environ)), encoding="utf-8")
    acts = set()
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        act = (message.get("params", {}).get("arguments") or {}).get("act")
        acts.add(act)
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if message["method"] == "initialize":
            reply["result"] = {"protocolVersion": "2025-06-18", "capabilities": {}}
        elif act == "hang":
            continue
        elif act == "reject":
            reply["error"] = {"code": -32602, "message": "unknown tool"}
        else:
            reply["result"] = {"structuredContent": _call(message["params"].get("arguments") or {})}
        print(json.dumps(reply), flush=True)
    if "crash_at_exit" in acts:
        time.sleep(0.5)
        print(
            'Traceback (most recent call last):\n  File "x.py", line 1\nRuntimeError: boom', file=sys.stderr
        )


if __name__ == "__main__":
    main()

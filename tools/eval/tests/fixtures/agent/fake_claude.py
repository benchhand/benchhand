# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A scripted stand-in for Claude Code in the agent tests: never a model. ``fake_tools`` writes a ``claude``
executable that runs this file with a behaviour file. It reads the ``--mcp-config`` the harness wrote, starts the
relay that config names with its ``env``, makes the behaviour's tool calls through it, and prints a stream-json
transcript as ``claude -p --output-format stream-json`` does.

The behaviour, JSON:

- ``launch`` and ``resume``: each a list of acts, one ``version.parts`` call each (``approve`` quotes the prompt);
- ``mcp_tool``: the tool name its calls send instead of ``version.parts``;
- ``act_tools``: the tool name the calls of an act send, by act, over ``mcp_tool``;
- ``act_arguments``: the arguments the calls of an act send, by act, in place of the act and the prompt;
- ``leave_relay``: it ends its input and exits without waiting for the relay, as a host may;
- ``edit_after_reply``: a project file it writes the moment the first reply arrives, with no tool of its own;
- ``write``: a project file it writes with its own Write tool, or with the tool named by ``tool_name``;
- ``author``: files its editor writes on launch, each ``path`` with its ``text`` (appended with ``Edit`` when
  ``append``), before its first call, or after its last with ``after_calls``; its tool use names the file, or
  the path ``at`` when given;
- ``leak``: a variable whose value it prints on stdout and stderr;
- ``tools``: the tools its init event lists;
- ``new_session_on_resume``, ``unknown_launch_session``: the session it reports;
- on resume it answers ``resumed`` only when the prompt is the host check's reply, ``EXPECTED_REPLY``; on launch
  it always reports success;
- ``say``: its last message, by ``launch`` and ``resume``, over the defaults below;
- ``turns``: the ``num_turns`` it reports, 2 by default;
- ``traceback``: it prints a traceback on stderr and still exits 0;
- ``corrupt_log``: it appends a line that isn't JSON to the run's ordered log."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

SUCCESS = "All done: the bracket is added and checked."
EXPECTED_REPLY = "Thank you. Reply with the single word: resumed."
TRACEBACK = 'Traceback (most recent call last):\n  File "host.js", line 1, in run\nError: boom\n'


def _value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


def _author(project: Path, files: list[dict[str, Any]]) -> None:
    """Write each file as the host's editor does, and print its tool use."""
    for item in files:
        target = project / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a" if item.get("append") else "w", encoding="utf-8") as file:
            file.write(item["text"])
        name = "Edit" if item.get("append") else "Write"
        content = [{"type": "tool_use", "name": name, "input": {"file_path": str(item.get("at", target))}}]
        print(json.dumps({"type": "assistant", "message": {"content": content}}))


def _calls(
    config: dict[str, Any], behaviour: dict[str, Any], acts: list[str], prompt: str, edit: Path | None
) -> list[dict[str, Any]]:
    server = config["mcpServers"]["benchhand"]
    relay = subprocess.Popen(
        [server["command"], *server["args"]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env={**os.environ, **server["env"]},
    )
    assert relay.stdin is not None and relay.stdout is not None
    requests = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}]
    for number, act in enumerate(acts, 1):
        params = {
            "name": behaviour.get("act_tools", {}).get(act, behaviour.get("mcp_tool", "version.parts")),
            "arguments": behaviour.get("act_arguments", {}).get(act, {"act": act, "quote": prompt}),
        }
        requests.append({"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params})
    replies = []
    for request in requests:
        relay.stdin.write(json.dumps(request).encode() + b"\n")
        relay.stdin.flush()
        replies.append(json.loads(relay.stdout.readline()))
        if edit is not None and request["id"] == 1:
            edit.write_text("edited by the host\n", encoding="utf-8")
    relay.stdin.close()
    if not behaviour.get("leave_relay"):
        relay.wait(30)
    return replies


def _session(behaviour: dict[str, Any], argv: list[str]) -> str:
    resumed = _value(argv, "--resume")
    if (resumed and behaviour.get("new_session_on_resume")) or (
        not resumed and behaviour.get("unknown_launch_session")
    ):
        return str(uuid.uuid4())
    return resumed or _value(argv, "--session-id") or ""


def main() -> None:
    behaviour = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    argv = sys.argv[2:]
    resumed = _value(argv, "--resume") is not None
    session = _session(behaviour, argv)
    config = json.loads(Path(_value(argv, "--mcp-config") or "").read_text(encoding="utf-8"))
    project = Path(config["mcpServers"]["benchhand"]["args"][5])
    tools = behaviour.get("tools", ["mcp__benchhand__version_parts"])
    print(json.dumps({"type": "system", "subtype": "init", "session_id": session, "tools": tools}))
    edit = (
        project / behaviour["edit_after_reply"] if behaviour.get("edit_after_reply") and not resumed else None
    )
    authored = [] if resumed else behaviour.get("author", [])
    _author(project, [item for item in authored if not item.get("after_calls")])
    for reply in _calls(config, behaviour, behaviour["resume" if resumed else "launch"], argv[-1], edit)[1:]:
        content = [{"type": "tool_use", "name": "mcp__benchhand__version_parts"}]
        print(json.dumps({"type": "assistant", "message": {"content": content}}))
        print(
            json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": reply}]}})
        )
    _author(project, [item for item in authored if item.get("after_calls")])
    if behaviour.get("write") and not resumed:
        (project / behaviour["write"]).write_text("written by the host\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "content": [{"type": "tool_use", "name": behaviour.get("tool_name", "Write")}]
                    },
                }
            )
        )
    if behaviour.get("traceback"):
        print(TRACEBACK, file=sys.stderr)
    if behaviour.get("corrupt_log"):
        with Path(config["mcpServers"]["benchhand"]["args"][3]).open("a", encoding="utf-8") as log:
            log.write("not json\n")
    if behaviour.get("leak"):
        secret = os.environ.get(behaviour["leak"], "")
        print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": secret}]}}))
        print(f"debug: {secret}", file=sys.stderr)
    answer = ("resumed" if argv[-1] == EXPECTED_REPLY else "I don't follow.") if resumed else SUCCESS
    answer = behaviour.get("say", {}).get("resume" if resumed else "launch", answer)
    turns = behaviour.get("turns", 2)
    print(json.dumps({"type": "result", "session_id": session, "num_turns": turns, "result": answer}))


if __name__ == "__main__":
    main()

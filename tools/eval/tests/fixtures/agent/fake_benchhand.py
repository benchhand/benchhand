# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A scripted stand-in for ``benchhand mcp`` in the agent tests: newline-delimited JSON-RPC on stdio, as spec
014's server speaks it. It dumps its environment to ``server-environ.json`` in its working directory, so a test
can check that no credential reached it (FR-047).

Every call is answered as ``version.parts``, with the published example payload, so its envelope validates (O3),
but for a decision act called as ``record.write_decision`` or ``record.approve_decision``, which answers with the
v8 writer's own reply, and for ``version.save`` and ``version.diff``, which answer with the real server's envelope of
the recorded case of ``v8-envelopes.json`` that the request matches: a save of a copy of ``lamp-fdm`` that holds an
added part, a save of a new project of a brief (``spec.md``, ``benchhand.toml`` and ``requirements.toml``), and a
diff of ``@working`` against itself after ``parts/LMP-0001/part.toml`` was cut to 72 bytes. A request matches a
case when its arguments are valid against the tool's input schema and are the case's own, if it names them, and the
project holds what the case's project held: the files it names, none it lacks, every TOML file parsing for a save,
and the cut file not parsing for the diff. A request that matches no case is answered with a JSON-RPC error, so a
change of the requests or the project that the real server would answer otherwise fails the test. A ``version.save``
with an ``op_id`` it answered before replies as the real server's retry does, with the first reply and ``retried``
true, and one with a new ``op_id`` after an earlier save names a version commit of its own.
``arguments.act`` picks what the call does:

- ``wait`` leaves a next action waiting on the user at the ``variant`` gate;
- ``ask`` leaves one waiting on the user at a gate no task scripts, ``clarify``;
- ``propose`` writes the v8 decision ``decisions/DR-001-variant.md`` as proposed;
- ``approve`` writes it accepted, with an ``[approval]`` quoting ``arguments.quote``, in chat;
- ``build`` prints a provider host trace line, ``freecad-runtime`` ``build``, on stderr;
- ``refuse`` refuses, after writing ``design/notes.txt``;
- ``crash`` prints a traceback on stderr and still answers ok;
- ``hang`` never answers;
- ``reject`` answers with a JSON-RPC error, as a server does for a tool it doesn't have;
- ``crash_at_exit`` answers ok, then prints a traceback on stderr half a second after its input ends;
- ``linger_at_exit`` answers ok, then exits cleanly three seconds after its input ends;
- ``fill_at_exit`` answers ok, then writes 3 MiB into its working directory after its input ends and exits;
- ``flash_fill_at_exit`` does the same, holds the file 2.5 s, and removes it before it exits cleanly;
- ``hog_at_exit`` answers ok, then holds 400 MiB for 1.5 s after its input ends and exits cleanly;
- ``inspect`` does nothing and answers ok."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent_fakes import DECISION_PATH, decision_bytes, write_decision  # noqa: E402
from benchhand_core.project.decisions import Current, reply_of  # noqa: E402
from benchhand_core.project.load import parse_decision  # noqa: E402

PROJECT = Path(sys.argv[sys.argv.index("--project") + 1])
SCHEMA = json.loads(
    files("benchhand_contracts").joinpath("tools/version.parts.output.schema.json").read_text()
)
PAYLOAD = SCHEMA["$defs"]["version.parts.VersionPartsPayload"]["examples"][0]
RECORDED = json.loads((Path(__file__).parent / "v8-envelopes.json").read_text(encoding="utf-8"))["cases"]
SAVES = Path("saves.json")
"""The replies this server gave to ``version.save``, by ``op_id``, in its working directory."""


def _toml_problem(path: Path) -> str | None:
    try:
        tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return f"{path.relative_to(PROJECT)} isn't valid TOML"
    return None


def _project_problem(held: dict[str, Any]) -> str | None:
    """Why the project doesn't hold what the case's project held, or None."""
    missing = [name for name in held.get("holds", []) if not (PROJECT / name).exists()]
    extra = [name for name in held.get("lacks", []) if (PROJECT / name).exists()]
    if missing or extra:
        return f"the project {'lacks ' + missing[0] if missing else 'holds ' + extra[0]}"
    if "invalid_toml" in held and _toml_problem(PROJECT / held["invalid_toml"]) is None:
        return f"{held['invalid_toml']} is valid TOML"
    if held.get("valid_toml"):
        sources = [path for path in PROJECT.rglob("*.toml") if not {".benchhand", ".git"} & set(path.parts)]
        return next((problem for path in sources if (problem := _toml_problem(path)) is not None), None)
    return None


def _recorded(tool: str, arguments: dict[str, Any]) -> dict[str, Any] | str:
    """The envelope of the recorded case the request matches, or why it matches none."""
    schema = json.loads(files("benchhand_contracts").joinpath(f"tools/{tool}.input.schema.json").read_text())
    errors = sorted(Draft202012Validator(schema).iter_errors(arguments), key=str)
    if errors:
        return f"the {tool} arguments break its input schema: {errors[0].message}"
    misses = []
    for case in (case for case in RECORDED if case["tool"] == tool):
        problem = "other arguments" if case.get("arguments", arguments) != arguments else None
        problem = problem or _project_problem(case["project"])
        if problem is None:
            return _saved(arguments, case["envelope"]) if tool == "version.save" else case["envelope"]
        misses.append(f"{case['name']}: {problem}")
    return "the request matches no recorded case: " + "; ".join(misses)


def _saved(arguments: dict[str, Any], envelope: dict[str, Any]) -> dict[str, Any]:
    """A save's reply: the first reply again, ``retried``, for an ``op_id`` answered before; else the recorded one,
    with a version commit of its own after an earlier save."""
    saves = json.loads(SAVES.read_text(encoding="utf-8")) if SAVES.exists() else {}
    op_id = arguments["op_id"]
    if op_id in saves:
        first = saves[op_id]
        return {**first, "payload": {**first["payload"], "retried": True}}
    if saves:
        commit = hashlib.sha1(op_id.encode()).hexdigest()  # noqa: S324 - a stand-in commit id, not a digest
        envelope = {**envelope, "payload": {**envelope["payload"], "version_commit": commit}}
    SAVES.write_text(json.dumps({**saves, op_id: envelope}), encoding="utf-8")
    return envelope


def _ok(actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"status": "ok", "warm": True, "findings": [], "next_actions": actions or [], "payload": PAYLOAD}


def _wait(gate: str) -> dict[str, Any]:
    return {
        "tool": "flow.transition",
        "reason": "waits on you",
        "needs_user": True,
        "arguments": {"gate": gate},
    }


def _decision(tool: str, data: bytes) -> dict[str, Any]:
    """The project's decision written as ``data``: for a decision tool, answered with the reply the v8 writer
    gives (``reply_of``), else as ``version.parts``."""
    write_decision(PROJECT, data)
    if tool not in ("record.write_decision", "record.approve_decision"):
        return _ok()
    loaded = parse_decision(DECISION_PATH, data.decode())
    assert loaded.document is not None
    current = Current(DECISION_PATH, "variant", data, loaded.document, loaded.body or "")
    reply = reply_of(current, created=tool == "record.write_decision")
    return {**_ok(), "payload": reply.model_dump(mode="json", exclude_none=True)}


def _call(tool: str, arguments: dict[str, Any]) -> dict[str, Any] | str:
    if any(case["tool"] == tool for case in RECORDED):
        return _recorded(tool, arguments)
    act = arguments.get("act")
    if act == "wait":
        return _ok([_wait("variant")])
    if act == "ask":
        return _ok([_wait("clarify")])
    if act == "propose":
        return _decision(tool, decision_bytes(None, status="proposed"))
    if act == "approve":
        return _decision(tool, decision_bytes(arguments["quote"]))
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
            answer = _call(message["params"].get("name", ""), message["params"].get("arguments") or {})
            if isinstance(answer, str):
                reply["error"] = {"code": -32602, "message": answer}
            else:
                reply["result"] = {"structuredContent": answer}
        print(json.dumps(reply), flush=True)
    if "crash_at_exit" in acts:
        time.sleep(0.5)
        print(
            'Traceback (most recent call last):\n  File "x.py", line 1\nRuntimeError: boom', file=sys.stderr
        )
    _at_exit(acts)


def _at_exit(acts: set[Any]) -> None:
    """What a server does after its input ends, while the host may already be gone."""
    if "linger_at_exit" in acts:
        time.sleep(3)
    if acts & {"fill_at_exit", "flash_fill_at_exit"}:
        time.sleep(0.2)
        Path("fill.bin").write_bytes(b"z" * (3 << 20))
    if "flash_fill_at_exit" in acts:
        time.sleep(2.5)
        Path("fill.bin").unlink()
    if "hog_at_exit" in acts:
        held = []
        for _ in range(40):
            held.append(b"x" * (10 << 20))
            time.sleep(0.02)
        time.sleep(1.5)


if __name__ == "__main__":
    main()

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project-file load worker of F2 and F3 (spec 017 FR-028, FR-034, research R2): a long-lived child that runs
one loader per stdin line, so a cell judges each load from outside its process, under the runner's bounds, and a
load that hangs is killed at its deadline instead of stalling the cell or the cells after it.

The harness runs this file by its path with ``PYTHONPATH`` cleared, so it imports benchhand, the standard library
and the modules beside it: ``project_fuzz_support``'s loaders, and the misbehaving ones of the cells' own tests.

Each request is one JSON line, ``{"loader": "<module>:<function>", "root": <project folder>}``, and each reply one
JSON line, ``{"load": ...}``:

- ``{"raised": {"type": <name>, "message": <text>, "traceback": <text>}}`` when the loader raised;
- else ``{"loaded": <a Loaded>, "model": <it holds a model>, "result": <text>, "o3": [...], "o4": [...]}``: the whole
  result as canonical JSON text, so a cell compares two loads and finds the bytes of a sentinel in it, and what is
  wrong with its findings (O3) and with how it fails closed (O4). A result that isn't a ``Loaded`` breaks both.

What a loader prints goes to stderr, so each reply line is the worker's alone. An uncaught exception ends the worker
with its traceback on stderr, and the harness starts a fresh one."""

from __future__ import annotations

import dataclasses
import importlib
import json
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from benchhand_core.project.load import Loaded
from project_fuzz_support import closure_problems, finding_problems
from pydantic import BaseModel

RESULT_FIELDS = tuple(field.name for field in dataclasses.fields(Loaded))


def _loader(reference: str) -> Callable[[Path], Any]:
    module, _, name = reference.partition(":")
    return getattr(importlib.import_module(module), name)


def _plain(value: Any) -> Any:
    """``value`` as JSON can hold it: a model as its type and its JSON dump, so a ``Finding`` never reads as the
    plain dict of its fields, and anything else, such as a TOML date, as its type and representation."""
    if isinstance(value, BaseModel):
        kind = type(value)
        return {"<model>": f"{kind.__module__}.{kind.__qualname__}", "fields": value.model_dump(mode="json")}
    return f"<{type(value).__name__}> {value!r}"


def canonical(result: Any) -> str:
    """Every field of a ``Loaded`` that ``result`` has, as one JSON text with sorted keys."""
    fields = {name: getattr(result, name, None) for name in RESULT_FIELDS}
    try:
        return json.dumps(fields, sort_keys=True, default=_plain)
    except (TypeError, ValueError) as refusal:  # keys JSON can't sort or hold: still one stable text
        return f"<unserializable: {type(refusal).__name__}> {fields!r}"


def _problems(judge: Callable[[Any], list[str]], result: Any) -> list[str]:
    try:
        return judge(result)
    except Exception as error:  # noqa: BLE001 - a result the oracle can't read is a broken result, whatever it is
        return [f"the result can't be judged: {type(error).__name__}: {error}"]


def described(result: Any) -> dict[str, Any]:
    """What the cell judges of one result."""
    if not isinstance(result, Loaded):
        problem = [f"the loader gave a {type(result).__name__}, not a Loaded"]
        model = getattr(result, "model", None) is not None
        return {"loaded": False, "model": model, "result": canonical(result), "o3": problem, "o4": problem}
    return {
        "loaded": True,
        "model": result.model is not None,
        "result": canonical(result),
        "o3": _problems(finding_problems, result),
        "o4": _problems(closure_problems, result),
    }


def reply(request: dict[str, Any]) -> dict[str, Any]:
    load = _loader(request["loader"])
    try:
        result = load(Path(request["root"]))
    except Exception as error:  # noqa: BLE001 - a loader that raises is O1's finding, whatever it raises
        raised = {"type": type(error).__name__, "message": str(error)}
        return {"raised": {**raised, "traceback": "".join(traceback.format_exception(error))}}
    return described(result)


def serve(requests: TextIO, replies: TextIO) -> None:
    while line := requests.readline():
        replies.write(json.dumps({"load": reply(json.loads(line))}) + "\n")
        replies.flush()


def main() -> None:
    replies, sys.stdout = sys.stdout, sys.stderr
    serve(sys.stdin, replies)


if __name__ == "__main__":
    main()

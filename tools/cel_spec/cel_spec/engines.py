# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two engines of the gate. Each returns one row per test: the `file`, `section` and `name` of the test, an
`outcome` (`value`, `parse_error`, `check_error` or `eval_error`), and for a value its `cel.expr.Value` in protobuf
JSON. An engine that can't run raises `EngineMissing`, which the gate reports as a failure."""

from __future__ import annotations

import base64
import json
import math
import os
import subprocess
from pathlib import Path
from typing import Any

import benchhand_contracts

Row = dict[str, Any]

SCOPE = "flow.gate"
"""The scope whose environment both engines build. Every shipped scope enables the same extensions and options, and
the tests bind no variable."""
MANIFEST = Path(benchhand_contracts.__file__).parent / "cel" / f"{SCOPE}.profile.json"
TOOL_TIMEOUT_SECONDS = 300


class EngineMissing(Exception):
    """An engine that didn't run, so it has no results."""


def pin_zones() -> None:
    """Points cel-expr-python's zone lookups at the zone files of the `tzdata` package.

    The engine is C++ and reads zones from `$TZDIR`, else the system's `/usr/share/zoneinfo`. Systems differ there:
    a recent Debian or Ubuntu `tzdata` leaves out legacy names such as `US/Central` (they moved to
    `tzdata-legacy`), so tests that name one passed on one host and failed on another. The package's copy is
    pinned in `uv.lock`, so the same zones load everywhere. It must run before the engine's first zone lookup."""
    try:
        import tzdata
    except ImportError as failed:
        raise EngineMissing(
            f"the tzdata package is missing, so the zone files aren't pinned: {failed}"
        ) from failed
    zones = Path(tzdata.__file__).parent / "zoneinfo"
    if not (zones / "US" / "Central").is_file():
        raise EngineMissing(f"{zones} has no zone files")
    os.environ["TZDIR"] = str(zones)


def go_rows(tool: Path, suite: Path) -> list[Row]:
    """cel-go's rows: the compile tool's `spec` command over `suite`, in the environment of `MANIFEST`."""
    command = [str(tool), "spec", "--scope", str(MANIFEST), str(suite)]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, check=False, timeout=TOOL_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as failed:
        raise EngineMissing(f"{tool} didn't run: {failed}") from failed
    if done.returncode != 0:
        raise EngineMissing(f"{tool} exited {done.returncode}: {done.stderr.strip()[:300]}")
    try:
        return [json.loads(line) for line in done.stdout.splitlines()]
    except json.JSONDecodeError as failed:
        raise EngineMissing(f"{tool} wrote a line that isn't JSON: {failed}") from failed


def host_rows(suite: list[dict[str, Any]]) -> list[Row]:
    """cel-expr-python's rows: each test on the environment the host loads for `SCOPE`."""
    pin_zones()
    try:
        from benchhand_core.cel import CelHost

        env = CelHost({}).load(SCOPE).env
    except Exception as failed:
        raise EngineMissing(f"the host can't load {SCOPE}: {failed}") from failed
    return [
        {"file": file["name"], "section": section["name"], "name": test["name"]} | _run(env, test)
        for file in suite
        for section in file["sections"]
        for test in section["tests"]
    ]


def _run(env: Any, test: dict[str, Any]) -> Row:
    try:
        parsed = env.compile(test["expr"], disable_check=True)
    except Exception as failed:
        return {"outcome": "parse_error", "message": _first_line(failed)}
    expression = parsed
    if not test.get("disableCheck"):
        try:
            expression = env.compile(test["expr"])
        except Exception as failed:
            return {"outcome": "check_error", "message": _first_line(failed)}
    try:
        result = expression.eval(data={})
    except Exception as failed:
        return {"outcome": "eval_error", "message": _first_line(failed)}
    if result.type().name() == "ERROR":
        return {"outcome": "eval_error", "message": _first_line(result.value())}
    return {"outcome": "value", "value": _encode(result)}


def _first_line(text: object) -> str:
    lines = str(text).splitlines()
    return lines[0] if lines else ""


def _encode(value: Any) -> dict[str, Any]:
    """The `cel.expr.Value` protobuf JSON of an evaluation result."""
    kind = value.type().name()
    plain = value.value()
    if kind.startswith("LIST"):
        return {"listValue": {"values": [_encode(item) for item in plain]}}
    if kind.startswith("MAP"):
        # The binding hands map keys back as Python values, so a key's int or uint kind is inferred.
        return {"mapValue": {"entries": [{"key": _key(k), "value": _encode(v)} for k, v in plain.items()]}}
    return _scalar(kind, plain)


def _key(key: object) -> dict[str, Any]:
    if isinstance(key, bool):
        return {"boolValue": key}
    if isinstance(key, int):
        return {"int64Value": str(key)}
    return {"stringValue": key}


def _scalar(kind: str, plain: Any) -> dict[str, Any]:
    if kind == "INT":
        return {"int64Value": str(plain)}
    if kind == "UINT":
        return {"uint64Value": str(plain)}
    if kind == "DOUBLE":
        return {"doubleValue": _double(plain)}
    if kind == "BYTES":
        return {"bytesValue": base64.b64encode(plain).decode()}
    if kind == "NULL":
        return {"nullValue": None}
    named = {"STRING": "stringValue", "BOOL": "boolValue"}
    if kind in named:
        return {named[kind]: plain}
    return {"unsupported": f"{kind}: {plain!r}"}


def _double(number: float) -> float | str:
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "Infinity" if number > 0 else "-Infinity"
    return number

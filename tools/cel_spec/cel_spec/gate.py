# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gate: each engine's rows against the suite's expected values and the engine's committed baseline.

Matching follows cel-spec's simple.proto: a value must equal the expected value (maps ignore order, any NaN
matches NaN), an `evalError` expectation matches any evaluation error, and an unset result means `true`. A
test that fails and isn't in the baseline, a baseline test that passes, a baseline entry that names no test, an
engine that didn't run and an engine that returned other rows than the suite's tests all fail the run.
"""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .engines import EngineMissing, Row, go_rows, host_rows

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel" / "spec-simple"
ENGINES = ("cel-go", "cel-expr-python")
"""The engines the run needs; the baseline of each is `<engine>.json` beside the suite."""
TRUE = {"boolValue": True}


def number(x: object) -> float:
    if isinstance(x, str):
        return {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}.get(x, float(x))
    if isinstance(x, int | float):
        return float(x)
    raise TypeError(f"not a number: {x!r}")


def equal(want: dict[str, Any], got: dict[str, Any]) -> bool:
    (wkind, wval), (gkind, gval) = next(iter(want.items())), next(iter(got.items()))
    if wkind != gkind:
        return False
    if wkind == "listValue":
        ws, gs = (wval or {}).get("values", []), (gval or {}).get("values", [])
        return len(ws) == len(gs) and all(equal(w, g) for w, g in zip(ws, gs, strict=True))
    if wkind == "mapValue":
        return _maps_equal((wval or {}).get("entries", []), (gval or {}).get("entries", []))
    return _scalars_equal(wkind, wval, gval)


def _scalars_equal(kind: str, want: Any, got: Any) -> bool:
    """Whether two values of a scalar kind are equal: integers by value, doubles with NaN equal to NaN, bytes decoded."""
    if kind in ("int64Value", "uint64Value"):
        return int(want) == int(got)
    if kind == "doubleValue":
        w, g = number(want), number(got)
        return (math.isnan(w) and math.isnan(g)) or w == g
    if kind == "bytesValue":
        return base64.b64decode(want or "") == base64.b64decode(got or "")
    return want == got


def _maps_equal(want: list[dict[str, Any]], got: list[dict[str, Any]]) -> bool:
    if len(want) != len(got):
        return False
    for w in want:
        match = [g for g in got if equal(w["key"], g["key"])]
        if len(match) != 1 or not equal(w["value"], match[0]["value"]):
            return False
    return True


def passes(test: dict[str, Any], row: Row) -> bool:
    outcome = row.get("outcome")
    if "evalError" in test:
        return outcome == "eval_error"
    return outcome == "value" and equal(test.get("value", TRUE), row["value"])


def keyed_tests(suite: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every test of the suite, by `file/section/name`."""
    return {
        f"{file['name']}/{section['name']}/{test['name']}": test
        for file in suite
        for section in file["sections"]
        for test in section["tests"]
    }


def failing(tests: dict[str, dict[str, Any]], rows: list[Row]) -> list[str]:
    """The keys of the tests `rows` fail, or raise `EngineMissing` when the rows aren't one per test, in order."""
    keys = [f"{row.get('file')}/{row.get('section')}/{row.get('name')}" for row in rows]
    if keys != list(tests):
        raise EngineMissing(
            f"it returned {len(rows)} rows that aren't the suite's {len(tests)} tests, in order"
        )
    return [key for key, row in zip(keys, rows, strict=True) if not passes(tests[key], row)]


def baseline_problems(
    engine: str, tests: dict[str, Any], failed: list[str], baseline: list[str]
) -> list[str]:
    known, now = set(baseline), set(failed)
    problems = [f"{engine}: {key}: fails and isn't in the baseline" for key in sorted(now - known)]
    problems += [
        f"{engine}: {key}: passes but is in the baseline" for key in sorted(known - now) if key in tests
    ]
    problems += [
        f"{engine}: {key}: the baseline names no test of the suite" for key in sorted(known - set(tests))
    ]
    return problems


def read_baseline(folder: Path, engine: str) -> list[str]:
    data = json.loads((folder / f"{engine}.json").read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(key, str) for key in data):
        raise ValueError(f"{engine}.json isn't a list of test keys")
    return data


def run(tool: Path, folder: Path = FIXTURES) -> tuple[list[str], list[str]]:
    """Run both engines over the suite in `folder`. Returns a summary line per engine that ran and the problems."""
    suite = json.loads((folder / "suite.json").read_text(encoding="utf-8"))
    tests = keyed_tests(suite)
    runners: dict[str, Callable[[], list[Row]]] = {
        "cel-go": lambda: go_rows(tool, folder / "suite.json"),
        "cel-expr-python": lambda: host_rows(suite),
    }
    summary: list[str] = []
    problems: list[str] = []
    for engine in ENGINES:
        try:
            failed = failing(tests, runners[engine]())
        except EngineMissing as missing:
            problems.append(f"{engine}: no results: {missing}")
            continue
        found = baseline_problems(engine, tests, failed, read_baseline(folder, engine))
        problems += found
        summary.append(f"{engine}: {len(tests) - len(failed)} of {len(tests)} tests pass, {len(failed)} fail")
    return summary, problems

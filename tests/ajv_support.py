# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one way a test runs a generated Ajv validator in node.

The cases go to node on stdin as JSON. In argv, one string over 128 KiB (Linux's MAX_ARG_STRLEN) fails with
E2BIG, and a test's cases grow with its contract. The script is a fixed text and holds no case.

JSON has no NaN or Infinity, so the helper writes each as `{"$nonfinite": "NaN"}` and node reads it back as the
number: a case may still hold one, as it could when the cases were a JavaScript literal.

The validators aren't committed. Before node runs, the helper generates them into `VALIDATORS` unless they are
current (`contracts_gen.validators`): one generation per pytest session, none on a rerun with the same inputs.
`needs_ajv` skips a test locally when node or the ui/ packages are missing; in CI the test runs, and fails.
"""

from __future__ import annotations

import functools
import json
import math
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from contracts_gen.sources import REPO_ROOT, VALIDATORS_OUT
from contracts_gen.validators import ensure_validators

VALIDATORS = REPO_ROOT / VALIDATORS_OUT
"""The generated validators: `VALIDATORS / "record/part.validate.js"` for contracts/record/part.tsp."""
IN_CI = os.environ.get("CI") == "true"
AJV_READY = shutil.which("node") is not None and (REPO_ROOT / "ui/shared/node_modules/ajv").is_dir()
needs_ajv = pytest.mark.skipif(
    not AJV_READY and not IN_CI,
    reason="needs node and `pnpm install` in ui/ to generate and run the validators",
)
"""Skip a test locally when node or Ajv is missing; in CI it runs, and fails without them."""

PRELUDE = """\
import { readFileSync } from "node:fs";
const cases = JSON.parse(readFileSync(0, "utf8"), (_key, value) =>
  value !== null && typeof value === "object" && "$nonfinite" in value ? Number(value["$nonfinite"]) : value,
);
"""
"""The script's start: it binds `cases` to what the test passed."""

VERDICTS = """\
const [module, name] = [cases.module, cases.export];
const check = (await import(module))[name];
console.log(JSON.stringify(cases.instances.map((instance) => check(instance))));
"""

CALLS = """\
const results = [];
for (const [module, name, instance] of cases) {
  results.push((await import(module))[name](instance));
}
console.log(JSON.stringify(results));
"""


def _uri(module: Path | str) -> str:
    return module.as_uri() if isinstance(module, Path) else module


def _encoded(value: Any) -> Any:
    """`value` with each NaN and infinity swapped for the object node turns back into the number."""
    if isinstance(value, float) and not math.isfinite(value):
        return {"$nonfinite": json.dumps(value)}
    if isinstance(value, list | tuple):
        return [_encoded(item) for item in value]
    if isinstance(value, dict):
        return {key: _encoded(item) for key, item in value.items()}
    return value


@functools.cache
def _validators() -> Path:
    """The validators, generated once per process (each pytest-xdist worker checks the stamp once)."""
    return ensure_validators()


def run_ajv(body: str, cases: Any) -> Any:
    """Run `body` in node as an ES module with `cases` bound, and return the JSON its one `console.log` wrote.

    `body` may `await import(...)` a generated validator by an absolute file URI below `VALIDATORS`, which holds
    the current validators before node starts. A failed generation raises `TypeScriptGenerationError`, and a
    node failure `CalledProcessError`.
    """
    _validators()
    # json.dumps writes ASCII, a lone surrogate as an escape, so the text encodes under any locale.
    run = subprocess.run(
        ["node", "--input-type=module", "-e", PRELUDE + body],
        input=json.dumps(_encoded(cases)),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(run.stdout)


def ajv_verdicts(module: Path | str, instances: Sequence[Any], export: str = "validate") -> list[Any]:
    """What the validator `export` of `module` returns for each instance, in order."""
    cases = {"module": _uri(module), "export": export, "instances": list(instances)}
    return run_ajv(VERDICTS, cases)


def ajv_calls(calls: Sequence[tuple[Path | str, str, Any]]) -> list[Any]:
    """What each `(module, export, instance)` call returns, in order."""
    return run_ajv(CALLS, [[_uri(module), export, instance] for module, export, instance in calls])

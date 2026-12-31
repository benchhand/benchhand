# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shared Ajv helper passes its cases on stdin (bhn-lxec), and runs validators generated where the tests run
(bhn-g6jkg)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ajv_support import needs_ajv, run_ajv
from contracts_gen.typescript import TypeScriptGenerationError
from contracts_gen.validators import STAMP, ensure_validators, inputs_digest, validators_are_current

# Linux fails an exec with E2BIG when one argv string is over 128 KiB (MAX_ARG_STRLEN).
MAX_ARG_STRLEN = 128 * 1024
WIDGET_ID = "https://benchhand.dev/contracts/demo/widget.schema.json"


@needs_ajv
def test_the_cases_reach_node_on_stdin_past_the_argv_string_limit() -> None:
    cases = ["x" * 1000] * 300
    assert len(json.dumps(cases)) > 2 * MAX_ARG_STRLEN
    assert run_ajv("console.log(JSON.stringify(cases.map((text) => text.length)));", cases) == [1000] * 300


@needs_ajv
def test_a_case_with_nan_infinity_or_a_lone_surrogate_reaches_node_as_it_is() -> None:
    cases = [{"n": float("nan"), "up": float("inf"), "down": float("-inf")}, "\ud800", [1.5, -0.0]]
    body = (
        "console.log(JSON.stringify([Number.isNaN(cases[0].n), String(cases[0].up), String(cases[0].down),"
        " cases[1].charCodeAt(0), cases[2][0], Object.is(cases[2][1], -0)]));"
    )
    assert run_ajv(body, cases) == [True, "Infinity", "-Infinity", 0xD800, 1.5, True]


def _schemas(tmp_path: Path, schema: dict[str, object]) -> Path:
    schemas = tmp_path / "schemas"
    (schemas / "demo").mkdir(parents=True)
    (schemas / "demo/widget.schema.json").write_text(json.dumps({"$id": WIDGET_ID, **schema}))
    return schemas


def test_validators_whose_stamp_matches_their_inputs_are_not_generated_again(tmp_path: Path) -> None:
    schemas = _schemas(tmp_path, {"type": "object"})
    out = tmp_path / "validators"
    out.mkdir()
    (out / STAMP).write_text(inputs_digest(schemas) + "\n")
    (out / "kept.validate.js").write_text("// the set the stamp describes\n")
    assert ensure_validators(out, schemas) == out
    assert sorted(path.name for path in out.iterdir()) == [STAMP, "kept.validate.js"]


def test_validators_are_current_only_when_their_stamp_matches_and_the_check_writes_nothing(
    tmp_path: Path,
) -> None:
    schemas = _schemas(tmp_path, {"type": "object"})
    out = tmp_path / "validators"
    assert not validators_are_current(out, schemas)  # no set at all
    out.mkdir()
    (out / STAMP).write_text("a digest of other inputs\n")
    assert not validators_are_current(out, schemas)
    (out / STAMP).write_text(inputs_digest(schemas) + "\n")
    assert validators_are_current(out, schemas)
    (schemas / "demo/widget.schema.json").write_text(json.dumps({"$id": WIDGET_ID, "type": "array"}))
    assert not validators_are_current(out, schemas)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["schemas", "validators"]


@needs_ajv
def test_stale_validators_are_replaced_as_a_whole_set(tmp_path: Path) -> None:
    schemas = _schemas(tmp_path, {"type": "object"})
    out = tmp_path / "validators"
    out.mkdir()
    (out / STAMP).write_text("a digest of other inputs\n")
    (out / "gone.validate.js").write_text("// a validator of a deleted schema\n")
    ensure_validators(out, schemas)
    assert sorted(path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file()) == [
        STAMP,
        "demo/widget.validate.js",
    ]
    assert (out / STAMP).read_text().strip() == inputs_digest(schemas)
    # No scratch folder is left beside the set; the lock file is all that stays.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["schemas", "validators", "validators.lock"]


@needs_ajv
def test_a_failed_generation_keeps_the_old_set_and_leaves_no_scratch_folder(tmp_path: Path) -> None:
    schemas = _schemas(tmp_path, {"type": "object", "nonsuch": 1})
    out = tmp_path / "validators"
    out.mkdir()
    (out / STAMP).write_text("a digest of other inputs\n")
    with pytest.raises(TypeScriptGenerationError, match="nonsuch"):
        ensure_validators(out, schemas)
    assert (out / STAMP).read_text() == "a digest of other inputs\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["schemas", "validators", "validators.lock"]

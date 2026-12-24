# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Python validator (jsonschema-rs) and the generated TypeScript validators (Ajv) give one verdict.

A pull request runs a smoke: the first valid and first invalid fixture of a few roots and ``$defs``, each with its
expected verdict. The full run (``tests/heavy-tests.txt``) takes the same first fixtures of every contract, then the
corpus of every example and invalid fixture of every contract with mutations of each (a key dropped, a value
replaced by another type, an extra key, an array emptied or doubled), judged by both. The patterns are judged
apart: jsonschema-rs reads them with Rust's regex engine and Ajv with ECMAScript's, so each pattern of every
contract meets strings that those engines read differently (a final newline, accents, other digits, astral
characters, line separators), and the verdicts are compared with node's own ``RegExp`` with the ``u`` flag.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_calls, run_ajv
from benchhand_contracts import violations
from benchhand_contracts.validation import ContractValidator
from contracts_gen.sources import EXAMPLES_OUT, REPO_ROOT, SCHEMAS_OUT, TYPESCRIPT_OUT
from referencing import Registry

needs_ajv = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "ui/shared/node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
CONTRACTS = "https://benchhand.dev/contracts/"
REPLACEMENTS: list[Any] = [None, True, 0, -1, 1.5, "", "x", "Bad Name!", "a\n", [], {}, ["x", "x"], "é"]
SMOKE_CONTRACTS = ["common/check", "common/url", "jobs/tools"]
MUTANTS_PER_EXAMPLE = 60
CALLS_PER_NODE_RUN = 20_000


def _replaced(root: Any, path: tuple[str | int, ...], value: Any) -> Any:
    if not path:
        return value
    step = path[0]
    inner = _replaced(root[step], path[1:], value)
    if isinstance(root, dict):
        return {**root, step: inner}
    assert isinstance(step, int)
    return [*root[:step], inner, *root[step + 1 :]]


def _places(node: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[tuple[str | int, ...], Any]]:
    yield path, node
    if isinstance(node, dict):
        for key, child in node.items():
            yield from _places(child, (*path, key))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from _places(child, (*path, index))


def _mutants(example: Any) -> list[Any]:
    """Mutations of ``example``, up to ``MUTANTS_PER_EXAMPLE`` of them spread over all its places."""
    found: list[Any] = []
    for path, node in _places(example):
        if path:
            found.extend(_replaced(example, path, value) for value in REPLACEMENTS)
        if isinstance(node, dict):
            found.append(_replaced(example, path, {**node, "extra_key": 1}))
            found.extend(
                _replaced(example, path, {k: v for k, v in node.items() if k != key}) for key in node
            )
        if isinstance(node, list) and node:
            found.append(_replaced(example, path, [*node, node[0]]))
            found.append(_replaced(example, path, []))
    stride = max(1, len(found) // MUTANTS_PER_EXAMPLE)
    return found[::stride]


def _fixture_stems() -> list[str]:
    """The stem of every contract that has an examples fixture, such as ``jobs/job``."""
    root = REPO_ROOT / EXAMPLES_OUT
    return [
        fixture.relative_to(root).as_posix().removesuffix(".examples.json")
        for fixture in sorted(root.rglob("*.examples.json"))
    ]


def _corpus(stem: str) -> list[tuple[Path, str, str, Any]]:
    """``(validator module, schema id, export name, instance)`` for each fixture and mutation of one contract."""
    corpus = []
    fixture = REPO_ROOT / EXAMPLES_OUT / f"{stem}.examples.json"
    module = REPO_ROOT / TYPESCRIPT_OUT / f"{stem}.validate.js"
    for case in json.loads(fixture.read_text())["cases"]:
        schema_id = case["schema_id"]
        export = "validate" + schema_id.partition("#/$defs/")[2]
        instances = [*case["valid"], *(entry["instance"] for entry in case["invalid"])]
        corpus.extend((module, schema_id, export, mutant) for each in instances for mutant in _mutants(each))
        corpus.extend((module, schema_id, export, each) for each in instances)
    return corpus


def _first_fixtures(stems: list[str] | None = None) -> list[tuple[Path, str, str, Any, bool]]:
    """``(validator module, schema id, export name, instance, expected verdict)``: a case's first valid and first
    invalid fixture, for the contracts named by ``stems`` or for every contract."""
    corpus = []
    root = REPO_ROOT / EXAMPLES_OUT
    fixtures = (
        sorted(root.rglob("*.examples.json"))
        if stems is None
        else [root / f"{s}.examples.json" for s in stems]
    )
    for fixture in fixtures:
        stem = fixture.relative_to(root).as_posix().removesuffix(".examples.json")
        module = REPO_ROOT / TYPESCRIPT_OUT / f"{stem}.validate.js"
        for case in json.loads(fixture.read_text())["cases"]:
            schema_id = case["schema_id"]
            export = "validate" + schema_id.partition("#/$defs/")[2]
            corpus.extend((module, schema_id, export, valid, True) for valid in case["valid"][:1])
            corpus.extend(
                (module, schema_id, export, entry["instance"], False) for entry in case["invalid"][:1]
            )
    return corpus


def _expected_verdict_misses(corpus: list[tuple[Path, str, str, Any, bool]]) -> list[tuple[Any, ...]]:
    ajv_says = ajv_calls([(module, export, instance) for module, _, export, instance, _ in corpus])
    wrong = []
    for (_, schema_id, _, instance, expected), ajv in zip(corpus, ajv_says, strict=True):
        python = violations(schema_id, instance) == []
        if not python == ajv == expected:
            wrong.append((schema_id, instance, expected, python, ajv))
    return wrong


@needs_ajv
def test_python_and_ajv_give_the_expected_verdict_to_a_few_root_and_defs_fixtures() -> None:
    corpus = _first_fixtures(SMOKE_CONTRACTS)
    assert {schema_id.partition("#")[2] == "" for _, schema_id, *_ in corpus} == {
        True,
        False,
    }  # roots and $defs
    assert {expected for *_, expected in corpus} == {True, False}
    assert _expected_verdict_misses(corpus)[:3] == []


@needs_ajv
def test_python_and_ajv_give_the_expected_verdict_to_the_first_fixtures_of_every_contract() -> None:
    corpus = _first_fixtures()
    assert len(corpus) > 100
    assert _expected_verdict_misses(corpus)[:3] == []


def test_every_contract_has_a_fixture_for_the_engine_agreement_sweep() -> None:
    """The sweep below runs once per fixture; an empty or short list would run it for none of the contracts."""
    assert len(_fixture_stems()) > 100


@needs_ajv
@pytest.mark.parametrize("stem", _fixture_stems())
def test_python_and_ajv_agree_on_every_fixture_and_mutation_of_every_contract(stem: str) -> None:
    """One case per contract, so each has its own time budget and a failure names the contract."""
    corpus = _corpus(stem)
    assert corpus
    disagreements = []
    accepted = 0
    for start in range(0, len(corpus), CALLS_PER_NODE_RUN):
        chunk = corpus[start : start + CALLS_PER_NODE_RUN]
        verdicts = ajv_calls([(module, export, instance) for module, _, export, instance in chunk])
        for (_, schema_id, _, instance), ajv_says in zip(chunk, verdicts, strict=True):
            python_says = violations(schema_id, instance) == []
            accepted += python_says
            if python_says != ajv_says:
                disagreements.append((schema_id, instance, python_says, ajv_says))
    assert disagreements[:3] == []
    assert accepted > 0  # the fixtures themselves pass, so the agreement isn't two refusals of everything


EDGE_STRINGS = [
    "", "a", "A", "z", "0", "9", "-", "_", ".", "/", " ", "\n", "\r", "\t", "\u2028", "\u0085", "\u00a0",
    "\u200b", "\x00", "\x7f", "\x9f", "é", "ß", "İ", "ı", "٣", "字", "𝒜", "😀", "a\n", "\na", "a\r\n", "Z",
]  # fmt: skip


def _strings_in(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, child in node.items():
            if key in ("examples", "enum", "const", "default"):
                yield from _strings_in(child)
            elif key != "description":
                yield from _strings_in(child)
    elif isinstance(node, list):
        for child in node:
            yield from _strings_in(child)


def _patterns(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("pattern"), str):
            yield node["pattern"]
        yield from node.get("patternProperties", {})
        for child in node.values():
            yield from _patterns(child)
    elif isinstance(node, list):
        for child in node:
            yield from _patterns(child)


def _pattern_cases() -> tuple[list[str], list[str]]:
    patterns: set[str] = set()
    examples: set[str] = set()
    for path in (REPO_ROOT / SCHEMAS_OUT).rglob("*.schema.json"):
        schema = json.loads(path.read_text())
        patterns.update(_patterns(schema))
        examples.update(text for text in _strings_in(schema.get("examples", [])) if len(text) < 200)
    strings = {*EDGE_STRINGS, *examples}
    strings.update(text + tail for text in examples for tail in ("\n", "é", " "))
    strings.update(head + text for text in examples for head in ("\n", "é", " "))
    strings.update(f"abc{edge}" for edge in EDGE_STRINGS)
    strings.update(f"{edge}abc" for edge in EDGE_STRINGS)
    return sorted(patterns), sorted(strings)


ECMASCRIPT_VERDICTS = """\
const rows = cases.patterns.map((pattern) => {
  const regex = new RegExp(pattern, "u");
  return cases.strings.map((text) => (regex.test(text) ? "1" : "0")).join("");
});
console.log(JSON.stringify(rows));
"""


@needs_ajv
def test_every_pattern_of_every_contract_matches_as_ecmascript_does() -> None:
    patterns, strings = _pattern_cases()
    assert len(patterns) > 100
    expected = run_ajv(ECMASCRIPT_VERDICTS, {"patterns": patterns, "strings": strings})
    disagreements = []
    for pattern, ecmascript in zip(patterns, expected, strict=True):
        matching = ContractValidator({"type": "string", "pattern": pattern}, registry=Registry())
        refusing_a_key = ContractValidator({"patternProperties": {pattern: False}}, registry=Registry())
        for text, verdict in zip(strings, ecmascript, strict=True):
            matched = verdict == "1"
            if matching.is_valid(text) != matched or refusing_a_key.is_valid({text: 1}) == matched:
                disagreements.append((pattern, text))
    assert disagreements[:5] == []


def test_a_pattern_is_refused_at_a_final_newline_and_by_a_non_ascii_digit() -> None:
    """Python's own ``re`` accepts ``"abc\\n"`` for ``^[a-z]+$``; ECMAScript and Rust don't."""
    strict = ContractValidator({"type": "string", "pattern": "^[a-z]+$"}, registry=Registry())
    assert [strict.is_valid(text) for text in ("abc", "abc\n", "abc ", "ábc")] == [True, False, False, False]
    digits = ContractValidator({"type": "string", "pattern": "^[0-9]+$"}, registry=Registry())
    assert [digits.is_valid(text) for text in ("123", "١٢٣")] == [True, False]


@needs_ajv
def test_a_format_is_an_annotation_in_python_and_in_ajv() -> None:
    """The one format the contracts use is ``date-time``, on ``jobs/job``'s ``Timestamp``, which the pattern
    constrains but a calendar doesn't: February 30th passes both."""
    schema_id = f"{CONTRACTS}jobs/job.schema.json#/$defs/Timestamp"
    module = REPO_ROOT / TYPESCRIPT_OUT / "jobs/job.validate.js"
    instances = ["2026-02-30T00:00:00Z", "2026-02-28T23:59:60+01:00", "2026-02-28 00:00:00Z"]
    ajv_says = ajv_calls([(module, "validateTimestamp", instance) for instance in instances])
    python_says = [violations(schema_id, instance) == [] for instance in instances]
    assert python_says == ajv_says == [True, True, False]

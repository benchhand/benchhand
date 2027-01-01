# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F4 CEL (spec 017 FR-027, FR-029, US5 scenario 3, research R1): generated expressions for each scope profile, and
mutated rule lists and bundles.

**Expressions.** Each scope the host packages is a cell. Its variables, slot and output type come from the packaged
scope declaration (``benchhand_contracts/cel/<scope>.declaration.json``), not from a copy here. Each example is an
expression and what the harness knows of it by construction (``expect``):

- ``accept``: built of literals, operators and macros alone, typed as the slot's output, so the host must take it;
- ``refuse``: an expression of another output type, one that names a variable the scope doesn't declare, or one with
  a syntax fault added (a dangling operator, an unbalanced bracket, an unterminated string), so the host must
  refuse it;
- ``either``: a variable of the scope read in an expression, a text mutation of an accepted expression, a deep
  nesting, a long expression and odd characters, which the host takes or refuses by its own rules.

The host's reply, which the debug-entry worker gives (``CelHost.check`` on the scope's slot), is judged: it must be
one of the two (an accepted expression has the slot's output type and no issue; a refused one has issues, each a
``cel.*`` code at a line and column inside the text), never a crash, and never a wrong pass of a ``refuse``
expression or a wrong refusal of an ``accept`` one.

**Rule lists and bundles.** benchhand's shipped list, ``fidelity``, and its bundle are the base, placed as a project's own
list. An example changes one place in the bundle (``release_eval.mutate``), the list's text, both or neither, writes
both beside each other under ``rules/``, and has the host judge them with no compile to recover with.
The harness's own judgement: a list whose text changed no longer matches the source hash its bundle records, and a
bundle that its published contract refuses is no bundle, so each must be refused; the unchanged pair must be
accepted; the rest is named by the host's finding."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urldefrag, urljoin

import tomlkit
from benchhand_contracts import schema_at
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from benchhand_core.cel.host import PACKAGED_PROFILES, SLOT_OUTPUT_TYPES
from benchhand_core.cel.profile import DECLARATION_SUFFIX, read_scope_declaration
from hypothesis import strategies as st
from tomlkit.exceptions import TOMLKitError
from typing_extensions import TypeIs

from release_eval.boundary import FINDING_ID, ProjectCopies, call_bounded, record_changed, worst
from release_eval.budget import NO_TIME_LEFT, Cap, dispatch_within
from release_eval.fuzz import CaseSite, Judged, first_failure, not_dispatched
from release_eval.mutate import mutated_documents
from release_eval.oracles import (
    O6_SAMPLE_EVERY,
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    deterministic,
    no_crash,
    tree_snapshot,
)
from release_eval.runner import ContainedRun

BUNDLE_SCHEMA_ID = contract_id("cel/bundle.schema.json")
DOCUMENTED_EXIT_CODES = (0,)
CEL_CODE = re.compile(r"^cel\.[a-z_]+(?:\.[a-z_]+)*$")
EXPECTATIONS = ("accept", "refuse", "either")


# The scopes


@dataclass(frozen=True)
class Scope:
    """One packaged scope: its name, the output type of its slot and the names of its variables, with the schema
    node that types each variable and the published contract's example activations of the scope, none when its
    contract gives none."""

    name: str
    output_type: str
    variables: tuple[str, ...]
    nodes: tuple[tuple[str, str], ...] = ()
    """Each variable's name and the ``$id#pointer`` of the schema node that types it, from the declaration."""
    activations: tuple[dict[str, Any], ...] = ()

    @property
    def cell(self) -> str:
        return f"F4/expression/{self.name}"


def contract_activations(nodes: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], ...]:
    """The examples the published contract gives of the activation whose properties type ``nodes``: the schema
    object each variable's pointer names a property of. None when the variables aren't the properties of one
    object, or it has no examples."""
    parents = {node.rsplit("/properties/", 1)[0] for _, node in nodes}
    if len(parents) != 1:
        return ()
    examples = schema_at(parents.pop()).get("examples", [])
    return tuple(example for example in examples if isinstance(example, dict))


def scopes() -> list[Scope]:
    """Every scope the host packages, from the declarations that ship, in name order."""
    names = sorted(
        entry.name.removesuffix(DECLARATION_SUFFIX)
        for entry in PACKAGED_PROFILES.iterdir()
        if entry.name.endswith(DECLARATION_SUFFIX)
    )
    found = []
    for name in names:
        declaration = read_scope_declaration(PACKAGED_PROFILES, name)
        output_type = SLOT_OUTPUT_TYPES[declaration.slot]
        nodes = tuple(
            (variable.name, f"{variable.schema_}#{variable.pointer}") for variable in declaration.variables
        )
        variables = tuple(variable.name for variable in declaration.variables)
        found.append(Scope(name, output_type, variables, nodes, contract_activations(nodes)))
    return found


# Evaluations with a known result


_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")
_PLAIN_TEXT = re.compile(r"^[ -!#-\[\]-~]*$")
"""Printable ASCII without a quote or a backslash, which a CEL string literal holds as it is."""
MAX_READ_DEPTH = 8


def _node(reference: str, base: str) -> tuple[Any, str]:
    """The schema node ``reference`` names, relative to the document ``base``, and that node's document."""
    target = urljoin(base, reference)
    return schema_at(target), urldefrag(target).url


def _resolved(node: Any, base: str, depth: int) -> tuple[Any, str, int]:
    """`node` with each `$ref` at its head followed, up to `MAX_READ_DEPTH`, and the base and depth that reaches."""
    while isinstance(node, Mapping) and "$ref" in node and depth <= MAX_READ_DEPTH:
        node, base = _node(node["$ref"], base)
        depth += 1
    return node, base, depth


def _string_reads(node: Any, base: str, value: Any, path: str, depth: int = 0) -> Iterator[tuple[str, str]]:
    node, base, depth = _resolved(node, base, depth)
    if not isinstance(node, Mapping) or depth > MAX_READ_DEPTH:
        return
    if node.get("type") == "string" and isinstance(value, str) and _PLAIN_TEXT.fullmatch(value):
        yield path, value
        return
    if not isinstance(value, Mapping):
        return
    entries = node.get("additionalProperties")
    if isinstance(entries, Mapping) and "properties" not in node:
        yield from _entry_reads(entries, base, value, path, depth)
        return
    yield from _required_reads(node, base, value, path, depth)


def _required_reads(
    node: Mapping[str, Any], base: str, value: Mapping[str, Any], path: str, depth: int
) -> Iterator[tuple[str, str]]:
    """The reads of each required property of `node` that `value` holds, under a plain identifier."""
    properties = node.get("properties")
    if not isinstance(properties, Mapping):
        return
    for name in node.get("required", []):
        if name in properties and name in value and _IDENTIFIER.fullmatch(name):
            yield from _string_reads(properties[name], base, value[name], f"{path}.{name}", depth + 1)


def _entry_reads(
    entries: Mapping[str, Any], base: str, value: Mapping[str, Any], path: str, depth: int
) -> Iterator[tuple[str, str]]:
    """The reads of a map (a TypeSpec Record): each entry the example holds, by its key, as CEL selects a map's
    string key with the field syntax; only keys that are identifiers can be written that way."""
    for name in sorted(value):
        if _IDENTIFIER.fullmatch(name):
            yield from _string_reads(entries, base, value[name], f"{path}.{name}", depth + 1)


def known_reads(scope: Scope, activation: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Each string field of ``activation`` that an expression of ``scope`` reads with no presence guard, by its
    CEL path, and its value: a field the published schema requires, reached through required fields alone."""
    reads = []
    for name, node in scope.nodes:
        if name in activation:
            reads.extend(_string_reads({"$ref": node}, node, activation[name], name))
    return reads


def _known_result(output_type: str, path: str, value: str, draw: st.DrawFn) -> tuple[str, Any]:
    """An expression of ``output_type`` over the read ``path``, whose value is ``value``, and its known result."""
    other = draw(st.text(alphabet="abcxyz", min_size=1, max_size=4))
    if output_type == "bool":
        equal = draw(st.booleans())
        literal = json.dumps(value if equal else value + other)
        return f"{path} == {literal}", equal
    if output_type == "string":
        return f"{path} + {json.dumps(other)}", value + other
    return f"[{path}, {json.dumps(other)}]", [value, other]


def evaluations(scope: Scope) -> st.SearchStrategy[dict[str, Any]] | None:
    """Expressions that read the scope's variables on one of its contract's example activations, each with the
    result it must give there: ``{"expression", "expect": "accept", "activation", "value"}``. None when the
    contract gives the scope no example activation with a field such an expression reads."""
    reads = [
        (activation, path, value)
        for activation in scope.activations
        for path, value in known_reads(scope, activation)
    ]
    if not reads:
        return None

    @st.composite
    def drawn(draw: st.DrawFn) -> dict[str, Any]:
        activation, path, value = draw(st.sampled_from(reads))
        expression, result = _known_result(scope.output_type, path, value, draw)
        return {"expression": expression, "expect": "accept", "activation": activation, "value": result}

    return drawn()


# Expressions


_ALPHABET = "abcxyz .-_é"
_STRING = st.text(alphabet=_ALPHABET, max_size=6).map(json.dumps)
_INT = st.integers(-5, 50).map(str)
_COMPARE = st.sampled_from(("==", "!=", "<", "<=", ">", ">="))
_FIELDS = st.sampled_from(("name", "id", "status", "version", "items", "kind", "gate", "value"))
_STRING_TESTS = st.sampled_from(("startsWith", "endsWith", "contains"))
_INT_LIST = st.lists(_INT, min_size=1, max_size=3).map(lambda items: f"[{', '.join(items)}]")
_STRING_LIST = st.lists(_STRING, min_size=1, max_size=3).map(lambda items: f"[{', '.join(items)}]")
_UNDECLARED = st.from_regex(r"zz_[a-z]{1,8}", fullmatch=True)
MAX_NESTING = 96
LONG_TERMS = 400


def _bool_leaf() -> st.SearchStrategy[str]:
    return st.one_of(
        st.sampled_from(("true", "false")),
        st.tuples(_INT, _COMPARE, _INT).map(" ".join),
        st.tuples(_STRING, _COMPARE, _STRING).map(" ".join),
        st.tuples(_STRING, _STRING_LIST).map(lambda parts: f"{parts[0]} in {parts[1]}"),
        st.tuples(_STRING, _STRING_TESTS, _STRING).map(lambda p: f"{p[0]}.{p[1]}({p[2]})"),
        st.tuples(_INT_LIST, _INT).map(lambda p: f"{p[0]}.exists(i, i > {p[1]})"),
        st.tuples(_INT_LIST, _INT).map(lambda p: f"{p[0]}.all(i, i != {p[1]})"),
        _STRING.map(lambda text: f"size({text}) > 1"),
    )


def _bool_step(inner: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.one_of(
        inner.map(lambda text: f"!({text})"),
        st.tuples(inner, inner).map(lambda p: f"({p[0]}) && ({p[1]})"),
        st.tuples(inner, inner).map(lambda p: f"({p[0]}) || ({p[1]})"),
        st.tuples(inner, inner, inner).map(lambda p: f"({p[0]}) ? ({p[1]}) : ({p[2]})"),
    )


def bool_expressions() -> st.SearchStrategy[str]:
    return st.recursive(_bool_leaf(), _bool_step, max_leaves=6)


def string_expressions() -> st.SearchStrategy[str]:
    leaf = st.one_of(_STRING, _INT.map(lambda number: f"string({number})"))
    return st.recursive(
        leaf,
        lambda inner: st.one_of(
            st.tuples(inner, inner).map(lambda p: f"({p[0]}) + ({p[1]})"),
            st.tuples(bool_expressions(), inner, inner).map(lambda p: f"({p[0]}) ? ({p[1]}) : ({p[2]})"),
        ),
        max_leaves=5,
    )


def list_expressions() -> st.SearchStrategy[str]:
    leaf = _STRING_LIST
    return st.recursive(
        leaf,
        lambda inner: st.one_of(
            st.tuples(inner, inner).map(lambda p: f"({p[0]}) + ({p[1]})"),
            st.tuples(bool_expressions(), inner, inner).map(lambda p: f"({p[0]}) ? ({p[1]}) : ({p[2]})"),
            st.tuples(inner, _STRING).map(lambda p: f"({p[0]}).map(s, s + {p[1]})"),
            st.tuples(inner, _STRING).map(lambda p: f"({p[0]}).filter(s, s != {p[1]})"),
        ),
        max_leaves=4,
    )


_BY_TYPE = {"bool": bool_expressions, "string": string_expressions, "list(string)": list_expressions}


def typed_expressions(output_type: str) -> st.SearchStrategy[str]:
    """Expressions of ``output_type`` built by construction from literals, operators and macros."""
    return _BY_TYPE[output_type]()


def _other_type(output_type: str) -> st.SearchStrategy[str]:
    return st.sampled_from(sorted(set(_BY_TYPE) - {output_type})).flatmap(typed_expressions)


def _undeclared(output_type: str) -> st.SearchStrategy[str]:
    wrap = {
        "bool": "{} == 1",
        "string": "string({})",
        "list(string)": "[string({})]",
    }[output_type]
    return _UNDECLARED.map(wrap.format)


_SYNTAX_FAULTS = (
    lambda text: f"({text}",
    lambda text: f"{text} )",
    lambda text: f"{text} &&",
    lambda text: f"{text} +",
    lambda text: f'{text} + "unterminated',
    lambda text: f"[{text}",
    lambda text: f"{text} ? 1",
)
"""A fault that no CEL text survives, added to a text that parses."""


def _broken(output_type: str) -> st.SearchStrategy[str]:
    return st.tuples(typed_expressions(output_type), st.sampled_from(_SYNTAX_FAULTS)).map(
        lambda p: p[1](p[0])
    )


def _read_variable(scope: Scope) -> st.SearchStrategy[str]:
    """A bool expression that reads one of the scope's variables, which the host takes or refuses by its rules."""
    variable = st.sampled_from(scope.variables)
    return st.one_of(
        variable.map(lambda name: f"{name} == null"),
        st.tuples(variable, _FIELDS).map(lambda p: f"has({p[0]}.{p[1]})"),
        st.tuples(variable, _FIELDS, _STRING).map(lambda p: f"{p[0]}.{p[1]} == {p[2]}"),
        variable.map(lambda name: f"size({name}) > 0"),
        variable.map(lambda name: f"{name}.exists(e, e == 1)"),
    )


def _either_typed(scope: Scope) -> st.SearchStrategy[str]:
    if scope.output_type == "bool":
        return st.tuples(_read_variable(scope), bool_expressions()).map(lambda p: f"({p[0]}) && ({p[1]})")
    return st.tuples(
        _read_variable(scope), typed_expressions(scope.output_type), typed_expressions(scope.output_type)
    ).map(lambda p: f"({p[0]}) ? ({p[1]}) : ({p[2]})")


_ODD = ("", " ", "\n", "\t", "\0", "// comment", "'", '"', "\\", "🙂", "é", "\u202e", "\r\n", "1" * 40, ";")


def mutated_text(text: str, draw: st.DrawFn) -> str:
    """``text`` with one edit: a character cut, an odd one inserted, a slice doubled, or the tail cut off."""
    if not text:
        return draw(st.sampled_from(_ODD))
    at = draw(st.integers(0, len(text)))
    edit = draw(st.sampled_from(("cut", "insert", "double", "truncate")))
    if edit == "cut":
        return text[:at] + text[at + 1 :]
    if edit == "insert":
        return text[:at] + draw(st.sampled_from(_ODD)) + text[at:]
    if edit == "double":
        return text[:at] + text[at:] + text[at:]
    return text[:at]


def _shape(scope: Scope, draw: st.DrawFn) -> str:
    shape = draw(st.sampled_from(("variable", "mutated", "nested", "long", "odd")))
    if shape == "variable":
        return draw(_either_typed(scope))
    if shape == "mutated":
        return mutated_text(draw(typed_expressions(scope.output_type)), draw)
    if shape == "nested":
        depth = draw(st.integers(1, MAX_NESTING))
        return "(" * depth + draw(typed_expressions(scope.output_type)) + ")" * depth
    if shape == "long":
        joiner = {"bool": " && ", "string": " + ", "list(string)": " + "}[scope.output_type]
        term = draw(typed_expressions(scope.output_type))
        return joiner.join([term] * draw(st.integers(2, LONG_TERMS)))
    return draw(st.sampled_from(_ODD))


def expressions(scope: Scope) -> st.SearchStrategy[dict[str, Any]]:
    """The examples of one expression cell: ``{"expression": text, "expect": accept | refuse | either}``, and, for
    a scope whose contract gives example activations, expressions that read its variables there, which must be
    accepted and give their known result."""
    evaluated = evaluations(scope)
    families = (
        "accept",
        "type",
        "name",
        "syntax",
        "either",
        *(("evaluate",) if evaluated is not None else ()),
    )

    @st.composite
    def drawn(draw: st.DrawFn) -> dict[str, Any]:
        family = draw(st.sampled_from(families))
        output_type = scope.output_type
        if family == "evaluate" and evaluated is not None:
            return draw(evaluated)
        if family == "accept":
            return {"expression": draw(typed_expressions(output_type)), "expect": "accept"}
        if family == "type":
            return {"expression": draw(_other_type(output_type)), "expect": "refuse"}
        if family == "name":
            return {"expression": draw(_undeclared(output_type)), "expect": "refuse"}
        if family == "syntax":
            return {"expression": draw(_broken(output_type)), "expect": "refuse"}
        return {"expression": _shape(scope, draw), "expect": "either"}

    return drawn()


# Judging one reply


def _issue_problem(issue: Any, expression: str) -> str | None:
    if not isinstance(issue, Mapping):
        return f"issue {issue!r} isn't an object"
    code, line, column = issue.get("code"), issue.get("line"), issue.get("column")
    if not isinstance(code, str) or CEL_CODE.fullmatch(code) is None:
        return f"issue code {code!r} isn't a named cel code"
    lines = expression.split("\n")
    if not _coordinate(line) or not _coordinate(column) or line > len(lines):
        return f"issue at line {line!r}, column {column!r} lies outside the {len(lines)} line(s) of the expression"
    if column > len(lines[line - 1]) + 1:
        return f"issue at line {line}, column {column} lies past the end of that line"
    return None


def _coordinate(value: Any) -> TypeIs[int]:
    """A 1-based line or column: an integer, never a bool, of at least 1. A column may be one past its line's last
    code point, the end of the input, where the checker places a fault at the end."""
    return type(value) is int and value >= 1


def reply_contract(reply: Mapping[str, Any] | None, scope: Scope, expression: str) -> OracleResult:
    """O3 over one check: accepted, with the slot's output type and no issue, or refused with named issues at a place
    in the text."""
    if reply is None:
        return OracleResult(OracleId.O3, Outcome.incomplete, "no reply")
    issues = reply.get("issues")
    if not isinstance(reply.get("accepted"), bool) or not isinstance(issues, list):
        return OracleResult(OracleId.O3, Outcome.failed, f"a reply of the wrong shape: {sorted(reply)}")
    if reply["accepted"] and (issues or reply.get("output_type") != scope.output_type):
        return OracleResult(
            OracleId.O3, Outcome.failed, "an accepted expression with an issue or another type"
        )
    if not reply["accepted"] and not issues:
        return OracleResult(OracleId.O3, Outcome.failed, "a refused expression names no issue")
    problems = [problem for issue in issues if (problem := _issue_problem(issue, expression))]
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, problems[0])
    return OracleResult(OracleId.O3, Outcome.passed)


def fails_closed(reply: Mapping[str, Any] | None, expect: str, subject: str) -> OracleResult:
    """O4: an input the harness built to be refused that the host accepts is a wrong pass, P0; one built to be
    accepted that it refuses is a wrong refusal."""
    if reply is None or not isinstance(reply.get("accepted"), bool):
        return OracleResult(OracleId.O4, Outcome.incomplete, "no reply")
    if expect == "refuse" and reply["accepted"]:
        return OracleResult(OracleId.O4, Outcome.failed, f"the host accepted {subject}", severity="P0")
    if expect == "accept" and not reply["accepted"]:
        return OracleResult(OracleId.O4, Outcome.failed, f"the host refused {subject}")
    return OracleResult(OracleId.O4, Outcome.passed)


def _evaluation_problem(evaluation: Any, expected: Any) -> str | None:
    if not isinstance(evaluation, Mapping):
        return "the host gave no evaluation"
    if evaluation.get("refused") or evaluation.get("unknown"):
        return f"the evaluation failed: {evaluation.get('refused') or evaluation.get('unknown')}"
    if evaluation.get("value") != expected:
        return f"the evaluation gave {evaluation.get('value')!r}, not {expected!r}"
    return None


def gives_known_result(reply: Mapping[str, Any] | None, value: Mapping[str, Any]) -> OracleResult:
    """O4 over an expression the harness knows the result of on its activation: once accepted, its evaluation must
    give that result. An input with no known result, and one the host refused, which ``fails_closed`` judges,
    pass here."""
    if "value" not in value or reply is None or reply.get("accepted") is not True:
        return OracleResult(OracleId.O4, Outcome.passed)
    problem = _evaluation_problem(reply.get("evaluation"), value["value"])
    if problem is not None:
        return OracleResult(OracleId.O4, Outcome.failed, f"{problem} on the contract's example activation")
    return OracleResult(OracleId.O4, Outcome.passed)


def second_check(replies: Sequence[dict[str, Any] | None]) -> OracleResult:
    """O6 over a sampled example: the second check's reply is the first's, unobserved when it wasn't sent."""
    if len(replies) < 2:
        return OracleResult(OracleId.O6, Outcome.incomplete, NO_TIME_LEFT)
    return deterministic(replies[0], replies[1], ())


class CelWorker(Protocol):
    """The debug-entry worker's CEL operations."""

    def cel_check(
        self,
        scope: str,
        expression: str,
        deadline_seconds: float,
        activation: Mapping[str, Any] | None = None,
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...

    def rule_list(
        self,
        project: Path,
        kind: str,
        file: str,
        deadline_seconds: float,
        activations: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


def _unchanged(before: Mapping[str, str], after: Mapping[str, str]) -> OracleResult:
    """O5: a check of an expression or a list judges and writes nothing."""
    changed = record_changed(before, after)
    if changed:
        return OracleResult(OracleId.O5, Outcome.failed, f"the check changed {', '.join(changed)}")
    return OracleResult(OracleId.O5, Outcome.passed)


@dataclass(frozen=True)
class ExpressionCell:
    """One F4 expression cell: a scope, the worker that checks its expressions and the cell's copies, which the
    sentinel sits beside. Each check is bounded by its limit or by what is left of the target's cap, checked just
    before it is dispatched: a second check with no time left isn't sent, and O6 is then unobserved."""

    case_id: str
    scope: Scope
    worker: CelWorker
    copies: ProjectCopies
    limit: CallLimit
    deadline: Cap | None = None

    def _check(self, value: Mapping[str, Any]) -> tuple[ContainedRun, dict[str, Any] | None] | None:
        activation = value.get("activation")

        def send(seconds: float) -> tuple[ContainedRun, dict[str, Any] | None]:
            if isinstance(activation, Mapping):
                return self.worker.cel_check(self.scope.name, value["expression"], seconds, activation)
            return self.worker.cel_check(self.scope.name, value["expression"], seconds)

        return dispatch_within(self.limit.seconds, self.deadline, send)

    def check(self, value: Any, index: int) -> Judged:
        expression, expect = value["expression"], value["expect"]
        before = tree_snapshot(self.copies.work)
        first = self._check(value)
        if first is None:
            return not_dispatched(NO_TIME_LEFT)
        after = tree_snapshot(self.copies.work)
        run, reply = first
        runs, replies = [run], [reply]
        second = self._check(value) if index % O6_SAMPLE_EVERY == 0 else None
        if second is not None:
            runs.append(second[0])
            replies.append(second[1])
        results = {
            OracleId.O1: worst(*(no_crash(each, DOCUMENTED_EXIT_CODES) for each in runs)),
            OracleId.O2: worst(*(call_bounded(each, self.limit) for each in runs)),
            OracleId.O3: worst(*(reply_contract(each, self.scope, expression) for each in replies)),
            OracleId.O4: worst(
                fails_closed(reply, expect, f"a {expect}-by-construction expression"),
                gives_known_result(reply, value),
            ),
            OracleId.O5: _unchanged(before, after),
            OracleId.O7: self.copies.sentinel.judge(runs),
        }
        if index % O6_SAMPLE_EVERY == 0:
            results[OracleId.O6] = second_check(replies)
        return first_failure(results, CaseSite(self.case_id, "F4", "cel.check"), run)


# Rule lists and bundles


@dataclass(frozen=True)
class RuleListBase:
    """One shipped rule list and its bundle, the legal pair that an example changes."""

    kind: str
    file: str
    text: str
    bundle: dict[str, Any]
    checkers: tuple[dict[str, Any], ...] = ()
    """The checkers of record of the list's scope, as its packaged profile names them."""

    @property
    def bundle_file(self) -> str:
        return self.file.removesuffix(".cel.toml") + ".celbundle.json"


def _checkers_of_record(scope: str) -> tuple[dict[str, Any], ...]:
    profile = json.loads((PACKAGED_PROFILES / f"{scope}.profile.json").read_text("utf-8"))
    return tuple(profile["checkers_of_record"])


def shipped_rule_lists() -> list[RuleListBase]:
    """benchhand's own list, ``fidelity``, as it ships under ``benchhand_core/flow/data`` (the other three kinds'
    lists retired in M2.14)."""
    folder = files("benchhand_core.flow") / "data"
    found = []
    for kind in ("fidelity",):
        file = f"{kind.replace('_', '-')}.cel.toml"
        bundle = json.loads((folder / file.replace(".cel.toml", ".celbundle.json")).read_text("utf-8"))
        checkers = _checkers_of_record(f"rule_list.{kind}")
        found.append(RuleListBase(kind, file, (folder / file).read_text("utf-8"), bundle, checkers))
    return found


def _mutated_list_text(text: str, draw: st.DrawFn) -> str:
    """A list's text with one place changed: by its TOML structure when it reads as TOML and the changed document
    still writes as TOML, else by its characters."""
    if draw(st.booleans()):
        try:
            document = tomllib.loads(text)
        except ValueError:
            document = None
        if isinstance(document, dict):
            try:
                return tomlkit.dumps(draw(mutated_documents([document])))
            except (TypeError, ValueError, TOMLKitError):
                pass
    return mutated_text(text, draw)


def rule_lists(bases: Sequence[RuleListBase]) -> st.SearchStrategy[dict[str, str]]:
    """The examples of the rule-list cell: ``{"kind", "list", "bundle"}``, the list's text and the bundle's text,
    with one of them, both or neither changed from a shipped base."""

    @st.composite
    def drawn(draw: st.DrawFn) -> dict[str, str]:
        base = draw(st.sampled_from(bases))
        change = draw(st.sampled_from(("bundle", "list", "both", "none")))
        text = _mutated_list_text(base.text, draw) if change in ("list", "both") else base.text
        bundle: Any = base.bundle
        if change in ("bundle", "both"):
            bundle = draw(mutated_documents([base.bundle]))
        return {"kind": base.kind, "list": text, "bundle": json.dumps(bundle)}

    return drawn()


def _bundle_problems(text: str) -> list[str]:
    """What the published bundle contract says is wrong with the bundle text; text that isn't JSON is one problem."""
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return ["the bundle isn't JSON"]
    return [str(found) for found in violations(BUNDLE_SCHEMA_ID, document)]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _payload_problem(name: str, expression: Any) -> str | None:
    try:
        decoded = base64.b64decode(expression["payload"], validate=True)
    except (binascii.Error, ValueError):
        return f"the {name} payload isn't base64"
    if _sha256(decoded) != expression["sha256"]:
        return f"the {name} payload's SHA-256 isn't that of its bytes"
    return None


def _identity_problems(document: Mapping[str, Any], text: str, base: RuleListBase) -> Iterator[str]:
    """What the harness itself finds wrong with a bundle its contract takes, for the list ``text`` (spec 002
    FR-045): the list it names, the profile and checker, the source hash and each payload's hash."""
    named = document["rule_list"]
    expected = {**base.bundle["rule_list"], "source_sha256": _sha256(text.encode("utf-8"))}
    for key in ("file", "scope", "kind", "output_type", "source_sha256"):
        if named.get(key) != expected[key]:
            yield f"the bundle's rule_list.{key} isn't the list's"
    if document["profile_sha256"] != base.bundle["profile_sha256"]:
        yield "the bundle's profile digest isn't the packaged profile's"
    if document["checker"] not in base.checkers:
        yield "the bundle's checker isn't one of record"
    if ("explanation" in document) != ("explanation" in base.bundle):
        yield "the bundle's explanation doesn't match the list's choices"
    for name in ("output", "explanation"):
        problem = _payload_problem(name, document[name]) if name in document else None
        if problem is not None:
            yield problem


def expectation(value: Mapping[str, str], base: RuleListBase) -> str:
    """What the host must do with the pair, from what the harness knows: ``refuse`` when the bundle breaks its
    contract, when the list's text isn't the one the bundle's source hash names, and when the harness's own check
    of the bundle's list, profile, checker or payload hashes fails; ``accept`` when nothing changed; else
    ``either``."""
    if _bundle_problems(value["bundle"]) or value["list"] != base.text:
        return "refuse"
    document = json.loads(value["bundle"])
    if next(_identity_problems(document, value["list"], base), None) is not None:
        return "refuse"
    if document == base.bundle:
        return "accept"
    return "either"


def list_reply_contract(reply: Mapping[str, Any] | None) -> OracleResult:
    """O3 over one rule-list judgement: accepted with no finding, or refused with findings that each validate
    against the finding schema."""
    if reply is None:
        return OracleResult(OracleId.O3, Outcome.incomplete, "no reply")
    findings = reply.get("findings")
    if not isinstance(reply.get("accepted"), bool) or not isinstance(findings, list):
        return OracleResult(OracleId.O3, Outcome.failed, f"a reply of the wrong shape: {sorted(reply)}")
    if reply["accepted"] != (not findings):
        return OracleResult(OracleId.O3, Outcome.failed, "the verdict and the findings disagree")
    problems = [str(found) for finding in findings for found in violations(FINDING_ID, finding)]
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, "; ".join(problems[:5]))
    return OracleResult(OracleId.O3, Outcome.passed)


@dataclass(frozen=True)
class KnownResult:
    """An activation of a rule list's scope and the result its shipped list gives there."""

    activation: dict[str, Any]
    result: Any


def loaded_list_results(reply: Mapping[str, Any] | None, known: Sequence[KnownResult]) -> OracleResult:
    """O4 over a rule list the host accepted: evaluated on each known activation, it gives the known result."""
    if not known or reply is None or reply.get("accepted") is not True:
        return OracleResult(OracleId.O4, Outcome.passed)
    evaluations = reply.get("evaluations")
    if not isinstance(evaluations, list) or len(evaluations) != len(known):
        return OracleResult(OracleId.O4, Outcome.failed, "the host gave no evaluation of each activation")
    for evaluation, expected in zip(evaluations, known, strict=True):
        problem = _evaluation_problem(evaluation, expected.result)
        if problem is not None:
            return OracleResult(OracleId.O4, Outcome.failed, f"the loaded list: {problem}")
    return OracleResult(OracleId.O4, Outcome.passed)


@dataclass(frozen=True)
class RuleListCell:
    """The F4 rule-list cell: the worker that judges a project's list, the shipped bases and the cell's copies, in
    which each example writes its list and its bundle."""

    case_id: str
    worker: CelWorker
    bases: Mapping[str, RuleListBase]
    copies: ProjectCopies
    limit: CallLimit
    deadline: Cap | None = None
    known: Mapping[str, Sequence[KnownResult]] = field(default_factory=dict)
    """Each kind's activations with the result the shipped list gives there: a list the host accepts is evaluated
    on each, and must give it."""

    def _judge(self, project: Path, base: RuleListBase) -> tuple[ContainedRun, dict[str, Any] | None] | None:
        activations = [known.activation for known in self.known.get(base.kind, ())]
        return dispatch_within(
            self.limit.seconds,
            self.deadline,
            lambda seconds: self.worker.rule_list(project, base.kind, base.file, seconds, activations),
        )

    def _known_results(self, reply: Mapping[str, Any] | None, base: RuleListBase) -> OracleResult:
        return loaded_list_results(reply, self.known.get(base.kind, ()))

    def _place(self, value: Mapping[str, str], base: RuleListBase) -> None:
        project = self.copies.work
        for path, text in (
            (project / "rules" / base.file, value["list"]),
            (project / "rules" / base.bundle_file, value["bundle"]),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def check(self, value: Any, index: int) -> Judged:
        base = self.bases[value["kind"]]
        self._place(value, base)
        before = tree_snapshot(self.copies.work)
        first = self._judge(self.copies.work, base)
        if first is None:
            return not_dispatched(NO_TIME_LEFT)
        after = tree_snapshot(self.copies.work)
        run, reply = first
        runs, replies = [run], [reply]
        second = self._judge(self.copies.work, base) if index % O6_SAMPLE_EVERY == 0 else None
        if second is not None:
            runs.append(second[0])
            replies.append(second[1])
        results = {
            OracleId.O1: worst(*(no_crash(each, DOCUMENTED_EXIT_CODES) for each in runs)),
            OracleId.O2: worst(*(call_bounded(each, self.limit) for each in runs)),
            OracleId.O3: worst(*(list_reply_contract(each) for each in replies)),
            OracleId.O4: worst(
                fails_closed(reply, expectation(value, base), f"a {base.kind} list and bundle"),
                self._known_results(reply, base),
            ),
            OracleId.O5: _unchanged(before, after),
            OracleId.O7: self.copies.sentinel.judge(runs),
        }
        if index % O6_SAMPLE_EVERY == 0:
            results[OracleId.O6] = second_check(replies)
        code = None
        if reply and isinstance(reply.get("findings"), list) and reply["findings"]:
            code = reply["findings"][0].get("code")
        return first_failure(results, CaseSite(self.case_id, "F4", "cel.bundle"), run, code)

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

**Rule lists and bundles.** Each of benchhand's four shipped lists and its bundle is a base, placed as a project's own
list. An example changes one place in the bundle (``release_eval.mutate``), the list's text, both or neither, writes
both under ``design/rules/`` and ``.benchhand/rules/``, and has the host judge them with no compile to recover with.
The harness's own judgement: a list whose text changed no longer matches the source hash its bundle records, and a
bundle that its published contract refuses is no bundle, so each must be refused; the unchanged pair must be
accepted; the rest is named by the host's finding."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, Protocol

import yaml
from benchhand_contracts.validation import violations
from benchhand_core.cel.host import PACKAGED_PROFILES, SLOT_OUTPUT_TYPES
from benchhand_core.cel.profile import DECLARATION_SUFFIX, read_scope_declaration
from hypothesis import strategies as st

from release_eval.boundary import FINDING_ID, ProjectCopies, call_bounded, record_changed, worst
from release_eval.budget import Deadline
from release_eval.fuzz import CaseSite, Judged, first_failure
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

BUNDLE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
DOCUMENTED_EXIT_CODES = (0,)
CEL_CODE = re.compile(r"^cel\.[a-z_]+(?:\.[a-z_]+)*$")
EXPECTATIONS = ("accept", "refuse", "either")


# The scopes


@dataclass(frozen=True)
class Scope:
    """One packaged scope: its name, the output type of its slot and the names of its variables."""

    name: str
    output_type: str
    variables: tuple[str, ...]

    @property
    def cell(self) -> str:
        return f"F4/expression/{self.name}"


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
        found.append(Scope(name, output_type, tuple(variable.name for variable in declaration.variables)))
    return found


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


def expressions(scope: Scope) -> st.SearchStrategy[dict[str, str]]:
    """The examples of one expression cell: ``{"expression": text, "expect": accept | refuse | either}``."""

    @st.composite
    def drawn(draw: st.DrawFn) -> dict[str, str]:
        family = draw(st.sampled_from(("accept", "type", "name", "syntax", "either")))
        output_type = scope.output_type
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
    lines = expression.count("\n") + 1
    if not (isinstance(line, int) and isinstance(column, int) and 1 <= line <= lines and column >= 1):
        return f"issue at line {line}, column {column} lies outside the {lines} line(s) of the expression"
    return None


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


class CelWorker(Protocol):
    """The debug-entry worker's CEL operations."""

    def cel_check(
        self, scope: str, expression: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...

    def rule_list(
        self, project: Path, kind: str, file: str, deadline_seconds: float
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
    sentinel sits beside. Each check is bounded by its limit or by what is left of the target's cap."""

    case_id: str
    scope: Scope
    worker: CelWorker
    copies: ProjectCopies
    limit: CallLimit
    deadline: Deadline | None = None

    def _seconds(self) -> float:
        return self.limit.seconds if self.deadline is None else self.deadline.bound(self.limit.seconds)

    def check(self, value: Any, index: int) -> Judged:
        expression, expect = value["expression"], value["expect"]
        before = tree_snapshot(self.copies.work)
        run, reply = self.worker.cel_check(self.scope.name, expression, self._seconds())
        after = tree_snapshot(self.copies.work)
        runs, replies = [run], [reply]
        if index % O6_SAMPLE_EVERY == 0:
            second_run, second = self.worker.cel_check(self.scope.name, expression, self._seconds())
            runs.append(second_run)
            replies.append(second)
        results = {
            OracleId.O1: worst(*(no_crash(each, DOCUMENTED_EXIT_CODES) for each in runs)),
            OracleId.O2: worst(*(call_bounded(each, self.limit) for each in runs)),
            OracleId.O3: worst(*(reply_contract(each, self.scope, expression) for each in replies)),
            OracleId.O4: fails_closed(reply, expect, f"a {expect}-by-construction expression"),
            OracleId.O5: _unchanged(before, after),
            OracleId.O7: self.copies.sentinel.judge(runs),
        }
        if len(replies) == 2:
            results[OracleId.O6] = deterministic(replies[0], replies[1], ())
        return first_failure(results, CaseSite(self.case_id, "F4", "cel.check"), run)


# Rule lists and bundles


@dataclass(frozen=True)
class RuleListBase:
    """One shipped rule list and its bundle, the legal pair that an example changes."""

    kind: str
    file: str
    text: str
    bundle: dict[str, Any]

    @property
    def bundle_file(self) -> str:
        return self.file.removesuffix(".celpolicy") + ".celbundle.json"


def shipped_rule_lists() -> list[RuleListBase]:
    """benchhand's own lists, one per kind, as they ship under ``benchhand_core/flow/data``."""
    folder = files("benchhand_core.flow") / "data"
    found = []
    for kind in ("checks_by_iteration", "dispatch", "fidelity", "rigor"):
        file = f"{kind.replace('_', '-')}.celpolicy"
        bundle = json.loads((folder / file.replace(".celpolicy", ".celbundle.json")).read_text("utf-8"))
        found.append(RuleListBase(kind, file, (folder / file).read_text("utf-8"), bundle))
    return found


def _mutated_list_text(text: str, draw: st.DrawFn) -> str:
    """A list's text with one place changed: by its YAML structure when it reads as YAML, else by its characters."""
    if draw(st.booleans()):
        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError:
            document = None
        if isinstance(document, (dict, list)):
            return yaml.safe_dump(draw(mutated_documents([document])), sort_keys=False, allow_unicode=True)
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


def expectation(value: Mapping[str, str], base: RuleListBase) -> str:
    """What the host must do with the pair, from what the harness knows: ``refuse`` when the bundle breaks its
    contract or the list's text isn't the one the bundle's source hash names, ``accept`` when neither changed,
    else ``either``."""
    problems = _bundle_problems(value["bundle"])
    if problems or value["list"] != base.text:
        return "refuse"
    if json.loads(value["bundle"]) == base.bundle:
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
class RuleListCell:
    """The F4 rule-list cell: the worker that judges a project's list, the shipped bases and the cell's copies, in
    which each example writes its list and its bundle."""

    case_id: str
    worker: CelWorker
    bases: Mapping[str, RuleListBase]
    copies: ProjectCopies
    limit: CallLimit
    deadline: Deadline | None = None

    def _seconds(self) -> float:
        return self.limit.seconds if self.deadline is None else self.deadline.bound(self.limit.seconds)

    def _place(self, value: Mapping[str, str], base: RuleListBase) -> None:
        project = self.copies.work
        for path, text in (
            (project / "design" / "rules" / base.file, value["list"]),
            (project / ".benchhand" / "rules" / base.bundle_file, value["bundle"]),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def check(self, value: Any, index: int) -> Judged:
        base = self.bases[value["kind"]]
        self._place(value, base)
        before = tree_snapshot(self.copies.work)
        run, reply = self.worker.rule_list(self.copies.work, base.kind, base.file, self._seconds())
        after = tree_snapshot(self.copies.work)
        runs, replies = [run], [reply]
        if index % O6_SAMPLE_EVERY == 0:
            second_run, second = self.worker.rule_list(
                self.copies.work, base.kind, base.file, self._seconds()
            )
            runs.append(second_run)
            replies.append(second)
        results = {
            OracleId.O1: worst(*(no_crash(each, DOCUMENTED_EXIT_CODES) for each in runs)),
            OracleId.O2: worst(*(call_bounded(each, self.limit) for each in runs)),
            OracleId.O3: worst(*(list_reply_contract(each) for each in replies)),
            OracleId.O4: fails_closed(reply, expectation(value, base), f"a {base.kind} list and bundle"),
            OracleId.O5: _unchanged(before, after),
            OracleId.O7: self.copies.sentinel.judge(runs),
        }
        if len(replies) == 2:
            results[OracleId.O6] = deterministic(replies[0], replies[1], ())
        code = None
        if reply and reply.get("findings"):
            code = reply["findings"][0].get("code")
        return first_failure(results, CaseSite(self.case_id, "F4", "cel.bundle"), run, code)

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's finding-code catalogue (spec 001; the lead ruling of bead `bhn-mol-g7o.9`).

`flow/findings.py` defines each `flow.*` code once, with one fixed summary, and every module that raises a code
imports its constant. One static check holds all of it (constitution IX), `static_faults`. It reads the source with
`ast`, so it imports no module to learn what one holds, and it reports a fault for:

- a string literal in `packages/*/src/` that fits the contract's `FindingCode` grammar (read from the generated
  schema) and starts with `flow.`, and is written outside the catalogue;
- a `flow.` code assembled at run time (`f"flow.{area}.x"`, `"flow." + area`, `"flow.%s" % area`,
  `"flow.{}".format(area)`);
- a catalogue entry no module imports and uses;
- at an emitter, a `code=` that isn't a catalogue constant, never a string literal, and a message that reaches a
  finding and isn't a string constant, a name bound in the same function only to permitted forms, a permitted
  f-string or a conditional of those. Anything else is refused: `.format()`, `%`, `+`, `str(...)`, an attribute, a
  call, a name bound elsewhere, an unchecked parameter, and a message another function returns. The rule keeps a
  finding's text a fixed surface that agents read (lead ruling `bhn-mol-g7o.9`, kept after ADR-0026).

A scan that read no emitter, no other source or no catalogue code proves nothing, so it is a fault too.

Emitters are the flow engine's modules (`benchhand_core/flow/`, `tools/flow_migrate.py`), where every sink call is
checked, and every other source of every package, where a sink call is checked when its code is a catalogue
constant, and refused when its code is a flow code literal or can't be resolved (a `**` mapping, a call, an f-string,
a conditional). A code that is a plain name or attribute is taken as another layer's code. An emitter is a call of a
sink: `Finding`, `LoadIssue`, the record helpers `error`, `warning` and `info`, and every function that passes one of
its parameters on as the message or the code of a sink, found by following the calls until no function is added. A
function that passes a parameter on is checked at each of its call sites, so its own use of the parameter is
allowed.

Two forms go beyond the rule above, because the engine holds its fixed messages in module-level tables: a name
bound once at module level to a string literal, and a lookup (`TABLE[key]`, `TABLE.get(key, default)`) in a
module-level dict whose values are all string literals. Each is as fixed as a literal at the call site, for as long
as nothing writes to the table: a subscript store, `del` or augmented assignment on it, a call of `update`,
`setdefault`, `pop`, `popitem`, `clear` or `__setitem__`, or a rebinding of its name in its module withdraws the
approval.

A code argument the scan can't see (a `**` mapping, a `*` argument, an omitted argument) is refused; a forwarded or
partial call is listed by name in `SITE_CODES`, with why.

Each form the check refuses has a planted fault in `PLANTED`, run through `static_faults` itself, so the check is
known to be able to fail. A form that must pass has no test: a false hit fails the real scan, and the engine's own
sources are the cases that pass.

Limits. It is a lint, not a proof. It resolves a call by name: in the module that defines the function, then in the
module a `from benchhand_core.flow.<module> import` names. It judges an interpolated expression by its text: `kind`
passes at a site that allows it, so a `kind` that held a record name would pass too. `SITE_ALLOWED` names, per
`module:function`, each expression a message there may interpolate and why its value is a position or comes from
a closed set, and `SITE_CODES` names each code there that is no catalogue constant and why; a new expression has to
be argued into the site that needs it.

Stated limit. These guards catch accidental leaks and accidental codes missing from the catalogue, not deliberate evasion:
reflection, `setattr`, `globals()`, `getattr` on a module, `exec` and `eval`, and values built in another module
and imported are out of reach. Review covers those cases.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

import benchhand_contracts
import benchhand_core
import pytest
from repo_support import PACKAGES

SOURCE = Path(benchhand_core.__file__).parent
CATALOGUE = SOURCE / "flow" / "findings.py"
LEGACY_LOADER = Path(__file__).parent / "legacy_loader.py"
"""The old YAML loader, test support for the gate machinery until M5.7e: it emits the `flow.load.*` codes of the
YAML flow, so the scans read it as they read a source."""
CATALOGUE_MODULE = "benchhand_core.flow.findings"
FLOW_MODULES = "benchhand_core.flow"
FINDING_SCHEMA = Path(benchhand_contracts.__file__).parent / "schemas" / "common" / "finding.schema.json"

# The contract's FindingCode grammar, as `contracts/common/finding.tsp` declares it and the generated schema holds
# it. The flow engine's codes are the ones that start with `flow.`.
CODE_PATTERN = json.loads(FINDING_SCHEMA.read_text(encoding="utf-8"))["$defs"]["FindingCode"]["pattern"]
CODE = re.compile(CODE_PATTERN)
FLOW_PREFIX = "flow."
# What the literal parts of a string that builds a `flow.` code are made of: code characters and the placeholders of
# `%` and `.format`. A message with a space in it, such as one that names the file `flow.yaml`, isn't one.
BUILT = re.compile(r"flow\.[a-z0-9_.{}%]*")

# Strings that fit the grammar and start with `flow.`, and are no finding code. Each is listed by name.
NOT_CODES: dict[str, str] = {
    "flow.yaml": "the name of the flow file",
    "flow.toml": "the name of the v8 project's flow file (project/load.py)",
    "flow.schema.json": "the name of the flow file's contract schema (project/load.py)",
    "flow.condition": "the name of the scope that types a flow.toml condition (flow/cel.py)",
    "flow.guide": "the name of a tool",
    "flow.impact": "the name of a tool",
    "flow.transition": "the name of a tool",
    "flow.migrate": "the name of a tool",
    "flow.advance": "the name of a tool",
    "flow.loop_back": "the name of a tool",
    "flow.stage_changed": "the name of a serve event, the `type` of one `GET /api/events` message (contracts/serve/events.tsp)",
    **{
        name: "a limit's name in the limit registry, its key in benchhand.toml's flow table (flow/limits.py)"
        for name in (
            "flow.max_issues",
            "flow.excerpt_max_chars",
            "flow.escalate_after_attempts",
            "flow.max_view_packets",
        )
    },
}

# Sources the scans skip, each by path under `packages/` and with why. Nothing else is skipped.
EXCLUDED: dict[str, str] = {
    "benchhand-contracts/src/benchhand_contracts/models/tool/audit_schema.py": (
        "generated from the audit tool's contract, which quotes a flow code in its own text; spec 001 doesn't own it"
    ),
    **dict.fromkeys(
        (
            "benchhand-contracts/src/benchhand_contracts/models/store/intent_schema.py",
            "benchhand-contracts/src/benchhand_contracts/models/store/slot_schema.py",
            "benchhand-contracts/src/benchhand_contracts/models/store/recovered_schema.py",
        ),
        "generated from a write plan's store contract, whose plan kind flow.loop_back names the operation, not a code",
    ),
}

EMITTERS = (SOURCE / "flow", SOURCE / "gateflow", SOURCE / "tools" / "flow_migrate.py", LEGACY_LOADER)

# Interpolated expressions a message may hold, per `module:function`, each with why its value is no record value,
# host path, CEL literal, engine text or raw OS error text. A module is its path under `benchhand_core/`.
_LIST = "a message helper of this module, whose every return this test checks at its own site"
_KIND = "a commitment kind of COMMITMENT_GATES or COMMITMENT_BINDINGS, or a rule-list kind"
_RULE_LIST_KIND = "a RuleListKind member"
SITE_ALLOWED: dict[str, dict[str, str]] = {
    "flow/advisory.py:Condition.finding": {
        "self.message": (
            "a condition's own message, which the flow's author wrote in flow.toml as the text flow.guide gives while "
            "it fails or is unknown (design-v8.7 section 5, Flow graph): the flow's text, no record value or engine text"
        ),
    },
    "flow/decision_request.py:_declared": {
        "step.gate": "a gate id, which the decision contract's pattern `^[a-z][a-z0-9_]*$` bounds",
        "edge": "the `from` and `to` Stage members of the recorded transition",
    },
    "flow/decision_request.py:_voided": {
        "void.id": "a decision id, which the decision contract's pattern `^DR-[0-9]{3}$` bounds",
        "provisional.id": "a decision id, which the decision contract's pattern `^DR-[0-9]{3}$` bounds",
    },
    "flow/decision_writer.py:_edge_undeclared": {
        "gate": "a gate id, which the decision contract's pattern `^[a-z][a-z0-9_]*$` bounds",
        "start": "the `from` Stage member of the decision's transition",
        "end": "the `to` Stage member of the decision's transition",
    },
    "flow/decision_writer.py:_check_recheck": {
        "scope.from_.value": "a Stage member, the recheck decision's recorded threshold",
        "scope.to.value": "a Stage member, the recheck decision's lowered threshold",
    },
    "flow/loader.py:_contract_issues": {
        "lacks": "built from the name of a property the contract requires, not instance data"
    },
    "flow/loader.py:_stage_ids": {"line": "a line number"},
    "flow/loader.py:_transition_stages": {"end": "`from` or `to`, a fixed key of a transition"},
    "flow/loader.py:_check_lists": {
        "milestone": "`save`, `build` or `release`, a fixed key of the check lists"
    },
    "gateflow/bounds.py:_depth_issue": {"MAX_YAML_DEPTH": "a count, the fixed YAML depth"},
    "flow/limits.py:too_many": {"rest": "a count of issues", "limits.max_issues": "a count, the issue bound"},
    "flow/limits.py:over_byte_bound": {"MAX_TEXT_BYTES": "a count, the fixed text-read cap"},
    "benchhand-core/tests/flow/legacy_loader.py:_Expressions._check": {"slot.value": "a ScopeSlot member"},
    "benchhand-core/tests/flow/legacy_loader.py:_checker_issue": {"slot.value": "a ScopeSlot member"},
    "benchhand-core/tests/flow/legacy_loader.py:_commitment_gates": {
        "kind": _KIND,
        "expected": "a gate id of COMMITMENT_GATES, which the code fixes",
    },
    # OPEN (PR body): contract-derived, not an enum this code defines. `rule` is the contract schema location of a
    # violation and `lacks` is built from the name of a property the contract requires; neither is instance data.
    "benchhand-core/tests/flow/legacy_loader.py:_contract_issues": {
        "rule": "OPEN: the contract's schema location",
        "lacks": "OPEN: built from the contract's required property name",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_contributed_list": {"kind.value": _RULE_LIST_KIND},
    "benchhand-core/tests/flow/legacy_loader.py:_contributed_lists": {"kind.value": _RULE_LIST_KIND},
    "benchhand-core/tests/flow/legacy_loader.py:_edge_binding_issues": {
        "kind": _KIND,
        "stage.value": "a Stage member",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_gate_binding_issues": {
        "kind": _KIND,
        "binding.gate_kind": "a gate kind of COMMITMENT_BINDINGS",
        "binding.stage.value": "a Stage member of COMMITMENT_BINDINGS",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_gate_ids": {"line": "a line number"},
    "benchhand-core/tests/flow/legacy_loader.py:_last_choice": {
        "kind.value": _RULE_LIST_KIND,
        "value": "the no-match text of a rule-list kind, from _NO_MATCH_TEXT",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_off_edge_issues": {"kind": _KIND},
    "benchhand-core/tests/flow/legacy_loader.py:_phases": {"line": "a line number"},
    "benchhand-core/tests/flow/legacy_loader.py:_reserved_root": {
        "kind.value": _RULE_LIST_KIND,
        "PROVIDER_ROOT": "the fixed name of the provider root",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_rule_lists": {"kind.value": _RULE_LIST_KIND},
    "flow/merge.py:_failed": {"_list_name(kind, origin)": _LIST},
    "flow/merge.py:_fidelity": {
        "_list_name(kind, origin)": _LIST,
        "domain": "the fidelities F0 to F3 joined, from FIDELITIES",
    },
    "flow/merge.py:_list_name": {"kind.value": _RULE_LIST_KIND},
    "flow/merge.py:_wrong_type": {"_list_name(kind, origin)": _LIST},
    "flow/obligations.py:_out_of_scope": {
        "obligation.family": "the check family of an obligation, a dotted rule name of the contract's grammar",
        "known": "a service class of the record's table or `unknown`, a closed set",
    },
    "flow/sealed_bundles.py:_notice": {
        "service_class": "a service class of the record's table, a closed set: a row is out of scope only for a known one",
        "outcome": "a ResultOutcome member's value or the fixed word not_assessed, a closed set",
    },
    "flow/policy.py:_read_refusal": {
        "_errno_name(failure)": "an errno name of the module table _ERRNO_NAMES, a closed set, or the fixed word unknown"
    },
    "flow/records.py:<module>": {
        "RECORD_VERSION": "the record format version this release reads, a constant of the record store"
    },
    "flow/records.py:error_findings": {
        "shown_location(violation.schema_path) or 'its contract'": (
            "the contract's schema location of a violation, or the fixed text 'its contract'"
        )
    },
}

# Codes at a site that are no catalogue constant, per `module:function`, each with why.
SITE_CODES: dict[str, dict[str, str]] = {
    "flow/loader.py:_structural": {
        "finding.code": "`save.invalid`, the code `project/toml.py`'s parse gives a file that isn't TOML, outside the flow catalogue"
    },
    "flow/loader.py:_parse": {
        "SAVE_INVALID": "`save.invalid` of `project/toml.py`, for bytes that aren't UTF-8, outside the flow catalogue"
    },
    "flow/loader.py:_condition_issue": {
        "code": "EXPRESSION, or one of spec 002's `cel.presence.*` codes (FR-031) that the CEL host gave, outside the flow catalogue"
    },
    "flow/loader.py:_check_lists": {
        "CHECK_UNKNOWN_ID": "`check.unknown_id` of the check registry's namespace (C-01), registered in codes/check_registry.py"
    },
    "benchhand-core/tests/flow/legacy_loader.py:_checker_issue": {
        "PRESENCE_UNGUARDED": "spec 002's `cel.presence.unguarded` (FR-031), the CEL host's code, outside the flow catalogue",
        "PRESENCE_HAS_ON_REQUIRED": "spec 002's `cel.presence.has_on_required` (FR-031), the CEL host's code, outside the flow catalogue",
        "PRESENCE_DYNAMIC_RECEIVER": "spec 002's `cel.presence.dynamic_receiver` (FR-031), the CEL host's code, outside the flow catalogue",
    },
    "benchhand-core/tests/flow/legacy_loader.py:_contributed_issue": {
        "PRESENCE_UNGUARDED": "spec 002's `cel.presence.unguarded` (FR-031), the CEL host's code, outside the flow catalogue",
        "PRESENCE_HAS_ON_REQUIRED": "spec 002's `cel.presence.has_on_required` (FR-031), the CEL host's code, outside the flow catalogue",
        "PRESENCE_DYNAMIC_RECEIVER": "spec 002's `cel.presence.dynamic_receiver` (FR-031), the CEL host's code, outside the flow catalogue",
    },
    "flow/decision_writer.py:_digest_missing": {
        "'decision.evidence_digest_missing'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_writer.py:_transition_missing": {
        "'decision.transition_missing'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_writer.py:_edge_undeclared": {
        "'decision.transition_undeclared'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_writer.py:_check_gate_fields": {
        "'decision.transition_undeclared'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_writer.py:_check_recheck": {
        "'decision.recheck_not_lower'": "a `decision.*` code of the lead ruling 12-18 (spec 013 FR-043), outside the flow catalogue"
    },
    "flow/decision_request.py:_approval_missing": {
        "'decision.approval_missing'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_request_channel": {
        "'decision.request_channel'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_request_blank": {
        "'decision.request_blank'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_void_unmatched": {
        "'decision.void_unmatched'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_undeclared": {
        "'decision.transition_undeclared'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_ambiguous": {
        "'decision.target_ambiguous'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_edges_ambiguous": {
        "'decision.target_ambiguous'": "a `decision.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_approval_given": {
        "'approval.provisional_approval_given'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_version_missing": {
        "'approval.provisional_version_missing'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_checks_unknown": {
        "'approval.provisional_checks_unknown'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_evidence_unknown": {
        "'approval.provisional_checks_unknown'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_check_to_run": {
        "'approval.provisional_check'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_voided": {
        "'approval.provisional_voided'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_stale": {
        "'approval.view_stale'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/freeze_check.py:_finding": {
        "'approval.unconfirmed'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_complete": {
        "'approval.scope_incomplete'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decision_request.py:_mismatched_path": {
        "'approval.scope_version_mismatch'": "an `approval.*` code of spec 012 FR-024, outside the flow catalogue"
    },
    "flow/decision_request.py:_mismatch_findings": {
        "'approval.scope_version_mismatch'": "an `approval.*` code of spec 012 FR-024, outside the flow catalogue"
    },
    "flow/approval_scope.py:unreadable_finding": {
        "'approval.item_unreadable'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/item_states.py:_selector_finding": {
        "'approval.selector_failed'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/transition_approval.py:_unavailable": {
        "'approval.evidence_unavailable'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/transition_approval.py:_sweep_unproved": {
        "'approval.unproved_intervals'": "an `approval.*` code of spec 001 FR-016, outside the flow catalogue"
    },
    "flow/evidence_binding.py:_changed": {
        "'approval.evidence_changed'": "an `approval.*` code of spec 012 FR-072, outside the flow catalogue"
    },
    "flow/decisions.py:_fixed_findings": {
        "found.code": "a record-layer code (`record.*`, `decision.*`) the record store gave its refusal; no flow code"
    },
    "flow/decisions.py:_own_field_refusal": {
        "'record.schema'": "a record-layer code: a rewrite's field the decision contract's update rule refuses; no flow code"
    },
    "flow/files.py:FlowFileError.finding": {
        "self.code": "the code its constructor was given, OUTSIDE_ROOT or NOT_REGULAR, the keys of `_MESSAGES`"
    },
    "benchhand-core/tests/flow/legacy_loader.py:_unreadable": {
        "error.code": "`record.unreadable`, spec 008's read-error code (FR-042); no flow code"
    },
    "flow/records.py:error_findings": {
        "record_error.code": "a record-layer code (`record.*`) that the record store gives its error; no flow code"
    },
    "record/rules/steps/validate.py:validator_findings": {
        "item['code']": "the `assembly.*` code of a producer finding, set where an order rule builds its Problem; no flow code"
    },
}


def is_flow_code(text: str) -> bool:
    """Whether `text` is a `flow.` finding code: it fits the contract's grammar, and is no listed name."""
    return text.startswith(FLOW_PREFIX) and CODE.fullmatch(text) is not None and text not in NOT_CODES


@cache
def _parse(path: Path) -> ast.Module:
    """The tree of one source file, parsed once per module: every caller reads the package's own files, which
    don't change during a run, and none edits the tree it gets."""
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _catalogue_constants(tree: ast.Module) -> dict[str, str]:
    """Each module-level `NAME = "flow.…"` of the catalogue, by name."""
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        and is_flow_code(node.value.value)
    }


def _sources() -> list[Path]:
    return sorted(
        path
        for path in [*PACKAGES.glob("*/src/**/*.py"), LEGACY_LOADER]
        if "__pycache__" not in path.parts
        and path != CATALOGUE
        and path.relative_to(PACKAGES).as_posix() not in EXCLUDED
    )


def _code_literals(tree: ast.Module) -> list[str]:
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and is_flow_code(node.value)
    ]


def _text(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _built_text(node: ast.AST) -> str | None:
    """The literal text of a string built at run time: an f-string's constant parts, the left side of `+` or `%`,
    the template of `.format`. None for any other node."""
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mod):
        return _text(node.left)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return _text(node.func.value)
    return None


def built_codes(tree: ast.Module) -> list[str]:
    """Each place a `flow.` code is assembled at run time, by line."""
    found = []
    for node in ast.walk(tree):
        text = _built_text(node)
        if text is not None and BUILT.fullmatch(text):
            found.append(f"line {getattr(node, 'lineno', 0)}: {ast.unparse(node)}")
    return found


def _imports(tree: ast.Module) -> dict[str, str]:
    """The catalogue names a module imports, by the name it uses for each."""
    return {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == CATALOGUE_MODULE
        for alias in node.names
    }


def _module_aliases(tree: ast.Module) -> set[str]:
    """The names a module uses for the catalogue module itself."""
    package, _, leaf = CATALOGUE_MODULE.rpartition(".")
    names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == package
        for alias in node.names
        if alias.name == leaf
    }
    return names | {
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == CATALOGUE_MODULE and alias.asname
    }


def _loaded(tree: ast.Module, names: set[str]) -> set[str]:
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id in names}


# --- the catalogue ---------------------------------------------------------------------------------------------


def missing_codes(trees: Mapping[str, ast.Module], catalogue: ast.Module) -> list[str]:
    """Code literals outside `catalogue`, and literals the catalogue lacks."""
    codes = set(_catalogue_constants(catalogue).values())
    found = [f"{name}: {code}" for name, tree in trees.items() for code in _code_literals(tree)]
    return [*found, *(f"catalogue: {code}" for code in _code_literals(catalogue) if code not in codes)]


def unused_entries(trees: Mapping[str, ast.Module], catalogue: ast.Module) -> list[str]:
    """Catalogue constants no other module imports and loads."""
    used: set[str] = set()
    for tree in trees.values():
        local = _imports(tree)
        used |= {local[name] for name in _loaded(tree, set(local))}
    return sorted(set(_catalogue_constants(catalogue)) - used)


# --- the emitters ----------------------------------------------------------------------------------------------

type Spec = tuple[int | None, str]
type Sinks = dict[str, dict[tuple[str, str], set[Spec]]]
type Scope = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef

ANY = ""  # the module of a seed sink: the name alone
_RECORD_HELPERS = ("error", "warning", "info")


def _seeds(finding: Spec, load_issue: Spec, helper: Spec) -> dict[tuple[str, str], set[Spec]]:
    seeds = {(ANY, "Finding"): {finding}, (ANY, "LoadIssue"): {load_issue}}
    return seeds | {(ANY, name): {helper} for name in _RECORD_HELPERS}


_SEEDS: Sinks = {
    "code": _seeds((None, "code"), (0, "code"), (0, "code")),
    "message": _seeds((None, "message"), (7, "message"), (2, "message")),
}


@dataclass(frozen=True)
class Use:
    """A call, the module it is in, the innermost function (or the module) around it and that unit's dotted name."""

    module: str
    node: ast.Call
    scope: Scope
    qualname: str


def _uses(module: str, tree: ast.Module) -> list[Use]:
    found: list[Use] = []

    def visit(node: ast.AST, scope: Scope, qualname: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = scope if isinstance(child, ast.ClassDef) else child
                visit(child, inner, f"{qualname}.{child.name}" if qualname else child.name)
                continue
            if isinstance(child, ast.Call):
                found.append(Use(module, child, scope, qualname or "<module>"))
            visit(child, scope, qualname)

    visit(tree, tree, "")
    return found


def _callee(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    return call.func.attr if isinstance(call.func, ast.Attribute) else ""


def _params(scope: Scope) -> list[Spec]:
    """The parameters a caller can pass, by position and name, without `self` or `cls`."""
    if isinstance(scope, ast.Module):
        return []
    positional = [*scope.args.posonlyargs, *scope.args.args]
    if positional and positional[0].arg in ("self", "cls"):
        positional = positional[1:]
    named: list[Spec] = [(index, arg.arg) for index, arg in enumerate(positional)]
    return [*named, *((None, arg.arg) for arg in scope.args.kwonlyargs)]


def _argument(call: ast.Call, spec: Spec) -> ast.expr | None:
    """The expression a call passes for `spec`, or None when it isn't visible."""
    index, name = spec
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    if (
        index is not None
        and index < len(call.args)
        and not any(isinstance(a, ast.Starred) for a in call.args[: index + 1])
    ):
        return call.args[index]
    return None


def _module_key(name: str) -> str:
    """The module `from benchhand_core.flow.<module> import` names, as a path under `benchhand_core/`."""
    return name.removeprefix("benchhand_core.").replace(".", "/") + ".py"


def _origins(module: str, tree: ast.Module) -> dict[str, str]:
    """The module each name a flow module imports from another flow module comes from."""
    return {
        alias.asname or alias.name: _module_key(node.module)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith(f"{FLOW_MODULES}.")
        for alias in node.names
    }


def _resolve(
    known: Mapping[tuple[str, str], set[Spec]], use: Use, origins: Mapping[str, str]
) -> tuple[str, str] | None:
    """The sink a call names: the function its own module defines, then the one the module imports it from, then a
    seed."""
    name = _callee(use.node)
    for module in (use.module, origins.get(name, ANY), ANY):
        if (module, name) in known:
            return (module, name)
    return None


def _lookup(known: Mapping[tuple[str, str], set[Spec]], use: Use, origins: Mapping[str, str]) -> set[Spec]:
    """The sink specs of the function a call names, empty for a call of no sink."""
    key = _resolve(known, use, origins)
    return set() if key is None else known[key]


def derive_sinks(trees: Mapping[str, ast.Module]) -> Sinks:
    """The seeds, and every function that passes a parameter on as a sink's code or message, until none is added."""
    sinks: Sinks = {role: {key: set(specs) for key, specs in seeds.items()} for role, seeds in _SEEDS.items()}
    origins = {module: _origins(module, tree) for module, tree in trees.items()}
    uses = [use for module, tree in trees.items() for use in _uses(module, tree)]
    changed = True
    while changed:
        changed = False
        for known in sinks.values():
            for use in uses:
                if isinstance(use.scope, ast.Module):
                    continue
                for spec in tuple(_lookup(known, use, origins[use.module])):
                    arg = _argument(use.node, spec)
                    passed = {p for p in _params(use.scope) if isinstance(arg, ast.Name) and p[1] == arg.id}
                    if not passed:
                        continue
                    specs = known.setdefault((use.module, use.scope.name), set())
                    changed |= not specs.issuperset(passed)
                    specs.update(passed)
    return sinks


def _own(scope: Scope) -> Iterator[ast.AST]:
    """The nodes of `scope`, not those of a function nested in it."""
    stack: list[ast.AST] = list(scope.body)
    while stack:
        node = stack.pop()
        yield node
        stack.extend(
            child
            for child in ast.iter_child_nodes(node)
            if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda)
        )


def _assigned(node: ast.AST, name: str) -> list[ast.expr | None]:
    """The values `node` assigns to `name` by a plain assignment."""
    if isinstance(node, ast.Assign):
        targets, value = node.targets, node.value
    elif isinstance(node, ast.AnnAssign):
        targets, value = [node.target], node.value
    else:
        return []
    return [value for target in targets if isinstance(target, ast.Name) and target.id == name]


def _bindings(scope: Scope, name: str) -> list[ast.expr | None]:
    """What `name` is bound to in `scope`: each assigned value, and None for any other binding or a parameter."""
    plain: list[ast.expr | None] = []
    stores = 0
    for node in _own(scope):
        stores += isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
        plain.extend(_assigned(node, name))
    if stores != len(plain) or any(p[1] == name for p in _params(scope)):
        plain.append(None)
    return plain


def _module_value(tree: ast.Module, name: str) -> ast.expr | None:
    """The value a module binds `name` to at top level, when it binds it exactly once and in no other way."""
    values = [value for node in tree.body for value in _assigned(node, name)]
    stores = sum(
        isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store) for n in ast.walk(tree)
    )
    return values[0] if len(values) == 1 and stores == 1 else None


@dataclass(frozen=True)
class Context:
    """What judging one message needs: the module, where the message is, the parameters that pass it on, the rules,
    and the helpers being read (so a helper that calls itself is read once)."""

    module: str
    tree: ast.Module
    qualname: str
    scope: Scope
    passed: frozenset[str]
    rules: Rules
    helpers: frozenset[str] = frozenset()

    @property
    def site(self) -> str:
        return f"{self.module}:{self.qualname}"

    @property
    def allowed(self) -> Mapping[str, str]:
        return self.rules.allowed.get(self.site, {})

    def at(self, qualname: str, scope: Scope) -> Context:
        """The context of another unit of the same module, with no parameter passed on."""
        return replace(self, qualname=qualname, scope=scope, passed=frozenset())


_MUTATORS = frozenset({"update", "setdefault", "pop", "popitem", "clear", "__setitem__"})


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _writes(node: ast.AST, name: str) -> bool:
    """Whether `node` writes to the table `name`, or binds the name again."""
    if isinstance(node, ast.Subscript):
        return isinstance(node.ctx, ast.Store | ast.Del) and _is_name(node.value, name)
    if isinstance(node, ast.AugAssign):
        return _is_name(node.target, name)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr in _MUTATORS and _is_name(node.func.value, name)
    if isinstance(node, ast.Import | ast.ImportFrom):
        return any((alias.asname or alias.name.split(".")[0]) == name for alias in node.names)
    return isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Del)


def _table_writes(tree: ast.Module, name: str) -> list[str]:
    """Each write to the module-level table `name` anywhere in its module, by line."""
    return [
        f"line {getattr(node, 'lineno', 0)}: {ast.unparse(node)}"
        for node in ast.walk(tree)
        if _writes(node, name)
    ]


def _lookup_faults(table: ast.expr, ctx: Context) -> list[str]:
    """Why `table` isn't a module-level dict whose values are all permitted message forms, judged at the module's
    own site (`<module>`)."""
    value = _module_value(ctx.tree, table.id) if isinstance(table, ast.Name) else None
    if not isinstance(value, ast.Dict) or not isinstance(table, ast.Name):
        return [f"`{ast.unparse(table)}` is no module-level table of messages"]
    if written := _table_writes(ctx.tree, table.id):
        return [f"`{table.id}` is written to, so it isn't fixed text: {text}" for text in written]
    inner = ctx.at("<module>", ctx.tree)
    return [f"in {inner.site}: {fault}" for item in value.values for fault in _why_not(item, inner)]


def _why_not(expr: ast.expr | None, ctx: Context, seen: frozenset[str] = frozenset()) -> list[str]:
    """Why `expr` isn't a permitted message: nothing when it is a constant, an f-string of allowed expressions, a
    name bound here only to permitted forms, a parameter that call sites check, a lookup in a table of constants,
    or a conditional of those."""
    if expr is None:
        return ["a binding that isn't a plain assignment"]
    if _text(expr) is not None:
        return []
    if isinstance(expr, ast.JoinedStr):
        return _interpolations(expr, ctx)
    if isinstance(expr, ast.IfExp):
        return [*_why_not(expr.body, ctx, seen), *_why_not(expr.orelse, ctx, seen)]
    if isinstance(expr, ast.Name):
        return _name_faults(expr.id, ctx, seen)
    if isinstance(expr, ast.Subscript):
        return _lookup_faults(expr.value, ctx)
    if isinstance(expr, ast.Call) and (table := _get_table(expr)) is not None:
        return [*_lookup_faults(table, ctx), *_why_not(expr.args[1], ctx, seen)]
    return [f"`{ast.unparse(expr)}` is a {type(expr).__name__}, not a permitted message form"]


def _get_table(call: ast.Call) -> ast.expr | None:
    """The table of a `TABLE.get(key, default)` call, or None for any other call."""
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "get"
        and len(call.args) == 2
        and not call.keywords
    ):
        return call.func.value
    return None


def _helper_faults(call: ast.Call, ctx: Context) -> list[str]:
    """Why a call interpolated into a message isn't a function of this module whose every return is a permitted
    message form, judged at the helper's own site."""
    name = call.func.id if isinstance(call.func, ast.Name) else ""
    found = [n for n in ctx.tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if not found or name in ctx.helpers:
        return [] if found else [f"`{ast.unparse(call)}` is no function of this module"]
    inner = replace(ctx.at(name, found[0]), helpers=ctx.helpers | {name})
    returns = [node.value for node in _own(found[0]) if isinstance(node, ast.Return)]
    return [f"in {inner.site}: {fault}" for value in returns for fault in _why_not(value, inner)]


def _interpolations(expr: ast.JoinedStr, ctx: Context) -> list[str]:
    values = [part.value for part in expr.values if isinstance(part, ast.FormattedValue)]
    texts = [ast.unparse(value) for value in values]
    faults = [f"interpolates {{{text}}}" for text in texts if text not in ctx.allowed]
    calls = [
        value
        for value, text in zip(values, texts, strict=True)
        if isinstance(value, ast.Call) and text in ctx.allowed
    ]
    return [*faults, *(fault for call in calls for fault in _helper_faults(call, ctx))]


def _name_faults(name: str, ctx: Context, seen: frozenset[str]) -> list[str]:
    if name in ctx.passed:
        return []
    if name in seen:
        return [f"`{name}` is bound to itself"]
    values = _bindings(ctx.scope, name)
    if values:
        return [fault for value in values for fault in _why_not(value, ctx, seen | {name})]
    fixed = _module_value(ctx.tree, name)
    if fixed is not None and _text(fixed) is not None:
        return []
    return [f"`{name}` is bound elsewhere"]


@dataclass
class Rules:
    """What the emitter checks allow: the interpolations per site, the codes that are no catalogue constant per site,
    the names the catalogue defines."""

    allowed: Mapping[str, Mapping[str, str]]
    codes: Mapping[str, Mapping[str, str]]
    names: set[str]


@dataclass(frozen=True)
class Unit:
    """A module under check: its name, tree, and the module each flow name it imports comes from."""

    module: str
    tree: ast.Module
    origins: Mapping[str, str]


def message_faults(unit: Unit, sinks: Sinks, rules: Rules, only: frozenset[int] | None = None) -> list[str]:
    """Each message that reaches a finding in `unit` and isn't a permitted form. `only` limits the check to the
    calls (by `id`) it holds."""
    faults = []
    for use in _uses(unit.module, unit.tree):
        if only is not None and id(use.node) not in only:
            continue
        specs = _lookup(sinks["message"], use, unit.origins)
        if not specs:
            continue
        own = sinks["message"].get((unit.module, getattr(use.scope, "name", "")), set())
        site = f"{unit.module}:{use.qualname}"
        ctx = Context(
            unit.module, unit.tree, use.qualname, use.scope, frozenset(name for _, name in own), rules
        )
        args = [_argument(use.node, spec) for spec in sorted(specs, key=str)]
        shown = [arg for arg in args if arg is not None]
        why = (
            [fault for arg in shown for fault in _why_not(arg, ctx)]
            if shown
            else ["the message isn't visible"]
        )
        faults.extend(f"{site}:{use.node.lineno}: {fault}" for fault in why)
    return faults


def _is_catalogue_ref(arg: ast.expr, tree: ast.Module, passed: set[str], names: set[str]) -> bool:
    """A code that is a catalogue constant: a name the module imports, which the catalogue defines (another flow
    module may re-export it), an attribute of the catalogue module, or a parameter that call sites check."""
    if isinstance(arg, ast.Name):
        imported = {
            alias.asname or alias.name
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom)
            for alias in n.names
        }
        return arg.id in passed or (arg.id in names and arg.id in imported)
    return (
        isinstance(arg, ast.Attribute)
        and isinstance(arg.value, ast.Name)
        and arg.value.id in _module_aliases(tree)
        and arg.attr in names
    )


def code_faults(unit: Unit, sinks: Sinks, rules: Rules) -> list[str]:
    """Each code that reaches a finding in `unit` and isn't a catalogue constant or a listed expression."""
    faults = []
    for use in _uses(unit.module, unit.tree):
        own = sinks["code"].get((unit.module, getattr(use.scope, "name", "")), set())
        passed = {name for _, name in own}
        site = f"{unit.module}:{use.qualname}"
        for spec in sorted(_lookup(sinks["code"], use, unit.origins), key=str):
            arg = _argument(use.node, spec)
            if arg is not None and _is_catalogue_ref(arg, unit.tree, passed, rules.names):
                continue
            text = ast.unparse(arg) if arg is not None else _unseen(use.node)
            if text in rules.codes.get(site, {}):
                continue
            faults.append(f"{site}:{use.node.lineno}: code is `{text}`, no catalogue constant")
    return faults


def _unseen(call: ast.Call) -> str:
    """What stands for a code argument the scan can't see: the `**` mapping or `*` argument, else `<absent>`."""
    for keyword in call.keywords:
        if keyword.arg is None:
            return f"**{ast.unparse(keyword.value)}"
    starred = [arg for arg in call.args if isinstance(arg, ast.Starred)]
    return f"*{ast.unparse(starred[0].value)}" if starred else "<absent>"


def _code_kind(arg: ast.expr, unit: Unit, rules: Rules) -> str:
    """What a code argument outside the flow engine is: `flow` (a catalogue constant), `other` (a plain name or
    attribute, or a literal that is no flow code: another layer's code) or `unresolved` (anything else, and a flow
    code literal)."""
    if isinstance(arg, ast.Name):
        return "flow" if _imports(unit.tree).get(arg.id) in rules.names else "other"
    if _is_catalogue_ref(arg, unit.tree, set(), rules.names):
        return "flow"
    text = _text(arg)
    if text is not None:
        return "unresolved" if is_flow_code(text) else "other"
    return "other" if isinstance(arg, ast.Name | ast.Attribute) else "unresolved"


def _sink_specs(sinks: Sinks, use: Use, origins: Mapping[str, str]) -> set[Spec]:
    """The code specs of a call outside the flow engine: a record helper counts only as a bare name, so `log.info`
    is none."""
    key = _resolve(sinks["code"], use, origins)
    if key is None:
        return set()
    if key == (ANY, _callee(use.node)) and _callee(use.node) in _RECORD_HELPERS:
        return sinks["code"][key] if isinstance(use.node.func, ast.Name) else set()
    return sinks["code"][key]


def outside_faults(unit: Unit, sinks: Sinks, rules: Rules) -> list[str]:
    """Each sink call in a module outside the flow engine whose code is a flow code literal or can't be resolved,
    and each message of a call whose code is a catalogue constant that isn't a permitted form."""
    faults = []
    flow: set[int] = set()
    for use in _uses(unit.module, unit.tree):
        site = f"{unit.module}:{use.qualname}"
        for spec in sorted(_sink_specs(sinks, use, unit.origins), key=str):
            arg = _argument(use.node, spec)
            kind = "unresolved" if arg is None else _code_kind(arg, unit, rules)
            text = ast.unparse(arg) if arg is not None else _unseen(use.node)
            if kind == "flow":
                flow.add(id(use.node))
            elif kind == "unresolved" and text not in rules.codes.get(site, {}):
                faults.append(f"{site}:{use.node.lineno}: code is `{text}`, no catalogue constant")
    return [*faults, *message_faults(unit, sinks, rules, frozenset(flow))]


def _name(path: Path) -> str:
    """A source's name: under `benchhand_core/` when it is in that package, else under `packages/`."""
    return path.relative_to(SOURCE if path.is_relative_to(SOURCE) else PACKAGES).as_posix()


def _other_trees() -> dict[str, ast.Module]:
    """Every other source of every package."""
    skip = {path for root in EMITTERS for path in ([root] if root.is_file() else root.rglob("*.py"))}
    return {_name(path): _parse(path) for path in _sources() if path not in skip}


def _emitter_trees() -> dict[str, ast.Module]:
    paths = [path for root in EMITTERS for path in ([root] if root.is_file() else sorted(root.rglob("*.py")))]
    return {
        _name(path): _parse(path) for path in paths if path != CATALOGUE and "__pycache__" not in path.parts
    }


def unchecked_helpers(
    trees: Mapping[str, ast.Module], sinks: Sinks, reported: Collection[str] | None = None
) -> list[str]:
    """Each function that passes a parameter on to a finding and that no scanned call site calls: its parameter
    reaches a finding unchecked."""
    origins = {module: _origins(module, tree) for module, tree in trees.items()}
    uses = [use for module, tree in trees.items() for use in _uses(module, tree)]
    called = {_resolve(known, use, origins[use.module]) for known in sinks.values() for use in uses}
    return [
        f"{module}:{name}: passes a parameter on to a finding, and no call site is checked"
        for known in sinks.values()
        for module, name in sorted(known)
        if module != ANY and (reported is None or module in reported) and (module, name) not in called
    ]


def emitter_faults(
    trees: dict[str, ast.Module], rules: Rules, others: Mapping[str, ast.Module] | None = None
) -> list[str]:
    """Every message and code at an emitter of `trees` that isn't a permitted form, and every flow emitter of
    `others` (the sources outside the flow engine) that isn't one."""
    every = {**trees, **(others or {})}
    sinks = derive_sinks(every)
    faults = unchecked_helpers(every, sinks, trees)
    for module, tree in trees.items():
        unit = Unit(module, tree, _origins(module, tree))
        faults += message_faults(unit, sinks, rules)
        faults += code_faults(unit, sinks, rules)
    for module, tree in (others or {}).items():
        faults += outside_faults(Unit(module, tree, _origins(module, tree)), sinks, rules)
    return faults


def _names() -> set[str]:
    return set(_catalogue_constants(_parse(CATALOGUE)))


# --- the static check ------------------------------------------------------------------------------------------


def catalogue_faults(trees: Mapping[str, ast.Module], catalogue: ast.Module) -> list[str]:
    """Each code literal outside the catalogue, each code assembled at run time, and each entry no module uses."""
    return [
        *missing_codes(trees, catalogue),
        *(f"{name}: {fault}" for name, tree in trees.items() for fault in built_codes(tree)),
        *(
            f"catalogue: {name} is imported and used by no module"
            for name in unused_entries(trees, catalogue)
        ),
    ]


_NOTHING_READ = "the scan read no emitter, no other source or no catalogue code, so it proves nothing"


def static_faults(
    emitters: Mapping[str, ast.Module],
    others: Mapping[str, ast.Module],
    catalogue: ast.Module,
    rules: Rules,
) -> list[str]:
    """The one static check (constitution IX): every fault of the catalogue and of every emitter. A scan that read
    no emitter, no other source or no catalogue code proves nothing, so it is a fault."""
    if not (emitters and others and _catalogue_constants(catalogue)):
        return [_NOTHING_READ]
    return [
        *catalogue_faults({**emitters, **others}, catalogue),
        *emitter_faults(dict(emitters), rules, others),
    ]


def test_the_flow_catalogue_and_its_emitters_pass_the_static_check() -> None:
    rules = Rules(SITE_ALLOWED, SITE_CODES, _names())
    assert static_faults(_emitter_trees(), _other_trees(), _parse(CATALOGUE), rules) == []


def test_the_code_strings_are_distinct_and_the_summaries_cover_them() -> None:
    from benchhand_core.flow import findings  # noqa: PLC0415 (the runtime view of what the scans read)

    constants = _catalogue_constants(_parse(CATALOGUE))
    assert len(set(constants.values())) == len(constants)
    assert set(findings.SUMMARIES) == set(constants.values())
    assert findings.summary(findings.NOT_YAML) == findings.SUMMARIES[findings.NOT_YAML]


# --- planted faults: each form the static check refuses, run through it ----------------------------------------

_CATALOGUE = 'NOT_BOOLEAN = "flow.load.not_boolean"\nNOT_YAML = "flow.load.not_yaml"\n'
# A clean emitter: it imports and uses each catalogue constant, so a fixture's one fault is the only one.
_BASE = """
from benchhand_contracts import Finding
from benchhand_core.flow import findings
from benchhand_core.flow.findings import NOT_BOOLEAN, NOT_YAML
def _clean_yaml():
    return Finding(code=NOT_YAML, message="fixed")
def _clean_boolean():
    return Finding(code=NOT_BOOLEAN, message="fixed")
"""
_IMPORTS = _BASE.split("def _clean_yaml")[0]
_TABLE = 'TABLE = {1: "a", 2: "b"}\n'
_LOOKUP = "\ndef f(k):\n    return Finding(code=NOT_YAML, message=TABLE[k])"


@dataclass(frozen=True)
class Planted:
    """A module of the flow engine (`m.py`) and one of another package (`other.py`) holding a planted fault, the
    catalogue they are checked against, the allowlists, and the faults the check reports, each without its line."""

    emitter: str = ""
    other: str = ""
    catalogue: str = _CATALOGUE
    allowed: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    codes: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    faults: tuple[str, ...] = ()


def _planted_faults(case: Planted) -> list[str]:
    rules = Rules(case.allowed, case.codes, set(_catalogue_constants(ast.parse(case.catalogue))))
    emitters = {"m.py": ast.parse(_BASE + case.emitter)}
    others = {"other.py": ast.parse(_IMPORTS + case.other)}
    found = static_faults(emitters, others, ast.parse(case.catalogue), rules)
    return [re.sub(r"(?<=:)\d+(?=: )|line \d+: ", "", fault).replace(":: ", ": ") for fault in found]


def _msg(expression: str, prefix: str = "") -> str:
    """Module text: `f(text)` returns a finding whose message is `expression`."""
    return f"{prefix}def f(text):\n    return Finding(code=NOT_YAML, message={expression})"


_COPY = 'def g(text):\n    return Finding(code=NOT_YAML, message=f"at {text}")'
_CODE = 'def f(text, a):\n    return Finding(code={}, message="x")'
_HELPER = "def h(message):\n    return Finding(code=NOT_YAML, message=message)\n"
_WRITE = "\ndef g(text, other):\n    "

PLANTED: dict[str, Planted] = {
    # the catalogue
    "a code literal outside the catalogue": Planted(
        emitter='x = "flow.load.c"', faults=("m.py: flow.load.c",)
    ),
    "a code assembled by an f-string": Planted(
        emitter='x = f"flow.{area}.x"', faults=("m.py: f'flow.{area}.x'",)
    ),
    "a code assembled by +": Planted(
        emitter='x = "flow.load." + area', faults=("m.py: 'flow.load.' + area",)
    ),
    "a code assembled by %": Planted(emitter='x = "flow.%s.x" % area', faults=("m.py: 'flow.%s.x' % area",)),
    "a code assembled by .format": Planted(
        emitter='x = "flow.{}.x".format(area)', faults=("m.py: 'flow.{}.x'.format(area)",)
    ),
    "a catalogue entry no module uses": Planted(
        catalogue=_CATALOGUE + 'UNUSED = "flow.load.unused"\n',
        faults=("catalogue: UNUSED is imported and used by no module",),
    ),
    # a message that isn't fixed text
    "a message built by .format": Planted(
        emitter=_msg('"at {}".format(text)'),
        faults=("m.py:f: `'at {}'.format(text)` is a Call, not a permitted message form",),
    ),
    "a message built by +": Planted(
        emitter=_msg('"at " + text'),
        faults=("m.py:f: `'at ' + text` is a BinOp, not a permitted message form",),
    ),
    "a message that is an f-string with an unlisted interpolation": Planted(
        emitter=_msg('f"at {text}"'), faults=("m.py:f: interpolates {text}",)
    ),
    "a message that is a conditional with an unlisted interpolation": Planted(
        emitter=_msg('f"at {text}" if text else "x"'), faults=("m.py:f: interpolates {text}",)
    ),
    "a message that is a name bound elsewhere": Planted(
        emitter=_msg("OTHER_NAME"), faults=("m.py:f: `OTHER_NAME` is bound elsewhere",)
    ),
    "a message looked up in a table of unfixed values": Planted(
        emitter=_msg("OPEN[text]", "OPEN = {1: other}\n"),
        faults=("m.py:f: in m.py:<module>: `other` is bound elsewhere",),
    ),
    "a message looked up with an unfixed default": Planted(
        emitter=_msg("TABLE.get(text, text)", _TABLE),
        faults=("m.py:f: a binding that isn't a plain assignment",),
    ),
    # a name that isn't bound to fixed text
    "a message name extended by +=": Planted(
        emitter='def f(text):\n    message = "x"\n    message += text\n    return Finding(code=NOT_YAML, message=message)',
        faults=("m.py:f: a binding that isn't a plain assignment",),
    ),
    "a message name bound twice at module level": Planted(
        emitter='FIXED = "a"\nFIXED = "b"\n' + _msg("FIXED"), faults=("m.py:f: `FIXED` is bound elsewhere",)
    ),
    # across calls
    "a parameter passed on, checked at its call site": Planted(
        emitter=_HELPER + "def f():\n    return h(missing)", faults=("m.py:f: `missing` is bound elsewhere",)
    ),
    "a parameter passed on that no call site checks": Planted(
        emitter=_HELPER.rstrip("\n"),
        faults=("m.py:h: passes a parameter on to a finding, and no call site is checked",),
    ),
    "a message through a helper of a helper": Planted(
        emitter=_HELPER + 'def g(text):\n    return h(text)\ndef f():\n    return g(f"at {nope}")',
        faults=("m.py:f: interpolates {nope}",),
    ),
    "an interpolation at a site that doesn't list it": Planted(
        emitter='def f(line):\n    return Finding(code=NOT_YAML, message=f"at {line}")\n' + _COPY,
        allowed={"m.py:f": {"line": "a line number"}},
        faults=("m.py:g: interpolates {text}",),
    ),
    # a code that isn't a catalogue constant
    "a code that is a string literal": Planted(
        emitter=_CODE.format('"decision.x"'),
        faults=("m.py:f: code is `'decision.x'`, no catalogue constant",),
    ),
    "a listed code expression at a site that doesn't list it": Planted(
        emitter=_CODE.format("text.code") + "\n" + _CODE.format("text.code").replace("def f", "def g"),
        codes={"m.py:f": {"text.code": "a record-layer code"}},
        faults=("m.py:g: code is `text.code`, no catalogue constant",),
    ),
    "a helper's code literal at its call site": Planted(
        emitter='def h(code, message):\n    return Finding(code=code, message=message)\ndef f():\n    return h("decision.x", "fixed")',
        faults=("m.py:f: code is `'decision.x'`, no catalogue constant",),
    ),
    "a code argument the scan can't see": Planted(
        emitter='def f(candidate):\n    return Finding(**{"code": candidate}, message="fixed")\ndef g(args):\n    return Finding(*args, message="fixed")',
        faults=(
            "m.py:f: code is `**{'code': candidate}`, no catalogue constant",
            "m.py:g: code is `*args`, no catalogue constant",
        ),
    ),
    # another package
    "a flow code literal in another package": Planted(
        other='def f():\n    return Finding(code="flow.load.not_yaml", message="x")',
        faults=(
            "other.py: flow.load.not_yaml",
            "other.py:f: code is `'flow.load.not_yaml'`, no catalogue constant",
        ),
    ),
    "a code that is a call in another package": Planted(
        other='def f(a):\n    return Finding(code=pick(a), message="x")',
        faults=("other.py:f: code is `pick(a)`, no catalogue constant",),
    ),
    "a code argument in a ** mapping in another package": Planted(
        other='def f(a):\n    return Finding(**a, message="x")',
        faults=("other.py:f: code is `**a`, no catalogue constant",),
    ),
    "an unlisted message of a catalogue code in another package": Planted(
        other='def f(text):\n    return Finding(code=NOT_YAML, message=f"at {text}")',
        faults=("other.py:f: interpolates {text}",),
    ),
    # a table that is written to
    "a table with a subscript store": Planted(
        emitter=_TABLE + _LOOKUP + _WRITE + 'TABLE["k"] = text',
        faults=("m.py:f: `TABLE` is written to, so it isn't fixed text: TABLE['k']",),
    ),
    "a table with a del": Planted(
        emitter=_TABLE + _LOOKUP + _WRITE + "del TABLE[1]",
        faults=("m.py:f: `TABLE` is written to, so it isn't fixed text: TABLE[1]",),
    ),
    "a table with an augmented assignment": Planted(
        emitter=_TABLE + _LOOKUP + _WRITE + "TABLE |= other",
        faults=("m.py:f: `TABLE` is no module-level table of messages",),
    ),
    "a table with a mutator call": Planted(
        emitter=_TABLE + _LOOKUP + _WRITE + "TABLE.update(other)",
        faults=("m.py:f: `TABLE` is written to, so it isn't fixed text: TABLE.update(other)",),
    ),
    "a table that is bound again": Planted(
        emitter=_TABLE + _LOOKUP + _WRITE + 'TABLE = {1: "x"}',
        faults=("m.py:f: `TABLE` is no module-level table of messages",),
    ),
}


@pytest.mark.parametrize("case", PLANTED.values(), ids=list(PLANTED))
def test_the_static_check_refuses_a_planted_fault(case: Planted) -> None:
    assert _planted_faults(case) == list(case.faults)


@pytest.mark.parametrize("missing", ["emitter", "other source", "catalogue code"])
def test_a_scan_that_read_nothing_is_a_fault(missing: str) -> None:
    module = {"m.py": ast.parse(_BASE)}
    emitters, others = ({} if missing == "emitter" else module), ({} if missing == "other source" else module)
    catalogue = ast.parse("" if missing == "catalogue code" else _CATALOGUE)

    assert static_faults(emitters, others, catalogue, Rules({}, {}, set())) == [_NOTHING_READ]

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Test-only inputs of the flow loader: a syntax-only CEL stand-in, the prototype flow's files and verified
bundles (spec 001, research R6)."""

from __future__ import annotations

import copy
import functools
import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path

import pytest
from benchhand_contracts import schema_at
from benchhand_core.cel.bundle import Origin, RuleListSource
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.rule_lists import load_rule_lists
from benchhand_core.flow.cel import CelCheck, CelIssue, ScopeSlot
from benchhand_core.flow.definition import RuleListKind, RulesBundle, VerifiedRuleList
from benchhand_core.record import store
from benchhand_core.record.formats import parse_yaml
from cel_expr_python import cel
from record_support import convert

REPOSITORY = Path(__file__).resolve().parents[4]
PROTOTYPE_FLOW = REPOSITORY / "tests" / "fixtures" / "flow" / "prototype-412b5d9"
HYBRID_FLOW = REPOSITORY / "tests" / "fixtures" / "flow" / "hybrid" / "flow.yaml"
LAMP_ARM_HW = REPOSITORY / "reference" / "examples" / "lamp-arm" / "hw"

_ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
_BUNDLE = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
_SLOT_MODELS = {
    ScopeSlot.gate_requirement: "GateActivation",
    ScopeSlot.edge_guard: "EdgeActivation",
    ScopeSlot.void_scope: "VoidScopeActivation",
    ScopeSlot.stage_check: "StageCheckActivation",
    ScopeSlot.approval_scope_selector: "ReapprovalScopeActivation",
}
_ERROR = re.compile(r"ERROR: <input>:(\d+):(\d+): ")


class SyntaxOnlyCel:
    """A `FlowCel` that checks syntax only, on cel-expr-python: every variable of the slot's activation model is
    declared dyn, so it can't type-check, and it gives no output type. Spec 002's host adapter replaces it
    (bead `bhn-fl87`)."""

    def __init__(self) -> None:
        self.checked: list[tuple[ScopeSlot, str]] = []

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        self.checked.append((scope, expression))
        model = schema_at(f"{_ACTIVATION}#/$defs/{_SLOT_MODELS[scope]}")
        env = cel.NewEnv(variables=dict.fromkeys(model["properties"], cel.Type.DYN))
        try:
            program = env.compile(expression)
        except RuntimeError as error:
            issues = {(int(line), int(column)) for line, column in _ERROR.findall(str(error))}
            return CelCheck(
                tuple(CelIssue(line, column, "a syntax error") for line, column in sorted(issues)), None, None
            )
        return CelCheck((), None, program)

    def eval(self, program: object, activation: Mapping[str, object]) -> object:
        assert isinstance(program, cel.Expression)
        return program.eval(data=dict(activation)).plain_value()

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        """The program's value with no variable bound: an expression that reads one fails, and gives None."""
        assert isinstance(program, cel.Expression)
        try:
            return program.eval(data={}).plain_value()
        except RuntimeError:
            return None


class TypedCel(SyntaxOnlyCel):
    """The stand-in, with the type checker's answer for named expressions: the issues it would find, or the
    output type it would give. A test double for what spec 002's host adapter types (bead `bhn-fl87`)."""

    def __init__(self, answers: Mapping[str, CelCheck]) -> None:
        super().__init__()
        self.answers = dict(answers)

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        checked = super().check(scope, expression)
        return self.answers.get(expression, checked)


def flow_source(folder: Path) -> bytes:
    """The bytes of flow.yaml in `folder`, as the caller's confined read (bead `bhn-sbmn`) gives them."""
    return (folder / "flow.yaml").read_bytes()


def verified_bundles(folder: Path) -> dict[RuleListKind, VerifiedRuleList]:
    """A verified rule list for each of the prototype flow's lists in `folder`: the list's bytes, and a bundle from
    the bundle contract's example, bound to that file and those bytes as spec 002's host binds it."""
    example = schema_at(_BUNDLE)["examples"][0]
    output_types = {RuleListKind.checks_by_iteration: "list(string)", RuleListKind.rigor: "list(string)"}
    bundles = {}
    for kind in RuleListKind:
        file = f"{kind.value.replace('_', '-')}.celpolicy"
        source = (folder / file).read_bytes()
        bundle = copy.deepcopy(example)
        bundle["rule_list"] |= {
            "file": file,
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "scope": f"rule_list.{kind.value}",
            "kind": kind.value,
            "output_type": output_types.get(kind, "string"),
        }
        bundles[kind] = VerifiedRuleList(kind, source, RulesBundle.model_validate(bundle))
    return bundles


def shipped_rule_lists() -> dict[RuleListKind, VerifiedRuleList]:
    """The four rule lists benchhand ships beside flow.yaml (`flow/data/`), each judged by the real CEL host against
    its shipped bundle, as spec 002's `load_rule_lists` does."""
    folder = Path(str(files("benchhand_core.flow") / "data"))
    verified = {}
    for kind in RuleListKind:
        source = RuleListSource(Origin.benchhand, kind, f"{kind.value.replace('_', '-')}.celpolicy", folder)
        report = load_rule_lists(CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}"}), [source])
        assert not report.refused, report.findings
        loaded = report.lists[0]
        verified[kind] = VerifiedRuleList(kind, loaded.text, loaded.bundle)
    return verified


@pytest.fixture
def flow_folder(tmp_path: Path) -> Path:
    """A copy of the prototype flow and its rule lists, for a test to seed."""
    folder = tmp_path / "flow"
    shutil.copytree(PROTOTYPE_FLOW, folder)
    return folder


@pytest.fixture
def hybrid_folder(tmp_path: Path) -> Path:
    """The loadable hybrid profile as flow.yaml, beside a copy of the prototype's rule lists, which it names."""
    folder = tmp_path / "hybrid"
    shutil.copytree(PROTOTYPE_FLOW, folder)
    shutil.copyfile(HYBRID_FLOW, folder / "flow.yaml")
    return folder


@functools.lru_cache(maxsize=4096)
def _parsed(text: str) -> object:
    return parse_yaml(text)


def parse_each_text_once_cached(text: str, *, line_offset: int = 0) -> object:
    """The record store's YAML parse, kept per text for the process. One flow call reads the whole lamp-arm
    record about ten times over, and the pure-Python bounded loader spent 80% of the next-action matrix (bead
    bhn-w8ck5) parsing the same few hundred texts again. The first parse of a text is the production one, so a
    text the bounds refuse raises each time (an exception is never cached); a hit returns a fresh copy, so no
    caller sees another's edits. The parser's own cases sit in tests/record, outside this fixture."""
    if line_offset:
        return parse_yaml(text, line_offset=line_offset)
    return copy.deepcopy(_parsed(text))


@pytest.fixture(autouse=True)
def parse_each_text_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every flow test reads the record through `parse_each_text_once_cached`."""
    monkeypatch.setattr(store, "parse_yaml", parse_each_text_once_cached)


_TEMPLATE: dict[str, Path] = {}


def copy_lamp_arm(destination: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project root under `destination` whose design/ is the reference lamp-arm record, converted to the current
    record version.

    The conversion runs once per test process into a session folder, and each call takes a copy (tests/record/
    conftest.py does the same): the conversion costs about 0.45 s, the copy about 0.01 s. The template lives in a
    module cache, not a session fixture, so the modules that import `lamp_arm` from here need nothing else."""
    if "template" not in _TEMPLATE:
        _TEMPLATE["template"] = convert(LAMP_ARM_HW, tmp_path_factory.mktemp("lamp-arm-template"))
    template = _TEMPLATE["template"]
    root = destination / "lamp-arm"
    shutil.copytree(template, root / template.name)
    return root


@pytest.fixture
def lamp_arm(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project root whose design/ is the reference lamp-arm record, converted to the current record version."""
    return copy_lamp_arm(tmp_path, tmp_path_factory)


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool, built once from tools/celcheck/ into a folder of the session. A missing `go` skips locally;
    in CI it fails, so the cases can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go not installed: the project-list cases need the compile tool, and CI installs go")
        pytest.skip("go not installed: run `mise install` to build the compile tool")
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", "-o", str(out), "."],  # noqa: S607
        cwd=REPOSITORY / "tools" / "celcheck",
        env={**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"},
        check=True,
    )
    return out
